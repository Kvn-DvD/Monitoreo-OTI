"""Prueba del recorrido real de la demo, sin acceso a equipos institucionales."""
from pathlib import Path
import argparse,datetime,json,time,sys,httpx
ROOT=Path(__file__).resolve().parents[1]
def main():
    parser=argparse.ArgumentParser();parser.add_argument('--base-url');parser.add_argument('--require-docker',action='store_true');parser.add_argument('--credentials',type=Path);parser.add_argument('--output',type=Path);args=parser.parse_args()
    from deployment_config import DEFAULTS,read_env
    origin=args.base_url or read_env(ROOT/'.runtime/v2/docker.env').get('OTI_PUBLIC_ORIGIN',DEFAULTS['OTI_PUBLIC_ORIGIN'])
    credential=json.loads((args.credentials or ROOT/'.runtime/v2/bootstrap.json').read_text(encoding='utf-8'))['users'][0]
    evidence={'mode':'demo','date_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'checks':[]}
    with httpx.Client(base_url=origin,timeout=20) as c:
        assert c.get('/api/overview').status_code==401
        assert c.get('/grafana/api/health').status_code==401
        evidence['checks'].append('API y gráficos rechazan consultas sin sesión')
        result=c.post('/api/auth/login',json={'username':credential['username'],'password':credential['password']});result.raise_for_status()
        c.headers['X-CSRF-Token']=result.json()['csrf']
        runtime=c.get('/api/deployment');runtime.raise_for_status();evidence['deployment']=runtime.json()
        if args.require_docker:assert evidence['deployment']['container'] and evidence['deployment']['platform']=='linux'
        notify=c.get('/api/notifications/status');notify.raise_for_status()
        assert notify.json()['mode']=='local','La comprobación automática exige modo local; no envía mensajes externos.'
        initial=c.get('/api/overview').json();assert len(initial['devices'])==8 and initial['source_healthy']
        assert all(d['status']=='Disponible' for d in initial['devices'])
        evidence['checks'].append('Ocho equipos simulados con lecturas vigentes desde Prometheus')
        # Grafana ejecuta una consulta real a Prometheus, con el usuario del portal.
        q={'queries':[{'refId':'A','datasource':{'uid':'oti-prometheus','type':'prometheus'},'expr':'oti_device_cpu_percent{mode="demo"}','instant':True,'range':False,'format':'time_series','intervalMs':5000,'maxDataPoints':100}],'from':str(int((time.time()-120)*1000)),'to':str(int(time.time()*1000))}
        graph=c.post('/grafana/api/ds/query',json=q);graph.raise_for_status();frames=graph.json()['results']['A']['frames'];assert frames and any(f['data']['values'] for f in frames)
        evidence['checks'].append('Consulta de Grafana a Prometheus a través de la sesión del portal')
        baseline={m['id'] for m in c.get('/api/mail').json()['messages']}
        try:
            c.post('/api/demo',json={'scenario':'cpu'}).raise_for_status()
            print('Escenario CPU aplicado. Esperando evaluación de Grafana y correo local…',flush=True)
            until=time.monotonic()+140;found_alert=None;found_mail=None
            while time.monotonic()<until:
                alerts=c.get('/api/alerts').json()['alerts']
                found_alert=next((a for a in alerts if 'CPU' in a['labels'].get('alertname','')),None)
                messages=c.get('/api/mail').json()['messages']
                found_mail=next((m for m in messages if m['id'] not in baseline and 'CPU' in m['body']+m['subject'] and 'Atención' in m['subject']),None)
                if found_alert and found_mail:break
                time.sleep(3)
            assert found_alert,'No se observó la alerta de CPU en el tiempo previsto.'
            assert found_mail,'No se observó el correo de CPU en el buzón local.'
            evidence['checks'].append('CPU elevada generó una alerta real en Grafana y un correo capturado por SMTP local')
            evidence['alert']={'title':found_alert['labels']['alertname'],'device_id':found_alert['labels'].get('device_id'),'starts_at':found_alert['starts_at']}
            evidence['mail']={'subject':found_mail['subject'],'received_at':found_mail['received_at'],'external_delivery':False}
            c.post('/api/alerts/'+found_alert['id']+'/acknowledge',json={}).raise_for_status()
            assert next(a for a in c.get('/api/alerts').json()['alerts'] if a['id']==found_alert['id'])['acknowledgement']
            evidence['checks'].append('Seguimiento de alerta registrado sin resolver la condición')
            c.post('/api/demo',json={'scenario':'puerto'}).raise_for_status()
            until=time.monotonic()+30
            while time.monotonic()<until:
                d=c.get('/api/devices/sw-demo-01').json()
                port=next(p for p in d['ports'] if p['name']=='Gi1/0/32')
                if port['admin']==1 and port['oper']==0:break
                time.sleep(3)
            assert port['admin']==1 and port['oper']==0 and d['device']['status']=='Atención'
            evidence['checks'].append('Puerto habilitado sin enlace identificado en la vista de detalle')
            c.post('/api/demo',json={'scenario':'sin_respuesta'}).raise_for_status()
            until=time.monotonic()+30
            while time.monotonic()<until:
                d=c.get('/api/devices/sw-demo-01').json()
                if d['device']['status']=='Sin respuesta':break
                time.sleep(3)
            assert d['device']['status']=='Sin respuesta' and d['device']['cpu_percent'] is None and all(p['oper'] is None for p in d['ports'])
            evidence['checks'].append('Pérdida de comunicación oculta lecturas actuales y no afirma una causa eléctrica')
        finally:c.post('/api/demo',json={'scenario':'normal'}).raise_for_status()
        until=time.monotonic()+40
        while time.monotonic()<until:
            normal=c.get('/api/overview').json()
            if all(d['status']=='Disponible' for d in normal['devices']):break
            time.sleep(3)
        assert all(d['status']=='Disponible' for d in normal['devices'])
        evidence['checks'].append('Escenario normal restaurado y ocho equipos disponibles')
        c.post('/api/auth/logout',json={}).raise_for_status()
    dest=args.output or ROOT/'evidencias/v2-recorrido.json';dest.parent.mkdir(exist_ok=True)
    dest.write_text(json.dumps(evidence,ensure_ascii=False,indent=2),encoding='utf-8')
    print('Recorrido completo verificado:',len(evidence['checks']),'comprobaciones. Evidencia en evidencias/v2-recorrido.json',flush=True)
if __name__=='__main__':main()
