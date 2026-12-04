"""Paneles Grafana propios del prototipo, sin plugins externos."""
from pathlib import Path
import json

ROOT=Path(__file__).resolve().parents[1]
DS={'type':'prometheus','uid':'oti-prometheus'}
BLUE='#2563EB';GREEN='#16A34A';AMBER='#D97706';RED='#DC2626';TEAL='#0F766E'
SEL='mode="demo",faculty=~"$facultad"'
NAV=[('Inicio','oti-campus','ciudad-universitaria'),('Switches','oti-switches','switches'),('Puntos Wi-Fi','oti-aps','puntos-wifi'),('Detalle de equipo','oti-equipo','equipo'),('Alertas','oti-alertas','alertas'),('Arquitectura','oti-arquitectura','arquitectura')]

def save(path,value):
    p=ROOT/path;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')

def target(expr,ref='A',instant=False,legend='{{device}}'):
    return dict(datasource=DS,editorMode='code',expr=expr,refId=ref,instant=instant,range=not instant,legendFormat=legend,format='table' if instant else 'time_series')

def panel(pid,title,typ,x,y,w,h,expr=None,unit='short',color=BLUE):
    p=dict(id=pid,title=title,type=typ,gridPos=dict(x=x,y=y,w=w,h=h),datasource=DS,
           fieldConfig={'defaults':{'unit':unit,'decimals':0,'color':{'mode':'fixed','fixedColor':color},'noValue':'Sin datos','thresholds':{'mode':'absolute','steps':[{'color':'green','value':None},{'color':'orange','value':80},{'color':'red','value':90}]}},'overrides':[]},options={})
    if expr is not None:p['targets']=[target(expr,instant=typ in ('stat','gauge','bargauge','table'))]
    if typ=='stat':p['options']={'reduceOptions':{'calcs':['lastNotNull'],'fields':'','values':False},'orientation':'auto','textMode':'auto','colorMode':'value','graphMode':'none','justifyMode':'auto','wideLayout':True}
    if typ=='timeseries':
        p['fieldConfig']['defaults']['color']={'mode':'palette-classic'}
        p['fieldConfig']['defaults']['custom']={'drawStyle':'line','lineInterpolation':'smooth','lineWidth':2,'fillOpacity':12,'showPoints':'never','spanNulls':False,'axisBorderShow':False}
        p['options']={'legend':{'displayMode':'list','placement':'bottom','showLegend':True},'tooltip':{'mode':'multi','sort':'desc'}}
    if typ=='gauge':p['options']={'reduceOptions':{'calcs':['lastNotNull'],'fields':'','values':False},'showThresholdLabels':False,'showThresholdMarkers':True};p['fieldConfig']['defaults']['color']={'mode':'thresholds'}
    return p

def text(pid,title,body,x,y,w,h):
    return dict(id=pid,title=title,type='text',gridPos=dict(x=x,y=y,w=w,h=h),options={'mode':'markdown','content':body})

def header(title,subtitle):
    nav=' · '.join(f'[{name}](/d/{uid}/{slug}?refresh=5s&kiosk)' for name,uid,slug in NAV)
    return text(1,'',f'## {title}\n**UNSM · Oficina de Tecnologías de la Información**  /  Ciudad Universitaria\n\n{subtitle}\n\n🟠 **DEMOSTRACIÓN LOCAL · Todas las métricas y ubicaciones de los ocho equipos son simuladas.**\n\n{nav}',0,0,24,7)

def variables(equipo=False):
    a=[dict(name='facultad',label='Facultad / zona demo',type='query',datasource=DS,definition='label_values(oti_device_reachable{mode="demo"}, faculty)',query={'query':'label_values(oti_device_reachable{mode="demo"}, faculty)','refId':'PrometheusVariableQueryEditor-VariableQuery'},refresh=1,sort=1,multi=True,includeAll=True,allValue='.*',current={'text':'Todas','value':'$__all'},options=[])]
    if equipo:a.append(dict(name='equipo',label='Equipo de demostración',type='query',datasource=DS,definition='label_values(oti_device_reachable{mode="demo",faculty=~"$facultad"}, device_id)',query={'query':'label_values(oti_device_reachable{mode="demo",faculty=~"$facultad"}, device_id)','refId':'PrometheusVariableQueryEditor-VariableQuery'},refresh=1,sort=1,multi=False,includeAll=False,current={'text':'core-demo-01','value':'core-demo-01'},options=[]))
    return {'list':a}

def dashboard(uid,title,panels,equipo=False):
    for p in panels:
        if p['id']!=1:p['gridPos']['y']+=2
    links=[dict(title=t,type='link',url=f'/d/{u}/{slug}?orgId=1&refresh=5s&kiosk',targetBlank=False,includeVars=False,keepTime=True,icon='dashboard') for t,u,slug in NAV]
    links.append(dict(title='Probar escenarios y correo',type='link',url='http://127.0.0.1:8765/',targetBlank=True,icon='external link'))
    return dict(uid=uid,title=title,description='Versión de desarrollo OTI/UNSM. Métricas simuladas; no representa el estado real de la universidad.',tags=['OTI','DEMO','Ciudad Universitaria'],timezone='browser',schemaVersion=39,version=1,editable=True,graphTooltip=1,refresh='5s',time={'from':'now-15m','to':'now'},timepicker={'refresh_intervals':['5s','10s','30s','1m']},templating=variables(equipo),annotations={'list':[]},links=links,panels=panels)

def device_table(pid,title,x,y,w,h,selector=SEL):
    p=panel(pid,title,'table',x,y,w,h,f'oti_device_reachable{{{selector}}}')
    p['options']={'showHeader':True,'cellHeight':'md','footer':{'show':False}}
    p['fieldConfig']['defaults'].update(custom={'align':'auto','cellOptions':{'type':'auto'},'inspect':False},color={'mode':'thresholds'},mappings=[{'type':'value','options':{'0':{'text':'Sin respuesta','color':RED},'1':{'text':'Disponible','color':GREEN}}}])
    p['fieldConfig']['overrides']=[
        {'matcher':{'id':'byName','options':'Estado'},'properties':[{'id':'custom.cellOptions','value':{'type':'color-text'}},{'id':'custom.width','value':145}]},
        {'matcher':{'id':'byName','options':'Equipo'},'properties':[{'id':'custom.width','value':260},{'id':'links','value':[{'title':'Ver detalle','url':'/d/oti-equipo/equipo?var-equipo=${__data.fields.device_id}&kiosk','targetBlank':False}]}]},
        {'matcher':{'id':'byName','options':'device_id'},'properties':[{'id':'custom.hidden','value':True}]}
    ]
    p['transformations']=[{'id':'labelsToFields','options':{'mode':'columns'}},{'id':'renameByRegex','options':{'regex':'^(Value(?: #A)?|oti_device_reachable)$','renamePattern':'Estado'}},{'id':'organize','options':{'excludeByName':{'Time':True,'instance':True,'job':True,'mode':True,'__name__':True},'indexByName':{'device':0,'faculty':1,'role':2,'vendor':3,'Estado':4,'device_id':5},'renameByName':{'device':'Equipo','faculty':'Facultad / zona demo','role':'Tipo','vendor':'Marca'}}}]
    return p

def build():
    save('config/grafana/provisioning/datasources/prometheus.yaml',{'apiVersion':1,'datasources':[{'name':'Prometheus · OTI','uid':'oti-prometheus','type':'prometheus','access':'proxy','url':'${OTI_PROMETHEUS_URL}','isDefault':True,'editable':False,'jsonData':{'httpMethod':'POST','timeInterval':'5s'}}]})
    save('config/grafana/provisioning/dashboards/oti.yaml',{'apiVersion':1,'providers':[{'name':'oti-local','orgId':1,'folder':'OTI · Ciudad Universitaria','folderUid':'oti-campus-folder','type':'file','disableDeletion':True,'updateIntervalSeconds':10,'allowUiUpdates':True,'options':{'path':'${OTI_DASHBOARDS_DIR}','foldersFromFilesStructure':False}}]})
    count=f'count(oti_device_reachable{{{SEL}}})'
    p=[header('Ciudad Universitaria','Una vista clara del estado de los equipos, sus recursos y las incidencias.'),
       panel(2,'Equipos de demostración','stat',0,5,6,4,count),
       panel(3,'Disponibles','stat',6,5,6,4,f'sum(oti_device_reachable{{{SEL}}})',color=GREEN),
       panel(4,'Sin respuesta','stat',12,5,6,4,f'count(oti_device_reachable{{{SEL}}} == 0) or vector(0)',color=RED),
       panel(5,'CPU o temperatura elevada','stat',18,5,6,4,f'count((oti_device_cpu_percent{{{SEL}}}>80) or on(device_id) (oti_device_temperature_celsius{{{SEL}}}>70)) or vector(0)',color=AMBER),
       device_table(6,'Equipos · selecciona un nombre para ver su detalle',0,9,15,10),
       panel(7,'CPU de los equipos (%)','timeseries',15,9,9,10,f'oti_device_cpu_percent{{{SEL}}}','percent'),
       panel(8,'Temperatura de los switches (°C)','timeseries',0,19,12,8,f'oti_device_temperature_celsius{{{SEL}}}','celsius'),
       panel(9,'Puertos activos por switch','bargauge',12,19,12,8,f'oti_device_ports_active{{{SEL},role!="AP"}}'),
       text(10,'Cómo interpretar esta pantalla','**Disponible:** responde en la demostración. **Sin respuesta:** se ha simulado una pérdida de comunicación; la causa eléctrica no se puede determinar con este dato.\n\nLos espacios sin CPU o temperatura significan que no se dispone de esa lectura. Los umbrales del prototipo (CPU > 80 %, temperatura > 70 °C) son ejemplos para validar con la OTI.',0,27,16,5),
       text(11,'Inventario recibido · referencia documental','**24** referencias de gestión de switches, incluidas **2** referencias Core. **67** AP en el listado del controlador Cisco.\n\nEstas cifras no son los ocho equipos ficticios del panel, ni un conteo físico completo de toda la universidad. Ubicaciones, series y modelos pendientes de conciliación.',16,27,8,5)]
    p[8]['fieldConfig']['defaults']['color']={'mode':'fixed','fixedColor':TEAL};p[8]['options']={'displayMode':'gradient','orientation':'horizontal','reduceOptions':{'calcs':['lastNotNull'],'fields':'','values':False},'showUnfilled':True}
    save('grafana/dashboards/01-campus.json',dashboard('oti-campus','Ciudad Universitaria · DEMO',p))

    sel=SEL+',role!="AP"'
    p=[header('Switches · Core y Distribución','Consulta puertos y recursos de los switches de demostración.'),panel(2,'Switches demo','stat',0,5,6,4,f'count(oti_device_reachable{{{sel}}})'),panel(3,'Puertos activos','stat',6,5,6,4,f'sum(oti_device_ports_active{{{sel}}})',color=GREEN),panel(4,'Puertos físicos demo','stat',12,5,6,4,f'sum(oti_device_ports_total{{{sel}}})'),panel(5,'Habilitados sin enlace','stat',18,5,6,4,f'count((oti_interface_admin_status{{{sel}}}==1) and on(device_id,interface) (oti_interface_oper_status{{{sel}}}==0)) or vector(0)',color=AMBER),device_table(6,'Switches de demostración',0,9,24,8,sel),panel(7,'CPU por switch','timeseries',0,17,12,8,f'oti_device_cpu_percent{{{sel}}}','percent'),panel(8,'Temperatura por switch','timeseries',12,17,12,8,f'oti_device_temperature_celsius{{{sel}}}','celsius'),text(9,'Puertos y alcance','Un puerto **activo** tiene enlace. Un puerto **habilitado sin enlace** puede estar desconectado o reservado; solo se debe alertar si la OTI indica que debe permanecer conectado.\n\nLas configuraciones reales para Nexus y Catalyst se preparan por separado, según sistema operativo y firmware verificados.',0,25,24,4)]
    save('grafana/dashboards/02-switches.json',dashboard('oti-switches','Switches · DEMO',p))

    sel=SEL+',role="AP"'
    p=[header('Puntos Wi-Fi','Identificación y estado de los AP, independientemente del nombre de la red Wi-Fi.'),panel(2,'AP de demostración','stat',0,5,8,4,f'count(oti_device_reachable{{{sel}}})'),panel(3,'AP disponibles','stat',8,5,8,4,f'sum(oti_device_reachable{{{sel}}})',color=GREEN),panel(4,'Clientes simulados','stat',16,5,8,4,f'sum(oti_device_clients{{{sel}}})',color=TEAL),device_table(5,'AP por zona y marca de demostración',0,9,24,8,sel),panel(6,'Clientes por AP · datos simulados','timeseries',0,17,12,8,f'oti_device_clients{{{sel}}}'),panel(7,'CPU disponible en la demostración','timeseries',12,17,12,8,f'oti_device_cpu_percent{{{sel}}}','percent'),text(8,'Identificación pendiente de campo','Cada AP tendrá un identificador propio. **ALUMNOS** o **ADMINISTRATIVOS** son nombres de redes Wi-Fi y no identifican por sí solos un AP físico.\n\nEn el inventario recibido hay **67 registros del controlador Cisco**. Los otros registros no se suman automáticamente. Se debe confirmar fabricante, modelo, controlador, ambiente y puerto de conexión. Las zonas mostradas aquí son ilustrativas.',0,25,24,5)]
    save('grafana/dashboards/03-aps.json',dashboard('oti-aps','Puntos Wi-Fi · DEMO',p))

    sel='mode="demo",device_id="$equipo"'
    p=[header('Detalle de equipo','Selecciona un equipo para revisar sus recursos y puertos.'),panel(2,'Comunicación','stat',0,5,6,4,f'oti_device_reachable{{{sel}}}',color=GREEN),panel(3,'CPU','gauge',6,5,6,4,f'oti_device_cpu_percent{{{sel}}}','percent'),panel(4,'Temperatura','gauge',12,5,6,4,f'oti_device_temperature_celsius{{{sel}}}','celsius'),panel(5,'Última lectura correcta','stat',18,5,6,4,f'time() - oti_device_last_success_timestamp_seconds{{{sel}}}','s'),panel(6,'CPU en el tiempo','timeseries',0,9,12,7,f'oti_device_cpu_percent{{{sel}}}','percent'),panel(7,'Temperatura en el tiempo','timeseries',12,9,12,7,f'oti_device_temperature_celsius{{{sel}}}','celsius')]
    p[1]['fieldConfig']['defaults'].update(mappings=[{'type':'value','options':{'0':{'text':'Sin respuesta','color':RED},'1':{'text':'Disponible','color':GREEN}}}])
    p[3]['fieldConfig']['defaults']['thresholds']={'mode':'absolute','steps':[{'color':'green','value':None},{'color':'orange','value':60},{'color':'red','value':70}]}
    for q in (p[2],p[3]):q['fieldConfig']['defaults'].update(min=0,max=100)
    ports=panel(8,'Puertos · verde activo / gris sin enlace','bargauge',0,16,24,9,f'oti_interface_oper_status{{{sel}}}')
    ports['targets'][0]['legendFormat']='{{interface}}';ports['options']={'displayMode':'basic','orientation':'vertical','reduceOptions':{'calcs':['lastNotNull'],'fields':'','values':False},'showUnfilled':True}
    ports['fieldConfig']['defaults'].update(min=0,max=1,color={'mode':'thresholds'},thresholds={'mode':'absolute','steps':[{'color':'#CBD5E1','value':None},{'color':GREEN,'value':1}]})
    p += [ports,panel(9,'Tráfico de entrada por puerto','timeseries',0,25,12,8,f'rate(oti_interface_rx_bytes_total{{{sel}}}[1m])*8','bps'),panel(10,'Tráfico de salida por puerto','timeseries',12,25,12,8,f'rate(oti_interface_tx_bytes_total{{{sel}}}[1m])*8','bps'),text(11,'Lecturas no disponibles','Los AP de esta demostración no muestran temperatura ni puertos de switch. **Sin datos** no significa cero ni ausencia de un problema.\n\nLa disponibilidad debe comprobarse junto con la fecha de la última lectura. El indicador `up` de Prometheus acredita acceso al colector, no a cada equipo de red.',0,33,24,4)]
    p[-3]['targets'][0]['legendFormat']='{{interface}}';p[-2]['targets'][0]['legendFormat']='{{interface}}'
    save('grafana/dashboards/04-equipo.json',dashboard('oti-equipo','Detalle de equipo · DEMO',p,True))

    p=[header('Alertas y notificaciones','Reglas de ejemplo para revisar con la OTI antes de usar equipos reales.'),text(2,'Cómo probarlas','1. Abre **[Escenarios y correo local](http://127.0.0.1:8765/)**.\n2. Activa CPU alta, temperatura alta o equipo sin respuesta.\n3. Espera aproximadamente un minuto.\n4. Revisa el buzón local y vuelve a estado normal.\n\n**Los mensajes se reciben únicamente en un buzón de pruebas de este equipo. No se envían a correos institucionales.**',0,5,10,10),dict(id=3,title='Alertas de demostración',type='alertlist',gridPos=dict(x=10,y=5,w=14,h=10),options={'viewMode':'list','groupMode':'default','maxItems':20,'sortOrder':1,'dashboardAlerts':False,'alertName':'','alertInstanceLabelFilter':'{mode="demo"}','stateFilter':{'firing':True,'pending':True,'noData':True,'error':True,'normal':False}}),text(4,'Reglas iniciales · requieren aprobación','| Situación | Criterio del prototipo | Mensaje |\n|---|---|---|\n| CPU elevada | Más de 80 % durante 30 s | Revisar carga del equipo |\n| Temperatura elevada | Más de 70 °C durante 30 s | Verificar lectura y condiciones del equipo |\n| Sin comunicación | No responde durante 30 s | Equipo inaccesible; causa pendiente |\n| Lecturas vencidas | Última lectura supera 30 s | Revisar comunicación y colector |\n\nLos umbrales son de demostración. Una pérdida de comunicación no demuestra un corte eléctrico.',0,15,24,9)]
    save('grafana/dashboards/05-alertas.json',dashboard('oti-alertas','Alertas · DEMO',p))
    p=[header('Arquitectura del prototipo','Una integración local preparada para evolucionar hacia la red de gestión de la universidad.'),text(2,'Recorrido que funciona en esta versión','## Datos simulados → Telegraf → Prometheus → Grafana\n\n**Generador local:** representa ocho equipos ficticios mediante lecturas HTTP.\n\n**Telegraf:** lee los datos y publica las métricas.\n\n**Prometheus:** consulta a Telegraf y guarda el historial.\n\n**Grafana:** muestra los paneles y evalúa las alertas.\n\n**SMTP local:** recibe los correos de prueba; no los retransmite.',0,5,14,12),text(3,'Conexiones reales · siguiente etapa','**Switches:** SNMPv3; Streaming Telemetry solo donde se compruebe soporte.\n\n**AP Cisco:** evaluar la información disponible en el controlador.\n\n**Otros AP:** identificar controlador o acceso individual compatible.\n\nLos ejemplos de configuración real están desactivados. Se necesita validar modelo, firmware, ubicación, acceso y permisos.',14,5,10,12),panel(4,'Prometheus puede consultar a Telegraf','stat',0,17,8,4,'up{job="oti-telegraf-demo"}',color=GREEN),panel(5,'Antigüedad de la demostración','stat',8,17,8,4,'time()-oti_demo_updated_timestamp_seconds{mode="demo"}','s'),panel(6,'Muestras que recibe Prometheus','stat',16,17,8,4,'scrape_samples_scraped{job="oti-telegraf-demo"}'),text(7,'Traslado a Ubuntu','Las configuraciones y los paneles se conservan en archivos. La carpeta `deploy/ubuntu` contiene la propuesta de despliegue de la demostración.\n\nPara la red institucional se deben definir los accesos autorizados, credenciales protegidas, certificados, retención, respaldos y servidor SMTP. La VM necesita continuidad de energía para poder notificar incidencias.',0,21,24,6)]
    save('grafana/dashboards/06-arquitectura.json',dashboard('oti-arquitectura','Arquitectura · DEMO',p))

    rules=[]
    for uid,title,expr,threshold,summary in [
      ('oti-cpu-demo','CPU elevada · DEMO','oti_device_cpu_percent{mode="demo"}',80,'CPU elevada en {{ $labels.device }} · DEMOSTRACIÓN'),
      ('oti-temp-demo','Temperatura elevada · DEMO','oti_device_temperature_celsius{mode="demo"}',70,'Temperatura elevada en {{ $labels.device }} · DEMOSTRACIÓN'),
      ('oti-down-demo','Equipo sin respuesta · DEMO','1-oti_device_reachable{mode="demo"}',.5,'Sin respuesta: {{ $labels.device }} · DEMOSTRACIÓN'),
      ('oti-stale-demo','Lecturas vencidas · DEMO','time()-oti_device_last_success_timestamp_seconds{mode="demo"}',30,'Lecturas vencidas: {{ $labels.device }} · DEMOSTRACIÓN'),
      ('oti-colector-demo','Colector inaccesible · DEMO','1-up{job="oti-telegraf-demo"}',.5,'Prometheus no puede consultar a Telegraf · DEMOSTRACIÓN'),
      ('oti-fuente-demo','Fuente sin métricas · DEMO','absent(oti_demo_updated_timestamp_seconds{mode="demo"})',.5,'No llegan métricas de la fuente de demostración')]:
        model={'refId':'C','type':'threshold','expression':'A','conditions':[{'evaluator':{'type':'gt','params':[threshold]},'operator':{'type':'and'},'query':{'params':['C']},'reducer':{'type':'last','params':[]},'type':'query'}]}
        rules.append({'uid':uid,'title':title,'condition':'C','data':[{'refId':'A','relativeTimeRange':{'from':120,'to':0},'datasourceUid':'oti-prometheus','model':{'expr':expr,'refId':'A','instant':True,'range':False,'intervalMs':1000,'maxDataPoints':43200}},{'refId':'C','relativeTimeRange':{'from':0,'to':0},'datasourceUid':'__expr__','model':model}],'noDataState':'OK','execErrState':'Error','for':'30s','annotations':{'summary':summary,'description':'Mensaje de prueba generado por métricas simuladas. No representa una incidencia real de la universidad.'},'labels':{'mode':'demo','severity':'warning'},'isPaused':False})
    subject='[DEMO OTI] {{ if eq .Status "firing" }}Atención{{ else }}Recuperado{{ end }} · {{ .CommonLabels.alertname }}'
    message='DEMOSTRACIÓN LOCAL. Este mensaje no describe una incidencia real de la universidad.\n\n{{ range .Alerts }}Equipo: {{ if .Labels.device }}{{ .Labels.device }}{{ else }}Sistema de recolección{{ end }}\nZona demostrativa: {{ .Labels.faculty }}\nEstado: {{ if eq .Status "firing" }}Requiere atención{{ else }}Condición recuperada{{ end }}\nMotivo: {{ .Annotations.summary }}\n\n{{ end }}Revisar las lecturas en el panel local. Una pérdida de comunicación no confirma un corte de energía.\n\nEntrega de prueba únicamente en el buzón de este equipo.'
    save('config/grafana/provisioning/alerting/oti.yaml',{'apiVersion':1,'groups':[{'orgId':1,'name':'OTI · Reglas de demostración','folder':'OTI · Ciudad Universitaria','interval':'10s','rules':rules}],'contactPoints':[{'orgId':1,'name':'Buzón local de demostración','receivers':[{'uid':'oti-local-email','type':'email','settings':{'addresses':'oti-demo@example.test','singleEmail':True,'subject':subject,'message':message},'disableResolveMessage':False}]}],'policies':[{'orgId':1,'receiver':'Buzón local de demostración','group_by':['alertname'],'group_wait':'5s','group_interval':'15s','repeat_interval':'4h'}]})
    print('Seis paneles y reglas locales preparados.')

if __name__=='__main__':build()
