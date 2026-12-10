import json,smtplib,sqlite3,ssl,time
from email import policy
from email.parser import BytesParser
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from backend.app import Settings,create_app
from backend.notifications import NotificationService,NotificationSettings

PASSWORD='Prueba-local-notificaciones-2026!'

@pytest.fixture
def portal(tmp_path):
    bootstrap=tmp_path/'bootstrap.json'
    bootstrap.write_text(json.dumps({'users':[{'username':r+'.test','name':r,'role':r,'password':PASSWORD} for r in ('admin','operator','viewer')]}),encoding='utf-8')
    settings=Settings(data_dir=tmp_path/'data',bootstrap_file=bootstrap,testing=True,feed_token='notify-test-token')
    app=create_app(settings)
    with TestClient(app) as client:yield client,app.state.notifications,settings

def login(client,role='admin'):
    response=client.post('/api/auth/login',json={'username':role+'.test','password':PASSWORD})
    assert response.status_code==200
    client.headers['X-CSRF-Token']=response.json()['csrf']

def payload(status='firing',event='cpu',name='CPU elevada · DEMO',fingerprint='event-1'):
    return {'alerts':[{'status':status,'labels':{'alertname':name,'mode':'demo','device':'Equipo de prueba','faculty':'Zona demo','oti_event':event},'annotations':{'summary':'Condición simulada'},'startsAt':'2026-11-16T12:00:00Z','fingerprint':fingerprint}]}

def save(c,config):
    response=c.put('/api/notifications/settings',json=config)
    assert response.status_code==200,response.text
    return response.json()

def test_notifications_require_admin_and_csrf(portal):
    c,_,_=portal
    assert c.get('/api/notifications/settings').status_code==401
    for role in ['viewer','operator']:
        login(c,role)
        assert c.get('/api/notifications/status').status_code==200
        assert c.get('/api/notifications/settings').status_code==403
        assert c.get('/api/notifications/deliveries').status_code==403
        assert c.put('/api/notifications/settings',json={}).status_code==403
        assert c.post('/api/notifications/test',json={'recipient':'oti-demo@example.test'}).status_code==403
    login(c);del c.headers['X-CSRF-Token']
    assert c.put('/api/notifications/settings',json={}).status_code==403

def test_recipients_persist_and_duplicate_or_header_injection_rejected(portal):
    c,service,_=portal;login(c)
    config=c.get('/api/notifications/settings').json()
    config['recipients']=[{'email':'redes@example.test','name':'Redes','active':True},{'email':'supervisor@example.test','name':'Supervisor','active':False}]
    save(c,config)
    fresh=NotificationService(service.data_dir);fresh.initialize()
    assert fresh.get()['recipients']==config['recipients']
    config['recipients'].append({'email':'redes@example.test','active':True})
    assert c.put('/api/notifications/settings',json=config).status_code==422
    config['recipients']=[{'email':'redes@example.test\r\nBcc: x@example.test','active':True}]
    assert c.put('/api/notifications/settings',json=config).status_code==422

def test_smtp_secret_encrypted_survives_restart_and_is_not_returned(portal):
    c,service,_=portal;login(c)
    config=c.get('/api/notifications/settings').json()
    config.update(mode='smtp',smtp={'host':'smtp.example.test','port':587,'security':'starttls','username':'oti@example.test','password':'Una-clave-SMTP-de-prueba','from_address':'oti@example.test','from_name':'OTI'})
    public=save(c,config)
    assert public['smtp']['password_set'] and 'password' not in public['smtp']
    with sqlite3.connect(service.path) as con:
        row=con.execute('SELECT config,password_cipher FROM notification_settings').fetchone()
    assert 'Una-clave-SMTP-de-prueba' not in ''.join(row) and row[1]
    restarted=NotificationService(service.data_dir);restarted.initialize()
    assert restarted.get()['smtp']['password_set']
    assert restarted.cipher.decrypt(row[1].encode()).decode()=='Una-clave-SMTP-de-prueba'
    save(c,public)
    config=public;config['smtp']['host']='otro.example.test'
    assert c.put('/api/notifications/settings',json=config).status_code==400

def test_smtp_validation_never_echoes_a_password(portal):
    c,_,_=portal;login(c)
    config=c.get('/api/notifications/settings').json()
    config['smtp'].update(password='Clave-que-no-debe-salir',host='https://invalido.example.test')
    response=c.put('/api/notifications/settings',json=config)
    assert response.status_code==422 and 'Clave-que-no-debe-salir' not in response.text

def test_grafana_webhook_requires_token_filters_events_and_deduplicates(portal):
    c,service,_=portal
    assert c.post('/api/notifications/events',json=payload()).status_code==401
    headers={'Authorization':'Bearer notify-test-token'}
    assert c.post('/api/notifications/events',json=payload(),headers=headers).json()['queued']==1
    assert c.post('/api/notifications/events',json=payload(),headers=headers).json()['queued']==0
    login(c);config=c.get('/api/notifications/settings').json();config.update(events=['temperature'],notify_recovery=False)
    save(c,config)
    assert c.post('/api/notifications/events',json=payload(),headers=headers).json()['filtered']==1
    assert c.post('/api/notifications/events',json=payload('resolved','temperature'),headers=headers).json()['filtered']==1
    assert c.post('/api/notifications/events',json=payload('firing','temperature'),headers=headers).json()['queued']==1
    config['enabled']=False;save(c,config)
    assert c.post('/api/notifications/events',json=payload(fingerprint='new'),headers=headers).json()['queued']==0

def test_docker_service_hostname_accepts_only_authenticated_grafana_events(portal):
    c,_,_=portal
    assert c.post('/api/notifications/events',json=payload(),headers={'Host':'app:8080'}).status_code==401
    response=c.post('/api/notifications/events',json=payload(),headers={'Host':'app:8080','Authorization':'Bearer notify-test-token'})
    assert response.status_code==200 and response.json()['queued']==1

def test_local_mail_reaches_actual_smtp_sink(portal,tmp_path,monkeypatch):
    # Usar el receptor SMTP de demostración, no una función que imite la entrega.
    import threading
    import demo.simulador as demo
    c,service,_=portal
    monkeypatch.setattr(demo,'DATA',tmp_path);monkeypatch.setattr(demo,'INBOX',[])
    server=demo.SMTPServer(('127.0.0.1',0),demo.SMTPHandler)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    service.local_port=server.server_address[1]
    try:
        login(c)
        response=c.post('/api/notifications/test',json={'recipient':'oti-demo@example.test'})
        assert response.status_code==200
        assert response.json()['delivery']['status']=='sent'
        assert len(demo.INBOX)==1 and 'Prueba de notificación' in demo.INBOX[0]['subject']
        assert demo.INBOX[0]['to']=='oti-demo@example.test'
        assert c.post('/api/notifications/test',json={'recipient':'otro@example.test'}).status_code==400
        config=c.get('/api/notifications/settings').json()
        config['recipients']=[{'email':'activo@example.test','active':True},{'email':'inactivo@example.test','active':False}]
        save(c,config)
        c.post('/api/notifications/events',json=payload(),headers={'Authorization':'Bearer notify-test-token'})
        result=service.deliver_one()
        assert result['status']=='sent' and demo.INBOX[0]['to']=='activo@example.test'
    finally:server.shutdown();server.server_close();thread.join(timeout=2)

def test_smtp_delivery_uses_tls_and_records_errors_without_credentials(portal,monkeypatch):
    c,service,_=portal;login(c);calls=[]
    class SMTP:
        def __init__(self,host,port,**kwargs):calls.append(('connect',host,port))
        def __enter__(self):return self
        def __exit__(self,*args):return False
        def ehlo(self):calls.append(('ehlo',))
        def starttls(self,context):assert context.verify_mode==ssl.CERT_REQUIRED;calls.append(('tls',))
        def login(self,user,password):assert password=='Clave-local-solo-pruebas';calls.append(('login',user))
        def send_message(self,msg,from_addr,to_addrs):
            assert ('tls',) in calls
            assert from_addr=='oti@example.test' and to_addrs==['oti-demo@example.test']
            return {}
    monkeypatch.setattr(smtplib,'SMTP',SMTP)
    config=c.get('/api/notifications/settings').json()
    config.update(mode='smtp',smtp={'host':'smtp.example.test','port':587,'security':'starttls','username':'oti@example.test','password':'Clave-local-solo-pruebas','from_address':'oti@example.test'})
    save(c,config)
    result=c.post('/api/notifications/test',json={'recipient':'oti-demo@example.test'}).json()['delivery']
    assert result['status']=='sent' and 'Aceptado por el servidor' in result['detail']
    def refuse(*args,**kwargs):raise smtplib.SMTPAuthenticationError(535,b'Clave-local-solo-pruebas')
    monkeypatch.setattr(SMTP,'login',refuse)
    result=c.post('/api/notifications/test',json={'recipient':'oti-demo@example.test'}).json()['delivery']
    assert result['status']=='failed' and 'Clave-local-solo-pruebas' not in json.dumps(result)

def test_local_mode_without_mail_server_is_logged_without_retries(portal):
    c,service,_=portal;login(c)
    # Puerto cerrado: no hay buzón local que reciba el aviso.
    service.local_port=9
    result=c.post('/api/notifications/test',json={'recipient':'oti-demo@example.test'}).json()['delivery']
    assert result['status']=='local_logged' and result['attempts']==1
    assert service.deliver_one() is None


def test_failed_network_delivery_retries_and_changed_settings_cancel_pending(portal,monkeypatch):
    c,service,_=portal;login(c)
    def offline(*args,**kwargs):raise ConnectionRefusedError('no disponible')
    monkeypatch.setattr(service,'_send',offline)
    result=c.post('/api/notifications/test',json={'recipient':'oti-demo@example.test'}).json()['delivery']
    assert result['status']=='queued' and result['attempts']==1
    config=c.get('/api/notifications/settings').json();config['notify_recovery']=False;save(c,config)
    assert service.deliveries()[0]['status']=='skipped'

def test_missing_encryption_key_never_silently_replaces_existing_secret(portal):
    c,service,_=portal;login(c)
    config=c.get('/api/notifications/settings').json();config['smtp']['password']='Clave-encriptada'
    save(c,config)
    (service.data_dir/'notification.key').unlink()
    with pytest.raises(RuntimeError,match='Restaura'):
        NotificationService(service.data_dir).initialize()

def test_whatsapp_alert_is_queued_in_parallel_and_uses_evolution_api(portal,monkeypatch):
    import backend.whatsapp as whatsapp_module
    c,service,_=portal;login(c)
    monkeypatch.setenv('OTI_WHATSAPP_PROVIDER','evolution')
    monkeypatch.setenv('OTI_WHATSAPP_API_URL','https://evolution.example.test')
    monkeypatch.setenv('OTI_WHATSAPP_API_TOKEN','test-api-key')
    monkeypatch.setenv('OTI_WHATSAPP_INSTANCE','oti-alerts')
    config=c.get('/api/notifications/settings').json()
    config.update(whatsapp_enabled=True,whatsapp_phone='+51987654321')
    save(c,config)
    alert=payload(fingerprint='parallel-whatsapp')
    alert['alerts'][0]['labels'].update(device='SW-Edificio-1',management_ip='10.40.0.2',faculty='FISI')
    assert c.post('/api/notifications/events',json=alert,headers={'Authorization':'Bearer notify-test-token'}).json()['queued']==2
    jobs=service.deliveries(10)
    whatsapp=next(job for job in jobs if job['mode']=='whatsapp')
    captured={}
    class Response:
        status=201
        def __enter__(self):return self
        def __exit__(self,*args):return False
        def read(self,limit):return b'{"ok":true}'
    def fake_open(request,timeout):
        captured['request']=request
        captured['body']=json.loads(request.data)
        assert timeout==25
        return Response()
    monkeypatch.setattr(whatsapp_module,'urlopen',fake_open)
    result=service.deliver_one(whatsapp['id'])
    assert result['status']=='sent'
    assert captured['request'].get_header('Apikey')=='test-api-key'
    assert captured['request'].full_url.endswith('/message/sendText/oti-alerts')
    assert captured['body']['number']=='51987654321'
    assert 'IP de gestión: 10.40.0.2' in captured['body']['text']

def test_whatsapp_number_and_provider_configuration_are_required(portal,monkeypatch):
    c,_,_=portal;login(c)
    config=c.get('/api/notifications/settings').json()
    config.update(whatsapp_enabled=True,whatsapp_phone='987654321')
    assert c.put('/api/notifications/settings',json=config).status_code==422
    config['whatsapp_phone']='+51987654321'
    response=c.put('/api/notifications/settings',json=config)
    assert response.status_code==400 and 'variables' in response.json()['detail']
    assert c.post('/api/notifications/whatsapp/test',json={}).status_code==400


def test_equipment_event_transitions_queue_only_on_state_changes(portal):
    _,service,_=portal
    labels={'mode':'real','device':'SW-01','device_id':'sw-01','management_ip':'10.0.0.1','faculty':'Redes','alertname':'Equipo sin respuesta'}
    assert service.track_equipment_event('sw-01:unreachable',False,labels,'Disponible')['queued']==0
    assert service.track_equipment_event('sw-01:unreachable',True,labels,'Equipo sin respuesta')['queued']==1
    assert service.track_equipment_event('sw-01:unreachable',True,labels,'Equipo sin respuesta')['queued']==0
    assert service.track_equipment_event('sw-01:unreachable',False,labels,'Equipo recuperado')['queued']==1
    deliveries=service.deliveries(10)
    assert len(deliveries)==2
    assert any('Atención' in job['subject'] for job in deliveries)
    assert any('Recuperado' in job['subject'] for job in deliveries)

def test_whatsapp_link_status_and_unlink_keep_a_single_number(portal,monkeypatch):
    import backend.app as app_module
    c,service,_=portal;login(c)
    linked={'provider':'evolution','configured':True,'instance':'oti-test','state':'CONNECTED','phone':'+51992673082','qr':None,'detail':None}
    monkeypatch.setattr(app_module.EvolutionClient,'status',lambda self:dict(linked))
    response=c.get('/api/whatsapp/status')
    assert response.status_code==200 and response.json()['phone']=='+51992673082'
    saved=service.get()
    assert saved['whatsapp_phone']=='+51992673082' and saved['whatsapp_enabled'] is True
    service.set_whatsapp_phone('+51987654321',enabled=True)
    monkeypatch.setattr(app_module.EvolutionClient,'link',lambda self:{**linked,'state':'SCAN_QR','phone':None,'qr':'data:image/png;base64,AAA'})
    response=c.post('/api/whatsapp/vincular',json={})
    assert response.status_code==200 and response.json()['qr'].startswith('data:image/png')
    assert service.get()['whatsapp_phone']=='' and service.get()['whatsapp_enabled'] is False
    monkeypatch.setattr(app_module.EvolutionClient,'unlink',lambda self:{**linked,'state':'DISCONNECTED','phone':None})
    assert c.post('/api/whatsapp/desvincular',json={}).status_code==200
    assert service.get()['whatsapp_phone']==''
    login(c,'operator')
    assert c.get('/api/whatsapp/status').status_code==403
    assert c.post('/api/whatsapp/vincular',json={}).status_code==403

def test_whatsapp_test_endpoint_returns_provider_error(portal,monkeypatch):
    import backend.whatsapp as whatsapp_module
    c,service,_=portal;login(c)
    monkeypatch.setenv('OTI_WHATSAPP_PROVIDER','evolution')
    monkeypatch.setenv('OTI_WHATSAPP_API_URL','http://evolution-api:8080')
    monkeypatch.setenv('OTI_WHATSAPP_API_TOKEN','test-api-key')
    monkeypatch.setenv('OTI_WHATSAPP_INSTANCE','oti-monitoreo')
    config=c.get('/api/notifications/settings').json()
    config.update(whatsapp_enabled=True,whatsapp_phone='+51992673082')
    save(c,config)
    def fake_send(self,phone,text):
        raise whatsapp_module.WhatsAppError('HTTP 500 en POST /message/sendText/oti-monitoreo: {"status":500,"error":"Internal Server Error","response":{"message":"Connection Closed"}}')
    monkeypatch.setattr(whatsapp_module.EvolutionClient,'send_text',fake_send)
    response=c.post('/api/notifications/whatsapp/test',json={})
    assert response.status_code==200
    data=response.json()
    assert data['ok'] is False
    assert 'Connection Closed' in data['error']
    assert data['delivery']['status']=='failed'


