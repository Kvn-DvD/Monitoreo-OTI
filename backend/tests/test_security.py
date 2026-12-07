import json,sqlite3,time
import httpx,pytest
from fastapi.testclient import TestClient
from backend.app import create_app,Settings,COOKIE

PASSWORD='Solo-pruebas-2026!'
class Stream(httpx.AsyncByteStream):
    async def __aiter__(self):yield b'{"ok":true}'
@pytest.fixture
def env(tmp_path):
    bootstrap=tmp_path/'bootstrap.json'
    bootstrap.write_text(json.dumps({'users':[{'username':r+'.test','name':r,'role':r,'password':PASSWORD} for r in ('admin','operator','viewer')]}),encoding='utf-8')
    state={'stale':False,'reachable':1,'starts':'2026-11-10T10:00:00Z','forwarded':None,'feed_stale':False,'grafana_ready':True}
    def upstream(req):
        if req.url.port==9090:
            query=req.url.params.get('query','');now=time.time();result=[]
            names={'reachable':state['reachable'],'last_success_timestamp_seconds':now-(90 if state['stale'] else 0),'cpu_percent':91,'temperature_celsius':42,'ports_total':48,'ports_active':28,'clients':14}
            if 'sum by' in query:result=[{'metric':{'device_id':'sw-demo-01'},'value':[now,'1']}]
            elif 'oti_demo_' in query:result=[{'metric':{},'value':[now,str(now-(90 if state['feed_stale'] else 0))]}]
            else:
                for name,value in names.items():
                    if query.startswith('oti_device_'+name+'{'):result=[{'metric':{'device_id':'sw-demo-01'},'value':[now,str(value)]}]
            return httpx.Response(200,json={'status':'success','data':{'resultType':'vector','result':result}})
        if req.url.path.endswith('/api/dashboards/uid/oti-v2-metricas'):
            return httpx.Response(200 if state['grafana_ready'] else 503,json={'dashboard':{'uid':'oti-v2-metricas'}})
        if 'alertmanager' in req.url.path:
            return httpx.Response(200,json=[{'labels':{'alertname':'CPU de equipo','device_id':'equipment-1','mode':'real'},'annotations':{'summary':'CPU elevada'},'startsAt':state['starts'],'status':{'state':'active'}}])
        if req.url.port==8766:
            if req.url.path=='/health':return httpx.Response(200,json={'status':'ok'})
            assert req.headers.get('x-oti-internal')=='test-feed-token'
            return httpx.Response(200,json={'scenario':'normal','scenario_name':'Normal'})
        state['forwarded']=dict(req.headers)
        return httpx.Response(200,headers={'Content-Type':'application/json','Set-Cookie':'unwanted=1'},stream=Stream())
    settings=Settings(data_dir=tmp_path/'data',bootstrap_file=bootstrap,testing=True,feed_token='test-feed-token')
    app=create_app(settings,httpx.MockTransport(upstream))
    with TestClient(app) as client:yield client,state,settings
def login(client,role='admin'):
    r=client.post('/api/auth/login',json={'username':role+'.test','password':PASSWORD})
    assert r.status_code==200
    client.headers['X-CSRF-Token']=r.json()['csrf']
    return r
def test_private_routes_and_login_cookie(env):
    c,state,s=env
    for path in ('/api/overview','/api/users','/api/mail','/grafana/api/health','/grafana/public/build/app.js'):
        assert c.get(path).status_code==401
    assert c.post('/api/auth/login',json={'username':'admin.test','password':'incorrecta'}).status_code==401
    r=login(c)
    assert 'httponly' in r.headers['set-cookie'].lower()
    assert 'samesite=strict' in r.headers['set-cookie'].lower()
    assert c.get('/api/auth/me').json()['user']['role']=='admin'
    with sqlite3.connect(s.data_dir/'oti.sqlite3') as db:
        h=db.execute('select password_hash from users limit 1').fetchone()[0]
        assert h.startswith('$argon2') and PASSWORD not in h
    assert c.post('/api/auth/logout',json={}).status_code==200
    assert c.get('/api/overview').status_code==401
@pytest.mark.parametrize('role,users,demo,change',[('viewer',403,403,403),('operator',403,200,200),('admin',200,200,200)])
def test_server_role_permissions(env,role,users,demo,change):
    c,_,_=env;login(c,role)
    assert c.get('/api/users').status_code==users
    assert c.get('/api/demo').status_code==demo
    assert c.post('/api/demo',json={'scenario':'normal'}).status_code==change
    assert c.put('/api/preferences',json={'organization':'Universidad de prueba','subtitle':'Centro de prueba'}).status_code==(200 if role=='admin' else 403)
def test_csrf_and_origin_are_required_for_changes(env):
    c,_,_=env;login(c)
    del c.headers['X-CSRF-Token']
    assert c.post('/api/demo',json={'scenario':'normal'}).status_code==403
    login(c)
    assert c.post('/api/demo',json={'scenario':'normal'},headers={'Origin':'https://otro-sitio.example'}).status_code==403
def test_proxy_discards_forged_identity_and_blocks_writes(env):
    c,state,_=env;login(c,'viewer')
    r=c.get('/grafana/api/user',headers={'X-WEBAUTH-USER':'impostor','X-WEBAUTH-ROLE':'Admin','Authorization':'Bearer inventado'})
    assert r.status_code==200
    assert state['forwarded']['x-webauth-user']=='viewer.test'
    assert state['forwarded']['x-webauth-role']=='Viewer'
    assert 'authorization' not in state['forwarded']
    assert 'set-cookie' not in r.headers
    assert c.post('/grafana/api/admin/users',json={}).status_code==403
    assert c.post('/grafana/api/ds/query',json={}).status_code==200
def test_new_inventory_starts_empty_without_demo_devices(env):
    c,_,_=env;login(c)
    assert c.get('/api/overview').json()['devices']==[]
def test_users_persist_and_session_revokes_on_disable(env):
    c,_,s=env;login(c)
    assert c.post('/api/users',json={'username':'nuevo.test','name':'Nuevo usuario','role':'viewer','password':PASSWORD}).status_code==201
    assert c.post('/api/users',json={'username':'nuevo.test','name':'Duplicado','role':'viewer','password':PASSWORD}).status_code==409
    users=c.get('/api/users').json()['users'];u=next(u for u in users if u['username']=='viewer.test')
    admin_cookie=c.cookies.get(COOKIE);admin_csrf=c.headers['X-CSRF-Token']
    login(c,'viewer');viewer_cookie=c.cookies.get(COOKIE)
    c.cookies.set(COOKIE,admin_cookie,domain='testserver.local',path='/');c.headers['X-CSRF-Token']=admin_csrf
    assert c.patch('/api/users/'+str(u['id']),json={'role':'viewer','active':False}).status_code==200
    c.cookies.set(COOKIE,viewer_cookie,domain='testserver.local',path='/')
    assert c.get('/api/auth/me').status_code==401
    with sqlite3.connect(s.data_dir/'oti.sqlite3') as db:assert db.execute('select active from users where id=?',(u['id'],)).fetchone()[0]==0
def test_self_lockout_prevented_and_password_can_change(env):
    c,_,_=env;login(c)
    me=c.get('/api/auth/me').json()['user']
    assert c.patch('/api/users/'+str(me['id']),json={'role':'viewer','active':False}).status_code==400
    assert c.post('/api/auth/password',json={'current_password':'incorrecta','password':'Nueva-clave-prueba-2026!'}).status_code==400
    assert c.post('/api/auth/password',json={'current_password':PASSWORD,'password':'Nueva-clave-prueba-2026!'}).status_code==200
    assert c.get('/api/auth/me').status_code==200
def test_alert_ack_is_specific_to_occurrence(env):
    c,state,_=env;login(c)
    ident=c.get('/api/alerts').json()['alerts'][0]['id']
    assert c.get('/api/alerts').json()['alerts'][0]['labels']['alertname']=='CPU de equipo'
    assert c.get('/api/alerts').json()['alerts'][0]['starts_at']==state['starts']
    assert c.post('/api/alerts/'+ident+'/acknowledge',json={}).status_code==200
    assert c.get('/api/alerts').json()['alerts'][0]['acknowledgement']['name']=='admin'
    state['starts']='2026-11-10T11:00:00Z'
    newer=c.get('/api/alerts').json()['alerts'][0]
    assert newer['id']!=ident and newer['acknowledgement'] is None

def test_equipment_connectivity_alerts_are_visible_and_acknowledgeable(env):
    c,_,_=env;login(c)
    created=c.post('/api/equipment',json={
        'name':'SW-01','equipment_type':'Switch','role':'Acceso','vendor':'Cisco',
        'model':'C9200','faculty':'Redes','management_ip':'10.0.0.10',
        'subnet_or_vlan':'VLAN 99','monitoring_port':443,'protocol':'RESTCONF API',
        'username':'reader','password':'equipo-secreto',
    })
    assert created.status_code==201
    item=created.json()
    c.app.state.notifications.track_equipment_event(
        item['id']+':unreachable',True,
        {'mode':'real','device':item['name'],'device_id':item['id'],'management_ip':item['management_ip'],'faculty':item['faculty'],'alertname':'Equipo sin respuesta'},
        'Equipo sin respuesta',
    )
    alert=next(a for a in c.get('/api/alerts').json()['alerts'] if a['labels'].get('alertname')=='Equipo sin respuesta')
    assert alert['labels']['management_ip']=='10.0.0.10'
    assert c.post('/api/alerts/'+alert['id']+'/acknowledge',json={}).status_code==200
    assert c.get('/api/alerts').json()['alerts'][-1]['acknowledgement']['name']=='admin'

def test_readiness_checks_pipeline_without_demo_service(env):
    c,state,_=env
    assert c.get('/api/health').status_code==200
    response=c.get('/api/ready');assert response.status_code==200
    assert all(response.json()['checks'].values())
    assert 'demo' not in response.json()['checks']
    state['grafana_ready']=False
    response=c.get('/api/ready');assert response.status_code==503
    assert response.json()['checks']['graphics'] is False

def test_deployment_metadata_requires_a_session(env):
    c,_,_=env
    assert c.get('/api/deployment').status_code==401
    login(c,'viewer');result=c.get('/api/deployment').json()
    assert result['mode']=='real' and isinstance(result['container'],bool)
    assert 'password' not in result and 'feed_token' not in result

def test_role_permissions_are_editable_and_apply_immediately(env):
    c,_,_=env;login(c)
    roles=c.get('/api/roles').json()['roles']
    viewer=next(r for r in roles if r['name']=='viewer')
    operator=next(r for r in roles if r['name']=='operator')
    permissions=viewer['permissions']
    permissions['demo']['view']=1
    updated=c.put('/api/roles/'+str(viewer['id']),json={'label':viewer['label'],'description':viewer['description'],'permissions':permissions})
    assert updated.status_code==200
    login(c,'viewer')
    assert c.get('/api/demo').status_code==200
    assert c.get('/api/auth/me').json()['user']['permissions']['demo']['view']==1
    login(c,'admin')
    admin=next(r for r in roles if r['name']=='admin')
    protected=c.put('/api/roles/'+str(admin['id']),json={'label':'Administrador','description':'Acceso total','permissions':{}})
    assert protected.status_code==200
    assert all(all(value==1 for value in actions.values()) for actions in protected.json()['permissions'].values())
    assert c.delete('/api/roles/'+str(admin['id'])).status_code==400
    assert c.delete('/api/roles/'+str(operator['id'])).status_code==409
    created=c.post('/api/roles',json={'label':'Temporal','description':'Prueba','permissions':{'dashboard':{'view':1}}})
    assert created.status_code==201
    assert c.delete('/api/roles/'+str(created.json()['id'])).status_code==200
