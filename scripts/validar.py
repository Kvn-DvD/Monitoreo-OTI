"""Comprueba la integración real local; opcionalmente ensaya CPU y correo."""
from pathlib import Path
import argparse,base64,json,time,urllib.parse,urllib.request

ROOT=Path(__file__).resolve().parents[1];RESULTS=[]
def get(url,data=None,auth=False):
    headers={}
    if auth:
        a=json.loads((ROOT/'.runtime/admin.json').read_text(encoding='utf-8'))
        headers['Authorization']='Basic '+base64.b64encode((a['user']+':'+a['password']).encode()).decode()
    if data is not None:headers['Content-Type']='application/json';data=json.dumps(data).encode()
    with urllib.request.urlopen(urllib.request.Request(url,data=data,headers=headers),timeout=20) as r:return json.load(r)
def query(expr):
    v=get('http://127.0.0.1:9090/api/v1/query?'+urllib.parse.urlencode({'query':expr}))
    assert v['status']=='success',v
    return v['data']['result']
def check(name,condition):
    assert condition,name
    RESULTS.append({'prueba':name,'resultado':'correcto'});print('OK: '+name,flush=True)
def until(predicate,timeout=90):
    end=time.monotonic()+timeout
    while time.monotonic()<end:
        value=predicate()
        if value:return value
        time.sleep(2)
    raise AssertionError('Se agotó la espera de una comprobación de integración')
def scenario(name):return get('http://127.0.0.1:8765/api/scenario',{'scenario':name})

def main(full=False):
    check('Simulador responde en modo demo',get('http://127.0.0.1:8765/health').get('mode')=='demo')
    check('Grafana y su configuración interna responden',get('http://127.0.0.1:3000/api/health').get('database')=='ok')
    until(lambda:len(query('oti_device_reachable{mode="demo"}'))==8,30)
    check('Ocho equipos demo llegan a Prometheus a través de Telegraf',len(query('oti_device_reachable{mode="demo"}'))==8)
    check('Prometheus alcanza al colector',query('up{job="oti-telegraf-demo"}')[0]['value'][1]=='1')
    check('No hay métricas marcadas como reales',not query('oti_device_reachable{mode="real"}'))
    dashboards=get('http://127.0.0.1:3000/api/search?type=dash-db',auth=True)
    check('Seis dashboards provisionados',len([d for d in dashboards if d['uid'].startswith('oti-')])==6)
    for p in sorted((ROOT/'grafana/dashboards').glob('*.json')):
        d=json.loads(p.read_text(encoding='utf-8'))
        actual=get('http://127.0.0.1:3000/api/dashboards/uid/'+d['uid'],auth=True)['dashboard']
        check('Dashboard disponible: '+d['uid'],actual['title']==d['title'])
        for panel in d['panels']:
            for t in panel.get('targets',[]):
                query(t['expr'].replace('$facultad','.*').replace('$equipo','core-demo-01'))
    check('Consultas PromQL de todos los paneles válidas',True)
    rules=get('http://127.0.0.1:3000/api/v1/provisioning/alert-rules',auth=True)
    check('Seis reglas de alerta cargadas',len([r for r in rules if r['uid'].startswith('oti-')])==6)
    # Ejecutar una consulta a través de Grafana comprueba también su conexión a Prometheus.
    v=get('http://127.0.0.1:3000/api/ds/query',{'from':'now-5m','to':'now','queries':[{'refId':'A','datasource':{'type':'prometheus','uid':'oti-prometheus'},'expr':'count(oti_device_reachable{mode="demo"})','instant':True,'range':False,'format':'table','intervalMs':5000,'maxDataPoints':1000}]},True)
    check('Grafana consulta a Prometheus',bool(v.get('results',{}).get('A',{}).get('frames')) and not v['results']['A'].get('error'))
    if full:
        scenario('normal');time.sleep(6)
        before=time.time();scenario('cpu')
        until(lambda:any(float(x['value'][1])>80 for x in query('oti_device_cpu_percent{device_id="sw-demo-01",mode="demo"}')),30)
        check('CPU simulada atraviesa Telegraf y Prometheus',True)
        msgs=until(lambda:[m for m in get('http://127.0.0.1:8765/api/inbox') if m['received_at']>=before and 'CPU' in m['subject'].upper()],120)
        check('Grafana entrega un correo en el SMTP local',bool(msgs) and all('example.test' in m['to'] for m in msgs))
        scenario('normal')
        until(lambda:all(float(x['value'][1])<80 for x in query('oti_device_cpu_percent{device_id="sw-demo-01",mode="demo"}')),30)
        check('Recuperación a valores normales',True)
        before=time.time();scenario('temperatura')
        until(lambda:any(float(x['value'][1])>70 for x in query('oti_device_temperature_celsius{device_id="core-demo-01"}')),30)
        msgs=until(lambda:[m for m in get('http://127.0.0.1:8765/api/inbox') if m['received_at']>=before and 'TEMPERATURA' in m['subject'].upper()],120)
        check('Temperatura elevada produce correo local con mensaje claro',bool(msgs) and all('[DEMO OTI]' in m['subject'] for m in msgs))
        scenario('normal')
        scenario('puerto')
        until(lambda:query('oti_interface_oper_status{device_id="sw-demo-01",interface="Gi1/0/32"}')[0]['value'][1]=='0',30)
        check('Puerto habilitado sin enlace se distingue de puerto activo',query('oti_interface_admin_status{device_id="sw-demo-01",interface="Gi1/0/32"}')[0]['value'][1]=='1')
        scenario('sin_respuesta')
        until(lambda:query('oti_device_reachable{device_id="sw-demo-01"}')[0]['value'][1]=='0',30)
        until(lambda:not query('oti_device_temperature_celsius{device_id="sw-demo-01"}'),45)
        check('Equipo inaccesible no fabrica temperatura cero',True)
        scenario('normal')
        until(lambda:query('oti_device_reachable{device_id="sw-demo-01"}')[0]['value'][1]=='1',30)
    result={'fecha_utc':time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()),'alcance':'Solo integración local con métricas simuladas; sin conexión ni pruebas en dispositivos reales.','pruebas':RESULTS}
    (ROOT/'evidencias').mkdir(exist_ok=True);(ROOT/'evidencias/verificacion-local.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8');print('Verificación guardada en evidencias/verificacion-local.json',flush=True)

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--escenarios',action='store_true');a=p.parse_args()
    try:main(a.escenarios)
    finally:
        if a.escenarios:
            try:scenario('normal')
            except Exception:pass
