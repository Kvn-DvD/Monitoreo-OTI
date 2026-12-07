"""Equipos ficticios para ensayar el recorrido completo sin acceder a la red UNSM."""
from pathlib import Path
from http.server import ThreadingHTTPServer,BaseHTTPRequestHandler
from urllib.parse import urlsplit
from email import policy
from email.parser import BytesParser
from html.parser import HTMLParser
import argparse,json,math,os,secrets,socketserver,threading,time,uuid

ROOT=Path(__file__).resolve().parents[1]
DATA=Path(os.environ.get('OTI_DEMO_DATA',ROOT/'data/demo'))
DATA.mkdir(parents=True,exist_ok=True)
LOCK=threading.RLock()
START=time.time()
SCENARIOS={'normal':'Funcionamiento normal','cpu':'CPU elevada','temperatura':'Temperatura elevada','sin_respuesta':'Equipo sin respuesta','puerto':'Puerto sin enlace'}
STATE={'scenario':'normal','changed_at':time.time()}
INTERNAL_TOKEN=os.getenv('OTI_FEED_TOKEN','')
DEVICES=[
 dict(id='core-demo-01',name='Core demo 01',role='Core',faculty='Data Center',vendor='Cisco',model='N9K · referencia',ports=48,cpu=True,temp=True),
 dict(id='core-demo-02',name='Core demo 02',role='Core',faculty='Data Center',vendor='Cisco',model='N9K · referencia',ports=48,cpu=True,temp=True),
 dict(id='sw-demo-01',name='Distribución demo FISI',role='Distribución',faculty='FISI · demo',vendor='Cisco',model='C9300 · referencia',ports=48,cpu=True,temp=True),
 dict(id='sw-demo-02',name='Distribución demo FICA',role='Distribución',faculty='FICA · demo',vendor='Cisco',model='C9300 · referencia',ports=24,cpu=True,temp=True),
 dict(id='ap-demo-01',name='AP demo Alumnos',role='AP',faculty='FISI · demo',vendor='Cisco',model='Por verificar',ports=0,cpu=True,temp=False),
 dict(id='ap-demo-02',name='AP demo Administrativo',role='AP',faculty='FISI · demo',vendor='TP-Link',model='Omada · demostración',ports=0,cpu=True,temp=False),
 dict(id='ap-demo-03',name='AP demo Aula',role='AP',faculty='FICA · demo',vendor='Huawei',model='Por verificar',ports=0,cpu=False,temp=False),
 dict(id='ap-demo-04',name='AP demo Biblioteca',role='AP',faculty='FICA · demo',vendor='Cisco',model='Por verificar',ports=0,cpu=True,temp=False),
]
LAST_SUCCESS={d['id']:time.time() for d in DEVICES}
COUNTERS={}
INBOX=[]
if (DATA/'inbox.json').exists():
    try:INBOX=json.loads((DATA/'inbox.json').read_text(encoding='utf-8'))
    except (ValueError,OSError):pass

def snapshot():
    with LOCK:
        now=time.time();scenario=STATE['scenario'];devices=[]
        for i,d in enumerate(DEVICES):
            phase=now/19+i
            up=not(scenario=='sin_respuesta' and d['id']=='sw-demo-01')
            if up:LAST_SUCCESS[d['id']]=now
            cpu=round(19+12*(1+math.sin(phase))/2+i*1.5,1) if d['cpu'] and up else None
            temp=round(36+i+4*math.sin(now/31+i),1) if d['temp'] and up else None
            if scenario=='cpu' and d['id']=='sw-demo-01':cpu=92.0+math.sin(phase)*2
            if scenario=='temperatura' and d['id']=='core-demo-01':temp=77.0+math.sin(phase)
            used=([28,24,32,13][i] if i<4 else 0) if up else 0
            if scenario=='puerto' and d['id']=='sw-demo-01':used-=1
            status='Sin respuesta' if not up else 'Atención' if (cpu or 0)>80 or (temp or 0)>70 or (scenario=='puerto' and d['id']=='sw-demo-01') else 'Disponible'
            devices.append(dict(d,reachable=int(up),cpu_percent=round(cpu,1) if cpu is not None else None,temperature_celsius=round(temp,1) if temp is not None else None,active_ports=used,last_success=LAST_SUCCESS[d['id']],status=status,clients=(12+i*3+int(4*math.sin(phase))) if d['role']=='AP' and up else 0,uptime=round(now-START+86400*(i+1)) if up else None))
        return {'mode':'demo','notice':'MÉTRICAS SIMULADAS · ubicaciones demostrativas, no validadas','scenario':scenario,'scenario_name':SCENARIOS[scenario],'updated_at':now,'devices':devices}

def escape_tag(value):
    return str(value).replace('\\','\\\\').replace(' ','\\ ').replace(',','\\,').replace('=','\\=')

def line(measurement,tags,fields):
    tagtext=','.join(f'{k}={escape_tag(v)}' for k,v in tags.items())
    values=','.join(f'{k}={v}i' if isinstance(v,int) else f'{k}={float(v)}' for k,v in fields.items() if v is not None)
    return f'{measurement},{tagtext} {values}'

def metrics_text():
    # Telegraf obtiene una lectura completa por HTTP; no hay archivos compartidos.
    # El bloqueo conserva juntos el escenario, los contadores y su instante de lectura.
    with LOCK:
        snap=snapshot();lines=[]
        for i,d in enumerate(snap['devices']):
            tags={'device_id':d['id'],'device':d['name'],'faculty':d['faculty'],'vendor':d['vendor'],'role':d['role'],'mode':'demo'}
            fields={'reachable':d['reachable'],'last_success_timestamp_seconds':d['last_success'],'cpu_percent':d['cpu_percent'],'temperature_celsius':d['temperature_celsius'],'uptime_seconds':d['uptime'],'ports_total':d['ports'],'ports_active':d['active_ports'] if d['ports'] else None,'clients':d['clients'] if d['role']=='AP' and d['reachable'] else None}
            lines.append(line('oti_device',tags,fields))
            if d['ports'] and d['reachable']:
                for p in range(1,d['ports']+1):
                    active=p<=d['active_ports']
                    admin=int(p<=([28,24,32,13][i]))
                    intags=dict(tags,interface=f'Gi1/0/{p:02}')
                    key=(d['id'],p);old=COUNTERS.get(key,(0,0));factor=(1+math.sin(time.time()/15+p)) if active else 0
                    COUNTERS[key]=(old[0]+int(450000*factor),old[1]+int(190000*factor))
                    lines.append(line('oti_interface',intags,dict(admin_status=admin,oper_status=int(active),rx_bytes_total=COUNTERS[key][0],tx_bytes_total=COUNTERS[key][1],errors_total=0)))
        lines.append(line('oti_demo',{'mode':'demo'},{'updated_timestamp_seconds':snap['updated_at'],'device_count':len(DEVICES)}))
        return '\n'.join(lines)+'\n'

class MailText(HTMLParser):
    """Extrae texto del correo sin ejecutar HTML ni cargar imágenes externas."""
    def __init__(self):super().__init__(convert_charrefs=True);self.parts=[];self.hidden=0
    def handle_starttag(self,tag,attrs):
        if tag in ('head','script','style','title','svg','noscript'):self.hidden+=1
        if not self.hidden and tag in ('p','div','tr','br','h1','h2','h3','li'):self.parts.append('\n')
    def handle_endtag(self,tag):
        if tag in ('head','script','style','title','svg','noscript'):self.hidden=max(0,self.hidden-1)
        if not self.hidden and tag in ('p','div','tr','h1','h2','h3','li'):self.parts.append('\n')
    def handle_data(self,data):
        if not self.hidden:self.parts.append(data)
    def text(self):
        return '\n'.join(line for raw in ''.join(self.parts).splitlines() if (line:=' '.join(raw.split())))

def public_mail(item):
    result=dict(item)
    if result.get('content_type')=='text/html':
        parser=MailText();parser.feed(result.get('body',''));parser.close()
        result['body']=parser.text();result['content_type']='text/plain'
    return result

def store_mail(raw):
    msg=BytesParser(policy=policy.default).parsebytes(raw)
    body=msg.get_body(preferencelist=('plain','html')) if msg.is_multipart() else msg
    try:content=body.get_content() if body else ''
    except Exception:content='Mensaje recibido; contenido no decodificable.'
    item={'id':uuid.uuid4().hex,'received_at':time.time(),'subject':str(msg.get('Subject','Sin asunto')),'from':str(msg.get('From','')),'to':str(msg.get('To','')),'body':content[:50000],'content_type':body.get_content_type() if body else 'text/plain'}
    with LOCK:
        INBOX.insert(0,item);del INBOX[50:]
        (DATA/'inbox.json').write_text(json.dumps(INBOX,ensure_ascii=False,indent=2),encoding='utf-8')

class SMTPHandler(socketserver.StreamRequestHandler):
    """Buzón SMTP local de pruebas; no retransmite correos a otros servidores."""
    def handle(self):
        self.request.settimeout(30);self.wfile.write(b'220 localhost OTI DEMO SMTP\r\n');data=[];reading=False
        for raw in self.rfile:
            if reading:
                if raw==b'.\r\n':store_mail(b''.join(data));data=[];reading=False;self.wfile.write(b'250 Mensaje recibido localmente\r\n')
                else:data.append(raw[1:] if raw.startswith(b'..') else raw)
                continue
            cmd=raw.decode('ascii','replace').strip().upper()
            if cmd.startswith(('EHLO','HELO')):self.wfile.write(b'250-localhost\r\n250 SIZE 1000000\r\n')
            elif cmd.startswith(('MAIL FROM:','RCPT TO:','RSET','NOOP')):self.wfile.write(b'250 OK\r\n')
            elif cmd=='DATA':reading=True;self.wfile.write(b'354 Termine con un punto\r\n')
            elif cmd=='QUIT':self.wfile.write(b'221 Hasta luego\r\n');return
            else:self.wfile.write(b'502 No soportado en demostracion\r\n')

class SMTPServer(socketserver.ThreadingTCPServer):
    allow_reuse_address=True
    daemon_threads=True

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def send_json(self,data,status=200):
        raw=json.dumps(data,ensure_ascii=False).encode();self.send_response(status);self.send_header('Content-Type','application/json; charset=utf-8');self.send_header('Cache-Control','no-store');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
    def do_GET(self):
        path=urlsplit(self.path).path
        if path=='/health':return self.send_json({'status':'ok','mode':'demo','smtp':'local-only'})
        if INTERNAL_TOKEN and not secrets.compare_digest(self.headers.get('X-OTI-Internal',''),INTERNAL_TOKEN):return self.send_json({'error':'Acceso interno'},401)
        if path=='/api/state':return self.send_json(snapshot())
        if path=='/lecturas':
            raw=metrics_text().encode('utf-8');self.send_response(200);self.send_header('Content-Type','text/plain; charset=utf-8');self.send_header('Cache-Control','no-store');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw);return
        if path=='/api/inbox':
            with LOCK:return self.send_json([public_mail(m) for m in INBOX])
        if path in ('/','/index.html','/demo.css','/demo.js'):
            p=ROOT/'demo/web'/('index.html' if path=='/' else path.lstrip('/'))
            if p.exists():
                raw=p.read_bytes();self.send_response(200);self.send_header('Content-Type',{'.html':'text/html; charset=utf-8','.css':'text/css; charset=utf-8','.js':'text/javascript; charset=utf-8'}[p.suffix]);self.end_headers();self.wfile.write(raw);return
        self.send_json({'error':'No encontrado'},404)
    def do_POST(self):
        if INTERNAL_TOKEN and not secrets.compare_digest(self.headers.get('X-OTI-Internal',''),INTERNAL_TOKEN):return self.send_json({'error':'Acceso interno'},401)
        # Los cambios se aceptan solo desde este panel local, sin CORS.
        if self.headers.get('Origin') not in (None,'http://127.0.0.1:8765','http://localhost:8765'):return self.send_json({'error':'Origen no permitido'},403)
        if urlsplit(self.path).path!='/api/scenario':return self.send_json({'error':'No encontrado'},404)
        length=int(self.headers.get('Content-Length','0'))
        if length>1024:return self.send_json({'error':'Petición demasiado grande'},413)
        try:scenario=json.loads(self.rfile.read(length)).get('scenario')
        except (ValueError,AttributeError):return self.send_json({'error':'Petición inválida'},400)
        if scenario not in SCENARIOS:return self.send_json({'error':'Escenario inválido'},400)
        with LOCK:STATE.update(scenario=scenario,changed_at=time.time())
        return self.send_json({'ok':True,'scenario':scenario,'name':SCENARIOS[scenario]})

    def do_DELETE(self):
        if INTERNAL_TOKEN and not secrets.compare_digest(self.headers.get('X-OTI-Internal',''),INTERNAL_TOKEN):return self.send_json({'error':'Acceso interno'},401)
        if urlsplit(self.path).path!='/api/inbox':return self.send_json({'error':'No encontrado'},404)
        with LOCK:
            cleared=len(INBOX);INBOX.clear()
            (DATA/'inbox.json').write_text('[]',encoding='utf-8')
        return self.send_json({'ok':True,'cleared':cleared})

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--bind',default='127.0.0.1');parser.add_argument('--port',type=int,default=8765);parser.add_argument('--smtp-port',type=int,default=1025);args=parser.parse_args()
    smtp=SMTPServer((args.bind,args.smtp_port),SMTPHandler);threading.Thread(target=smtp.serve_forever,daemon=True).start()
    print(f'Servicio de demostración disponible: HTTP {args.port}; SMTP {args.smtp_port}',flush=True)
    ThreadingHTTPServer((args.bind,args.port),Handler).serve_forever()
