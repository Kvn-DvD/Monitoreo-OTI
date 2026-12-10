"""Destinatarios, entrega SMTP y cola persistente para las alertas de Grafana."""
from __future__ import annotations
from contextlib import contextmanager
from email.message import EmailMessage
from email.utils import formataddr,formatdate
from pathlib import Path
from typing import Literal
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request,urlopen
import calendar,hashlib,json,logging,os,re,smtplib,socket,sqlite3,ssl,threading,time
from datetime import datetime,timedelta,timezone
from uuid import uuid4

from cryptography.fernet import Fernet,InvalidToken
from pydantic import BaseModel,Field,field_validator,model_validator
from backend.whatsapp import EvolutionClient,WhatsAppError
from backend.correlation import CorrelationDecision,CorrelationEngine,is_connectivity_alert

EVENTS={'cpu','temperature','unreachable','collection'}
EMAIL=re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?\.[A-Za-z]{2,63}$")

def email_address(value):
    value=value.strip()
    if len(value)>254 or not EMAIL.fullmatch(value) or '..' in value.split('@')[1]:
        raise ValueError('Escribe una dirección de correo válida, sin nombres ni espacios.')
    local,domain=value.rsplit('@',1)
    return local+'@'+domain.lower()

class Recipient(BaseModel):
    email:str=Field(max_length=254)
    name:str=Field(default='',max_length=80)
    active:bool=True
    @field_validator('email')
    @classmethod
    def valid_email(cls,value):return email_address(value)

class SMTPSettings(BaseModel):
    host:str=Field(default='',max_length=253)
    port:int=Field(default=587,ge=1,le=65535)
    security:Literal['starttls','tls']='starttls'
    username:str=Field(default='',max_length=254)
    password:str|None=Field(default=None,max_length=1024,repr=False)
    clear_password:bool=False
    from_address:str=Field(default='',max_length=254)
    from_name:str=Field(default='OTI Monitoreo',min_length=1,max_length=80)
    @field_validator('host','username','from_name')
    @classmethod
    def single_line(cls,value):
        if any(ord(c)<32 or ord(c)==127 for c in value):raise ValueError('No se permiten saltos de línea ni caracteres de control.')
        return value.strip()
    @field_validator('host')
    @classmethod
    def valid_host(cls,value):
        if value and not re.fullmatch(r'[A-Za-z0-9.:-]+',value):raise ValueError('Indica solo el nombre o IP del servidor, sin URL ni puerto.')
        return value
    @field_validator('from_address')
    @classmethod
    def valid_from(cls,value):return email_address(value) if value.strip() else ''

class NotificationSettings(BaseModel):
    enabled:bool=True
    mode:Literal['local','smtp']='local'
    recipients:list[Recipient]=Field(default_factory=lambda:[Recipient(email='oti-demo@example.test',name='Buzón de prueba')],max_length=30)
    events:list[Literal['cpu','temperature','unreachable','collection']]=Field(default_factory=lambda:sorted(EVENTS),max_length=4)
    notify_recovery:bool=True
    smtp:SMTPSettings=Field(default_factory=SMTPSettings)
    whatsapp_enabled:bool=False
    whatsapp_phone:str=''
    @field_validator('whatsapp_phone')
    @classmethod
    def valid_phone(cls,value):
        value=value.strip()
        if value and not re.fullmatch(r'\+[1-9][0-9]{6,14}',value):
            raise ValueError('Usa un número WhatsApp internacional, por ejemplo +51987654321.')
        return value
    @model_validator(mode='after')
    def valid_settings(self):
        addresses=[r.email.lower() for r in self.recipients]
        if len(addresses)!=len(set(addresses)):raise ValueError('Hay destinatarios repetidos.')
        if self.enabled and not any(r.active for r in self.recipients):raise ValueError('Agrega al menos un destinatario activo o desactiva los avisos.')
        if self.mode=='smtp' and (not self.smtp.host or not self.smtp.from_address):raise ValueError('Completa el servidor y la dirección del remitente para el envío real.')
        return self

class TestMail(BaseModel):
    recipient:str=Field(max_length=254)
    @field_validator('recipient')
    @classmethod
    def valid_recipient(cls,value):return email_address(value)

class TestWhatsApp(BaseModel):
    pass

class GrafanaAlert(BaseModel):
    status:Literal['firing','resolved']
    labels:dict[str,str]=Field(default_factory=dict,max_length=40)
    annotations:dict[str,str]=Field(default_factory=dict,max_length=30)
    startsAt:str=Field(default='',max_length=100)
    fingerprint:str=Field(default='',max_length=128)
    @field_validator('labels','annotations')
    @classmethod
    def bounded_values(cls,value):
        if any(len(k)>128 or len(v)>4000 for k,v in value.items()):raise ValueError('Alerta demasiado grande.')
        return value

class GrafanaNotification(BaseModel):
    alerts:list[GrafanaAlert]=Field(min_length=1,max_length=100)

class NotificationError(ValueError):pass

class LocalMailboxUnavailable(OSError):
    """No hay buzón SMTP local escuchando; el aviso solo queda en el historial."""

def _utc(value:str)->datetime:
    parsed=datetime.fromisoformat(value.strip().replace('Z','+00:00'))
    if parsed.tzinfo is None:parsed=parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)

def _iso(value:datetime)->str:
    return value.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')

def _shift_months(value:datetime,months:int)->datetime:
    index=value.month-1+months
    year=value.year+index//12;month=index%12+1
    day=min(value.day,calendar.monthrange(year,month)[1])
    return value.replace(year=year,month=month,day=day)

class MaintenanceWindowInput(BaseModel):
    """Ventana de mantenimiento que silencia los avisos externos."""
    name:str=Field(min_length=3,max_length=120)
    start_at:str=Field(min_length=10,max_length=40)
    end_at:str=Field(min_length=10,max_length=40)
    recurring:Literal['none','weekly','monthly']='none'
    device_ids:list[str]=Field(default_factory=list,max_length=200)
    faculty_ids:list[str]=Field(default_factory=list,max_length=100)
    active:bool=True
    @field_validator('name')
    @classmethod
    def clean_name(cls,value):
        value=value.strip()
        if not value or any(ord(c)<32 or ord(c)==127 for c in value):raise ValueError('Indica un motivo válido para la ventana.')
        return value
    @field_validator('start_at','end_at')
    @classmethod
    def valid_date(cls,value):
        try:return _iso(_utc(value))
        except ValueError:raise ValueError('Usa una fecha ISO-8601 en UTC, por ejemplo 2026-12-10T22:00:00Z.')
    @field_validator('device_ids','faculty_ids')
    @classmethod
    def clean_scope(cls,values):
        output=[]
        for raw in values:
            item=str(raw).strip()
            if not item or len(item)>120 or any(ord(c)<32 or ord(c)==127 for c in item):continue
            if item not in output:output.append(item)
        return output
    @model_validator(mode='after')
    def valid_window(self):
        start=_utc(self.start_at);end=_utc(self.end_at)
        if end<=start:raise ValueError('El fin de la ventana debe ser posterior al inicio.')
        if self.recurring!='none' and end-start>timedelta(days=31):
            raise ValueError('Una ventana recurrente no puede durar más de 31 días.')
        return self

class NotificationService:
    def __init__(self,data_dir:Path,local_host='127.0.0.1',local_port=1026):
        self.data_dir=data_dir;self.path=data_dir/'oti.sqlite3'
        self.local_host=local_host;self.local_port=local_port
        self.lock=threading.RLock();self.cipher=None
        # Se asigna desde app.py cuando el inventario ya está disponible.
        self.correlation:CorrelationEngine|None=None

    @contextmanager
    def db(self):
        con=sqlite3.connect(self.path,timeout=10);con.row_factory=sqlite3.Row
        try:yield con;con.commit()
        except Exception:con.rollback();raise
        finally:con.close()

    def initialize(self):
        with self.db() as con:
            con.executescript('''
            CREATE TABLE IF NOT EXISTS notification_settings(id INTEGER PRIMARY KEY CHECK(id=1),config TEXT NOT NULL,password_cipher TEXT NOT NULL DEFAULT '',revision INTEGER NOT NULL DEFAULT 1);
            CREATE TABLE IF NOT EXISTS notification_deliveries(id INTEGER PRIMARY KEY,created_at REAL NOT NULL,updated_at REAL NOT NULL,kind TEXT NOT NULL,event_key TEXT NOT NULL,revision INTEGER NOT NULL,mode TEXT NOT NULL,recipients TEXT NOT NULL,subject TEXT NOT NULL,body TEXT NOT NULL,status TEXT NOT NULL,attempts INTEGER NOT NULL DEFAULT 0,next_attempt REAL NOT NULL DEFAULT 0,detail TEXT NOT NULL DEFAULT '');
            CREATE TABLE IF NOT EXISTS notification_event_states(event_key TEXT PRIMARY KEY,active INTEGER NOT NULL,starts_at TEXT NOT NULL,updated_at REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS maintenance_windows(
                id TEXT PRIMARY KEY,name TEXT NOT NULL,start_at TEXT NOT NULL,end_at TEXT NOT NULL,
                recurring TEXT NOT NULL DEFAULT 'none',device_ids TEXT NOT NULL DEFAULT '[]',
                faculty_ids TEXT NOT NULL DEFAULT '[]',created_by TEXT NOT NULL DEFAULT '',
                created_at REAL NOT NULL,active INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE IF NOT EXISTS alert_correlations(
                device_id TEXT NOT NULL,alertname TEXT NOT NULL,hostname TEXT NOT NULL DEFAULT '',
                faculty TEXT NOT NULL DEFAULT '',role TEXT NOT NULL DEFAULT '',starts_at TEXT NOT NULL DEFAULT '',
                state TEXT NOT NULL DEFAULT 'active',is_root_cause INTEGER NOT NULL DEFAULT 0,
                suppressed_by_device_id TEXT NOT NULL DEFAULT '',suppressed_by_hostname TEXT NOT NULL DEFAULT '',
                suppressed_by_faculty TEXT NOT NULL DEFAULT '',correlation_reason TEXT NOT NULL DEFAULT '',
                release_at REAL,updated_at REAL NOT NULL,
                PRIMARY KEY(device_id,alertname)
            );
            CREATE INDEX IF NOT EXISTS notification_pending ON notification_deliveries(status,next_attempt);
            CREATE INDEX IF NOT EXISTS notification_dedup ON notification_deliveries(event_key,created_at);
            CREATE INDEX IF NOT EXISTS alert_correlation_root ON alert_correlations(state,is_root_cause);
            CREATE INDEX IF NOT EXISTS alert_correlation_parent ON alert_correlations(suppressed_by_device_id,state);
            ''')
            row=con.execute('SELECT * FROM notification_settings WHERE id=1').fetchone()
            if row is None:
                defaults=NotificationSettings().model_dump(exclude={'smtp':{'password','clear_password'}})
                con.execute('INSERT INTO notification_settings(id,config) VALUES(1,?)',(json.dumps(defaults),))
            delivery_columns={row['name'] for row in con.execute('PRAGMA table_info(notification_deliveries)')}
            if 'silenced_by_maintenance' not in delivery_columns:
                con.execute('ALTER TABLE notification_deliveries ADD COLUMN silenced_by_maintenance INTEGER NOT NULL DEFAULT 0')
            if 'maintenance_window_name' not in delivery_columns:
                con.execute("ALTER TABLE notification_deliveries ADD COLUMN maintenance_window_name TEXT NOT NULL DEFAULT ''")
            # Un trabajo interrumpido puede reintentarse; conserva su ID e intentos.
            con.execute("UPDATE notification_deliveries SET status='queued' WHERE status='sending'")
        keyfile=self.data_dir/'notification.key'
        if not keyfile.exists():
            if row is not None and row['password_cipher']:raise RuntimeError('Falta la clave de notificaciones. Restaura también notification.key desde la copia privada.')
            try:
                fd=os.open(keyfile,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
                with os.fdopen(fd,'wb') as stream:stream.write(Fernet.generate_key())
            except FileExistsError:pass
        self.cipher=Fernet(keyfile.read_bytes())
        if os.name!='nt':keyfile.chmod(0o600)

    def _settings(self):
        with self.db() as con:row=con.execute('SELECT * FROM notification_settings WHERE id=1').fetchone()
        config=json.loads(row['config']);config['revision']=row['revision']
        config.setdefault('whatsapp_enabled',False);config.setdefault('whatsapp_phone','')
        return config,row['password_cipher']

    def get(self):
        config,secret=self._settings();config['smtp']['password_set']=bool(secret)
        return config

    def save(self,body:NotificationSettings):
        with self.lock:
            old,cipher=self._settings();smtp=body.smtp
            if body.whatsapp_enabled and not self.whatsapp_provider()['configured']:
                raise NotificationError('Configura primero las variables OTI_WHATSAPP_* del proveedor.')
            changed=(old['smtp']['host'],old['smtp']['username'])!=(smtp.host,smtp.username)
            if smtp.clear_password or changed:cipher=''
            if smtp.password:cipher=self.cipher.encrypt(smtp.password.encode()).decode()
            if body.mode=='smtp' and smtp.username and not cipher:raise NotificationError('Escribe la contraseña para esta cuenta y servidor SMTP.')
            config=body.model_dump(exclude={'smtp':{'password','clear_password'}})
            # El número solo se administra al vincular WhatsApp; un formulario
            # antiguo no debe borrar el número ya vinculado.
            if not config.get('whatsapp_phone'):config['whatsapp_phone']=old.get('whatsapp_phone','')
            if config['whatsapp_enabled'] and not config['whatsapp_phone']:
                raise NotificationError('Vincula un número de WhatsApp antes de activar este canal.')
            with self.db() as con:
                con.execute('UPDATE notification_settings SET config=?,password_cipher=?,revision=revision+1 WHERE id=1',(json.dumps(config,ensure_ascii=False),cipher))
                con.execute("UPDATE notification_deliveries SET status='skipped',detail='Configuración modificada antes de enviar.',updated_at=? WHERE status='queued'",(time.time(),))
        return self.get()

    def set_whatsapp_phone(self,phone:str,enabled:bool|None=None):
        """Guarda el único número activo. Reemplaza el anterior y descarta su cola."""
        phone=(phone or '').strip()
        if phone and not re.fullmatch(r'\+[1-9][0-9]{6,14}',phone):
            raise NotificationError('Usa un número WhatsApp internacional, por ejemplo +51987654321.')
        with self.lock:
            config,_=self._settings()
            previous=config.get('whatsapp_phone','')
            if enabled is not None:config['whatsapp_enabled']=bool(enabled)
            if not phone:config['whatsapp_enabled']=False
            config['whatsapp_phone']=phone
            with self.db() as con:
                con.execute('UPDATE notification_settings SET config=? WHERE id=1',(json.dumps(config,ensure_ascii=False),))
                if previous!=phone:
                    con.execute("UPDATE notification_deliveries SET status='skipped',detail=?,updated_at=? WHERE status IN ('queued','sending') AND mode='whatsapp'",('Número de WhatsApp reemplazado antes de enviar.',time.time()))
        return self.get()

    def deliveries(self,limit=12):
        with self.db() as con:
            rows=con.execute('SELECT id,created_at,updated_at,kind,mode,subject,status,attempts,detail,recipients,silenced_by_maintenance,maintenance_window_name FROM notification_deliveries ORDER BY id DESC LIMIT ?',(limit,)).fetchall()
        output=[]
        for row in rows:
            item=dict(row,recipients=json.loads(row['recipients']))
            item['silenced_by_maintenance']=bool(item['silenced_by_maintenance'])
            output.append(item)
        return output

    def status(self):
        config,_=self._settings();rows=self.deliveries(1)
        last={k:v for k,v in rows[0].items() if k!='recipients'} if rows else None
        provider=self.whatsapp_provider()
        return {'enabled':config['enabled'],'mode':config['mode'],'configured':config['mode']=='local' or bool(config['smtp']['host'] and config['smtp']['from_address']),'whatsapp_enabled':config['whatsapp_enabled'],'whatsapp_phone':config.get('whatsapp_phone',''),'whatsapp_provider':provider['provider'],'whatsapp_configured':provider['configured'],'last_delivery':last}

    @staticmethod
    def whatsapp_provider():
        provider=os.getenv('OTI_WHATSAPP_PROVIDER','').strip().lower()
        if provider=='evolution':
            configured=bool(os.getenv('OTI_WHATSAPP_API_URL') and os.getenv('OTI_WHATSAPP_API_TOKEN') and os.getenv('OTI_WHATSAPP_INSTANCE'))
        elif provider=='twilio':
            configured=bool(os.getenv('OTI_TWILIO_ACCOUNT_SID') and os.getenv('OTI_TWILIO_AUTH_TOKEN') and os.getenv('OTI_TWILIO_WHATSAPP_FROM'))
        elif provider=='meta':
            configured=bool(os.getenv('OTI_META_PHONE_NUMBER_ID') and os.getenv('OTI_META_ACCESS_TOKEN') and os.getenv('OTI_META_TEMPLATE_NAME'))
        else:
            provider=''
            configured=False
        return {'provider':provider,'configured':configured}

    def _insert(self,con,config,kind,event_key,recipients,subject,body,mode=None):
        now=time.time()
        mode=mode or config['mode']
        return con.execute('INSERT INTO notification_deliveries(created_at,updated_at,kind,event_key,revision,mode,recipients,subject,body,status,next_attempt) VALUES(?,?,?,?,?,?,?,?,?,?,?)',(now,now,kind,event_key,config['revision'],mode,json.dumps(recipients),subject[:250],body[:50000],'queued',now)).lastrowid

    def queue_test(self,recipient):
        config,_=self._settings()
        if recipient not in [r['email'] for r in config['recipients'] if r['active']]:raise NotificationError('Elige un destinatario activo de la configuración guardada.')
        with self.db() as con:
            con.execute('BEGIN IMMEDIATE')
            if con.execute("SELECT count(*) FROM notification_deliveries WHERE kind='test' AND created_at>?",(time.time()-60,)).fetchone()[0]>=3:raise NotificationError('Espera un minuto antes de volver a probar el correo.')
            return self._insert(con,config,'test','test',[recipient],'[DEMO OTI] Prueba de notificación','Mensaje de prueba del sistema OTI.\n\nNo corresponde a una incidencia real.\n\n'+('Entrega únicamente en el buzón local de Demostración.' if config['mode']=='local' else 'Se solicitó una prueba de entrega al servicio SMTP configurado.'))

    def queue_whatsapp_test(self):
        config,_=self._settings()
        provider=self.whatsapp_provider()
        if not provider['configured']:raise NotificationError('Configura el proveedor WhatsApp mediante variables OTI_WHATSAPP_* antes de probarlo.')
        if not config['whatsapp_phone']:raise NotificationError('Vincula primero un número de WhatsApp desde la interfaz.')
        with self.db() as con:
            con.execute('BEGIN IMMEDIATE')
            if con.execute("SELECT count(*) FROM notification_deliveries WHERE kind='whatsapp-test' AND created_at>?",(time.time()-60,)).fetchone()[0]>=3:
                raise NotificationError('Espera un minuto antes de volver a probar WhatsApp.')
            return self._insert(con,config,'whatsapp-test','whatsapp-test',[config['whatsapp_phone']],'Prueba de notificación OTI','Prueba de entrega WhatsApp del sistema OTI. No corresponde a una incidencia real.','whatsapp')
    @staticmethod
    def category(alert):
        event=alert.labels.get('oti_event','')
        if event in EVENTS:return event
        name=alert.labels.get('alertname','').lower()
        if 'cpu' in name:return 'cpu'
        if 'temperatura' in name:return 'temperature'
        if 'sin respuesta' in name or 'vencidas' in name:return 'unreachable'
        return 'collection'

    # ------------------------------------------------------------------
    # Correlación jerárquica y supresión en cascada
    # ------------------------------------------------------------------
    def _engine(self):
        engine=getattr(self,'correlation',None)
        if engine is not None:
            try:engine.refresh()
            except Exception:logging.exception('No se pudo actualizar la jerarquía de correlación.')
        return engine

    @staticmethod
    def _alert_name(alert):
        return (alert.labels.get('alertname') or '').strip() or 'Equipo sin respuesta'

    def _correlation_entries(self,alerts):
        """Devuelve sólo las alertas de conectividad que pertenecen al inventario."""
        engine=self._engine()
        if engine is None:return []
        entries=[]
        for index,alert in enumerate(alerts):
            labels=alert.labels
            if not is_connectivity_alert(labels,labels.get('alertname','')):continue
            device=engine.resolve(labels)
            if not device:continue
            entries.append((index,alert,device,self._alert_name(alert)))
        return entries

    def _active_roots(self,con):
        engine=self._engine()
        if engine is None:return []
        rows=con.execute("SELECT device_id FROM alert_correlations WHERE state='active' AND is_root_cause=1").fetchall()
        roots=[]
        for row in rows:
            device=engine.resolve(ident=row['device_id'])
            if device:roots.append(device)
        return roots

    @staticmethod
    def _find_root(engine,device,active_roots):
        """Busca la causa raíz activa más cercana que explica la caída del equipo."""
        best=None
        for root in active_roots:
            if root.id==device.id:continue
            reason=engine.relationship(device,root)
            if not reason:continue
            distance=100
            for index,ancestor in enumerate(engine.ancestors(device.id),start=1):
                if ancestor.id==root.id:distance=index;break
            candidate=(distance,-root.rank,(root.hostname or '').lower(),root,reason)
            if best is None or candidate[:3]<best[:3]:best=candidate
        if best is None:return None,None
        return best[3],best[4]

    def _write_correlation(self,con,alert,device,alertname,*,state,is_root_cause,root=None,reason='',release_at=None):
        started=alert.startsAt or time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime())
        con.execute(
            '''INSERT INTO alert_correlations(
                   device_id,alertname,hostname,faculty,role,starts_at,state,is_root_cause,
                   suppressed_by_device_id,suppressed_by_hostname,suppressed_by_faculty,
                   correlation_reason,release_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(device_id,alertname) DO UPDATE SET
                   hostname=excluded.hostname,faculty=excluded.faculty,role=excluded.role,
                   starts_at=excluded.starts_at,state=excluded.state,is_root_cause=excluded.is_root_cause,
                   suppressed_by_device_id=excluded.suppressed_by_device_id,
                   suppressed_by_hostname=excluded.suppressed_by_hostname,
                   suppressed_by_faculty=excluded.suppressed_by_faculty,
                   correlation_reason=excluded.correlation_reason,release_at=excluded.release_at,
                   updated_at=excluded.updated_at''',
            (device.id,alertname,device.hostname,device.faculty,device.label,started,state,int(is_root_cause),
             root.id if root else '',root.hostname if root else '',root.faculty if root else '',
             reason or '',release_at,time.time()),
        )

    def _apply_correlation(self,con,alerts):
        """Actualiza la jerarquía antes de encolar. Devuelve una decisión por alerta."""
        decisions=[CorrelationDecision() for _ in alerts]
        entries=self._correlation_entries(alerts)
        engine=self._engine()
        if not entries or engine is None:return decisions
        now=time.time()
        active_roots=self._active_roots(con)

        # 1. Recuperaciones: retiran raíces activas y programan la gracia de sus hijos.
        for index,alert,device,alertname in entries:
            if alert.status!='resolved':continue
            row=con.execute('SELECT state,is_root_cause FROM alert_correlations WHERE device_id=? AND alertname=?',(device.id,alertname)).fetchone()
            if row and row['state']!='resolved' and row['is_root_cause']:
                con.execute(
                    "UPDATE alert_correlations SET release_at=?,updated_at=? WHERE state='suppressed' AND suppressed_by_device_id=?",
                    (now+engine.grace_seconds,now,device.id),
                )
            active_roots=[root for root in active_roots if root.id!=device.id]
            self._write_correlation(con,alert,device,alertname,state='resolved',is_root_cause=False)
            decisions[index]=CorrelationDecision(reason='Alerta recuperada.')

        # 2. Caídas: primero las raíces de mayor jerarquía; luego sus dependientes.
        firing=[entry for entry in entries if entry[1].status=='firing']
        firing.sort(key=lambda entry:(-entry[2].rank,(entry[2].hostname or '').lower(),entry[2].id))
        for index,alert,device,alertname in firing:
            existing=con.execute('SELECT * FROM alert_correlations WHERE device_id=? AND alertname=?',(device.id,alertname)).fetchone()
            # La gracia posterior a la recuperación del padre mantiene la supresión temporalmente.
            if existing and existing['state']=='suppressed' and existing['release_at'] and existing['release_at']>now:
                root=engine.resolve(ident=existing['suppressed_by_device_id']) if existing['suppressed_by_device_id'] else None
                self._write_correlation(con,alert,device,alertname,state='suppressed',is_root_cause=False,root=root,
                                        reason=existing['correlation_reason'],release_at=existing['release_at'])
                decisions[index]=CorrelationDecision(suppressed=True,root=root,reason=existing['correlation_reason'])
                continue
            root,reason=self._find_root(engine,device,active_roots)
            if root is not None:
                self._write_correlation(con,alert,device,alertname,state='suppressed',is_root_cause=False,root=root,reason=reason)
                decisions[index]=CorrelationDecision(suppressed=True,root=root,reason=reason)
                continue
            is_root=engine.is_root_candidate(device)
            if is_root and all(item.id!=device.id for item in active_roots):active_roots.append(device)
            note=('Causa raíz: el equipo concentra la conectividad aguas abajo.' if is_root else '')
            self._write_correlation(con,alert,device,alertname,state='active',is_root_cause=is_root,reason=note)
            decisions[index]=CorrelationDecision(is_root_cause=is_root,reason=note or None)
            if is_root:
                # Las alertas de hijos que ya estaban activas también pasan a supresión.
                for row in con.execute("SELECT * FROM alert_correlations WHERE state='active' AND is_root_cause=0 AND device_id<>?",(device.id,)).fetchall():
                    child=engine.resolve(ident=row['device_id'])
                    if not child:continue
                    reason=engine.relationship(child,device)
                    if not reason:continue
                    con.execute(
                        '''UPDATE alert_correlations SET state='suppressed',suppressed_by_device_id=?,
                           suppressed_by_hostname=?,suppressed_by_faculty=?,correlation_reason=?,release_at=NULL,updated_at=?
                           WHERE device_id=? AND alertname=?''',
                        (device.id,device.hostname,device.faculty,reason,now,row['device_id'],row['alertname']),
                    )
        return decisions

    def _decorate_correlation(self,con,row):
        item=dict(row)
        item['is_root_cause']=bool(item['is_root_cause'])
        item['suppressed_by']=None
        if item['suppressed_by_device_id']:
            item['suppressed_by']={'device_id':item['suppressed_by_device_id'],'hostname':item['suppressed_by_hostname'],'faculty':item['suppressed_by_faculty']}
        item['suppressed_count']=0
        if item['is_root_cause']:
            item['suppressed_count']=con.execute("SELECT count(*) FROM alert_correlations WHERE state='suppressed' AND suppressed_by_device_id=?",(item['device_id'],)).fetchone()[0]
        return item

    def correlation_events(self):
        with self.db() as con:
            rows=con.execute('SELECT * FROM alert_correlations ORDER BY is_root_cause DESC,updated_at DESC').fetchall()
            return [self._decorate_correlation(con,row) for row in rows]

    def correlation_for(self,device_id,alertname=None):
        if not device_id:return None
        with self.db() as con:
            if alertname:
                row=con.execute('SELECT * FROM alert_correlations WHERE device_id=? AND alertname=?',(device_id,alertname)).fetchone()
            else:
                row=con.execute('SELECT * FROM alert_correlations WHERE device_id=? ORDER BY is_root_cause DESC,updated_at DESC LIMIT 1',(device_id,)).fetchone()
            return self._decorate_correlation(con,row) if row else None

    def correlated_summary(self):
        with self.db() as con:
            roots=con.execute("SELECT * FROM alert_correlations WHERE state='active' AND is_root_cause=1 ORDER BY updated_at DESC").fetchall()
            incidents=[]
            for root in roots:
                children=con.execute("SELECT * FROM alert_correlations WHERE state='suppressed' AND suppressed_by_device_id=? ORDER BY hostname",(root['device_id'],)).fetchall()
                incidents.append({
                    'root_cause':self._decorate_correlation(con,root),
                    'root':{'device_id':root['device_id'],'hostname':root['hostname'],'faculty':root['faculty'],'role':root['role']},
                    'suppressed_count':len(children),
                    'affected_devices':[
                        {'device_id':child['device_id'],'hostname':child['hostname'],'faculty':child['faculty'],
                         'role':child['role'],'correlation_reason':child['correlation_reason']}
                        for child in children
                    ],
                })
        return {'incidents':incidents,'total':len(incidents),'generated_at':time.time()}

    def release_expired_suppressions(self):
        """Libera la cascada cuando el padre lleva recuperado el periodo de gracia."""
        with self.lock:
            now=time.time();released=[]
            with self.db() as con:
                con.execute('BEGIN IMMEDIATE')
                rows=con.execute("SELECT * FROM alert_correlations WHERE state='suppressed' AND release_at IS NOT NULL AND release_at<=? ORDER BY release_at",(now,)).fetchall()
                for row in rows:
                    parent=con.execute('SELECT state,is_root_cause FROM alert_correlations WHERE device_id=?',(row['suppressed_by_device_id'],)).fetchone()
                    if parent and parent['state']=='active' and parent['is_root_cause']:
                        con.execute('UPDATE alert_correlations SET release_at=NULL,updated_at=? WHERE device_id=? AND alertname=?',(now,row['device_id'],row['alertname']))
                        continue
                    con.execute(
                        '''UPDATE alert_correlations SET state='active',is_root_cause=0,
                           suppressed_by_device_id='',suppressed_by_hostname='',suppressed_by_faculty='',
                           correlation_reason=?,release_at=NULL,updated_at=? WHERE device_id=? AND alertname=?''',
                        (f'Cascada liberada: {row["suppressed_by_hostname"]} se recuperó y el equipo sigue sin responder.',now,row['device_id'],row['alertname']),
                    )
                    released.append(dict(row))
            queued=0
            if released:
                config,_=self._settings()
                recipients=[r['email'] for r in config['recipients'] if r['active']]
                whatsapp=config.get('whatsapp_enabled') and bool(config.get('whatsapp_phone'))
                if config['enabled'] and 'unreachable' in config['events'] and (recipients or whatsapp):
                    with self.db() as con:
                        con.execute('BEGIN IMMEDIATE')
                        for row in released:
                            title=' '.join((row['alertname'] or 'Equipo sin respuesta').split())[:150]
                            body=('Equipo: '+row['hostname']+'\nIP de gestión: no indicada\nZona: '+(row['faculty'] or 'No indicada')
                                  +'\nEstado: Atención\nMotivo: El equipo sigue sin responder después de la recuperación de '
                                  +row['suppressed_by_hostname']+'. La supresión en cascada fue liberada.')
                            digest=hashlib.sha256(json.dumps({'device':row['device_id'],'released':int(now),'starts':row['starts_at']},sort_keys=True).encode()).hexdigest()
                            window=self.maintenance_for({'device_id':row['device_id'],'faculty':row['faculty']},con)
                            if window:
                                self._record_silenced(con,config,GrafanaAlert(status='firing',
                                    labels={'alertname':row['alertname'],'device':row['hostname'],'device_id':row['device_id'],'faculty':row['faculty']},
                                    annotations={'summary':'Cascada liberada durante la ventana de mantenimiento.'},startsAt=row['starts_at']),digest,window)
                                continue
                            if recipients:self._insert(con,config,'alert',digest,recipients,'[OTI] Atención · '+title,body);queued+=1
                            if whatsapp:self._insert(con,config,'alert',digest+'-whatsapp',[config['whatsapp_phone']],'[OTI WhatsApp] Atención · '+title,body,'whatsapp');queued+=1
            return {'released':len(released),'queued':queued}

    # ------------------------------------------------------------------
    # Ventanas de mantenimiento (silenciamiento de alertas)
    # ------------------------------------------------------------------
    @staticmethod
    def _occurrence(window,now):
        """Devuelve el intervalo vigente de la ventana, o None si está cerrada."""
        start=_utc(window['start_at']);end=_utc(window['end_at'])
        recurring=window.get('recurring') or 'none'
        duration=end-start
        if recurring=='none':return (start,end) if start<=now<end else None
        if now<start:return None
        if recurring=='weekly':
            steps=max(0,int((now-start).total_seconds()//(7*86400)))
            candidate=start+timedelta(weeks=steps)
            if candidate>now:steps-=1;candidate=start+timedelta(weeks=steps)
            finish=candidate+duration
            if now>=finish and steps>0:
                candidate=start+timedelta(weeks=steps-1);finish=candidate+duration
        else:
            steps=max(0,(now.year-start.year)*12+(now.month-start.month))
            candidate=_shift_months(start,steps)
            if candidate>now:steps-=1;candidate=_shift_months(start,steps)
            finish=candidate+duration
            if now>=finish and steps>0:
                candidate=_shift_months(start,steps-1);finish=candidate+duration
        return (candidate,finish) if candidate<=now<finish else None

    @staticmethod
    def _decorate_window(window,now):
        item=dict(window)
        item['device_ids']=json.loads(item.get('device_ids') or '[]')
        item['faculty_ids']=json.loads(item.get('faculty_ids') or '[]')
        item['active']=bool(item.get('active',1))
        occurrence=NotificationService._occurrence(item,now) if item['active'] else None
        item['currently_active']=bool(occurrence)
        item['occurrence_start']=_iso(occurrence[0]) if occurrence else ''
        item['occurrence_end']=_iso(occurrence[1]) if occurrence else ''
        return item

    def maintenance_windows(self,active_only=False):
        now=datetime.now(timezone.utc)
        with self.db() as con:rows=con.execute('SELECT * FROM maintenance_windows ORDER BY start_at,id').fetchall()
        windows=[self._decorate_window(row,now) for row in rows]
        return [window for window in windows if window['currently_active']] if active_only else windows

    def maintenance_window(self,window_id):
        now=datetime.now(timezone.utc)
        with self.db() as con:row=con.execute('SELECT * FROM maintenance_windows WHERE id=?',(window_id,)).fetchone()
        return self._decorate_window(row,now) if row else None

    def create_maintenance_window(self,body:MaintenanceWindowInput,created_by=''):
        window_id=str(uuid4())
        with self.db() as con:
            con.execute(
                'INSERT INTO maintenance_windows(id,name,start_at,end_at,recurring,device_ids,faculty_ids,created_by,created_at,active) VALUES(?,?,?,?,?,?,?,?,?,?)',
                (window_id,body.name,body.start_at,body.end_at,body.recurring,json.dumps(body.device_ids),json.dumps(body.faculty_ids),created_by[:120],time.time(),int(body.active)),
            )
        return self.maintenance_window(window_id)

    def delete_maintenance_window(self,window_id):
        with self.db() as con:return con.execute('DELETE FROM maintenance_windows WHERE id=?',(window_id,)).rowcount>0

    @staticmethod
    def _covers(window,labels):
        device=str(labels.get('device_id') or '').strip()
        faculty=str(labels.get('faculty') or labels.get('facultad_zona') or '').strip()
        devices=window.get('device_ids') or []
        faculties=window.get('faculty_ids') or []
        if not devices and not faculties:return True
        return bool((device and device in devices) or (faculty and faculty in faculties))

    def maintenance_for(self,labels,con=None):
        """Devuelve la ventana activa que cubre la alerta, si existe."""
        if not isinstance(labels,dict):return None
        now=datetime.now(timezone.utc)
        if con is not None:
            rows=con.execute('SELECT * FROM maintenance_windows WHERE active=1').fetchall()
        else:
            with self.db() as own:rows=own.execute('SELECT * FROM maintenance_windows WHERE active=1').fetchall()
        matches=[]
        for row in rows:
            window=self._decorate_window(row,now)
            if window['currently_active'] and self._covers(window,labels):matches.append(window)
        if not matches:return None
        matches.sort(key=lambda item:item['occurrence_start'])
        return matches[-1]

    def _record_silenced(self,con,config,alert,digest,window):
        title=' '.join((alert.labels.get('alertname') or 'Alerta del sistema').split())[:150]
        device=alert.labels.get('device',alert.labels.get('device_id','Sistema de recolección'))
        body=('Equipo: '+device+'\nZona: '+alert.labels.get('faculty','No indicada')
              +'\nMotivo: '+alert.annotations.get('summary',title)
              +'\nVentana de mantenimiento: '+window['name']
              +'\nInicio: '+window.get('occurrence_start','')+'\nFin: '+window.get('occurrence_end',''))
        now=time.time()
        con.execute(
            'INSERT INTO notification_deliveries(created_at,updated_at,kind,event_key,revision,mode,recipients,subject,body,status,attempts,next_attempt,detail,silenced_by_maintenance,maintenance_window_name) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
            (now,now,'alert',digest,config['revision'],config['mode'],'[]','[OTI] Silenciada · '+title,body[:50000],
             'silenced',1,now,'Silenciada por ventana de mantenimiento: '+window['name'],1,window['name'][:120]),
        )

    def receive(self,payload:GrafanaNotification):
        with self.lock:
            config,_=self._settings()
            recipients=[r['email'] for r in config['recipients'] if r['active']]
            whatsapp=config.get('whatsapp_enabled') and bool(config.get('whatsapp_phone'))
            enabled=bool(config['enabled'] and (recipients or whatsapp))
            queued=filtered=suppressed=silenced=0
            with self.db() as con:
                con.execute('BEGIN IMMEDIATE')
                decisions=self._apply_correlation(con,payload.alerts)
                for index,alert in enumerate(payload.alerts):
                    decision=decisions[index]
                    if decision.suppressed:suppressed+=1;filtered+=1;continue
                    if self.category(alert) not in config['events'] or (alert.status=='resolved' and not config['notify_recovery']):filtered+=1;continue
                    if not enabled:filtered+=1;continue
                    digest=hashlib.sha256(json.dumps({'labels':alert.labels,'fingerprint':alert.fingerprint,'starts':alert.startsAt,'status':alert.status},sort_keys=True).encode()).hexdigest()
                    if con.execute('SELECT 1 FROM notification_deliveries WHERE event_key=? AND created_at>?',(digest,time.time()-60)).fetchone():continue
                    window=self.maintenance_for(alert.labels,con)
                    if window:
                        # La ventana silencia el envío externo; queda en el historial.
                        self._record_silenced(con,config,alert,digest,window);silenced+=1;filtered+=1;continue
                    title=' '.join(alert.labels.get('alertname','Alerta del sistema').split())[:150]
                    state='Atención' if alert.status=='firing' else 'Recuperado'
                    device=alert.labels.get('device',alert.labels.get('device_id','Sistema de recolección'))
                    address=alert.labels.get('management_ip',alert.labels.get('ip','No indicada'))
                    occurred=alert.startsAt or time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime())
                    body=('Equipo: '+device+'\nIP de gestión: '+address+'\nZona: '+alert.labels.get('faculty','No indicada')
                          +'\nEstado: '+state+'\nMotivo: '+alert.annotations.get('summary',title)+'\nHora del evento: '+occurred)
                    if decision.is_root_cause:
                        body+='\nCorrelación: causa raíz de '+str(con.execute("SELECT count(*) FROM alert_correlations WHERE state='suppressed' AND suppressed_by_device_id=?",(alert.labels.get('device_id',''),)).fetchone()[0])+' equipo(s) dependiente(s).'
                    if recipients:
                        self._insert(con,config,'alert',digest,recipients,'[OTI] '+state+' · '+title,body);queued+=1
                    if whatsapp:
                        self._insert(con,config,'alert',digest+'-whatsapp',[config['whatsapp_phone']],
                                     '[OTI WhatsApp] '+state+' · '+title,body,'whatsapp');queued+=1
            return {'queued':queued,'filtered':filtered,'suppressed':suppressed,'silenced':silenced}

    def track_equipment_event(self,event_key,active,labels,summary):
        now=time.time()
        occurred=time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime(now))
        with self.lock:
            with self.db() as con:
                con.execute('BEGIN IMMEDIATE')
                previous=con.execute('SELECT active,starts_at FROM notification_event_states WHERE event_key=?',(event_key,)).fetchone()
                if previous and bool(previous['active'])==active:return {'queued':0,'filtered':1}
                if previous is None and not active:
                    con.execute('INSERT INTO notification_event_states(event_key,active,starts_at,updated_at) VALUES(?,0,?,?)',(event_key,occurred,now))
                    return {'queued':0,'filtered':1}
                starts_at=occurred if active or not previous else previous['starts_at']
                con.execute('INSERT INTO notification_event_states(event_key,active,starts_at,updated_at) VALUES(?,?,?,?) ON CONFLICT(event_key) DO UPDATE SET active=excluded.active,starts_at=excluded.starts_at,updated_at=excluded.updated_at',(event_key,int(active),starts_at,now))
            alert=GrafanaAlert(
                status='firing' if active else 'resolved',
                labels={**labels,'oti_event':'unreachable' if event_key.endswith(':unreachable') else 'cpu'},
                annotations={'summary':summary},
                startsAt=starts_at,
                fingerprint=event_key,
            )
            return self.receive(GrafanaNotification(alerts=[alert]))

    def active_event_states(self):
        with self.db() as con:
            rows=con.execute(
                'SELECT event_key,starts_at,updated_at FROM notification_event_states WHERE active=1'
            ).fetchall()
        return [dict(row) for row in rows]

    @staticmethod
    def error_detail(error,mode='smtp'):
        if mode=='whatsapp':
            detail=str(error).strip() or 'sin detalle del proveedor'
            return ('El proveedor WhatsApp rechazó el mensaje: '+detail)[:450]
        if isinstance(error,smtplib.SMTPAuthenticationError):return 'El servidor rechazó la autenticación. Revisa la cuenta y sus permisos de envío.'
        if isinstance(error,ssl.SSLError):return 'No se pudo verificar la conexión cifrada con el servidor de correo.'
        if isinstance(error,smtplib.SMTPRecipientsRefused):return 'El servidor rechazó los destinatarios. Revisa las direcciones y sus permisos.'
        if isinstance(error,smtplib.SMTPNotSupportedError):return 'El servidor no admite el cifrado o la autenticación seleccionados.'
        if isinstance(error,InvalidToken):return 'No se pudo abrir la clave SMTP. Restaura la configuración y su clave privada.'
        if isinstance(error,(OSError,socket.timeout,smtplib.SMTPServerDisconnected)):return 'No se pudo conectar o completar la entrega. Se volverá a intentar si corresponde.'
        return 'El servicio de correo rechazó la entrega. Revisa su configuración.'

    def _send(self,config,cipher,job):
        if job['mode']=='whatsapp':
            self._send_whatsapp(job)
            return False
        smtp=config['smtp'];local=job['mode']=='local'
        msg=EmailMessage();msg['Subject']=job['subject']
        sender='grafana-demo@example.test' if local else smtp['from_address']
        msg['From']=formataddr(('OTI · DEMOSTRACIÓN LOCAL' if local else smtp['from_name'],sender))
        recipients=json.loads(job['recipients']);msg['To']=', '.join(recipients)
        msg['Message-ID']=f"<oti-notification-{job['id']}@{sender.rsplit('@',1)[1]}>"
        msg['Date']=formatdate(localtime=False)
        msg.set_content(job['body'])
        context=ssl.create_default_context()
        if local:
            # Modo local sin receptor: no se reintenta contra 127.0.0.1:1026.
            try:client=smtplib.SMTP(self.local_host,self.local_port,timeout=5)
            except (OSError,smtplib.SMTPException) as error:raise LocalMailboxUnavailable('buzón local no disponible') from error
        elif smtp['security']=='tls':client=smtplib.SMTP_SSL(smtp['host'],smtp['port'],timeout=8,context=context)
        else:client=smtplib.SMTP(smtp['host'],smtp['port'],timeout=8)
        with client:
            client.ehlo()
            if not local and smtp['security']=='starttls':client.starttls(context=context);client.ehlo()
            if not local and smtp['username']:
                password=self.cipher.decrypt(cipher.encode()).decode() if cipher else ''
                client.login(smtp['username'],password)
            rejected=client.send_message(msg,from_addr=sender,to_addrs=recipients)
        return bool(rejected)

    @staticmethod
    def _send_whatsapp(job):
        provider=os.getenv('OTI_WHATSAPP_PROVIDER','').strip().lower()
        if not NotificationService.whatsapp_provider()['configured']:
            raise ValueError('Faltan variables de configuración WhatsApp.')
        phone=json.loads(job['recipients'])[0]
        body=job['body']
        if provider=='evolution':
            # Misma URL interna, instancia y API Key con las que se generó el QR.
            EvolutionClient.from_env().send_text(phone,body)
            return
        if provider=='twilio':
            sid=os.getenv('OTI_TWILIO_ACCOUNT_SID','')
            token=os.getenv('OTI_TWILIO_AUTH_TOKEN','')
            url=f'https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json'
            sender=os.getenv('OTI_TWILIO_WHATSAPP_FROM','')
            data=urlencode({'From':sender,'To':'whatsapp:'+phone,'Body':body}).encode()
            import base64
            auth=base64.b64encode(f'{sid}:{token}'.encode()).decode()
            request=Request(url,data=data,headers={'Authorization':'Basic '+auth,'Content-Type':'application/x-www-form-urlencoded'},method='POST')
        elif provider=='meta':
            number_id=os.getenv('OTI_META_PHONE_NUMBER_ID','')
            token=os.getenv('OTI_META_ACCESS_TOKEN','')
            version=os.getenv('OTI_META_GRAPH_VERSION','v22.0')
            template=os.getenv('OTI_META_TEMPLATE_NAME','')
            language=os.getenv('OTI_META_TEMPLATE_LANGUAGE','es')
            url=f'https://graph.facebook.com/{version}/{number_id}/messages'
            payload={'messaging_product':'whatsapp','to':phone.lstrip('+'),'type':'template',
                     'template':{'name':template,'language':{'code':language},
                                 'components':[{'type':'body','parameters':[{'type':'text','text':body[:1024]}]}]}}
            request=Request(url,data=json.dumps(payload).encode(),
                            headers={'Authorization':'Bearer '+token,'Content-Type':'application/json'},method='POST')
        else:
            raise ValueError('No hay un proveedor WhatsApp configurado.')
        try:
            with urlopen(request,timeout=15) as response:
                raw=response.read(4096)
                status=response.status
        except HTTPError as error:
            detail=error.read(600).decode('utf-8',errors='replace')
            raise OSError(f'HTTP {error.code}: {detail[:500]}') from error
        if not 200<=status<300:
            raise OSError(f'HTTP {status}: {raw[:500].decode("utf-8",errors="replace")}')

    def deliver_one(self,ident=None):
        with self.lock:
            now=time.time()
            with self.db() as con:
                con.execute('BEGIN IMMEDIATE')
                query="SELECT * FROM notification_deliveries WHERE status='queued' AND next_attempt<=?"
                args=[now]
                if ident is not None:query+=' AND id=?';args.append(ident)
                job=con.execute(query+' ORDER BY id LIMIT 1',args).fetchone()
                if job is None:return None
                con.execute("UPDATE notification_deliveries SET status='sending',attempts=attempts+1,updated_at=? WHERE id=?",(now,job['id']))
            config,cipher=self._settings();attempts=job['attempts']+1
            if config['revision']!=job['revision']:status,detail='skipped','Configuración modificada antes de enviar.'
            else:
                try:
                    partial=self._send(config,cipher,job)
                    status='partial' if partial else 'sent'
                    detail='El servidor rechazó algunas direcciones; no se reenvía automáticamente.' if partial else 'Recibido en el buzón local.' if job['mode']=='local' else 'Aceptado por el proveedor WhatsApp.' if job['mode']=='whatsapp' else 'Aceptado por el servidor SMTP. Comprueba la recepción en el buzón del destinatario.'
                except LocalMailboxUnavailable:
                    # Sin servidor local configurado no se reintenta: queda registrado.
                    status='local_logged';detail='Modo local sin servidor de correo: el aviso quedó registrado en este sistema y no se reintentará.'
                except (OSError,smtplib.SMTPException,ssl.SSLError,InvalidToken,UnicodeError,ValueError,WhatsAppError) as error:
                    logging.getLogger(__name__).warning('Fallo de entrega %s (%s): %s',job['id'],job['mode'],error)
                    # SMTPException también hereda de OSError; distinguir 4xx de 5xx.
                    if isinstance(error,smtplib.SMTPResponseException):transient=400<=error.smtp_code<500
                    elif isinstance(error,smtplib.SMTPServerDisconnected):transient=True
                    elif isinstance(error,WhatsAppError):transient=error.status is None or error.status==429 or 500<=error.status<600
                    elif getattr(error,'code',None) is not None:transient=error.code==429 or 500<=error.code<600
                    else:transient=isinstance(error,OSError) and not isinstance(error,(smtplib.SMTPException,ssl.SSLError,WhatsAppError))
                    # Una prueba manual no debe reenviarse sola minutos después.
                    if job['kind']=='whatsapp-test':transient=False
                    status='queued' if transient and attempts<3 else 'failed';detail=self.error_detail(error,job['mode'])
            with self.db() as con:
                con.execute('UPDATE notification_deliveries SET status=?,detail=?,updated_at=?,next_attempt=? WHERE id=?',(status,detail,time.time(),time.time()+min(60,15*attempts),job['id']))
                # Conservar el historial reciente sin crecimiento ilimitado.
                con.execute("DELETE FROM notification_deliveries WHERE id NOT IN (SELECT id FROM notification_deliveries ORDER BY id DESC LIMIT 500) AND status NOT IN ('queued','sending')")
            return next((d for d in self.deliveries(500) if d['id']==job['id']),None)

    def rotate_encryption_key(self, old_key: bytes, new_key: bytes) -> dict:
        """
        Rota la clave de cifrado de notificaciones: descifra con old_key y cifra con new_key.
        Retorna estadísticas de la operación.
        """
        from cryptography.fernet import Fernet
        old_fernet = Fernet(old_key)
        new_fernet = Fernet(new_key)
        self.cipher = new_fernet
        
        stats = {'rotated': False, 'errors': 0}
        with self.db() as con:
            row = con.execute("SELECT password_cipher FROM notification_settings WHERE id=1").fetchone()
            if row and row['password_cipher']:
                try:
                    decrypted = old_fernet.decrypt(row['password_cipher'].encode())
                    new_cipher = new_fernet.encrypt(decrypted).decode()
                    con.execute("UPDATE notification_settings SET password_cipher=? WHERE id=1", (new_cipher,))
                    stats['rotated'] = True
                except Exception as e:
                    stats['errors'] += 1
                    print(f'Error rotando clave SMTP: {e}')
        return stats
