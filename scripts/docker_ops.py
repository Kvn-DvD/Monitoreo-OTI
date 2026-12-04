"""Operaciones Docker portables. No usa la API del motor por otro canal."""
from pathlib import Path
import argparse,datetime,hashlib,json,os,shutil,subprocess,sys,time,urllib.error,urllib.request
from deployment_config import DEFAULTS,read_env,validate,write_env
from volume_archive import inspect_archive

ROOT=Path(__file__).resolve().parents[1]
PRIVATE=ROOT/'.runtime/v2';ENV=PRIVATE/'docker.env'
SERVICES=('app','demo','telegraf','prometheus','grafana')
VOLUMES=('app-data','demo-data','prometheus-data','grafana-data')
PRIVATE_FILES=('bootstrap.json','docker.env','accesos-locales.txt')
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
    def __init__(self):
        self.exe=docker_executable()
        self.compose=[self.exe,'compose','--project-directory',str(ROOT),'--env-file',str(ENV),'-f',str(ROOT/'compose.yaml')]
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
        return {k:model['volumes'][k]['name'] for k in VOLUMES}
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
def backup(d,resume=True):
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
        for logical,name in names.items():
            print('Guardando '+logical+'…',flush=True)
            path=folder/(logical+'.tar.gz')
            with path.open('wb') as stream:d.archive(image,name,'export',stream)
            meta=inspect_archive(path);files[path.name]={'sha256':digest(path),'bytes':path.stat().st_size,**meta}
        private=folder/'private';private.mkdir(mode=0o700)
        for name in PRIVATE_FILES:
            path=PRIVATE/name
            if path.exists():
                dest=private/name;shutil.copyfile(path,dest)
                if os.name!='nt':dest.chmod(0o600)
                files['private/'+name]={'sha256':digest(dest),'bytes':dest.stat().st_size}
        manifest={'format':1,'created_utc':stamp,'platform':info,'project':project,'files':files,'contains_private_data':True}
        (folder/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
        (folder/'COPIA_PRIVADA.txt').write_text('Incluye usuarios, claves e historial. Trasladar por un medio privado autorizado. No publicar.\n',encoding='utf-8')
        completed=True;print('Copia privada completa: '+str(folder),flush=True)
        return folder
    finally:
        # Si falla la copia se reanudan los servicios previos. Nunca se restauran datos automáticamente.
        if running and (resume or not completed):d.run(['start',*running])
def checked_backup(folder):
    folder=Path(folder).resolve()
    meta=json.loads((folder/'manifest.json').read_text(encoding='utf-8'))
    expected={k+'.tar.gz' for k in VOLUMES}|{'private/bootstrap.json','private/docker.env','private/accesos-locales.txt'}
    if meta.get('format')!=1 or not isinstance(meta.get('files'),dict):raise ValueError('Formato de copia inválido.')
    if not {k+'.tar.gz' for k in VOLUMES}.issubset(meta['files']):raise ValueError('Faltan volúmenes en la copia.')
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
    folder,meta=checked_backup(folder);info=d.info()
    if info['architecture']!=meta['platform']['architecture']:raise RuntimeError('La arquitectura de la VM debe coincidir con la copia.')
    for name in PRIVATE_FILES:
        src=folder/'private'/name;dest=PRIVATE/name
        if src.exists() and dest.exists() and digest(src)!=digest(dest):raise RuntimeError('El destino ya tiene claves distintas. Restaura en una copia nueva del proyecto.')
    PRIVATE.mkdir(parents=True,exist_ok=True,mode=0o700)
    for name in PRIVATE_FILES:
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
    states={r['Service']:{'state':r.get('State'),'health':r.get('Health','')} for r in rows if r.get('Service') in SERVICES}
    values=read_env(ENV);origin=values.get('OTI_PUBLIC_ORIGIN',DEFAULTS['OTI_PUBLIC_ORIGIN'])
    ready=get_json(origin.rstrip('/')+'/api/ready')
    result={'platform':info,'services':states,'readiness':ready,'checked_utc':datetime.datetime.now(datetime.timezone.utc).isoformat()}
    if any(states.get(s,{}).get('state')!='running' for s in SERVICES) or ready.get('status')!='ready':raise RuntimeError('No todos los servicios están listos.')
    out=ROOT/'evidencias/v2-docker-validacion.json';out.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print('Docker Linux: cinco servicios en marcha y aplicación lista. Resultado: '+str(out))
    return result
def configure(args):
    from v2 import prepare
    prepare();values=dict(DEFAULTS);values.update(read_env(ENV))
    updates={'origin':'OTI_PUBLIC_ORIGIN','bind':'OTI_BIND_ADDRESS','port':'OTI_HTTP_PORT','retention':'OTI_RETENTION'}
    for attr,key in updates.items():
        if getattr(args,attr,None) is not None:values[key]=str(getattr(args,attr)).rstrip('/')
    if getattr(args,'origin',None):values['OTI_COOKIE_SECURE']='true' if args.origin.startswith('https://') else 'false'
    write_env(ENV,values)
    print('Configuración conservada. Origen público: '+values['OTI_PUBLIC_ORIGIN'])
def main():
    p=argparse.ArgumentParser()
    p.add_argument('action',choices=['preparar','iniciar','actualizar','verificar','respaldo','restaurar']);p.add_argument('--copy',type=Path)
    p.add_argument('--origin');p.add_argument('--bind');p.add_argument('--port',type=int);p.add_argument('--retention')
    args=p.parse_args()
    if args.action=='preparar':configure(args);return
    d=Docker()
    if args.action=='restaurar':
        if not args.copy:p.error('restaurar requiere --copy CARPETA')
        restore(d,args.copy);return
    if not ENV.exists():raise RuntimeError('Ejecuta primero preparar.')
    validate({**DEFAULTS,**read_env(ENV)});d.info()
    if args.action=='respaldo':backup(d);return
    if args.action=='verificar':verify(d);return
    if args.action=='actualizar':
        configure(args)
        print('Construyendo antes de pausar los servicios…',flush=True);d.run(['build'])
        backup(d,resume=False)
    if args.action in ('iniciar','actualizar'):
        d.run(['up','-d',*(['--build'] if args.action=='iniciar' else []),'--wait','--wait-timeout','240'])
        verify(d)
if __name__=='__main__':
    try:main()
    except Exception as error:print('No se completó la operación: '+str(error),file=sys.stderr);sys.exit(1)
