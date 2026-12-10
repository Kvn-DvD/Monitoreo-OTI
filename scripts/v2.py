"""Inicio local y preparación de Docker; todos los datos continúan simulados."""
from pathlib import Path
import argparse,ctypes,json,os,secrets,signal,socket,subprocess,sys,time,urllib.request,webbrowser
ROOT=Path(__file__).resolve().parents[1];RUN=ROOT/'.runtime/v2';DATA=ROOT/'data/v2';LOG=ROOT/'logs/v2'
URL='http://127.0.0.1:8080/';REG=RUN/'processes.json'
def prepare():
    RUN.mkdir(parents=True,exist_ok=True)
    for d in ('app','app/telegraf.d','grafana','prometheus','demo'):(DATA/d).mkdir(parents=True,exist_ok=True)
    LOG.mkdir(parents=True,exist_ok=True)
    p=RUN/'bootstrap.json'
    if not p.exists():
        users=[dict(username=n,name=name,role=role,password=secrets.token_urlsafe(15)) for n,name,role in [('admin.oti','Administrador OTI','admin'),('operador.oti','Operador OTI','operator'),('consulta.oti','Consulta OTI','viewer')]]
        p.write_text(json.dumps({'users':users,'internal_token':secrets.token_urlsafe(40),'trap_token':secrets.token_urlsafe(40),'whatsapp_token':secrets.token_urlsafe(40),'grafana_password':secrets.token_urlsafe(32)},indent=2),encoding='utf-8')
        (RUN/'accesos-locales.txt').write_text('ACCESOS PRIVADOS · OTI MONITOREO V2\n'+URL+'\n\n'+'\n\n'.join(f"Perfil: {u['role']}\nUsuario: {u['username']}\nContraseña: {u['password']}" for u in users)+'\n\nContraseñas iniciales. Si las cambias en la aplicación, este archivo no se actualiza. No distribuir con las fuentes.\n',encoding='utf-8')
    secret=json.loads(p.read_text(encoding='utf-8'))
    # Instalaciones anteriores no tienen trap_token ni whatsapp_token: se agregan
    # sin cambiar los demás secretos.
    missing=False
    if not secret.get('trap_token'):
        secret['trap_token']=secrets.token_urlsafe(40);missing=True
    if not secret.get('whatsapp_token'):
        secret['whatsapp_token']=secrets.token_urlsafe(40);missing=True
    if missing:
        p.write_text(json.dumps(secret,indent=2),encoding='utf-8')
    from deployment_config import DEFAULTS,read_env,write_env
    values=dict(DEFAULTS);values.update(read_env(RUN/'docker.env'));values.update(read_env(ROOT/'.env'))
    values.update(OTI_FEED_TOKEN=secret['internal_token'],OTI_TRAP_TOKEN=secret['trap_token'],
                  OTI_WHATSAPP_API_TOKEN=secret['whatsapp_token'],OTI_GRAFANA_PASSWORD=secret['grafana_password'])
    write_env(RUN/'docker.env',values)
    if os.name!='nt':
        RUN.chmod(0o700);p.chmod(0o600)
        if (RUN/'accesos-locales.txt').exists():(RUN/'accesos-locales.txt').chmod(0o600)
    from generar_v2 import build
    build()
    return secret
def ready(url):
    try:
        with urllib.request.urlopen(url,timeout=2) as r:return r.status==200
    except Exception:return False
def wait(url,p,timeout=90):
    until=time.monotonic()+timeout
    while time.monotonic()<until:
        if ready(url):return
        if p.poll() is not None:raise RuntimeError('No pudo iniciar '+url+'. Revisa logs/v2/.')
        time.sleep(1)
    raise RuntimeError('Tiempo de espera agotado: '+url)
def components():
    return {x['name']:ROOT/x['executable'] for x in json.loads((ROOT/'docs/componentes.json').read_text(encoding='utf-8'))}
def spawn(name,args,env):
    stream=(LOG/(name+'.log')).open('ab')
    return subprocess.Popen([str(a) for a in args],cwd=ROOT,env=env,stdin=subprocess.DEVNULL,stdout=stream,stderr=stream,creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
def ini():
    p=RUN/'grafana.ini'
    p.write_text(f'''[paths]
data = {(DATA/'grafana').as_posix()}
logs = {LOG.as_posix()}
plugins = {(RUN/'plugins').as_posix()}
provisioning = {(ROOT/'config/v2/grafana/provisioning').as_posix()}
[server]
http_addr = 127.0.0.1
http_port = 3300
root_url = {URL}grafana/
serve_from_sub_path = true
[security]
allow_embedding = true
cookie_samesite = strict
[auth]
disable_login_form = true
disable_signout_menu = true
[auth.anonymous]
enabled = false
[auth.basic]
enabled = false
[auth.proxy]
enabled = true
header_name = X-WEBAUTH-USER
header_property = username
auto_sign_up = true
whitelist = 127.0.0.1, ::1
headers = Role:X-WEBAUTH-ROLE
enable_login_token = false
[users]
allow_sign_up = false
auto_assign_org_role = Viewer
default_theme = light
default_language = es-ES
[analytics]
reporting_enabled = false
check_for_updates = false
check_for_plugin_updates = false
[plugins]
preinstall_disabled = true
[dashboards]
min_refresh_interval = 5s
[live]
max_connections = 0
[smtp]
enabled = true
host = 127.0.0.1:1026
from_address = grafana-demo@example.test
from_name = OTI · DEMOSTRACIÓN LOCAL
startTLS_policy = NoStartTLS
[unified_alerting]
enabled = true
min_interval = 10s
[log]
mode = console
level = warn
''',encoding='utf-8')
    return p
def start(open_browser=False):
    secret=prepare()
    if ready(URL+'api/health'):
        print('La aplicación v2 ya está disponible: '+URL,flush=True)
        if open_browser:webbrowser.open(URL)
        return None
    old=ROOT/'.runtime/processes.json'
    if old.exists():
        import local
        local.stop()
        time.sleep(2)
    for port in (8080,3300,9090,9273,8766,1026):
        with socket.socket() as sock:
            try:sock.bind(('127.0.0.1',port))
            except OSError:raise RuntimeError(f'El puerto {port} está ocupado. No se detuvo ningún programa ajeno.')
    c=components()
    for name,p in c.items():
        if not p.exists():raise RuntimeError('Falta '+name+'. Ejecuta scripts/descargar_componentes.py.')
    env=os.environ.copy();env.update(read_env(ROOT/'.env'));env.update(read_env(RUN/'docker.env'));env.update(OTI_FEED_TOKEN=secret['internal_token'],OTI_DEMO_DATA=str(DATA/'demo'),PYTHONPATH=str(RUN/'python-packages')+os.pathsep+str(ROOT))
    steps=[
        ('demo',[sys.executable,ROOT/'demo/simulador.py','--port','8766','--smtp-port','1026'],env.copy(),URL.replace(':8080/',':8766/health'),30),
        ('telegraf',[c['telegraf'],'--config',ROOT/'config/v2/telegraf.conf','--config-directory',DATA/'app/telegraf.d','--watch-config'],dict(env,OTI_METRICS_LISTEN='127.0.0.1:9273'),'http://127.0.0.1:9273/metrics',30),
        ('prometheus',[c['prometheus'],'--config.file='+str(ROOT/'config/v2/prometheus-local.yml'),'--storage.tsdb.path='+str(DATA/'prometheus'),'--storage.tsdb.retention.time=7d','--web.listen-address=127.0.0.1:9090'],env.copy(),'http://127.0.0.1:9090/-/ready',30),
        ('grafana',[c['grafana'],'server','--homepath',c['grafana'].parent.parent,'--config',ini()],dict(env,GF_SECURITY_ADMIN_USER='oti-provisioner',GF_SECURITY_ADMIN_PASSWORD=secret['grafana_password'],OTI_PROMETHEUS_URL='http://127.0.0.1:9090',OTI_NOTIFICATION_URL='http://127.0.0.1:8080/api/notifications/events',OTI_DASHBOARDS_DIR=(ROOT/'grafana/v2').as_posix()),'http://127.0.0.1:3300/grafana/api/health',240),
        ('app',[sys.executable,'-m','uvicorn','backend.app:app','--host','127.0.0.1','--port','8080','--no-access-log'],env.copy(),URL+'api/health',35),
    ]
    active=[];handles=[]
    try:
        for name,args,service_env,url,timeout in steps:
            print('Iniciando '+name+'…',flush=True);p=spawn(name,args,service_env);handles.append(p);active.append({'name':name,'pid':p.pid,'exe':str(Path(args[0]).resolve())});wait(url,p,timeout)
        REG.write_text(json.dumps({'root':str(ROOT),'started':time.time(),'processes':active},indent=2),encoding='utf-8')
    except Exception:
        for p in reversed(handles):
            if p.poll() is None:p.terminate()
        raise
    print('Aplicación unificada disponible: '+URL+'\nAccesos privados: .runtime/v2/accesos-locales.txt',flush=True)
    if open_browser:webbrowser.open(URL)
    return handles
def stop():
    if not REG.exists():print('No hay procesos v2 registrados.');return
    record=json.loads(REG.read_text(encoding='utf-8'))
    if Path(record['root']).resolve()!=ROOT:raise RuntimeError('Registro ajeno al proyecto.')
    for item in reversed(record['processes']):
        pid=item['pid']
        try:
            if os.name=='nt':
                from ctypes import wintypes
                k=ctypes.WinDLL('kernel32',use_last_error=True);k.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD];k.OpenProcess.restype=wintypes.HANDLE;k.CloseHandle.argtypes=[wintypes.HANDLE]
                h=k.OpenProcess(0x1000,False,pid)
                if not h:continue
                size=wintypes.DWORD(32768);buf=ctypes.create_unicode_buffer(size.value)
                k.QueryFullProcessImageNameW.argtypes=[wintypes.HANDLE,wintypes.DWORD,wintypes.LPWSTR,ctypes.POINTER(wintypes.DWORD)]
                ok=k.QueryFullProcessImageNameW(h,0,buf,ctypes.byref(size));k.CloseHandle(h)
                if not ok or Path(buf.value).resolve()!=Path(item['exe']).resolve():continue
            os.kill(pid,signal.SIGTERM)
        except OSError:pass
    REG.unlink(missing_ok=True);print('Versión 2 detenida. Los datos se conservan.')
def main():
    p=argparse.ArgumentParser();p.add_argument('action',choices=['preparar','serve','stop','status']);p.add_argument('--open',action='store_true');a=p.parse_args()
    if a.action=='preparar':prepare();print('Preparado. Credenciales guardadas únicamente en .runtime/v2/.')
    elif a.action=='stop':stop()
    elif a.action=='status':print('Aplicación disponible: '+str(ready(URL+'api/health')))
    else:
        handles=start(a.open)
        if not handles:return
        print('Mantén esta ventana abierta. Ctrl+C detiene la versión 2.',flush=True)
        try:
            while REG.exists():
                failed=[p for p in handles if p.poll() is not None]
                if failed:raise RuntimeError('Un servicio terminó. Revisa logs/v2/.')
                time.sleep(2)
        finally:stop()
if __name__=='__main__':
    try:main()
    except KeyboardInterrupt:pass
    except Exception as e:print(str(e),file=sys.stderr);sys.exit(1)
