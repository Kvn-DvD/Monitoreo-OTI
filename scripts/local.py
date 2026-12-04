"""Inicia y detiene únicamente los procesos de este prototipo local."""
from pathlib import Path
import argparse,base64,json,os,secrets,signal,socket,subprocess,sys,time,urllib.request,webbrowser

ROOT=Path(__file__).resolve().parents[1];RUNTIME=ROOT/'.runtime';LOGS=ROOT/'logs'
URL='http://127.0.0.1:3000/d/oti-campus/ciudad-universitaria?orgId=1&from=now-15m&to=now&refresh=5s&kiosk'
URL_DEMO='http://127.0.0.1:8765/'

def health(url):
    try:
        with urllib.request.urlopen(url,timeout=2) as r:return r.status==200
    except Exception:return False

def wait_ready(url,seconds=90,process=None):
    end=time.monotonic()+seconds
    while time.monotonic()<end:
        if health(url):return
        if process is not None and process.poll() is not None:raise RuntimeError('El servicio terminó antes de iniciar: '+url+'; revisar logs/')
        time.sleep(1)
    raise RuntimeError('El servicio no respondió: '+url+'; revisar logs/')

def load_components():
    p=ROOT/'docs/componentes.json'
    if not p.exists():raise RuntimeError('Primero ejecutar scripts/descargar_componentes.py')
    return {c['name']:ROOT/c['executable'] for c in json.loads(p.read_text(encoding='utf-8'))}

def run_hidden(args,env=None):
    LOGS.mkdir(exist_ok=True)
    name=Path(args[0]).stem
    if name.startswith('python') and len(args)>1:name=Path(args[1]).stem
    flags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0
    return subprocess.Popen([str(x) for x in args],cwd=ROOT,env=env,stdin=subprocess.DEVNULL,stdout=(LOGS/f'{name}.out.log').open('ab'),stderr=(LOGS/f'{name}.err.log').open('ab'),creationflags=flags,start_new_session=(os.name!='nt'))

def grafana_ini():
    for d in ['data/grafana','data/prometheus','data/demo','logs']:(ROOT/d).mkdir(parents=True,exist_ok=True)
    path=RUNTIME/'grafana.ini'
    path.write_text(f'''[paths]
data = {(ROOT/'data/grafana').as_posix()}
logs = {(ROOT/'logs').as_posix()}
plugins = {(ROOT/'.runtime/grafana-plugins').as_posix()}
provisioning = {(ROOT/'config/grafana/provisioning').as_posix()}
[server]
http_addr = 127.0.0.1
http_port = 3000
root_url = http://127.0.0.1:3000/
[analytics]
reporting_enabled = false
check_for_updates = false
check_for_plugin_updates = false
[plugins]
preinstall_disabled = true
[users]
allow_sign_up = false
default_theme = light
default_language = es-ES
home_page = /d/oti-campus/ciudad-universitaria
[auth.anonymous]
enabled = true
org_role = Viewer
[auth]
disable_login_form = false
[dashboards]
default_home_dashboard_path = {(ROOT/'grafana/dashboards/01-campus.json').as_posix()}
min_refresh_interval = 5s
[smtp]
enabled = true
host = 127.0.0.1:1025
from_address = grafana-demo@example.test
from_name = OTI · DEMOSTRACIÓN LOCAL
startTLS_policy = NoStartTLS
[unified_alerting]
enabled = true
min_interval = 10s
[log]
mode = console
level = info
''',encoding='utf-8')
    return path

def start(open_browser=False):
    if all(health(u) for u in ['http://127.0.0.1:8765/health','http://127.0.0.1:9273/metrics','http://127.0.0.1:9090/-/ready','http://127.0.0.1:3000/api/health']):
        print('El prototipo ya está iniciado.');
        if open_browser:webbrowser.open(URL)
        return
    for port in (3000,9090,9273,8765,1025):
        with socket.socket() as s:
            try:s.bind(('127.0.0.1',port))
            except OSError:raise RuntimeError(f'El puerto {port} está ocupado. No se detuvo ningún proceso ajeno.')
    components=load_components();RUNTIME.mkdir(exist_ok=True);pids=[]
    admin_path=RUNTIME/'admin.json'
    if not admin_path.exists():admin_path.write_text(json.dumps({'user':'oti-dev','password':secrets.token_urlsafe(24)}),encoding='utf-8')
    admin=json.loads(admin_path.read_text(encoding='utf-8'))
    try:
        p=run_hidden([sys.executable,ROOT/'demo/simulador.py']);pids.append({'name':'simulador','pid':p.pid});wait_ready('http://127.0.0.1:8765/health',15)
        env=os.environ.copy();env['OTI_DEMO_URL']='http://127.0.0.1:8765/lecturas';env['OTI_METRICS_LISTEN']='127.0.0.1:9273'
        p=run_hidden([components['telegraf'],'--config',ROOT/'config/telegraf/demo.conf'],env);pids.append({'name':'telegraf','pid':p.pid});wait_ready('http://127.0.0.1:9273/metrics',25)
        p=run_hidden([components['prometheus'],'--config.file='+str(ROOT/'config/prometheus/prometheus.yml'),'--storage.tsdb.path='+str(ROOT/'data/prometheus'),'--storage.tsdb.retention.time=7d','--web.listen-address=127.0.0.1:9090']);pids.append({'name':'prometheus','pid':p.pid});wait_ready('http://127.0.0.1:9090/-/ready',25)
        env=os.environ.copy();env['GF_SECURITY_ADMIN_USER']=admin['user'];env['GF_SECURITY_ADMIN_PASSWORD']=admin['password'];env['OTI_DASHBOARDS_DIR']=(ROOT/'grafana/dashboards').as_posix();env['OTI_PROMETHEUS_URL']='http://127.0.0.1:9090'
        exe=components['grafana'];home=exe.parent.parent
        p=run_hidden([exe,'server','--homepath',home,'--config',grafana_ini()],env);pids.append({'name':'grafana','pid':p.pid});wait_ready('http://127.0.0.1:3000/api/health',240,p)
        (RUNTIME/'processes.json').write_text(json.dumps({'root':str(ROOT),'started_at':time.time(),'processes':pids},indent=2),encoding='utf-8')
    except Exception:
        for item in reversed(pids):
            try:os.kill(item['pid'],signal.SIGTERM)
            except OSError:pass
        raise
    print('Listo. Grafana: '+URL+'\nEscenarios y buzón: '+URL_DEMO)
    if open_browser:webbrowser.open(URL)

def stop():
    p=RUNTIME/'processes.json'
    if not p.exists():print('No hay procesos registrados de este proyecto.');return
    # Verificar identidad del proceso por ruta antes de usar un PID que pudo reutilizarse.
    data=json.loads(p.read_text(encoding='utf-8'))
    if Path(data['root']).resolve()!=ROOT.resolve():raise RuntimeError('El registro no pertenece a este proyecto.')
    for item in reversed(data['processes']):
        pid=item['pid']
        try:
            if os.name=='nt':
                import ctypes
                from ctypes import wintypes
                kernel=ctypes.WinDLL('kernel32',use_last_error=True)
                kernel.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD];kernel.OpenProcess.restype=wintypes.HANDLE
                h=kernel.OpenProcess(0x1000,False,pid)
                if not h:continue
                size=wintypes.DWORD(32768);buf=ctypes.create_unicode_buffer(size.value)
                kernel.QueryFullProcessImageNameW.argtypes=[wintypes.HANDLE,wintypes.DWORD,wintypes.LPWSTR,ctypes.POINTER(wintypes.DWORD)]
                ok=kernel.QueryFullProcessImageNameW(h,0,buf,ctypes.byref(size));kernel.CloseHandle.argtypes=[wintypes.HANDLE];kernel.CloseHandle(h)
                if not ok:continue
                exe=Path(buf.value).resolve()
                expected=(Path(sys.executable).resolve() if item['name']=='simulador' else load_components()[item['name']].resolve())
                if exe!=expected:print('PID reutilizado; omitido:',item['name']);continue
            os.kill(pid,signal.SIGTERM)
        except OSError:pass
    p.unlink(missing_ok=True);print('Prototipo detenido. Se conservan datos y configuraciones.')

def status():
    for n,u in [('simulador','http://127.0.0.1:8765/health'),('telegraf','http://127.0.0.1:9273/metrics'),('prometheus','http://127.0.0.1:9090/-/ready'),('grafana','http://127.0.0.1:3000/api/health')]:print(n+': '+('disponible' if health(u) else 'detenido'))

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('action',choices=['start','serve','stop','status']);p.add_argument('--open',action='store_true');a=p.parse_args()
    try:
        if a.action in ('start','serve'):
            start(a.open)
            if a.action=='serve':
                print('Supervisor local activo. Ctrl+C detiene los componentes.',flush=True)
                registry=RUNTIME/'processes.json'
                own_started=json.loads(registry.read_text(encoding='utf-8'))['started_at']
                try:
                    while registry.exists():
                        if json.loads(registry.read_text(encoding='utf-8'))['started_at']!=own_started:break
                        time.sleep(2)
                except KeyboardInterrupt:
                    if registry.exists() and json.loads(registry.read_text(encoding='utf-8'))['started_at']==own_started:stop()
        elif a.action=='stop':stop()
        else:status()
    except Exception as e:print(str(e),file=sys.stderr);sys.exit(1)
