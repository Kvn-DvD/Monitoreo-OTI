"""Una entrada web, sesiones de servidor y Grafana autenticado por el portal."""
from __future__ import annotations
from contextlib import asynccontextmanager,contextmanager,suppress
from dataclasses import dataclass,field
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit
import asyncio,csv,datetime,hashlib,json,logging,os,platform,re,secrets,sqlite3,shutil,tempfile,time

import httpx
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError,InvalidHashError
from fastapi import FastAPI,HTTPException,Request
from fastapi.responses import FileResponse,JSONResponse,Response,StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel,Field
from starlette.background import BackgroundTask
from starlette.middleware.trustedhost import TrustedHostMiddleware
from backend.notifications import NotificationService,NotificationSettings,NotificationError,TestMail,TestWhatsApp,GrafanaNotification,MaintenanceWindowInput
from backend.whatsapp import EvolutionClient,WhatsAppError
from backend.equipment import EquipmentStore,EquipmentInput,ControllerInput,FacultyInput,ZoneInput,SyntheticCheckInput
from backend.topology import build_topology, TopologyData
from backend.reports import build_report, build_excel, build_pdf
from backend.traps import process_trap
from backend.correlation import CorrelationEngine

ROOT=Path(__file__).resolve().parents[1]
PH=PasswordHasher()
COOKIE='oti_session'
VERSION='2.1.0-dev'
USERNAME=r'^[a-z0-9][a-z0-9._-]{2,39}$'

@dataclass
class Settings:
    data_dir:Path=field(default_factory=lambda:Path(os.getenv('OTI_DATA_DIR',ROOT/'data/v2/app')))
    bootstrap_file:Path=field(default_factory=lambda:Path(os.getenv('OTI_BOOTSTRAP_FILE',ROOT/'.runtime/v2/bootstrap.json')))
    frontend_dir:Path=field(default_factory=lambda:Path(os.getenv('OTI_FRONTEND_DIR',ROOT/'frontend/dist')))
    prometheus_urls:list[str]=field(default_factory=lambda:[u.strip() for u in os.getenv('OTI_PROMETHEUS_URLS','http://127.0.0.1:9090').split(',') if u.strip()])
    grafana_url:str=field(default_factory=lambda:os.getenv('OTI_GRAFANA_URL','http://127.0.0.1:3300/grafana'))
    demo_url:str=field(default_factory=lambda:os.getenv('OTI_DEMO_URL','http://127.0.0.1:8766'))
    feed_token:str=field(default_factory=lambda:os.getenv('OTI_FEED_TOKEN',''))
    trap_token:str=field(default_factory=lambda:os.getenv('OTI_TRAP_TOKEN',''))
    public_origin:str=field(default_factory=lambda:os.getenv('OTI_PUBLIC_ORIGIN','http://127.0.0.1:8080'))
    secure_cookie:bool=field(default_factory=lambda:os.getenv('OTI_COOKIE_SECURE','false').lower()=='true')
    testing:bool=False
    ephemeral_bootstrap:bool=field(default_factory=lambda:os.getenv('OTI_EPHEMERAL_BOOTSTRAP','false').lower()=='true')
    local_smtp_port:int=field(default_factory=lambda:int(os.getenv('OTI_LOCAL_SMTP_PORT','1026')))
    demo_enabled:bool=field(default_factory=lambda:os.getenv('OTI_ENABLE_DEMO','true').strip().lower() not in ('0','false','no','off',''))

class Login(BaseModel):
    username:str=Field(min_length=1,max_length=80)
    password:str=Field(min_length=1,max_length=128)
class NewUser(BaseModel):
    username:str=Field(pattern=USERNAME)
    name:str=Field(min_length=2,max_length=80)
    role:str=Field(min_length=2,max_length=60)
    password:str=Field(min_length=12,max_length=128)
class UserChange(BaseModel):
    role:str=Field(min_length=2,max_length=60)
    active:bool
class RoleInput(BaseModel):
    label:str=Field(min_length=2,max_length=60)
    description:str=Field(default='',max_length=200)
    permissions:dict[str,dict[str,int]]=Field(default_factory=dict)

# Catálogo de módulos y acciones que pueden asignarse a un perfil.
MODULE_LABELS={
    'dashboard':'Resumen',
    'facultades':'Facultades y zonas',
    'switches':'Switches',
    'wifi':'Puntos Wi-Fi',
    'alertas':'Alertas',
    'demo':'Demostración',
    'users':'Usuarios y permisos',
    'config':'Configuración',
}
MODULE_ACTIONS={
    'dashboard':('view',),
    'facultades':('view','create','edit','delete'),
    'switches':('view','create','edit','delete','sync'),
    'wifi':('view','create','edit','delete','sync'),
    'alertas':('view','acknowledge'),
    'demo':('view','change_scenario','clear_inbox'),
    'users':('view','create','edit','delete','reset_password'),
    'config':('view','edit'),
}
ACTION_LABELS={
    'view':'Ver / Consultar',
    'create':'Crear / Registrar',
    'edit':'Editar / Modificar',
    'delete':'Eliminar',
    'sync':'Sincronizar',
    'acknowledge':'Gestionar alertas',
    'change_scenario':'Cambiar escenario',
    'clear_inbox':'Vaciar buzón',
    'reset_password':'Restablecer contraseña',
}
EDIT_ROLE_PERMISSIONS=set().union(*[set(a) for a in MODULE_ACTIONS.values()])

def clean_permissions(raw):
    """Normaliza la matriz de permisos y descarta módulos o acciones desconocidas."""
    out={}
    for module,actions in MODULE_ACTIONS.items():
        values=raw.get(module,{}) if isinstance(raw,dict) else {}
        out[module]={action:(1 if int(values.get(action,0) or 0) else 0) for action in actions}
    return out

def default_permissions(role):
    full={module:{action:1 for action in actions} for module,actions in MODULE_ACTIONS.items()}
    if role=='admin':return full
    if role=='operator':
        return clean_permissions({
            'dashboard':{'view':1},'facultades':{'view':1},
            'switches':{'view':1,'sync':1},'wifi':{'view':1,'sync':1},
            'alertas':{'view':1,'acknowledge':1},'demo':{'view':1,'change_scenario':1},
        })
    if role=='viewer':
        return clean_permissions({'dashboard':{'view':1},'facultades':{'view':1},'switches':{'view':1},'wifi':{'view':1},'alertas':{'view':1}})
    return clean_permissions({})

def role_slug(label):
    import unicodedata
    base=unicodedata.normalize('NFKD',label).encode('ascii','ignore').decode().lower()
    slug=re.sub(r'[^a-z0-9]+','-',base).strip('-')[:52]
    return slug or 'perfil'
class PasswordChange(BaseModel):
    password:str=Field(min_length=12,max_length=128)
class Scenario(BaseModel):
    scenario:Literal['normal','cpu','temperatura','sin_respuesta','puerto']
class Preferences(BaseModel):
    organization:str=Field(min_length=3,max_length=90)
    subtitle:str=Field(min_length=3,max_length=120)
class OwnPassword(BaseModel):
    current_password:str=Field(min_length=1,max_length=128)
    password:str=Field(min_length=12,max_length=128)

def create_app(settings:Settings|None=None,transport=None):
    s=settings or Settings();s.data_dir.mkdir(parents=True,exist_ok=True)
    dbpath=s.data_dir/'oti.sqlite3'
    equipment=EquipmentStore(s.data_dir)
    dummy_hash=PH.hash(secrets.token_urlsafe(24))
    notifications=NotificationService(s.data_dir,urlsplit(s.demo_url).hostname or '127.0.0.1',s.local_smtp_port)
    correlation=CorrelationEngine(equipment)
    notifications.correlation=correlation
    probe_interval_seconds=max(15,min(300,int(os.getenv('OTI_PROBE_INTERVAL_SECONDS','30'))))

    @contextmanager
    def db():
        con=sqlite3.connect(dbpath,timeout=10);con.row_factory=sqlite3.Row
        con.execute('PRAGMA foreign_keys=ON')
        try:yield con;con.commit()
        finally:con.close()

    def initialize():
        with db() as con:
            con.executescript('''
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY,username TEXT UNIQUE NOT NULL,name TEXT NOT NULL,role TEXT NOT NULL,password_hash TEXT NOT NULL,active INTEGER NOT NULL DEFAULT 1,created_at REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS sessions(token_hash TEXT PRIMARY KEY,user_id INTEGER REFERENCES users(id),csrf TEXT NOT NULL,expires_at REAL NOT NULL,last_seen REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS login_attempts(username TEXT,ip TEXT,at REAL);
            CREATE TABLE IF NOT EXISTS acknowledgements(fingerprint TEXT PRIMARY KEY,user_id INTEGER REFERENCES users(id),at REAL);
            CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY,at REAL,user_id INTEGER,action TEXT,detail TEXT);
            CREATE TABLE IF NOT EXISTS preferences(id INTEGER PRIMARY KEY CHECK(id=1),organization TEXT,subtitle TEXT);
            INSERT OR IGNORE INTO preferences VALUES(1,'OTI · Universidad Nacional de San Martín','Ciudad Universitaria · Centro de monitoreo');
            CREATE TABLE IF NOT EXISTS roles(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT UNIQUE NOT NULL,
                label TEXT NOT NULL DEFAULT '',
                description TEXT NOT NULL DEFAULT '',
                is_system INTEGER NOT NULL DEFAULT 0,
                permissions TEXT NOT NULL DEFAULT '{}',
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            );
            ''')
            columns={row[1] for row in con.execute('PRAGMA table_info(roles)').fetchall()}
            if 'label' not in columns:
                con.execute("ALTER TABLE roles ADD COLUMN label TEXT NOT NULL DEFAULT ''")
                con.execute("UPDATE roles SET label=CASE name WHEN 'admin' THEN 'Administrador' WHEN 'operator' THEN 'Operador' WHEN 'viewer' THEN 'Consulta' ELSE name END")
            existing=con.execute('SELECT count(*) FROM roles').fetchone()[0]
            if existing==0:
                now=time.time()
                default_roles=[
                    ('admin','Administrador','Acceso total al sistema: gestión de usuarios, configuración, equipos, alertas y demostración.',
                     1,json.dumps(default_permissions('admin')),now,now),
                    ('operator','Operador','Operación y monitoreo: consulta métricas, gestiona alertas, prueba escenarios, sincroniza APs.',
                     1,json.dumps(default_permissions('operator')),now,now),
                    ('viewer','Consulta','Solo lectura: consulta equipos, gráficos y alertas sin modificar datos.',
                     1,json.dumps(default_permissions('viewer')),now,now),
                ]
                for r in default_roles:
                    con.execute('INSERT INTO roles(name,label,description,is_system,permissions,created_at,updated_at) VALUES(?,?,?,?,?,?,?)',r)
            else:
                # Completa etiquetas faltantes en instalaciones previas.
                con.execute("UPDATE roles SET label=CASE name WHEN 'admin' THEN 'Administrador' WHEN 'operator' THEN 'Operador' WHEN 'viewer' THEN 'Consulta' ELSE name END WHERE label=''")
            if con.execute('SELECT count(*) FROM users').fetchone()[0]==0:
                if not s.bootstrap_file.exists():raise RuntimeError('Falta preparar los accesos locales. Ejecuta scripts/v2.py preparar.')
                bootstrap=json.loads(s.bootstrap_file.read_text(encoding='utf-8'))
                for u in bootstrap['users']:
                    con.execute('INSERT INTO users(username,name,role,password_hash,created_at) VALUES(?,?,?,?,?)',(u['username'],u['name'],u['role'],PH.hash(u['password']),time.time()))

    @asynccontextmanager
    async def lifespan(app):
        print("DEBUG lifespan: starting")
        initialize()
        notifications.initialize()
        print("DEBUG lifespan: calling equipment.initialize()")
        equipment.initialize()
        print("DEBUG lifespan: equipment.initialize() done")
        correlation.refresh(force=True)
        if s.ephemeral_bootstrap and s.bootstrap_file.exists():
            if s.bootstrap_file.resolve().parent!=s.data_dir.resolve() or s.bootstrap_file.name!='bootstrap.seed.json':raise RuntimeError('Ruta de la semilla temporal inválida.')
            s.bootstrap_file.unlink()
        app.state.http=httpx.AsyncClient(timeout=8,follow_redirects=False,transport=transport)
        app.state.notifications=notifications
        app.state.equipment=equipment
        app.state.correlation=correlation
        async def deliver_pending():
            while True:
                try:await asyncio.to_thread(notifications.deliver_one)
                except sqlite3.OperationalError:logging.exception('No se pudo procesar la cola de notificaciones.')
                await asyncio.sleep(2)
        async def monitor_cycle():
            devices=equipment.list_equipment()
            controller_status={}
            semaphore=asyncio.Semaphore(20)
            async def sync_controller(controller):
                async with semaphore:
                    try:
                        result=await equipment.sync_controller(controller['id'],app.state.http,regenerate=False)
                        for item in result['devices']:
                            state=item.get('controller_state','').lower()
                            controller_status[item['id']]=any(
                                value in state for value in ('registered','online','connected',' up')
                            ) or state=='up'
                    except Exception:
                        logging.exception('No se pudo sincronizar el controlador %s.',controller['name'])
            await asyncio.gather(*(sync_controller(controller) for controller in equipment.list_controllers()))
            async def inspect(item):
                async with semaphore:
                    if item.get('controller_id'):
                        available=controller_status.get(item['id'],False)
                        equipment.record_probe(item['id'],available)
                    else:
                        try:
                            result=await probe_equipment(item)
                            available=result['available']
                        except Exception:
                            logging.exception('No se pudo comprobar el equipo %s (%s).',item['name'],item['management_ip'])
                            available=False
                labels={
                    'device':item['name'],'device_id':item['id'],
                    'management_ip':item['management_ip'],'faculty':item['faculty'],
                    'alertname':'Equipo sin respuesta',
                }
                summary=('Equipo sin respuesta a la consulta de monitoreo.' if not available
                         else 'El equipo volvió a responder a la consulta de monitoreo.')
                try:
                    await asyncio.to_thread(
                        notifications.track_equipment_event,
                        item['id']+':unreachable',not available,labels,summary,
                    )
                except Exception:
                    logging.exception('No se pudo registrar la alerta de conectividad del equipo %s.',item['name'])
            await asyncio.gather(*(inspect(item) for item in devices))
            try:await asyncio.to_thread(notifications.release_expired_suppressions)
            except Exception:logging.exception('No se pudo liberar la supresión en cascada de alertas.')
        async def monitor_network():
            while True:
                try:await monitor_cycle()
                except Exception:logging.exception('Falló el ciclo de monitoreo de equipos.')
                await asyncio.sleep(probe_interval_seconds)
        worker=asyncio.create_task(deliver_pending()) if not s.testing else None
        monitor=asyncio.create_task(monitor_network()) if not s.testing else None
        try:yield
        finally:
            for task in (worker,monitor):
                if task:
                    task.cancel()
                    with suppress(asyncio.CancelledError):await task
            await app.state.http.aclose()

    app=FastAPI(title='OTI · Monitoreo',version=VERSION,lifespan=lifespan,docs_url=None,redoc_url=None,openapi_url=None)
    hosts=[urlsplit(s.public_origin).hostname,'127.0.0.1','localhost','app']+(['testserver'] if s.testing else [])
    app.add_middleware(TrustedHostMiddleware,allowed_hosts=list(set(hosts)))

    @app.exception_handler(RequestValidationError)
    async def validation_error(request,exc):
        # No devolver los valores ingresados: pueden contener una clave SMTP.
        return JSONResponse({'detail':'Revisa los datos ingresados. '+str(exc.errors()[0]['msg'])[:180]},status_code=422)

    def role_record(role):
        with db() as con:
            row=con.execute('SELECT * FROM roles WHERE name=?',(role,)).fetchone()
        if not row:return None
        item=dict(row)
        try:item['permissions']=clean_permissions(json.loads(item.get('permissions') or '{}'))
        except (ValueError,TypeError):item['permissions']=clean_permissions({})
        return item
    def permissions_of(user):
        if not user:return clean_permissions({})
        if user['role']=='admin':return clean_permissions(default_permissions('admin'))
        record=role_record(user['role'])
        return record['permissions'] if record else clean_permissions({})
    def user_out(row):
        record=role_record(row['role'])
        return {
            'id':row['id'],'username':row['username'],'name':row['name'],
            'role':row['role'],'role_label':record['label'] if record else row['role'],
            'active':row['active'],'permissions':permissions_of(row),
        }
    def audit(uid,action,detail=''):
        with db() as con:con.execute('INSERT INTO audit(at,user_id,action,detail) VALUES(?,?,?,?)',(time.time(),uid,action,detail[:300]))
    def current(request):
        token=request.cookies.get(COOKIE,'')
        if not token or len(token)>256:return None
        with db() as con:
            row=con.execute('SELECT users.*,sessions.csrf,sessions.expires_at,sessions.last_seen FROM sessions JOIN users ON users.id=sessions.user_id WHERE token_hash=?',(hashlib.sha256(token.encode()).hexdigest(),)).fetchone()
            now=time.time()
            if not row or not row['active'] or row['expires_at']<now or row['last_seen']<now-1800:return None
            con.execute('UPDATE sessions SET last_seen=? WHERE token_hash=?',(now,hashlib.sha256(token.encode()).hexdigest()))
            return dict(row)
    def require(request,roles=None):
        u=getattr(request.state,'user',None)
        if not u:raise HTTPException(401,'Inicia sesión para continuar.')
        if roles and u['role'] not in roles:raise HTTPException(403,'Tu perfil no permite realizar esta acción.')
        return u
    def can(user,module,action):
        if not user:return False
        if user['role']=='admin':return True
        return bool(permissions_of(user).get(module,{}).get(action))
    def require_perm(request,module,action):
        u=require(request)
        if not can(u,module,action):raise HTTPException(403,'Tu perfil no permite realizar esta acción.')
        return u

    @app.middleware('http')
    async def access(request,call_next):
        path=request.url.path
        if path=='/api/notifications/events' and request.method=='POST':
            if not s.feed_token or not secrets.compare_digest(request.headers.get('authorization',''),'Bearer '+s.feed_token):
                return JSONResponse({'detail':'Notificación no autorizada.'},401)
        if request.method not in ('GET','HEAD','OPTIONS'):
            origin=request.headers.get('origin')
            allowed={s.public_origin,s.public_origin.replace('127.0.0.1','localhost')}
            if origin and origin not in allowed:return JSONResponse({'detail':'Origen no permitido.'},403)
            try:
                if int(request.headers.get('content-length','0'))>1_000_000:return JSONResponse({'detail':'Petición demasiado grande.'},413)
            except ValueError:return JSONResponse({'detail':'Petición inválida.'},400)
        public_feed=path=='/api/notifications/events' and request.method=='POST'
        protected=(path.startswith('/api/') and path not in ('/api/health','/api/ready','/api/auth/login') and not public_feed) or path.startswith('/grafana')
        if protected:
            u=current(request)
            if not u:return JSONResponse({'detail':'Inicia sesión para continuar.'},401,headers={'Cache-Control':'no-store'})
            request.state.user=u
            if path.startswith('/api/') and request.method not in ('GET','HEAD','OPTIONS'):
                if not secrets.compare_digest(request.headers.get('x-csrf-token',''),u['csrf']):return JSONResponse({'detail':'La sesión necesita actualizarse. Recarga la página.'},403)
        response=await call_next(request)
        response.headers['X-Content-Type-Options']='nosniff'
        response.headers['Referrer-Policy']='same-origin'
        response.headers['X-Frame-Options']='SAMEORIGIN'
        if protected or path.startswith('/api/auth'):response.headers['Cache-Control']='no-store, private'
        if not path.startswith('/grafana'):
            response.headers['Content-Security-Policy']="default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'self'"
        return response

    @app.get('/api/health')
    def health():return {'status':'ok','mode':'real','version':VERSION}

    @app.get('/api/deployment')
    def deployment(request:Request):
        require(request)
        return {'version':VERSION,'mode':'real','platform':platform.system().lower(),'architecture':platform.machine(),'container':Path('/.dockerenv').is_file(),'deployment':os.getenv('OTI_DEPLOYMENT','local'),'origin':s.public_origin}

    @app.post('/api/system/backup')
    def system_backup(request:Request):
        u=require_perm(request,'config','edit')
        import tempfile, tarfile
        from pathlib import Path
        # Crear backup de la BD SQLite usando backup API
        with tempfile.NamedTemporaryFile(suffix='.db', delete=False) as tmp_db:
            tmp_db_path = tmp_db.name
        try:
            with db() as con:
                backup_con = sqlite3.connect(tmp_db_path)
                con.backup(backup_con)
                backup_con.close()
            # Crear tar.gz con la BD y claves
            with tempfile.NamedTemporaryFile(suffix='.tar.gz', delete=False) as tmp_archive:
                tmp_archive_path = tmp_archive.name
            with tarfile.open(tmp_archive_path, 'w:gz') as tar:
                tar.add(tmp_db_path, arcname='oti.sqlite3')
                # Incluir claves de cifrado
                for key_name in ('equipment.key', 'notification.key'):
                    key_path = s.data_dir / key_name
                    if key_path.exists():
                        tar.add(key_path, arcname=f'keys/{key_name}')
                # Incluir telegraf.secrets.env si existe
                telegraf_secrets = s.data_dir / 'telegraf.secrets.env'
                if telegraf_secrets.exists():
                    tar.add(telegraf_secrets, arcname='telegraf.secrets.env')
            # Calcular SHA256
            import hashlib
            sha256_hash = hashlib.sha256()
            with open(tmp_archive_path, 'rb') as f:
                for chunk in iter(lambda: f.read(8192), b''):
                    sha256_hash.update(chunk)
            sha256_hex = sha256_hash.hexdigest()
            # Devolver archivo
            from fastapi.responses import FileResponse
            response = FileResponse(
                tmp_archive_path,
                media_type='application/gzip',
                filename=f'oti-backup-{datetime.datetime.now().strftime("%Y%m%dT%H%M%S")}.tar.gz',
                headers={
                    'X-Backup-SHA256': sha256_hex,
                    'X-Backup-Version': '2',
                }
            )
            audit(u['id'], 'Backup del sistema', f'SHA256: {sha256_hex}')
            return response
        finally:
            # Limpiar archivos temporales
            for p in (tmp_db_path, tmp_archive_path):
                try:
                    Path(p).unlink(missing_ok=True)
                except Exception:
                    pass

    @app.post('/api/system/restore')
    async def system_restore(request:Request):
        u=require_perm(request,'config','edit')
        import tempfile, tarfile, hashlib
        from pathlib import Path
        form = await request.form()
        file = form.get('file')
        if not file or not hasattr(file, 'file'):
            raise HTTPException(400, 'Se requiere un archivo .tar.gz')
        # Leer archivo y verificar SHA256
        content = await file.read()
        sha256_hash = hashlib.sha256(content).hexdigest()
        provided_sha256 = request.headers.get('X-Backup-SHA256')
        if provided_sha256 and provided_sha256 != sha256_hash:
            raise HTTPException(400, f'Checksum SHA256 no coincide: esperado {provided_sha256}, calculado {sha256_hash}')
        # Extraer tar.gz
        with tempfile.TemporaryDirectory() as tmpdir:
            tmpdir_path = Path(tmpdir)
            archive_path = tmpdir_path / 'backup.tar.gz'
            archive_path.write_bytes(content)
            with tarfile.open(archive_path, 'r:gz') as tar:
                tar.extractall(tmpdir_path)
            # Verificar estructura
            db_path = tmpdir_path / 'oti.sqlite3'
            if not db_path.exists():
                raise HTTPException(400, 'Backup inválido: falta oti.sqlite3')
            # Restaurar BD
            with db() as con:
                new_con = sqlite3.connect(db_path)
                new_con.backup(con)
                new_con.close()
            # Restaurar claves
            keys_dir = tmpdir_path / 'keys'
            if keys_dir.exists():
                for key_name in ('equipment.key', 'notification.key'):
                    src = keys_dir / key_name
                    if src.exists():
                        dest = s.data_dir / key_name
                        shutil.copy2(src, dest)
                        if os.name != 'nt':
                            dest.chmod(0o600)
            # Restaurar telegraf.secrets.env
            telegraf_secrets = tmpdir_path / 'telegraf.secrets.env'
            if telegraf_secrets.exists():
                dest = s.data_dir / 'telegraf.secrets.env'
                shutil.copy2(telegraf_secrets, dest)
                if os.name != 'nt':
                    dest.chmod(0o600)
        # Recargar configuraciones
        equipment.regenerate_telegraf()
        audit(u['id'], 'Restauración del sistema', 'Backup restaurado correctamente')
        return {'status': 'ok', 'message': 'Sistema restaurado. Reinicia los servicios para aplicar cambios.'}

    @app.post('/api/system/reload-prometheus')
    async def reload_prometheus(request: Request):
        """Dispara reload en caliente (/-/reload) en todas las instancias de Prometheus configuradas."""
        u = require_perm(request, 'config', 'edit')
        results = []
        for url in s.prometheus_urls:
            try:
                # Prometheus reload endpoint is /-/reload (POST)
                reload_url = url.rstrip('/') + '/-/reload'
                response = await app.state.http.post(reload_url, timeout=10.0)
                results.append({
                    'url': url,
                    'success': response.is_success,
                    'status': response.status_code,
                    'message': 'Recarga exitosa' if response.is_success else response.text[:200]
                })
            except httpx.HTTPError as e:
                results.append({
                    'url': url,
                    'success': False,
                    'status': 0,
                    'message': f'Error de conexión: {e}'
                })
        all_ok = all(r['success'] for r in results)
        audit(u['id'], 'Recarga de Prometheus', f'{sum(r["success"] for r in results)}/{len(results)} instancias')
        return JSONResponse(
            {'reloaded': all_ok, 'results': results},
            status_code=200 if all_ok else 502
        )

    @app.get('/api/ready')
    async def readiness():
        checks={}
        with db() as con:checks['database']=con.execute('SELECT 1').fetchone()[0]==1
        # Check Prometheus with fallback
        prometheus_healthy = False
        for url in s.prometheus_urls:
            try:
                response = await app.state.http.get(url + '/api/v1/status/runtimeinfo')
                if response.is_success and bool(response.json().get('data')):
                    prometheus_healthy = True
                    break
            except (httpx.HTTPError, ValueError, KeyError, TypeError, IndexError):
                continue
        checks['metrics'] = prometheus_healthy
        try:
            response=await app.state.http.get(s.grafana_url+'/api/dashboards/uid/oti-v2-metricas',headers={'X-WEBAUTH-USER':'oti-readiness','X-WEBAUTH-ROLE':'Viewer'})
            checks['graphics']=response.is_success and response.json().get('dashboard',{}).get('uid')=='oti-v2-metricas'
        except (httpx.HTTPError,ValueError):checks['graphics']=False
        ok=all(checks.values())
        return JSONResponse({'status':'ready' if ok else 'waiting','checks':checks,'mode':'real'},status_code=200 if ok else 503)

    @app.post('/api/auth/login')
    def login(body:Login,request:Request):
        username=body.username.strip().lower();ip=request.client.host if request.client else 'local';now=time.time()
        with db() as con:
            con.execute('DELETE FROM login_attempts WHERE at<?',(now-600,))
            attempts=con.execute('SELECT count(*) FROM login_attempts WHERE at>? AND (username=? OR ip=?)',(now-300,username,ip)).fetchone()[0]
            if attempts>=10:raise HTTPException(429,'Demasiados intentos. Espera unos minutos.')
            row=con.execute('SELECT * FROM users WHERE username=?',(username,)).fetchone()
        try:valid=PH.verify(row['password_hash'] if row else dummy_hash,body.password)
        except (VerifyMismatchError,InvalidHashError):valid=False
        if not valid or not row or not row['active']:
            with db() as con:con.execute('INSERT INTO login_attempts VALUES(?,?,?)',(username,ip,now))
            raise HTTPException(401,'Usuario o contraseña incorrectos.')
        token=secrets.token_urlsafe(40);csrf=secrets.token_urlsafe(32)
        with db() as con:
            con.execute('DELETE FROM sessions WHERE expires_at<?',(now,))
            con.execute('DELETE FROM login_attempts WHERE username=?',(username,))
            con.execute('INSERT INTO sessions VALUES(?,?,?,?,?)',(hashlib.sha256(token.encode()).hexdigest(),row['id'],csrf,now+28800,now))
        audit(row['id'],'Inicio de sesión')
        response=JSONResponse({'user':user_out(row),'csrf':csrf})
        response.set_cookie(COOKIE,token,max_age=28800,httponly=True,secure=s.secure_cookie,samesite='strict',path='/')
        return response

    @app.get('/api/auth/me')
    def me(request:Request):
        u=require(request);return {'user':user_out(u),'csrf':u['csrf']}

    @app.get('/api/config')
    def app_config(request:Request):
        require(request)
        return {
            'demo_enabled':s.demo_enabled,
            'version':VERSION,
            'deployment':os.getenv('OTI_DEPLOYMENT','local'),
        }

    @app.post('/api/auth/logout')
    def logout(request:Request):
        u=require(request)
        with db() as con:con.execute('DELETE FROM sessions WHERE token_hash=?',(hashlib.sha256(request.cookies[COOKIE].encode()).hexdigest(),))
        audit(u['id'],'Cierre de sesión');response=JSONResponse({'ok':True});response.delete_cookie(COOKIE,path='/');return response

    @app.post('/api/auth/password')
    def own_password(body:OwnPassword,request:Request):
        u=require(request)
        try:valid=PH.verify(u['password_hash'],body.current_password)
        except (VerifyMismatchError,InvalidHashError):valid=False
        if not valid:raise HTTPException(400,'La contraseña actual no es correcta.')
        with db() as con:
            con.execute('UPDATE users SET password_hash=? WHERE id=?',(PH.hash(body.password),u['id']))
            con.execute('DELETE FROM sessions WHERE user_id=? AND token_hash!=?',(u['id'],hashlib.sha256(request.cookies[COOKIE].encode()).hexdigest()))
        audit(u['id'],'Contraseña propia actualizada');return {'ok':True}

    async def prom(expr):
        """Query Prometheus with automatic fallback across configured URLs."""
        last_error = None
        for url in s.prometheus_urls:
            try:
                r = await app.state.http.get(url + '/api/v1/query', params={'query': expr})
                r.raise_for_status()
                v = r.json()
                if v.get('status') != 'success':
                    raise ValueError('Consulta no disponible')
                return v['data']['result']
            except (httpx.HTTPError, ValueError, KeyError) as e:
                last_error = e
                continue
        raise HTTPException(503, f'No se pueden consultar las métricas en ninguna instancia de Prometheus. Último error: {last_error}')

    async def overview_data():
        devices=equipment.list_equipment()
        if not devices:
            return {'mode':'real','devices':[],'updated_at':None,'source_healthy':False,'faculties':[]}
        results=await asyncio.gather(
            prom('timestamp(oti_device_uptime_centiseconds)'),
            prom('oti_device_cpu_percent'),
            prom('oti_device_temperature_celsius'),
            prom('count by(device_id) (oti_interface_oper_status)'),
            prom('sum by(device_id) (oti_interface_oper_status == 1)'),
        )
        uptime=results[0]
        metric_names=('cpu_percent','temperature_celsius','ports_total','ports_active')
        maps={n:{x['metric']['device_id']:float(x['value'][1]) for x in result if 'device_id' in x['metric']} for n,result in zip(metric_names,results[1:])}
        maps['last_success_timestamp_seconds']={x['metric']['device_id']:float(x['value'][1]) for x in uptime if 'device_id' in x['metric']}
        maps['reachable']={x['metric']['device_id']:1 for x in uptime if 'device_id' in x['metric']}
        now=time.time();output=[]
        for meta in devices:
            ident=meta['id']
            d={**meta,'id':ident,'cpu':False,'temp':False,'ports':int(maps['ports_total'].get(ident,0))}
            last=maps['last_success_timestamp_seconds'].get(ident)
            reachable=maps['reachable'].get(ident);fresh=last is not None and now-last<30
            # Las cifras vencidas nunca se muestran como lecturas actuales.
            for n in ('cpu_percent','temperature_celsius','ports_active'):d[n]=maps[n].get(ident) if fresh and reachable==1 else None
            d['clients']=meta.get('connected_clients')
            d.update(last_success=last,reachable=reachable,ports_total=maps['ports_total'].get(ident),fresh=fresh)
            probe_fresh=meta.get('last_probe') is not None and now-meta['last_probe']<probe_interval_seconds*2
            d['status']=(
                'Sin respuesta' if probe_fresh and meta.get('last_probe_status')=='unavailable'
                else 'Disponible' if meta.get('controller_id') and probe_fresh and meta.get('last_probe_status')=='available'
                else 'Sin datos' if reachable is None
                else 'Datos vencidos' if not fresh
                else 'Atención' if (d['cpu_percent'] or 0)>80 or (d['temperature_celsius'] or 0)>70
                else 'Disponible'
            )
            output.append(d)
        feed=uptime
        faults=await prom('sum by(device_id) ((oti_interface_admin_status == 1) and (oti_interface_oper_status == 0))')
        faultmap={x['metric'].get('device_id'):float(x['value'][1]) for x in faults}
        for d in output:
            d['ports_without_link']=int(faultmap.get(d['id'],0)) if d['fresh'] and d['reachable']==1 else None
            if d['status']=='Disponible' and d['ports_without_link']:d['status']='Atención'
        updated=float(feed[0]['value'][1]) if feed else None
        return {'mode':'real','devices':output,'updated_at':updated,'source_healthy':updated is not None and now-updated<30,'faculties':sorted({d['faculty'] for d in devices})}

    @app.get('/api/overview')
    async def overview(request:Request):require(request);return await overview_data()

    @app.get('/api/devices/{ident}')
    async def detail(ident:str,request:Request):
        require(request)
        stored=equipment.get_equipment(ident)
        if not stored:raise HTTPException(404,'Equipo no encontrado.')
        state=await overview_data();device=next(d for d in state['devices'] if d['id']==ident)
        selector='device_id='+json.dumps(ident)
        values=await asyncio.gather(prom('oti_interface_oper_status{'+selector+'}'),prom('oti_interface_admin_status{'+selector+'}'))
        oper={x['metric'].get('interface',x['metric'].get('interface_index','')):float(x['value'][1]) for x in values[0]}
        admin={x['metric'].get('interface',x['metric'].get('interface_index','')):float(x['value'][1]) for x in values[1]}
        port_names=sorted(set(oper)|set(admin))
        ports=[{'name':name,'oper':oper.get(name) if device['fresh'] and device['reachable']==1 else None,'admin':admin.get(name)} for name in port_names]
        return {'device':device,'ports':ports}

    async def grafana_json(path):
        try:
            r=await app.state.http.get(s.grafana_url+'/'+path,headers={'X-WEBAUTH-USER':'oti-system','X-WEBAUTH-ROLE':'Admin'});r.raise_for_status();return r.json()
        except (httpx.HTTPError,ValueError):raise HTTPException(503,'Grafana no está disponible en este momento.')

    @app.get('/api/alerts')
    async def alerts(request:Request):
        require(request)
        await asyncio.to_thread(notifications.release_expired_suppressions)
        rows=await grafana_json('api/alertmanager/grafana/api/v2/alerts')
        output=[]
        with db() as con:
            for row in rows:
                labels=row.get('labels',{})
                if labels.get('mode')=='demo' or labels.get('job')=='oti-demo':continue
                fp=hashlib.sha256(json.dumps({'alert':labels.get('alertname'),'device':labels.get('device_id','sistema'),'starts':row.get('startsAt')},sort_keys=True).encode()).hexdigest()[:24]
                ack=con.execute('SELECT acknowledgements.at,users.name FROM acknowledgements JOIN users ON users.id=acknowledgements.user_id WHERE fingerprint=?',(fp,)).fetchone()
                output.append({'id':fp,'labels':labels,'annotations':row.get('annotations',{}),'starts_at':row.get('startsAt'),'state':row.get('status',{}).get('state','active'),'acknowledgement':dict(ack) if ack else None})
            known={(item['labels'].get('alertname'),item['labels'].get('device_id')) for item in output}
            for event in notifications.active_event_states():
                ident,event_type=event['event_key'].rsplit(':',1)
                if event_type!='unreachable':continue
                device=equipment.get_equipment(ident)
                if not device:continue
                labels={
                    'device':device['name'],'device_id':ident,
                    'management_ip':device['management_ip'],'faculty':device['faculty'],
                    'alertname':'Equipo sin respuesta','oti_event':'unreachable','severity':'critical',
                }
                if (labels['alertname'],ident) in known:continue
                fp=hashlib.sha256(json.dumps({'alert':labels['alertname'],'device':ident,'starts':event['starts_at']},sort_keys=True).encode()).hexdigest()[:24]
                ack=con.execute('SELECT acknowledgements.at,users.name FROM acknowledgements JOIN users ON users.id=acknowledgements.user_id WHERE fingerprint=?',(fp,)).fetchone()
                output.append({
                    'id':fp,'labels':labels,
                    'annotations':{'summary':'El equipo no responde a la comprobación de conectividad.'},
                    'starts_at':event['starts_at'],'state':'active',
                    'acknowledgement':dict(ack) if ack else None,
                })
        for item in output:
            row=notifications.correlation_for(item['labels'].get('device_id',''))
            item['is_root_cause']=bool(row and row['is_root_cause'])
            item['suppressed_count']=row['suppressed_count'] if row else 0
            item['suppressed_by']=row['suppressed_by'] if row else None
            item['correlation_reason']=row['correlation_reason'] if row else ''
            item['suppressed']=bool(row and row['state']=='suppressed')
            window=notifications.maintenance_for(item['labels'])
            item['silenced_by_maintenance']=bool(window)
            item['maintenance_window_name']=window['name'] if window else ''
        return {'alerts':output,'mode':'real'}

    @app.get('/api/alerts/correlated-summary')
    async def alerts_correlated_summary(request:Request):
        require(request)
        await asyncio.to_thread(notifications.release_expired_suppressions)
        return notifications.correlated_summary()

    @app.post('/api/alerts/{fingerprint}/acknowledge')
    def acknowledge(fingerprint:str,request:Request):
        u=require_perm(request,'alertas','acknowledge')
        if not re.fullmatch('[a-f0-9]{24}',fingerprint):raise HTTPException(400,'Identificador inválido.')
        with db() as con:con.execute('INSERT OR REPLACE INTO acknowledgements VALUES(?,?,?)',(fingerprint,u['id'],time.time()))
        audit(u['id'],'Seguimiento de alerta',fingerprint);return {'ok':True}

    async def feed(path,method='GET',body=None):
        try:
            r=await app.state.http.request(method,s.demo_url+path,headers={'X-OTI-Internal':s.feed_token},json=body);r.raise_for_status();return r.json()
        except (httpx.HTTPError,ValueError):raise HTTPException(503,'El servicio de demostración no está disponible.')

    def require_demo():
        if not s.demo_enabled:
            raise HTTPException(403,'El entorno de demostración está deshabilitado en producción.')

    @app.get('/api/demo')
    async def demo(request:Request):
        require_perm(request,'demo','view');require_demo();v=await feed('/api/state');return {'scenario':v['scenario'],'scenario_name':v['scenario_name']}
    @app.post('/api/demo')
    async def demo_change(body:Scenario,request:Request):
        u=require_perm(request,'demo','change_scenario');require_demo();result=await feed('/api/scenario','POST',{'scenario':body.scenario});audit(u['id'],'Escenario de demostración',body.scenario);return result
    @app.get('/api/mail')
    async def mail(request:Request):
        require_perm(request,'demo','view');return {'messages':await feed('/api/inbox')}
    @app.post('/api/mail/clear')
    async def mail_clear(request:Request):
        u=require_perm(request,'demo','clear_inbox')
        result=await feed('/api/inbox','DELETE')
        audit(u['id'],'Buzón de pruebas vaciado',f"{result.get('cleared',0)} mensajes")
        return result

    @app.get('/api/inventory')
    def inventory(request:Request):
        require(request)
        items=equipment.list_equipment()
        return {'switches':[d for d in items if d['equipment_type']=='Switch'],
                'access_points':[d for d in items if d['equipment_type']=='Access Point']}

    @app.get('/api/equipment')
    def equipment_list(request:Request):
        require(request)
        return {'equipment':equipment.list_equipment()}

    @app.get('/api/equipment/vendor-profiles')
    def equipment_vendor_profiles(request:Request, device_type: str | None = None):
        require(request)
        profiles = equipment.get_vendor_profiles(device_type)
        return {'profiles': profiles}

    @app.post('/api/equipment',status_code=201)
    def equipment_create(body:EquipmentInput,request:Request):
        print(f"DEBUG ENDPOINT CALLED: vendor_profile={getattr(body, 'vendor_profile', 'MISSING')}", flush=True)
        vp = getattr(body, 'vendor_profile', 'MISSING')
        if vp == 'MISSING':
            raise HTTPException(400, f"vendor_profile missing from body: {body.model_dump()}")
        module='wifi' if body.equipment_type=='Access Point' else 'switches'
        u=require_perm(request,module,'create')
        try:
            item=equipment.save_equipment(body)
        except sqlite3.IntegrityError:
            raise HTTPException(409,'Ya existe un equipo con esa IP y puerto de monitoreo.')
        except ValueError as error:
            raise HTTPException(400,str(error))
        except Exception as e:
            print(f"DEBUG endpoint ERROR: {e}", flush=True)
            raise
        audit(u['id'],'Equipo de red creado',f'{item["name"]} · {item["management_ip"]}')
        # Verificación opcional de métricas post-onboarding
        verify = request.query_params.get('verify', '').lower() == 'true'
        if verify:
            import asyncio
            try:
                result = asyncio.run(equipment.verify_equipment_metrics(item['id'], http=app.state.http))
                item['verification'] = result
            except Exception:
                pass
        return item

    @app.put('/api/equipment/{ident}')
    def equipment_update(ident:str,body:EquipmentInput,request:Request):
        stored=equipment.get_equipment(ident)
        module='wifi' if (stored or body).get('equipment_type')=='Access Point' else ('wifi' if body.equipment_type=='Access Point' else 'switches')
        u=require_perm(request,module,'edit')
        try:
            item=equipment.save_equipment(body,ident)
        except sqlite3.IntegrityError:
            raise HTTPException(409,'Ya existe un equipo con esa IP y puerto de monitoreo.')
        except ValueError as error:
            raise HTTPException(400,str(error))
        if item is None:raise HTTPException(404,'Equipo no encontrado.')
        audit(u['id'],'Equipo de red actualizado',f'{item["name"]} · {item["management_ip"]}')
        # Verificación opcional de métricas post-actualización
        verify = request.query_params.get('verify', '').lower() == 'true'
        if verify:
            import asyncio
            try:
                result = asyncio.run(equipment.verify_equipment_metrics(item['id'], http=app.state.http))
                item['verification'] = result
            except Exception:
                pass
        return item

    @app.delete('/api/equipment/{ident}')
    def equipment_delete(ident:str,request:Request):
        item=equipment.get_equipment(ident)
        if not item:raise HTTPException(404,'Equipo no encontrado.')
        u=require_perm(request,'wifi' if item['equipment_type']=='Access Point' else 'switches','delete')
        equipment.delete_equipment(ident)
        audit(u['id'],'Equipo de red eliminado',f'{item["name"]} · {item["management_ip"]}')
        return {'ok':True}

    @app.get('/api/equipment/bulk-template')
    def equipment_bulk_template(request:Request):
        """Descarga plantilla CSV para importación masiva de equipos."""
        require_perm(request, 'switches', 'create')  # o 'wifi', 'create' - cualquiera de los dos módulos
        from fastapi.responses import StreamingResponse
        import io
        csv_content = equipment.generate_bulk_template()
        return StreamingResponse(
            io.StringIO(csv_content),
            media_type="text/csv",
            headers={"Content-Disposition": "attachment; filename=plantilla_equipos_oti.csv"}
        )

    @app.post('/api/equipment/bulk')
    async def equipment_bulk_import(request:Request):
        """Importación masiva de equipos desde JSON o archivo CSV/XLSX."""
        u = require_perm(request, 'switches', 'create')
        
        content_type = request.headers.get('content-type', '')
        
        items = []
        dry_run = request.query_params.get('dry_run', '').lower() == 'true'
        
        if 'multipart/form-data' in content_type:
            # Archivo subido
            form = await request.form()
            file = form.get('file')
            if not file:
                raise HTTPException(400, 'No se proporcionó archivo')
            
            filename = file.filename or ''
            content = await file.read()
            
            if filename.endswith('.csv'):
                # Parsear CSV
                import io
                text = content.decode('utf-8')
                reader = csv.DictReader(io.StringIO(text))
                items = [row for row in reader]
            elif filename.endswith('.xlsx'):
                # Parsear XLSX si openpyxl está disponible
                try:
                    import openpyxl
                    import io
                    wb = openpyxl.load_workbook(io.BytesIO(content))
                    ws = wb.active
                    headers = [cell.value for cell in ws[1]]
                    for row in ws.iter_rows(min_row=2, values_only=True):
                        if any(v is not None for v in row):
                            items.append(dict(zip(headers, row)))
                except ImportError:
                    raise HTTPException(400, 'openpyxl no está instalado. Use CSV o instale openpyxl para XLSX.')
            else:
                raise HTTPException(400, 'Formato no soportado. Use .csv o .xlsx')
        else:
            # JSON body
            body = await request.json()
            items = body.get('items', [])
            if not isinstance(items, list):
                raise HTTPException(400, 'Se espera una lista de items en "items"')
        
        if not items:
            raise HTTPException(400, 'No hay items para importar')
        
        # Procesar importación
        try:
            result = equipment.bulk_import_equipment(items, dry_run=dry_run, user_id=u['id'])
        except Exception as e:
            raise HTTPException(500, f'Error en importación: {str(e)}')
        
        if not dry_run and (result['created'] > 0 or result['updated'] > 0):
            audit(u['id'], 'Importación masiva de equipos', f"Creados: {result['created']}, Actualizados: {result['updated']}, Fallidos: {result['failed']}")
        
        return result

    async def probe_equipment(item):
        if item.get('controller_id'):
            controller=equipment.get_controller(item['controller_id'])
            if not controller:raise HTTPException(400,'El controlador asociado ya no existe.')
            credentials=equipment.controller_credentials(controller['id'])
            probe_target={**controller,'monitoring_port':controller['port'],'protocol':'RESTCONF API','username':controller['username']}
        else:
            credentials=equipment.credentials(item['id'])
            probe_target=item
        try:
            ok,message=await equipment.probe(probe_target,credentials,app.state.http)
        except RuntimeError as error:
            raise HTTPException(503,str(error))
        equipment.record_probe(item['id'],ok)
        return {'available':ok,'message':message,'checked_at':time.time()}

    @app.post('/api/equipment/test-connection')
    async def equipment_test(body:EquipmentInput,request:Request):
        u=require(request)
        module='wifi' if body.equipment_type=='Access Point' else 'switches'
        if not (can(u,module,'create') or can(u,module,'edit')):
            raise HTTPException(403,'Tu perfil no permite realizar esta acción.')
        if body.controller_id:
            controller=equipment.get_controller(body.controller_id)
            if not controller:raise HTTPException(400,'Elige un controlador registrado.')
            item={**controller,'protocol':'RESTCONF API','username':controller['username']}
            credentials=equipment.controller_credentials(controller['id'])
        else:
            item=body.model_dump(exclude={'password','community','auth_password','privacy_password'})
            item['id']='unsaved'
            credentials=body.secret_values()
        try:
            ok,message=await equipment.probe(item,credentials,app.state.http)
        except RuntimeError as error:
            raise HTTPException(503,str(error))
        except (KeyError,ValueError):
            raise HTTPException(400,'Completa las credenciales del protocolo seleccionado.')
        return {'available':ok,'message':message,'checked_at':time.time()}

    @app.post('/api/equipment/{ident}/read-now')
    async def equipment_read_now(ident:str,request:Request):
        item=equipment.get_equipment(ident)
        if not item:raise HTTPException(404,'Equipo no encontrado.')
        module='wifi' if item['equipment_type']=='Access Point' else 'switches'
        u=require(request)
        if not (can(u,module,'sync') or can(u,module,'edit')):
            raise HTTPException(403,'Tu perfil no permite realizar esta acción.')
        try:
            result=await probe_equipment(item)
        except (KeyError,ValueError):
            raise HTTPException(400,'Completa las credenciales del protocolo seleccionado.')
        audit(u['id'],'Lectura de conectividad solicitada',f'{item["name"]} · {result["message"]}')
        return result

    @app.post('/api/equipment/{ident}/verify')
    async def equipment_verify(ident:str,request:Request):
        u=require(request)
        item=equipment.get_equipment(ident)
        module='wifi' if (item and item.get('equipment_type')=='Access Point') else 'switches'
        if not (can(u,module,'view') or can(u,module,'sync')):
            raise HTTPException(403,'Tu perfil no permite realizar esta acción.')
        result=await equipment.verify_equipment_metrics(ident, http=app.state.http)
        return result

    @app.get('/api/equipment/{ident}/interfaces')
    async def equipment_interfaces(ident:str,request:Request):
        u=require(request)
        item=equipment.get_equipment(ident)
        if not item:raise HTTPException(404,'Equipo no encontrado.')
        module='wifi' if item['equipment_type']=='Access Point' else 'switches'
        if not (can(u,module,'view') or can(u,module,'sync')):
            raise HTTPException(403,'Tu perfil no permite realizar esta acción.')
        
        # Helper para consultar Prometheus con fallback
        async def prom_query(query: str, timeout: float = 10.0):
            last_error = None
            for url in s.prometheus_urls:
                try:
                    async with app.state.http.get(
                        f'{url}/api/v1/query',
                        params={'query': query},
                        timeout=timeout
                    ) as resp:
                        resp.raise_for_status()
                        data = resp.json()
                        if data.get('status') == 'success':
                            return data['data']['result']
                except (httpx.HTTPError, ValueError, KeyError) as e:
                    last_error = e
                    continue
            return None
        
        interfaces = []
        try:
            results = await prom_query(f'oti_interface_oper_status{{device_id="{ident}"}}')
            if results is None:
                return {'device_id': ident, 'device_name': item['name'], 'summary': 'No se pudo consultar Prometheus', 'interfaces': []}
                
            for result in results:
                labels = result.get('metric', {})
                if_index = labels.get('interface_index', '0')
                if_name = labels.get('if_name', labels.get('interface', 'N/A'))
                if_alias = labels.get('if_alias', '')
                if_speed = labels.get('if_high_speed', labels.get('if_speed', '0'))
                admin_status = labels.get('admin_status', '1')
                oper_status = labels.get('oper_status', '2')
                
                # Obtener tráfico actual
                rx_bytes = 0
                tx_bytes = 0
                try:
                    rx_data = await prom_query(f'rate(oti_interface_rx_bytes_total{{device_id="{ident}",interface_index="{if_index}"}}[1m])', timeout=5.0)
                    if rx_data: rx_bytes = float(rx_data[0]['value'][1])
                except: pass
                try:
                    tx_data = await prom_query(f'rate(oti_interface_tx_bytes_total{{device_id="{ident}",interface_index="{if_index}"}}[1m])', timeout=5.0)
                    if tx_data: tx_bytes = float(tx_data[0]['value'][1])
                except: pass
                
                # Determinar estado
                if admin_status == '2':
                    status = 'admin_down'
                elif oper_status == '1':
                    status = 'up'
                else:
                    status = 'down'
                
                interfaces.append({
                    'if_index': if_index,
                    'name': if_name,
                    'alias': if_alias,
                    'speed_mbps': int(float(if_speed) / 1e6) if if_speed and float(if_speed) > 0 else 0,
                    'admin_status': admin_status,
                    'oper_status': oper_status,
                    'status': status,
                    'rx_mbps': round(rx_bytes * 8 / 1e6, 2),
                    'tx_mbps': round(tx_bytes * 8 / 1e6, 2),
                })
        except Exception as e:
            pass
        
        # Calcular resumen
        total = len(interfaces)
        up = sum(1 for i in interfaces if i['status'] == 'up')
        down = sum(1 for i in interfaces if i['status'] == 'down')
        admin_down = sum(1 for i in interfaces if i['status'] == 'admin_down')
        
        return {
            'device_id': ident,
            'device_name': item['name'],
            'summary': f'{total} puertos totales · {up} activos (UP) · {down} inactivos (DOWN) · {admin_down} Admin Down',
            'interfaces': interfaces
        }

    @app.post('/api/equipment/{ident}/discover-interfaces')
    async def equipment_discover_interfaces(ident:str,request:Request):
        u=require(request)
        item=equipment.get_equipment(ident)
        if not item:raise HTTPException(404,'Equipo no encontrado.')
        module='wifi' if item['equipment_type']=='Access Point' else 'switches'
        if not (can(u,module,'sync') or can(u,module,'edit')):
            raise HTTPException(403,'Tu perfil no permite realizar esta acción.')
        # Forzar regeneración de Telegraf para este equipo (re-scrape)
        equipment.regenerate_telegraf()
        # Esperar breve tiempo para que Telegraf recargue y scrapee
        import asyncio
        await asyncio.sleep(3)
        # Reutilizar el endpoint GET para devolver interfaces actualizadas
        return await equipment_interfaces(ident, request)

    # ===== TOPOLOGÍA DE RED =====
    @app.get('/api/topology')
    async def topology_get(request: Request):
        """Obtiene la topología de red completa (nodos y enlaces)."""
        require(request)
        facultad_zona = request.query_params.get('facultad_zona')
        
        # Obtener URLs de Prometheus desde settings
        prometheus_urls = s.prometheus_urls
        
        try:
            topology = await build_topology(equipment, prometheus_urls, facultad_zona)
            correlation.set_links(topology.links)
            return {
                "nodes": [n.__dict__ for n in topology.nodes],
                "links": [l.__dict__ for l in topology.links],
                "stats": topology.stats
            }
        except Exception as e:
            logger.exception("Error construyendo topología")
            raise HTTPException(500, f"Error construyendo topología: {str(e)}")

    @app.post('/api/topology/refresh')
    async def topology_refresh(request: Request):
        """Fuerza re-scrape de Telegraf y actualiza la vista de vecinos."""
        u = require_perm(request, 'switches', 'sync')
        
        # Forzar regeneración de Telegraf para todos los equipos
        equipment.regenerate_telegraf()
        
        # Esperar a que Telegraf recargue y haga el primer scrape
        import asyncio
        await asyncio.sleep(5)
        
        # Reconstruir topología
        prometheus_urls = s.prometheus_urls
        topology = await build_topology(equipment, s.prometheus_urls)
        correlation.set_links(topology.links)
        
        audit(u['id'], 'Refresco de topología', f"Nodos: {len(topology.nodes)}, Enlaces: {len(topology.links)}")
        
        return {
            "status": "ok",
            "message": "Topología actualizada",
            "stats": topology.stats
        }

    # ===== REPORTES DE DISPONIBILIDAD Y SLA =====
    def report_query_params(request:Request):
        period=request.query_params.get('period','7d')
        faculty=request.query_params.get('faculty') or None
        start=request.query_params.get('start') or None
        end=request.query_params.get('end') or None
        return period,faculty,start,end

    @app.get('/api/reports/sla')
    async def reports_sla(request:Request):
        """Devuelve los datos del reporte ejecutivo para previsualizarlo en la web."""
        require(request)
        period,faculty,start,end=report_query_params(request)
        try:
            report=await build_report(equipment,s.prometheus_urls,period,faculty,start,end,client=app.state.http)
        except ValueError as error:
            raise HTTPException(400,str(error))
        return report.to_dict()

    @app.get('/api/reports/export')
    async def reports_export(request:Request):
        """Descarga el reporte ejecutivo en PDF o Excel."""
        u=require(request)
        period,faculty,start,end=report_query_params(request)
        fmt=(request.query_params.get('format') or 'pdf').strip().lower()
        if fmt not in ('pdf','xlsx'):
            raise HTTPException(400,'Formato no válido. Usa pdf o xlsx.')
        try:
            report=await build_report(equipment,s.prometheus_urls,period,faculty,start,end,client=app.state.http)
            content=build_pdf(report) if fmt=='pdf' else build_excel(report)
        except ValueError as error:
            raise HTTPException(400,str(error))
        except Exception:
            logging.exception('No se pudo generar el reporte de SLA.')
            raise HTTPException(500,'No se pudo generar el reporte. Revisa la disponibilidad de Prometheus.')
        extension='pdf' if fmt=='pdf' else 'xlsx'
        media='application/pdf' if fmt=='pdf' else 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        stamp=datetime.datetime.now().strftime('%Y%m%d_%H%M')
        filename=f'reporte_sla_{report.period}_{stamp}.{extension}'
        audit(u['id'],'Reporte SLA generado',f"{extension.upper()} · {period} · {faculty or 'todas las facultades'}")
        return Response(content=content,media_type=media,headers={
            'Content-Disposition':f'attachment; filename="{filename}"',
            'X-Report-Period':report.period,
            'X-Report-Devices':str(report.total_devices),
        })

    @app.get('/api/controllers')
    def controllers_list(request:Request):
        require_perm(request,'wifi','view')
        return {'controllers':equipment.list_controllers()}

    @app.post('/api/controllers',status_code=201)
    def controller_create(body:ControllerInput,request:Request):
        u=require_perm(request,'wifi','create')
        try:
            item=equipment.save_controller(body)
        except sqlite3.IntegrityError:
            raise HTTPException(409,'Ya existe un controlador con esa IP.')
        except ValueError as error:
            raise HTTPException(400,str(error))
        audit(u['id'],'Controlador inalámbrico registrado',f'{item["name"]} · {item["management_ip"]}')
        return item

    @app.post('/api/controllers/test-connection')
    async def controller_test(body:ControllerInput,request:Request):
        u=require(request)
        if not (can(u,'wifi','create') or can(u,'wifi','edit')):
            raise HTTPException(403,'Tu perfil no permite realizar esta acción.')
        if not body.password:raise HTTPException(400,'Indica la contraseña del controlador.')
        target={'management_ip':body.management_ip,'monitoring_port':body.port,'protocol':'RESTCONF API','username':body.username}
        try:
            ok,message=await equipment.probe(target,{'password':body.password.get_secret_value()},app.state.http)
        except RuntimeError as error:
            raise HTTPException(503,str(error))
        return {'available':ok,'message':message,'checked_at':time.time()}

    @app.put('/api/controllers/{ident}')
    def controller_update(ident:str,body:ControllerInput,request:Request):
        u=require_perm(request,'wifi','edit')
        try:
            item=equipment.save_controller(body,ident)
        except sqlite3.IntegrityError:
            raise HTTPException(409,'Ya existe un controlador con esa IP.')
        except ValueError as error:
            raise HTTPException(400,str(error))
        if item is None:raise HTTPException(404,'Controlador no encontrado.')
        audit(u['id'],'Controlador inalámbrico actualizado',f'{item["name"]} · {item["management_ip"]}')
        return item

    @app.delete('/api/controllers/{ident}')
    def controller_delete(ident:str,request:Request):
        u=require_perm(request,'wifi','delete')
        if not equipment.get_controller(ident):raise HTTPException(404,'Controlador no encontrado.')
        with equipment.db() as con:
            linked=con.execute('SELECT count(*) FROM equipment WHERE controller_id=?',(ident,)).fetchone()[0]
            if linked:raise HTTPException(409,'Desasocia primero los AP administrados por este controlador.')
            con.execute('DELETE FROM wireless_controllers WHERE id=?',(ident,))
        audit(u['id'],'Controlador inalámbrico eliminado',ident)
        return {'ok':True}

    @app.post('/api/controllers/{ident}/sync')
    async def controller_sync(ident:str,request:Request):
        u=require_perm(request,'wifi','sync')
        try:
            result=await equipment.sync_controller(ident,app.state.http)
        except KeyError:
            raise HTTPException(404,'Controlador no encontrado.')
        except ValueError as error:
            raise HTTPException(502,str(error))
        audit(u['id'],'AP sincronizados desde controlador',f'{ident} · {result["imported"]} equipos')
        return result

    # ===== FACULTIES =====
    @app.get('/api/faculties')
    def faculties_list(request:Request):
        require(request)
        return {'faculties':equipment.list_faculties()}

    @app.post('/api/faculties',status_code=201)
    def faculty_create(body:FacultyInput,request:Request):
        u=require_perm(request,'facultades','create')
        try:
            item=equipment.save_faculty(body)
        except sqlite3.IntegrityError:
            raise HTTPException(409,'Ya existe una facultad con ese nombre.')
        except ValueError as error:
            raise HTTPException(400,str(error))
        audit(u['id'],'Facultad creada',item['name'])
        return item

    @app.put('/api/faculties/{ident}')
    def faculty_update(ident:str,body:FacultyInput,request:Request):
        u=require_perm(request,'facultades','edit')
        try:
            item=equipment.save_faculty(body,ident)
        except sqlite3.IntegrityError:
            raise HTTPException(409,'Ya existe una facultad con ese nombre.')
        except ValueError as error:
            raise HTTPException(400,str(error))
        if item is None:raise HTTPException(404,'Facultad no encontrada.')
        audit(u['id'],'Facultad actualizada',item['name'])
        return item

    @app.delete('/api/faculties/{ident}')
    def faculty_delete(ident:str,request:Request):
        u=require_perm(request,'facultades','delete')
        try:
            deleted=equipment.delete_faculty(ident)
        except ValueError as error:
            raise HTTPException(409,str(error))
        if not deleted:raise HTTPException(404,'Facultad no encontrada.')
        audit(u['id'],'Facultad eliminada',ident)
        return {'ok':True}

    # ===== ZONES =====
    @app.get('/api/zones')
    def zones_list(request:Request):
        require(request)
        faculty_id=request.query_params.get('faculty_id')
        return {'zones':equipment.list_zones(faculty_id)}

    @app.post('/api/zones',status_code=201)
    def zone_create(body:ZoneInput,request:Request):
        u=require_perm(request,'facultades','create')
        try:
            item=equipment.save_zone(body)
        except ValueError as error:
            raise HTTPException(400,str(error))
        audit(u['id'],'Zona creada',f"{item['name']} · {item['faculty_name']}")
        return item

    @app.put('/api/zones/{ident}')
    def zone_update(ident:str,body:ZoneInput,request:Request):
        u=require_perm(request,'facultades','edit')
        try:
            item=equipment.save_zone(body,ident)
        except ValueError as error:
            raise HTTPException(400,str(error))
        if item is None:raise HTTPException(404,'Zona no encontrada.')
        audit(u['id'],'Zona actualizada',f"{item['name']} · {item['faculty_name']}")
        return item

    @app.delete('/api/zones/{ident}')
    def zone_delete(ident:str,request:Request):
        u=require_perm(request,'facultades','delete')
        try:
            deleted=equipment.delete_zone(ident)
        except ValueError as error:
            raise HTTPException(409,str(error))
        if not deleted:raise HTTPException(404,'Zona no encontrada.')
        audit(u['id'],'Zona eliminada',ident)
        return {'ok':True}

    @app.get('/api/preferences')
    def preferences(request:Request):
        require(request)
        with db() as con:return dict(con.execute('SELECT organization,subtitle FROM preferences WHERE id=1').fetchone())
    @app.put('/api/preferences')
    def update_preferences(body:Preferences,request:Request):
        u=require_perm(request,'config','edit')
        with db() as con:con.execute('UPDATE preferences SET organization=?,subtitle=? WHERE id=1',(body.organization.strip(),body.subtitle.strip()))
        audit(u['id'],'Preferencias de presentación actualizadas');return body.model_dump()

    @app.get('/api/config/keys-info')
    def config_keys_info(request:Request):
        require_perm(request,'config','view')
        import os
        from pathlib import Path
        data_dir = Path(os.getenv('OTI_DATA_DIR', ROOT/'data/v2/app'))
        info = {'equipment_key': None, 'notification_key': None, 'ca_cert': None}
        # Check equipment.key
        eq_key = data_dir / 'equipment.key'
        if eq_key.exists():
            info['equipment_key'] = 'present'
        # Check notification.key
        notif_key = data_dir / 'notification.key'
        if notif_key.exists():
            info['notification_key'] = 'present'
        # Check CA cert
        ca_cert = data_dir / 'pki' / 'ca.crt'
        if ca_cert.exists():
            import datetime
            from cryptography import x509
            from cryptography.hazmat.primitives import serialization
            try:
                cert_data = ca_cert.read_bytes()
                cert = x509.load_pem_x509_certificate(cert_data)
                info['ca_cert'] = cert.not_valid_after_utc.replace(tzinfo=None).isoformat() if hasattr(cert, 'not_valid_after_utc') else cert.not_valid_after.isoformat()
            except Exception:
                info['ca_cert'] = 'present'
        return info

    @app.get('/api/config/ca-cert')
    def config_ca_cert(request:Request):
        require_perm(request,'config','view')
        import os
        from pathlib import Path
        from fastapi.responses import FileResponse
        data_dir = Path(os.getenv('OTI_DATA_DIR', ROOT/'data/v2/app'))
        ca_cert = data_dir / 'pki' / 'ca.crt'
        if not ca_cert.exists():
            raise HTTPException(404,'Certificado CA no encontrado. Ejecute init-ca primero.')
        return FileResponse(ca_cert, media_type='application/x-x509-ca-cert', filename='oti-ca.crt')

    @app.get('/api/notifications/status')
    def notification_status(request:Request):
        require(request);return notifications.status()

    @app.get('/api/notifications/settings')
    def notification_settings(request:Request):
        require_perm(request,'config','view');return notifications.get()

    @app.put('/api/notifications/settings')
    def notification_save(body:NotificationSettings,request:Request):
        u=require_perm(request,'config','edit')
        try:result=notifications.save(body)
        except NotificationError as error:raise HTTPException(400,str(error))
        audit(u['id'],'Notificaciones actualizadas',f"Modo {body.mode}; {sum(r.active for r in body.recipients)} destinatarios activos")
        return result

    @app.get('/api/notifications/deliveries')
    def notification_deliveries(request:Request):
        require_perm(request,'config','view');return {'deliveries':notifications.deliveries()}

    @app.post('/api/notifications/test')
    def notification_test(body:TestMail,request:Request):
        u=require_perm(request,'config','edit')
        try:ident=notifications.queue_test(body.recipient)
        except NotificationError as error:raise HTTPException(400,str(error))
        result=notifications.deliver_one(ident)
        if result is None:result=next((d for d in notifications.deliveries() if d['id']==ident),None)
        audit(u['id'],'Prueba de correo solicitada',f'Entrega {ident}')
        return {'delivery':result}

    @app.post('/api/notifications/whatsapp/test')
    def notification_whatsapp_test(body:TestWhatsApp,request:Request):
        u=require_perm(request,'config','edit')
        try:ident=notifications.queue_whatsapp_test()
        except NotificationError as error:raise HTTPException(400,str(error))
        result=notifications.deliver_one(ident)
        if result is None:result=next((d for d in notifications.deliveries() if d['id']==ident),None)
        ok=bool(result and result.get('status')=='sent')
        audit(u['id'],'Prueba de WhatsApp solicitada',f"Entrega {ident}: {result.get('status') if result else 'sin resultado'}")
        return {'delivery':result,'ok':ok,'error':None if ok else (result or {}).get('detail','No se pudo enviar la prueba.')}
    @app.get('/api/whatsapp/status')
    def whatsapp_status(request:Request):
        require_perm(request,'config','view')
        try:state=EvolutionClient.from_env().status()
        except WhatsAppError as error:raise HTTPException(502,str(error))
        phone=state.get('phone')
        if state.get('state')=='CONNECTED' and phone and notifications.get().get('whatsapp_phone','')!=phone:
            # El número detectado al escanear reemplaza cualquier registro previo.
            notifications.set_whatsapp_phone(phone,enabled=True)
        return state

    @app.post('/api/whatsapp/vincular')
    def whatsapp_link(request:Request):
        u=require_perm(request,'config','edit')
        try:state=EvolutionClient.from_env().link()
        except WhatsAppError as error:raise HTTPException(502,str(error))
        # La sesión anterior ya no existe: no debe quedar un número huérfano.
        notifications.set_whatsapp_phone('')
        audit(u['id'],'Vinculación de WhatsApp iniciada',state.get('instance',''))
        return state

    @app.post('/api/whatsapp/desvincular')
    def whatsapp_unlink(request:Request):
        u=require_perm(request,'config','edit')
        try:state=EvolutionClient.from_env().unlink()
        except WhatsAppError as error:raise HTTPException(502,str(error))
        notifications.set_whatsapp_phone('')
        audit(u['id'],'WhatsApp desvinculado')
        return state

    @app.get('/api/maintenance-windows')
    def maintenance_windows_list(request:Request):
        require_perm(request,'config','view')
        return {'windows':notifications.maintenance_windows()}

    @app.post('/api/maintenance-windows',status_code=201)
    def maintenance_window_create(body:MaintenanceWindowInput,request:Request):
        u=require_perm(request,'config','edit')
        window=notifications.create_maintenance_window(body,u['username'])
        audit(u['id'],'Ventana de mantenimiento creada',f"{window['name']} · {window['start_at']} → {window['end_at']}")
        return window

    @app.delete('/api/maintenance-windows/{window_id}')
    def maintenance_window_delete(window_id:str,request:Request):
        u=require_perm(request,'config','edit')
        if not re.fullmatch(r'[0-9a-f-]{36}',window_id):raise HTTPException(400,'Identificador inválido.')
        if not notifications.delete_maintenance_window(window_id):raise HTTPException(404,'Ventana de mantenimiento no encontrada.')
        audit(u['id'],'Ventana de mantenimiento eliminada',window_id)
        return {'ok':True}

    async def synthetic_sample(expr):
        """Consulta una métrica sintética sin romper la vista si Prometheus falla."""
        try:
            rows=await prom(expr)
        except HTTPException:
            return None
        return float(rows[0]['value'][1]) if rows else None

    @app.get('/api/synthetic-checks')
    async def synthetic_checks_list(request:Request):
        require_perm(request,'config','view')
        items=equipment.list_synthetic_checks()
        probes=[]
        for item in items:
            if item['check_type']=='http':
                code_metric,time_metric='http_response_result_code','http_response_response_time'
            else:
                code_metric,time_metric='dns_query_rcode_value','dns_query_query_time_ms'
            selector='check_id='+json.dumps(item['id'])
            probes.append(asyncio.gather(
                synthetic_sample(f'{code_metric}{{{selector}}}'),
                synthetic_sample(f'{time_metric}{{{selector}}}'),
            ))
        samples=await asyncio.gather(*probes) if probes else []
        output=[];latencies=[];online=0;slow=0;down=0
        for item,(code,latency) in zip(items,samples):
            if item['check_type']=='http':
                latency_ms=round(latency*1000,1) if latency is not None else None
                expected=item['expected_status'] or 200
                if code is None:state='sin_datos'
                elif int(code)==int(expected):state='lento' if (latency_ms or 0)>1500 else 'online'
                else:state='caido'
            else:
                latency_ms=round(latency,1) if latency is not None else None
                if code is None:state='sin_datos'
                elif int(code)==0:state='lento' if (latency_ms or 0)>500 else 'online'
                else:state='caido'
            if state=='online':online+=1
            elif state=='lento':slow+=1
            elif state=='caido':down+=1
            if latency_ms is not None:latencies.append(latency_ms)
            output.append({**item,'state':state,'result_code':int(code) if code is not None else None,'latency_ms':latency_ms})
        summary={
            'total':len(output),
            'enabled':sum(1 for item in output if item['enabled']),
            'online':online,
            'slow':slow,
            'down':down,
            'avg_latency_ms':round(sum(latencies)/len(latencies),1) if latencies else None,
        }
        return {'checks':output,'summary':summary}

    @app.post('/api/synthetic-checks',status_code=201)
    def synthetic_check_create(body:SyntheticCheckInput,request:Request):
        u=require_perm(request,'config','edit')
        try:
            item=equipment.save_synthetic_check(body)
        except ValueError as error:
            raise HTTPException(400,str(error))
        audit(u['id'],'Check sintético creado',f"{item['check_type'].upper()} · {item['name']} · {item['target']}")
        return item

    @app.delete('/api/synthetic-checks/{check_id}')
    def synthetic_check_delete(check_id:str,request:Request):
        u=require_perm(request,'config','edit')
        item=equipment.get_synthetic_check(check_id)
        if not item:raise HTTPException(404,'Check sintético no encontrado.')
        equipment.delete_synthetic_check(check_id)
        audit(u['id'],'Check sintético eliminado',f"{item['name']} · {item['target']}")
        return {'ok':True}

    @app.get('/api/notifications/events')
    async def notification_events_list(request:Request):
        require(request)
        await asyncio.to_thread(notifications.release_expired_suppressions)
        return {'events':notifications.correlation_events(),'mode':'real'}

    @app.post('/api/notifications/events')
    def notification_events(body:GrafanaNotification,request:Request):
        expected='Bearer '+s.feed_token
        if not s.feed_token or not secrets.compare_digest(request.headers.get('authorization',''),expected):raise HTTPException(401,'Notificación no autorizada.')
        return notifications.receive(body)

    @app.post('/api/traps/ingest')
    async def traps_ingest(request:Request):
        # Autenticación por token interno (OTI_TRAP_TOKEN)
        expected='Bearer '+s.trap_token
        if not s.trap_token or not secrets.compare_digest(request.headers.get('authorization',''),expected):
            raise HTTPException(401,'Trap no autorizado: token inválido o faltante.')
        stdin_text=await request.body()
        result=await process_trap(stdin_text.decode('utf-8'), equipment, notifications, s.trap_token)
        if not result.get('ok'):
            raise HTTPException(400, result.get('error', 'Error procesando trap'))
        return result

    def role_list_rows():
        with db() as con:
            rows=con.execute("SELECT roles.*,(SELECT count(*) FROM users WHERE users.role=roles.name) AS users_count FROM roles ORDER BY CASE name WHEN 'admin' THEN 0 WHEN 'operator' THEN 1 WHEN 'viewer' THEN 2 ELSE 3 END,label COLLATE NOCASE").fetchall()
        output=[]
        for row in rows:
            item=dict(row)
            try:item['permissions']=clean_permissions(json.loads(item.get('permissions') or '{}'))
            except (ValueError,TypeError):item['permissions']=clean_permissions({})
            output.append(item)
        return output

    def unique_role_name(label):
        base=role_slug(label)
        with db() as con:names={row[0] for row in con.execute('SELECT name FROM roles')}
        name=base;index=2
        while name in names:
            name=(base[:55]+'-'+str(index))[:60];index+=1
        return name

    def validate_role(role):
        with db() as con:exists=con.execute('SELECT 1 FROM roles WHERE name=?',(role,)).fetchone()
        if not exists:raise HTTPException(400,'El perfil seleccionado no existe.')

    # ===== ROLES / PERFILES =====
    @app.get('/api/roles')
    def roles_list(request:Request):
        require(request)
        modules=[{'name':module,'label':MODULE_LABELS[module],
                  'actions':[{'name':action,'label':ACTION_LABELS[action]} for action in MODULE_ACTIONS[module]]}
                 for module in MODULE_ACTIONS]
        return {'roles':role_list_rows(),'modules':modules}

    @app.post('/api/roles',status_code=201)
    def role_create(body:RoleInput,request:Request):
        u=require_perm(request,'users','create')
        label=body.label.strip()
        if len(label)<2:raise HTTPException(400,'Indica un nombre de perfil válido.')
        name=unique_role_name(label);now=time.time()
        permissions=clean_permissions(body.permissions)
        try:
            with db() as con:con.execute('INSERT INTO roles(name,label,description,is_system,permissions,created_at,updated_at) VALUES(?,?,?,?,?,?,?)',(name,label,body.description.strip(),0,json.dumps(permissions),now,now))
        except sqlite3.IntegrityError:raise HTTPException(409,'Ya existe un perfil con ese nombre.')
        audit(u['id'],'Perfil creado',label)
        return role_record(name)

    @app.put('/api/roles/{ident}')
    def role_update(ident:int,body:RoleInput,request:Request):
        u=require_perm(request,'users','edit')
        with db() as con:old=con.execute('SELECT * FROM roles WHERE id=?',(ident,)).fetchone()
        if not old:raise HTTPException(404,'Perfil no encontrado.')
        label=body.label.strip()
        if len(label)<2:raise HTTPException(400,'Indica un nombre de perfil válido.')
        # El perfil Administrador conserva siempre la matriz completa para evitar un bloqueo total.
        permissions=clean_permissions(default_permissions('admin')) if old['name']=='admin' else clean_permissions(body.permissions)
        with db() as con:con.execute('UPDATE roles SET label=?,description=?,permissions=?,updated_at=? WHERE id=?',(label,body.description.strip(),json.dumps(permissions),time.time(),ident))
        audit(u['id'],'Perfil actualizado',label)
        return role_record(old['name'])

    @app.delete('/api/roles/{ident}')
    def role_delete(ident:int,request:Request):
        u=require_perm(request,'users','delete')
        with db() as con:
            old=con.execute('SELECT * FROM roles WHERE id=?',(ident,)).fetchone()
            if not old:raise HTTPException(404,'Perfil no encontrado.')
            if old['name']=='admin':raise HTTPException(400,'El perfil Administrador no se puede eliminar.')
            assigned=con.execute('SELECT count(*) FROM users WHERE role=?',(old['name'],)).fetchone()[0]
            if assigned:raise HTTPException(409,'Reasigna a los usuarios de este perfil antes de eliminarlo.')
            con.execute('DELETE FROM roles WHERE id=?',(ident,))
        audit(u['id'],'Perfil eliminado',old['label'])
        return {'ok':True}

    @app.get('/api/users')
    def users(request:Request):
        require_perm(request,'users','view')
        with db() as con:return {'users':[user_out(r) for r in con.execute('SELECT * FROM users ORDER BY id')]}
    @app.post('/api/users',status_code=201)
    def create_user(body:NewUser,request:Request):
        u=require_perm(request,'users','create')
        validate_role(body.role)
        if body.role=='admin' and u['role']!='admin':raise HTTPException(403,'Solo un administrador puede asignar ese perfil.')
        try:
            with db() as con:con.execute('INSERT INTO users(username,name,role,password_hash,created_at) VALUES(?,?,?,?,?)',(body.username,body.name.strip(),body.role,PH.hash(body.password),time.time()))
        except sqlite3.IntegrityError:raise HTTPException(409,'Ese nombre de usuario ya está registrado.')
        audit(u['id'],'Usuario creado',body.username);return {'ok':True}
    @app.patch('/api/users/{ident}')
    def change_user(ident:int,body:UserChange,request:Request):
        u=require_perm(request,'users','edit')
        validate_role(body.role)
        if body.role=='admin' and u['role']!='admin':raise HTTPException(403,'Solo un administrador puede asignar ese perfil.')
        if ident==u['id'] and (not body.active or body.role!='admin'):raise HTTPException(400,'No puedes quitarte tu propio acceso de administración.')
        with db() as con:
            old=con.execute('SELECT * FROM users WHERE id=?',(ident,)).fetchone()
            if not old:raise HTTPException(404,'Usuario no encontrado.')
            count=con.execute('SELECT count(*) FROM users WHERE active=1 AND role="admin"').fetchone()[0]
            if old['role']=='admin' and old['active'] and count<=1 and (not body.active or body.role!='admin'):raise HTTPException(400,'Debe permanecer un administrador activo.')
            con.execute('UPDATE users SET role=?,active=? WHERE id=?',(body.role,int(body.active),ident));con.execute('DELETE FROM sessions WHERE user_id=?',(ident,))
        audit(u['id'],'Acceso de usuario actualizado',f'{old["username"]} · {body.role}');return {'ok':True}
    @app.post('/api/users/{ident}/password')
    def reset_password(ident:int,body:PasswordChange,request:Request):
        u=require_perm(request,'users','reset_password')
        if ident==u['id']:raise HTTPException(400,'Para tu propia cuenta utiliza un procedimiento de cambio de clave supervisado.')
        with db() as con:
            if not con.execute('SELECT id FROM users WHERE id=?',(ident,)).fetchone():raise HTTPException(404,'Usuario no encontrado.')
            con.execute('UPDATE users SET password_hash=? WHERE id=?',(PH.hash(body.password),ident));con.execute('DELETE FROM sessions WHERE user_id=?',(ident,))
        audit(u['id'],'Clave de usuario restablecida',str(ident));return {'ok':True}
    @app.get('/api/audit')
    def audit_log(request:Request):
        require_perm(request,'config','view')
        with db() as con:return {'events':[dict(r) for r in con.execute('SELECT audit.id,at,action,detail,users.name FROM audit LEFT JOIN users ON users.id=audit.user_id ORDER BY audit.id DESC LIMIT 30')]}

    @app.api_route('/grafana/{path:path}',methods=['GET','HEAD','POST','PUT','PATCH','DELETE'])
    async def grafana_proxy(path:str,request:Request):
        u=require(request)
        if '..' in path.split('/') or '\\' in path:raise HTTPException(400,'Ruta inválida.')
        # La integración solo permite lectura y las consultas POST de las gráficas.
        if request.method not in ('GET','HEAD') and path not in ('api/ds/query','api/frontend-metrics'):
            raise HTTPException(403,'La edición de Grafana está reservada al aprovisionamiento del proyecto.')
        if path.startswith(('api/admin/','api/auth/')) or path in ('login','logout'):raise HTTPException(403,'Ruta no disponible desde el portal.')
        forwarded={'X-WEBAUTH-USER':u['username'],'X-WEBAUTH-ROLE':'Viewer','Accept':request.headers.get('accept','*/*')}
        if request.headers.get('content-type'):forwarded['Content-Type']=request.headers['content-type']
        req=app.state.http.build_request(request.method,s.grafana_url+'/'+path,params=request.query_params,headers=forwarded,content=await request.body())
        try:upstream=await app.state.http.send(req,stream=True)
        except httpx.HTTPError:raise HTTPException(503,'Los gráficos no están disponibles. Inténtalo de nuevo en unos segundos.')
        excluded={'connection','keep-alive','transfer-encoding','content-length','set-cookie','x-frame-options'}
        headers={k:v for k,v in upstream.headers.items() if k.lower() not in excluded}
        if 'location' in headers:headers['location']=headers['location'].replace(s.grafana_url,s.public_origin+'/grafana')
        return StreamingResponse(upstream.aiter_raw(),status_code=upstream.status_code,headers=headers,background=BackgroundTask(upstream.aclose))

    if (s.frontend_dir/'assets').exists():app.mount('/assets',StaticFiles(directory=s.frontend_dir/'assets'),name='assets')
    @app.get('/{path:path}')
    def spa(path:str):
        if path.startswith(('api/','grafana')):raise HTTPException(404,'Ruta no encontrada.')
        p=s.frontend_dir/'index.html'
        if not p.exists():raise HTTPException(503,'Falta compilar la interfaz de la versión 2.')
        return FileResponse(p)
    return app

app=create_app()
