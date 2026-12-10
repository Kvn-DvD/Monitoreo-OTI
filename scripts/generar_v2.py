"""Gráficos sin navegación duplicada y servicios de la aplicación unificada."""
from pathlib import Path
import json,shutil
from construir_paneles import panel,target,DS
ROOT=Path(__file__).resolve().parents[1]
def save(rel,value):
    p=ROOT/rel;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')
def build():
    sel='faculty=~"$facultad"'
    chosen='device_id=~"$equipo"'
    specs=[
        (2,'CPU de switches',f'oti_device_cpu_percent{{{sel},role!="AP"}}','percent'),
        (3,'Temperatura de switches',f'oti_device_temperature_celsius{{{sel}}}','celsius'),
        (4,'Tráfico del equipo',f'sum(rate(oti_interface_rx_bytes_total{{{chosen}}}[1m])) * 8','bps'),
        (5,'CPU',f'oti_device_cpu_percent{{{chosen}}}','percent'),
        (6,'Temperatura',f'oti_device_temperature_celsius{{{chosen}}}','celsius'),
        (7,'Estado de puertos',f'oti_interface_oper_status{{{chosen}}}','short'),
    ]
    panels=[]
    for i,(pid,title,expr,unit) in enumerate(specs):
        p=panel(pid,'','timeseries',0,i*8,24,8,expr,unit)
        p['description']=title+' · métricas de equipos registrados'
        p['fieldConfig']['defaults']['decimals']=1 if unit in ('percent','celsius') else 0
        p['fieldConfig']['defaults']['min']=0
        p['options']['legend'].update(calcs=[],showLegend=pid in (2,3,4),displayMode='list')
        p['options']['tooltip']['mode']='single'
        p['fieldConfig']['defaults']['custom'].update(axisColorMode='text',axisLabel='',axisGridShow=True,fillOpacity=8,lineWidth=2)
        p['fieldConfig']['defaults']['color']={'mode':'palette-classic'}
        if pid in (5,6,7):
            p['fieldConfig']['defaults']['color']={'mode':'fixed','fixedColor':'#1c9a82'}
        if pid==4:
            p['targets'][0]['legendFormat']='Recepción'
            p['targets'].append(target(f'sum(rate(oti_interface_tx_bytes_total{{{chosen}}}[1m])) * 8',ref='B',legend='Transmisión'))
        panels.append(p)
    variables=[{'name':n,'type':'custom','hide':2,'query':'.*','current':{'text':'Todos','value':'.*'},'options':[{'text':'Todos','value':'.*','selected':True}],'includeAll':False,'multi':False} for n in ('facultad','equipo')]
    save('grafana/v2/metricas.json',{'uid':'oti-v2-metricas','title':'Métricas integradas OTI','schemaVersion':41,'version':1,'editable':False,'tags':['oti','v2'],'timezone':'browser','refresh':'10s','time':{'from':'now-15m','to':'now'},'panels':panels,'templating':{'list':variables},'links':[]})
    base='config/v2/grafana/provisioning/'
    save(base+'datasources/prometheus.yaml',{'apiVersion':1,'datasources':[{'name':'Prometheus · OTI','uid':'oti-prometheus','type':'prometheus','access':'proxy','url':'${OTI_PROMETHEUS_URL}','isDefault':True,'editable':False,'jsonData':{'httpMethod':'POST','timeInterval':'5s'}}]})
    save(base+'dashboards/oti.yaml',{'apiVersion':1,'providers':[{'name':'oti-v2','orgId':1,'folder':'OTI · Gráficos integrados','type':'file','disableDeletion':True,'allowUiUpdates':False,'updateIntervalSeconds':10,'options':{'path':'${OTI_DASHBOARDS_DIR}'}}]})
    dest=ROOT/base/'alerting/oti.yaml';dest.parent.mkdir(parents=True,exist_ok=True)
    alerts=json.loads((ROOT/'config/grafana/provisioning/alerting/oti.yaml').read_text(encoding='utf-8'))
    categories={'oti-cpu-demo':'cpu','oti-temp-demo':'temperature','oti-down-demo':'unreachable','oti-stale-demo':'unreachable','oti-colector-demo':'collection','oti-fuente-demo':'collection','oti-interface-down':'link_down','oti-interface-missing':'interface_missing'}
    for group in alerts['groups']:
        group['name']='OTI · Alertas operativas'
        group['rules']=[rule for rule in group['rules'] if rule['uid'] not in ('oti-stale-demo','oti-fuente-demo')]
        for rule in group['rules']:rule['labels']['oti_event']=categories.get(rule['uid'],'collection')
        for rule in group['rules']:
            rule['title']=rule['title'].replace(' · DEMO','')
            rule['labels']['mode']='real'
            for entry in rule.get('data',[]):
                model=entry.get('model',{})
                if 'expr' in model:
                    model['expr']=model['expr'].replace('mode="demo",','').replace(',mode="demo"','').replace('mode="demo"','').replace('oti-telegraf-demo','oti-telegraf')
            for key in ('summary','description'):
                if key in rule.get('annotations',{}):
                    rule['annotations'][key]=rule['annotations'][key].replace(' · DEMOSTRACIÓN','').replace('Mensaje de prueba generado por métricas simuladas. No representa una incidencia real de la universidad.','Revisa las lecturas recientes del equipo y confirma el estado por un segundo canal.')
    alerts['deleteContactPoints']=[{'orgId':1,'uid':'oti-local-email'}]
    alerts['contactPoints']=[{'orgId':1,'name':'Notificaciones OTI','receivers':[{'uid':'oti-portal-notifications','type':'webhook','settings':{'url':'${OTI_NOTIFICATION_URL}','httpMethod':'POST','authorization_scheme':'Bearer','authorization_credentials':'${OTI_FEED_TOKEN}','maxAlerts':'100'},'disableResolveMessage':False}]}]
    for policy in alerts['policies']:policy['receiver']='Notificaciones OTI'
    save(base+'alerting/oti.yaml',alerts)
    p=ROOT/'config/v2/telegraf.conf';p.parent.mkdir(parents=True,exist_ok=True)
    if not p.exists():raise RuntimeError('Falta la configuración base de Telegraf.')
    base_prom=(ROOT/'config/prometheus/prometheus.yml').read_text(encoding='utf-8')
    (ROOT/'config/v2/prometheus-local.yml').write_text(base_prom,encoding='utf-8')
    docker_prom=base_prom.replace('127.0.0.1:9273','telegraf:9273').replace('127.0.0.1:9090','prometheus:9090')
    (ROOT/'config/v2/prometheus-docker.yml').write_text(docker_prom,encoding='utf-8')
    # Perfil HA: Prometheus raspa los dos colectores y cada uno recibe su shard.
    (ROOT/'config/v2/prometheus-ha.yml').write_text(docker_prom.replace("- targets: ['telegraf:9273']","- targets: ['telegraf:9273', 'telegraf-2:9274']"),encoding='utf-8')
    print('Gráficos integrados y configuración v2 preparados.')
if __name__=='__main__':build()
