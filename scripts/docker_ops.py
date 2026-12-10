"""Operaciones Docker portables. No usa la API del motor por otro canal."""
from pathlib import Path
import argparse,datetime,hashlib,json,os,shutil,subprocess,sys,time,urllib.error,urllib.request
from deployment_config import DEFAULTS,read_env,validate,write_env
from volume_archive import inspect_archive

ROOT=Path(__file__).resolve().parents[1]
PRIVATE=ROOT/'.runtime/v2';ENV=PRIVATE/'docker.env'

# Servicios y volúmenes por perfil
# SERVICES_DEV: servicios que arrancan por defecto con compose.yaml (sin --profile demo)
SERVICES_DEV=('app','telegraf','prometheus','grafana','evolution-api','evolution-db','snmptrapd')
VOLUMES_DEV=('app-data','prometheus-data','grafana-data','evolution-db-data','evolution-instances')
# SERVICES_PROD: servicios en compose.prod.yaml (mismo conjunto, sin demo)
SERVICES_PROD=('app','telegraf','prometheus','grafana','evolution-api','evolution-db','snmptrapd')
VOLUMES_PROD=('app-data','prometheus-data','grafana-data','evolution-db-data','evolution-instances')
# SERVICIOS HA (perfil "ha"): réplicas opcionales para alta disponibilidad
SERVICES_HA=('prometheus-replica','grafana-replica','telegraf-2')
VOLUMES_HA=('prometheus-replica-data','grafana-replica-data')
# Compatibilidad hacia atrás para tests
SERVICES=SERVICES_DEV
VOLUMES=VOLUMES_DEV
# Archivos privados que se incluyen en el backup
PRIVATE_FILES=('bootstrap.json','docker.env','accesos-locales.txt')
# Archivos de claves de cifrado para backup/restore
KEY_FILES=('equipment.key','notification.key')

def _encrypt_stream(stream, passphrase):
    """Cifra un stream usando Fernet derivado de passphrase."""
    from cryptography.fernet import Fernet
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    import base64
    salt = os.urandom(16)
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=100000)
    key = base64.urlsafe_b64encode(kdf.derive(passphrase.encode()))
    fernet = Fernet(key)
    # Escribir salt primero, luego datos cifrados
    return salt + fernet.encrypt(stream.read())

def _decrypt_stream(stream, passphrase):
    """Descifra un stream usando Fernet derivado de passphrase."""
    from cryptography.fernet import Fernet
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    import base64
    salt = stream.read(16)
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=100000)
    key = base64.urlsafe_b64encode(kdf.derive(passphrase.encode()))
    fernet = Fernet(key)
    return fernet.decrypt(stream.read())

def digest(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):h.update(block)
    return h.hexdigest()

def docker_executable():
    found=shutil.which('docker')
    candidates=[found,os.getenv('OTI_DOCKER'),str(Path(os.getenv('LOCALAPPDATA',''))/'Programs/DockerDesktop/resources/bin/docker.exe'),str(Path(os.getenv('ProgramFiles',''))/'Docker/Docker/resources/bin/docker.exe')]
    for p in candidates:
        if p and Path(p).is_file():return str(Path(p).resolve())
    raise RuntimeError('No se encontró Docker. Abre una terminal donde docker esté disponible.')

class Docker:
    def __init__(self, prod=False, ha=False):
        self.exe=docker_executable()
        self.prod=prod
        self.ha=ha
        compose_file = ROOT/'compose.prod.yaml' if prod else ROOT/'compose.yaml'
        self.compose=[self.exe,'compose','--project-directory',str(ROOT),'--env-file',str(ENV),'-f',str(compose_file)]
        # Servicios base
        self.services = SERVICES_PROD if prod else SERVICES_DEV
        self.volumes = VOLUMES_PROD if prod else VOLUMES_DEV
        # Si se activa HA, añadir servicios de réplica
        if ha:
            self.services = self.services + SERVICES_HA
            self.volumes = self.volumes + VOLUMES_HA
    def run(self,args,*,compose=True,capture=False,stdin=None,stdout=None,check=True):
        cmd=(self.compose if compose else [self.exe])+list(args)
        result=subprocess.run(cmd,cwd=ROOT,stdin=stdin,stdout=subprocess.PIPE if capture else stdout,stderr=subprocess.PIPE if capture else None)
        if check and result.returncode:
            # No se imprime configuración resuelta ni secretos desde stderr.
            raise RuntimeError('Docker no pudo completar: '+args[0]+'. Consulta la terminal; no se borraron volúmenes.')
        if capture:return result.stdout.decode('utf-8',errors='replace').strip() if result.returncode==0 else None
        return result.returncode
    def info(self):
        raw=self.run(['info','--format','{{json .}}'],compose=False,capture=True,check=False)
        if not raw:raise RuntimeError('Esta terminal no puede acceder al motor Docker. No cambies sus protecciones; ejecuta el lanzador desde tu sesión normal.')
        info=json.loads(raw)
        if info.get('OSType')!='linux':raise RuntimeError('El proyecto necesita contenedores Linux.')
        return {'os':info['OSType'],'architecture':info.get('Architecture'),'version':info.get('ServerVersion')}
    def model(self):return json.loads(self.run(['config','--format','json'],capture=True))
    def running(self):return (self.run(['ps','--status','running','--services'],capture=True) or '').splitlines()
    def volume_names(self):
        model=self.model()
        return {k:model['volumes'][k]['name'] for k in self.volumes if k in model.get('volumes',{})}
    def volume_info(self,name):
        raw=self.run(['volume','inspect',name],compose=False,capture=True,check=False)
        return json.loads(raw)[0] if raw else None
    def helper_image(self):
        cid=self.run(['ps','-aq','app'],capture=True)
        if not cid:raise RuntimeError('No se encontró el contenedor app para preparar la copia.')
        return self.run(['inspect','--format','{{.Image}}',cid.splitlines()[0]],compose=False,capture=True)
    def archive(self,image,volume,action,stream=None):
        script=(ROOT/'scripts/volume_archive.py').read_text(encoding='utf-8')
        mount='type=volume,source='+volume+',target=/volume'+(',readonly' if action!='restore' else '')
        args=['run','--rm','-i','--network','none','--read-only','--user','0:0','--mount',mount,'--entrypoint','python',image,'-c',script,action,'/volume']
        return self.run(args,compose=False,stdin=stream if action=='restore' else subprocess.DEVNULL,stdout=stream if action=='export' else None,check=action!='empty')

def require_own_volume(d,name,project):
    info=d.volume_info(name)
    if info and info.get('Labels',{}).get('com.docker.compose.project')!=project:raise RuntimeError('El volumen '+name+' no pertenece a este proyecto.')
    return info

def backup(d,resume=True, encrypt=False):
    info=d.info();model=d.model();project=model['name'];names=d.volume_names()
    for name in names.values():
        if not require_own_volume(d,name,project):raise RuntimeError('No se encontró el volumen '+name+'. No se creó una copia incompleta.')
    image=d.helper_image();running=d.running()
    stamp=datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    folder=PRIVATE/'backups'/stamp;folder.mkdir(parents=True,mode=0o700)
    d.run(['stop','--timeout','30',*running]) if running else None
    completed=False
    try:
        files={}
        # Clave de cifrado opcional
        passphrase = os.getenv('OTI_BACKUP_PASSPHRASE') if encrypt else None
        for logical,name in names.items():
            print('Guardando '+logical+'…',flush=True)
            path=folder/(logical+'.tar.gz')
            # Exportar a archivo temporal y luego cifrar si es necesario
            with path.open('wb') as stream:
                d.archive(image,name,'export',stream)
            # Cifrar si hay passphrase
            if passphrase:
                with path.open('rb') as f_in:
                    encrypted_data = _encrypt_stream(f_in, passphrase)
                with path.open('wb') as f_out:
                    f_out.write(encrypted_data)
            meta=inspect_archive(path);files[path.name]={'sha256':digest(path),'bytes':path.stat().st_size,**meta}
        private=folder/'private';private.mkdir(mode=0o700)
        for name in PRIVATE_FILES + KEY_FILES:
            path=PRIVATE/name
            if path.exists():
                dest=private/name
                shutil.copyfile(path,dest)
                if os.name!='nt':dest.chmod(0o600)
                files['private/'+name]={'sha256':digest(dest),'bytes':dest.stat().st_size}
        manifest={'format':2,'created_utc':stamp,'platform':info,'project':project,'files':files,'contains_private_data':True,'encrypted':encrypt}
        (folder/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
        (folder/'COPIA_PRIVADA.txt').write_text('Incluye usuarios, claves e historial. Trasladar por un medio privado autorizado. No publicar.\n',encoding='utf-8')
        completed=True;print('Copia privada completa: '+str(folder),flush=True)
        return folder
    finally:
        # Si falla la copia se reanudan los servicios previos. Nunca se restauran datos automáticamente.
        if running and (resume or not completed):d.run(['start',*running])

def checked_backup(folder, volumes_tuple=None):
    if volumes_tuple is None:
        volumes_tuple = VOLUMES
    folder=Path(folder).resolve()
    meta=json.loads((folder/'manifest.json').read_text(encoding='utf-8'))
    expected={k+'.tar.gz' for k in volumes_tuple}|{'private/bootstrap.json','private/docker.env','private/accesos-locales.txt'}
    if meta.get('format') not in (1, 2) or not isinstance(meta.get('files'),dict):raise ValueError('Formato de copia inválido.')
    if not {k+'.tar.gz' for k in volumes_tuple}.issubset(meta['files']):raise ValueError('Faltan volúmenes en la copia.')
    for name,data in meta['files'].items():
        if name not in expected:raise ValueError('Archivo inesperado en la copia.')
        path=folder/name
        if path.is_symlink() or not path.is_file() or path.resolve().parent not in (folder,folder/'private'):raise ValueError('Ruta inválida en la copia.')
        if digest(path)!=data['sha256']:raise ValueError('La copia está incompleta o cambió: '+name)
        if name.endswith('.tar.gz'):inspect_archive(path)
    for name in ('bootstrap.json','docker.env'):
        if 'private/'+name not in meta['files']:raise ValueError('Faltan las claves necesarias para la migración.')
    return folder,meta

def restore(d,folder):
    folder,meta=checked_backup(folder, d.volumes);info=d.info()
    if info['architecture']!=meta['platform']['architecture']:raise RuntimeError('La arquitectura de la VM debe coincidir con la copia.')
    # Verificar passphrase si el backup está cifrado
    encrypted = meta.get('encrypted', False)
    passphrase = os.getenv('OTI_BACKUP_PASSPHRASE') if encrypted else None
    if encrypted and not passphrase:
        raise RuntimeError('El backup está cifrado. Defina OTI_BACKUP_PASSPHRASE para restaurar.')
    for name in PRIVATE_FILES + KEY_FILES:
        src=folder/'private'/name;dest=PRIVATE/name
        if src.exists() and dest.exists() and digest(src)!=digest(dest):raise RuntimeError('El destino ya tiene claves distintas. Restaura en una copia nueva del proyecto.')
    PRIVATE.mkdir(parents=True,exist_ok=True,mode=0o700)
    for name in PRIVATE_FILES + KEY_FILES:
        src=folder/'private'/name;dest=PRIVATE/name
        if src.exists() and not dest.exists():
            shutil.copyfile(src,dest)
            if os.name!='nt':dest.chmod(0o600)
    model=d.model();names=d.volume_names();project=model['name']
    if d.running():raise RuntimeError('Hay servicios en marcha en el destino. No se restauró ningún volumen.')
    d.run(['build'])
    image=model['services']['app']['image']
    # Comprobar TODOS los destinos antes de extraer el primer archivo.
    for logical,name in names.items():
        if not require_own_volume(d,name,project):
            d.run(['volume','create','--label','com.docker.compose.project='+project,'--label','com.docker.compose.volume='+logical,name],compose=False)
        if d.archive(image,name,'empty')!=0:raise RuntimeError('El destino contiene datos. No se sobrescribió ningún volumen.')
    for logical,name in names.items():
        path = folder/(logical+'.tar.gz')
        # Des cifrar si es necesario
        if encrypted and passphrase:
            import tempfile
            with tempfile.NamedTemporaryFile(delete=False) as tmp:
                with path.open('rb') as f_in:
                    decrypted = _decrypt_stream(f_in, passphrase)
                tmp.write(decrypted)
                tmp_path = tmp.name
            try:
                with open(tmp_path, 'rb') as stream:d.archive(image,name,'restore',stream)
            finally:
                os.unlink(tmp_path)
        else:
            with (folder/(logical+'.tar.gz')).open('rb') as stream:d.archive(image,name,'restore',stream)
    print('Datos restaurados en volúmenes vacíos. Ajusta la dirección con preparar y luego ejecuta iniciar.')

def get_json(url):
    with urllib.request.urlopen(url,timeout=12) as response:return json.load(response)

def verify(d):
    info=d.info();model=d.model()
    raw=d.run(['ps','-a','--format','json'],capture=True);rows=[]
    if raw:
        try:parsed=json.loads(raw);rows=parsed if isinstance(parsed,list) else [parsed]
        except json.JSONDecodeError:rows=[json.loads(line) for line in raw.splitlines() if line]
    states={r['Service']:{'state':r.get('State'),'health':r.get('Health','')} for r in rows if r.get('Service') in d.services}
    values=read_env(ENV);origin=values.get('OTI_PUBLIC_ORIGIN',DEFAULTS['OTI_PUBLIC_ORIGIN'])
    ready=get_json(origin.rstrip('/')+'/api/ready')
    result={'platform':info,'services':states,'readiness':ready,'checked_utc':datetime.datetime.now(datetime.timezone.utc).isoformat()}
    # Verificar servicios base
    base_services = SERVICES_PROD if d.prod else SERVICES_DEV
    for s in base_services:
        if states.get(s,{}).get('state')!='running':
            raise RuntimeError(f'Servicio base {s} no está en ejecución.')
    # Si HA está activo, verificar también las réplicas
    if d.ha:
        for s in SERVICES_HA:
            if states.get(s,{}).get('state')!='running':
                raise RuntimeError(f'Servicio HA {s} no está en ejecución.')
    if ready.get('status')!='ready':raise RuntimeError('La aplicación no reporta ready.')
    mode = 'producción' if d.prod else 'desarrollo'
    ha_suffix = ' + HA' if d.ha else ''
    out=ROOT/'evidencias/v2-docker-validacion.json';out.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(f'Docker Linux ({mode}{ha_suffix}): {len(d.services)} servicios en marcha y aplicación lista. Resultado: '+str(out))
    return result

def rotate_keys(d):
    """Rota las claves de cifrado equipment.key y notification.key."""
    import asyncio
    from cryptography.fernet import Fernet
    from backend.equipment import EquipmentStore
    from backend.notifications import NotificationService
    
    # Asegurar que el contenedor app está corriendo
    running = d.running()
    if 'app' not in running:
        raise RuntimeError('El servicio app debe estar corriendo para rotar claves.')
    
    # Generar nuevas claves
    new_equipment_key = Fernet.generate_key()
    new_notification_key = Fernet.generate_key()
    
    # Backup de claves antiguas
    old_equipment_key = (PRIVATE/'equipment.key').read_bytes() if (PRIVATE/'equipment.key').exists() else None
    old_notification_key = (PRIVATE/'notification.key').read_bytes() if (PRIVATE/'notification.key').exists() else None
    
    # Guardar backup de claves antiguas
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    key_backup_dir = PRIVATE/'key_backups'/stamp
    key_backup_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    if old_equipment_key:
        (key_backup_dir/'equipment.key').write_bytes(old_equipment_key)
    if old_notification_key:
        (key_backup_dir/'notification.key').write_bytes(old_notification_key)
    (key_backup_dir/'ROTATION_INFO.txt').write_text(
        f'Rotación de claves: {stamp}\n'
        f'Archivo: ROTATION_INFO.txt\n'
        f'Las claves antiguas se guardaron aquí para recuperación si es necesario.\n',
        encoding='utf-8'
    )
    if os.name != 'nt':
        (key_backup_dir/'equipment.key').chmod(0o600)
        (key_backup_dir/'notification.key').chmod(0o600)
    
    # Escribir nuevas claves
    (PRIVATE/'equipment.key').write_bytes(new_equipment_key)
    (PRIVATE/'notification.key').write_bytes(new_notification_key)
    if os.name != 'nt':
        (PRIVATE/'equipment.key').chmod(0o600)
        (PRIVATE/'notification.key').chmod(0o600)
    
    # Re-cifrar credenciales de equipos en la BD
    print('Re-cifrando credenciales de equipos...', flush=True)
    equipment_store = EquipmentStore(ROOT/'data'/'v2'/'app')
    equipment_store._ensure_initialized()
    with equipment_store.db() as con:
        rows = con.execute("SELECT id, secret_cipher FROM equipment WHERE secret_cipher != ''").fetchall()
        old_fernet = Fernet(old_equipment_key) if old_equipment_key else None
        new_fernet = Fernet(Fernet.generate_key())  # placeholder, se actualiza abajo
        # Cargar nueva clave en equipment_store
        equipment_store.cipher = Fernet(new_equipment_key)
        for row in rows:
            try:
                if old_fernet and row['secret_cipher']:
                    decrypted = old_fernet.decrypt(row['secret_cipher'].encode())
                    re_encrypted = equipment_store.cipher.encrypt(decrypted).decode()
                    con.execute("UPDATE equipment SET secret_cipher=? WHERE id=?", (re_encrypted, row['id']))
                elif row['secret_cipher']:
                    # Si no hay clave antigua, no se puede descifrar
                    print(f'ADVERTENCIA: No se pudo re-cifrar equipo {row["id"]}: falta clave antigua')
            except Exception as e:
                print(f'Error re-cifrando equipo {row["id"]}: {e}')
    
    # Re-cifrar contraseña SMTP en notificaciones
    print('Re-cifrando configuración de notificaciones...', flush=True)
    notif_service = NotificationService(ROOT/'data'/'v2'/'app')
    notif_service._ensure_initialized()
    with notif_service.db() as con:
        row = con.execute("SELECT password_cipher FROM notification_settings WHERE id=1").fetchone()
        if row and row['password_cipher']:
            old_notif_fernet = Fernet(old_notification_key) if old_notification_key else None
            if old_notif_fernet:
                decrypted = old_notif_fernet.decrypt(row['password_cipher'].encode())
                new_notif_cipher = Fernet(new_notification_key).encrypt(decrypted).decode()
                con.execute("UPDATE notification_settings SET password_cipher=? WHERE id=1", (new_notif_cipher,))
    
    # Regenerar telegraf.secrets.env y recargar Telegraf
    print('Regenerando telegraf.secrets.env...', flush=True)
    equipment_store.regenerate_telegraf()
    
    print(f'Rotación de claves completada. Backup en: {key_backup_dir}')
    return {'status': 'ok', 'backup_dir': str(key_backup_dir)}

def configure(args):
    from v2 import prepare
    prepare();values=dict(DEFAULTS);values.update(read_env(ENV))
    updates={'origin':'OTI_PUBLIC_ORIGIN','bind':'OTI_BIND_ADDRESS','port':'OTI_HTTP_PORT','retention':'OTI_RETENTION'}
    for attr,key in updates.items():
        if getattr(args,attr,None) is not None:values[key]=str(getattr(args,attr)).rstrip('/')
    if getattr(args,'origin',None):values['OTI_COOKIE_SECURE']='true' if args.origin.startswith('https://') else 'false'
    if getattr(args,'ha',False):values.update(OTI_TELEGRAF_SHARDS='2',OTI_PROMETHEUS_CONFIG='prometheus-ha.yml')
    write_env(ENV,values)
    print('Configuración conservada. Origen público: '+values['OTI_PUBLIC_ORIGIN'])

def main():
    p=argparse.ArgumentParser()
    p.add_argument('action',choices=['preparar','iniciar','actualizar','verificar','respaldo','restaurar','rotar-claves']);p.add_argument('--copy',type=Path)
    p.add_argument('--origin');p.add_argument('--bind');p.add_argument('--port',type=int);p.add_argument('--retention')
    p.add_argument('--prod',action='store_true',help='Usar compose.prod.yaml para despliegue en producción (sin servicio demo)')
    p.add_argument('--ha',action='store_true',help='Activar perfil de alta disponibilidad (prometheus-replica, grafana-replica, telegraf-2)')
    p.add_argument('--encrypt',action='store_true',help='Cifrar el backup con OTI_BACKUP_PASSPHRASE')
    args=p.parse_args()
    if args.action=='preparar':configure(args);return
    d=Docker(prod=args.prod, ha=args.ha)
    if args.action=='restaurar':
        if not args.copy:p.error('restaurar requiere --copy CARPETA')
        restore(d,args.copy);return
    if args.action=='rotar-claves':
        rotate_keys(d);return
    if not ENV.exists():raise RuntimeError('Ejecuta primero preparar.')
    validate({**DEFAULTS,**read_env(ENV)});d.info()
    if args.ha:
        # Perfil HA: la app reparte los equipos y Prometheus raspa los dos colectores.
        values={**DEFAULTS,**read_env(ENV)};values.update(OTI_TELEGRAF_SHARDS='2',OTI_PROMETHEUS_CONFIG='prometheus-ha.yml')
        write_env(ENV,values)
    if args.action=='respaldo':backup(d, encrypt=args.encrypt);return
    if args.action=='verificar':verify(d);return
    if args.action=='actualizar':
        configure(args)
        print('Construyendo antes de pausar los servicios…',flush=True);d.run(['build'])
        backup(d,resume=False, encrypt=args.encrypt)
    if args.action in ('iniciar','actualizar'):
        # Pasar --profile ha si está activado
        up_args = ['up','-d',*(['--build'] if args.action=='iniciar' else []),'--wait','--wait-timeout','240']
        if args.ha:
            up_args = ['--profile','ha'] + up_args
        d.run(up_args)
        verify(d)

if __name__=='__main__':
    try:main()
    except Exception as error:print('No se completó la operación: '+str(error),file=sys.stderr);sys.exit(1)