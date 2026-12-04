import {FormEvent,useEffect,useState} from 'react';
import {AlertTriangle,CheckCircle2,Mail,Plus,RefreshCw,Send,ShieldCheck,Trash2} from 'lucide-react';
import {api} from './api';
import './notifications.css';

type Recipient={email:string;name:string;active:boolean};
type Smtp={host:string;port:number;security:'starttls'|'tls';username:string;from_address:string;from_name:string;password_set:boolean};
type Config={enabled:boolean;mode:'local'|'smtp';recipients:Recipient[];events:string[];notify_recovery:boolean;smtp:Smtp;revision:number;whatsapp_enabled:boolean;whatsapp_phone:string};
type Delivery={id:number;updated_at:number;kind:string;mode:string;subject:string;status:string;detail:string;attempts:number};
const eventOptions=[['cpu','CPU elevada'],['temperature','Temperatura alta'],['unreachable','Equipo sin respuesta o lecturas vencidas'],['collection','Problemas en la recolección de métricas']];
const statusNames:Record<string,string>={sent:'Aceptado',partial:'Entrega parcial',failed:'No enviado',queued:'Pendiente',sending:'Enviando',skipped:'Omitido'};

export default function Notifications(){
 const [form,setForm]=useState<Config|null>(null),[saved,setSaved]=useState<Config|null>(null);
 const [password,setPassword]=useState(''),[clearPassword,setClearPassword]=useState(false);
 const [dirty,setDirty]=useState(false),[busy,setBusy]=useState(false),[testing,setTesting]=useState(false),[testingWhatsapp,setTestingWhatsapp]=useState(false);
 const [error,setError]=useState(''),[message,setMessage]=useState(''),[testMessage,setTestMessage]=useState('');
 const [testRecipient,setTestRecipient]=useState(''),[deliveries,setDeliveries]=useState<Delivery[]>([]);
 async function history(){try{setDeliveries((await api<{deliveries:Delivery[]}>('/notifications/deliveries')).deliveries);}catch{/* La carga principal muestra los errores de acceso. */}}
 useEffect(()=>{
  let mounted=true;
  api<Config>('/notifications/settings').then(c=>{if(mounted){setForm(c);setSaved(c);setTestRecipient(c.recipients.find(r=>r.active)?.email||'');}}).catch(e=>{if(mounted)setError(e.message);});
  void history();const timer=setInterval(history,6000);return()=>{mounted=false;clearInterval(timer);};
 },[]);
 function change(patch:Partial<Config>){setForm(f=>f?{...f,...patch}:f);setDirty(true);setMessage('');setTestMessage('');}
 function smtp(patch:Partial<Smtp>){if(form)change({smtp:{...form.smtp,...patch}});}
 function recipient(index:number,patch:Partial<Recipient>){if(form)change({recipients:form.recipients.map((r,i)=>i===index?{...r,...patch}:r)});}
 async function save(e:FormEvent){
  e.preventDefault();if(!form)return;setBusy(true);setError('');setMessage('');setTestMessage('');
  try{
   const payload={enabled:form.enabled,mode:form.mode,recipients:form.recipients,events:form.events,notify_recovery:form.notify_recovery,whatsapp_enabled:form.whatsapp_enabled,whatsapp_phone:form.whatsapp_phone,smtp:{...form.smtp,password:password||undefined,clear_password:clearPassword}};
   const c=await api<Config>('/notifications/settings','PUT',payload);setForm(c);setSaved(c);setDirty(false);setPassword('');setClearPassword(false);
   setTestRecipient(previous=>c.recipients.some(r=>r.active&&r.email===previous)?previous:c.recipients.find(r=>r.active)?.email||'');
   setMessage(c.enabled?(c.mode==='local'?'Guardado. Los avisos se capturarán únicamente en el buzón local.':'Guardado. Los avisos se enviarán mediante el servicio SMTP configurado.'):'Guardado. Los avisos automáticos están desactivados.');void history();
  }catch(e){setError((e as Error).message);}finally{setBusy(false);}
 }
 async function test(e:FormEvent){
  e.preventDefault();setTesting(true);setError('');setTestMessage('');
  try{const result=await api<{delivery:Delivery}>('/notifications/test','POST',{recipient:testRecipient});setTestMessage(result.delivery?.detail||'Prueba registrada. Revisa el historial.');await history();}
  catch(e){setError((e as Error).message);}finally{setTesting(false);}
 }
 async function testWhatsapp(){
  setTestingWhatsapp(true);setError('');setTestMessage('');
  try{const result=await api<{delivery:Delivery}>('/notifications/whatsapp/test','POST',{});setTestMessage(result.delivery?.detail||'Prueba WhatsApp registrada. Revisa el historial.');await history();}
  catch(e){setError((e as Error).message);}finally{setTestingWhatsapp(false);}
 }
 if(!form)return <section className="card notification-settings"><div className="card-heading"><h3><Mail size={18}/> Notificaciones por correo</h3></div><p className={error?'error':'loading'}>{error||'Cargando la configuración del correo…'}</p></section>;
 return <section className="card notification-settings" aria-labelledby="notifications-title">
  <div className="card-heading"><div><h3 id="notifications-title"><Mail size={19}/> Notificaciones por correo y WhatsApp</h3><p>Los avisos se envían en paralelo por los canales habilitados.</p></div><span className={'notification-badge '+(saved?.mode==='smtp'?'real':'')}>{!saved?.enabled?'Avisos pausados':saved?.mode==='smtp'?'Correo SMTP':'Correo local'}</span></div>
  <form onSubmit={save} className="notification-form">
   <label className="notification-check notification-enable"><input type="checkbox" checked={form.enabled} onChange={e=>change({enabled:e.target.checked})}/><span><strong>Activar avisos automáticos</strong><small>Las pruebas manuales siguen disponibles aunque pauses los avisos.</small></span></label>
   <fieldset><legend>Modo de entrega</legend><div className="notification-modes">
    <label className={'notification-mode '+(form.mode==='local'?'selected':'')}><input type="radio" name="notification-mode" value="local" checked={form.mode==='local'} onChange={()=>change({mode:'local'})}/><span><strong>Buzón local de pruebas</strong><small>Los mensajes se leen en Demostración. No salen de este entorno.</small></span></label>
    <label className={'notification-mode '+(form.mode==='smtp'?'selected':'')}><input type="radio" name="notification-mode" value="smtp" checked={form.mode==='smtp'} onChange={()=>change({mode:'smtp'})}/><span><strong>Correos reales</strong><small>Entrega mediante el servicio SMTP autorizado por la OTI.</small></span></label>
   </div></fieldset>
   {form.mode==='smtp'&&<div className="notification-notice"><AlertTriangle size={18}/><span>El panel continúa con datos simulados. Al guardar este modo, sus alertas también se enviarán a las direcciones activas.</span></div>}
   <fieldset><legend>Destinatarios</legend><p className="notification-help">Puedes registrar hasta 30 direcciones. Solo recibirán avisos las que estén activas.</p>
    <div className="notification-recipients">{form.recipients.map((r,index)=><div className="notification-recipient" key={index}>
     <label>Nombre o área<input value={r.name} maxLength={80} placeholder="Ej. Responsable de redes" onChange={e=>recipient(index,{name:e.target.value})}/></label>
     <label>Correo electrónico<input type="email" value={r.email} maxLength={254} placeholder="Escribe la dirección" required onChange={e=>recipient(index,{email:e.target.value})}/></label>
     <label className="notification-check"><input type="checkbox" checked={r.active} onChange={e=>recipient(index,{active:e.target.checked})}/> Activo</label>
     <button className="icon-button" type="button" aria-label={'Retirar destinatario '+(r.email||String(index+1))} onClick={()=>change({recipients:form.recipients.filter((_,i)=>i!==index)})}><Trash2 size={17}/></button>
    </div>)}</div>
    <button type="button" className="btn" disabled={form.recipients.length>=30} onClick={()=>change({recipients:[...form.recipients,{name:'',email:'',active:true}]})}><Plus size={16}/> Agregar destinatario</button>
   </fieldset>
   <fieldset><legend>WhatsApp</legend><label className="notification-check notification-enable"><input type="checkbox" checked={form.whatsapp_enabled} onChange={e=>change({whatsapp_enabled:e.target.checked})}/><span><strong>Enviar también por WhatsApp</strong><small>Requiere configurar el proveedor en el entorno del servidor.</small></span></label><div className="notification-fields"><label>Número de destino<input type="tel" value={form.whatsapp_phone} onChange={e=>change({whatsapp_phone:e.target.value})} placeholder="+51987654321" pattern="^\+[1-9][0-9]{7,14}$" maxLength={16} required={form.whatsapp_enabled}/><small>Formato internacional E.164, incluido el código de país.</small></label><div className="notification-notice"><ShieldCheck size={17}/><span>Proveedor seleccionado mediante OTI_WHATSAPP_PROVIDER: Evolution API, Twilio o Meta Cloud API. Las claves viven solo en variables de entorno.</span></div></div></fieldset>
   {form.mode==='smtp'&&<fieldset><legend>Servicio de envío</legend><div className="notification-fields">
    <label>Servidor SMTP<input value={form.smtp.host} maxLength={253} placeholder="Nombre del servidor autorizado" required onChange={e=>smtp({host:e.target.value})}/></label>
    <label>Puerto<input type="number" min={1} max={65535} value={form.smtp.port} required onChange={e=>smtp({port:Number(e.target.value)})}/></label>
    <label>Cifrado<select value={form.smtp.security} onChange={e=>smtp({security:e.target.value as Smtp['security']})}><option value="starttls">STARTTLS</option><option value="tls">TLS desde la conexión</option></select></label>
    <label>Nombre del remitente<input value={form.smtp.from_name} minLength={1} maxLength={80} required onChange={e=>smtp({from_name:e.target.value})}/></label>
    <label>Correo del remitente<input type="email" value={form.smtp.from_address} maxLength={254} required onChange={e=>smtp({from_address:e.target.value})}/></label>
    <label>Usuario SMTP<input value={form.smtp.username} autoComplete="off" maxLength={254} placeholder="Si el servidor requiere autenticación" onChange={e=>smtp({username:e.target.value})}/></label>
    <label>Contraseña SMTP<input type="password" value={password} autoComplete="new-password" maxLength={1024} placeholder={form.smtp.password_set?'Guardada; deja vacío para conservar':'Contraseña de la cuenta de envío'} onChange={e=>{setPassword(e.target.value);setDirty(true);}}/><small>La clave se guarda cifrada y nunca se devuelve a la pantalla.</small></label>
   </div>{form.smtp.password_set&&<label className="notification-check"><input type="checkbox" checked={clearPassword} onChange={e=>{setClearPassword(e.target.checked);setDirty(true);}}/> Eliminar la contraseña guardada</label>}<p className="notification-help">Utiliza el servidor, el puerto y el tipo de cifrado indicados por la OTI. Si cambias la cuenta o el servidor, vuelve a ingresar su contraseña.</p></fieldset>}
   <fieldset><legend>Avisos que se enviarán</legend><div className="notification-event-grid">{eventOptions.map(([id,name])=><label key={id} className="notification-check"><input type="checkbox" checked={form.events.includes(id)} onChange={e=>change({events:e.target.checked?[...form.events,id]:form.events.filter(x=>x!==id)})}/>{name}</label>)}</div><label className="notification-check notification-recovery"><input type="checkbox" checked={form.notify_recovery} onChange={e=>change({notify_recovery:e.target.checked})}/> Avisar también cuando el equipo o la condición se recupere</label></fieldset>
   {error&&<div className="error" role="alert"><AlertTriangle size={17}/>{error}</div>}{message&&<div className="notification-notice success" role="status"><CheckCircle2 size={18}/>{message}</div>}
   <div className="notification-save"><span><ShieldCheck size={16}/> Solo el administrador puede modificar estos datos.</span><button className="btn primary" disabled={busy||testing}>{busy?'Guardando…':'Guardar notificaciones'}</button></div>
  </form>
  <div className="notification-test"><h3>Comprobar el envío</h3><p>Prueba los canales con la configuración guardada.</p>
  <form onSubmit={test}><label>Destinatario de correo<select required value={testRecipient} onChange={e=>setTestRecipient(e.target.value)}><option value="" disabled>Selecciona una dirección</option>{saved?.recipients.filter(r=>r.active).map(r=><option value={r.email} key={r.email}>{r.name?r.name+' · ':''}{r.email}</option>)}</select></label><button className="btn" disabled={testing||busy||dirty||!testRecipient}><Send size={16}/>{testing?'Enviando…':'Probar correo'}</button><button type="button" className="btn" disabled={testingWhatsapp||busy||dirty||!saved?.whatsapp_enabled||!saved.whatsapp_phone} onClick={()=>void testWhatsapp()}><Send size={16}/>{testingWhatsapp?'Enviando…':'Probar WhatsApp'}</button></form>
   {dirty&&<p className="notification-help">Guarda los cambios antes de probar el envío.</p>}{testMessage&&<div className="notification-notice" role="status">{testMessage}</div>}
  </div>
  <div className="card-heading notification-history-heading"><div><h3>Últimos intentos de entrega</h3><p>“Aceptado” indica que el servidor recibió el mensaje; para correo real, confirma su llegada en el buzón de destino.</p></div><button type="button" className="icon-button" aria-label="Actualizar historial de correo" onClick={history}><RefreshCw size={16}/></button></div>
  <div className="table-scroll"><table><thead><tr><th>Fecha y hora</th><th>Mensaje</th><th>Entrega</th><th>Resultado</th></tr></thead><tbody>{deliveries.slice(0,8).map(d=><tr key={d.id}><td>{new Date(d.updated_at*1000).toLocaleString('es-PE')}</td><td><strong>{d.subject}</strong><small className="notification-history-detail">{d.detail}</small></td><td>{d.mode==='local'?'Buzón local':d.mode==='whatsapp'?'WhatsApp':'SMTP'}</td><td><span className={'status '+(d.status==='sent'?'good':d.status==='failed'||d.status==='partial'?'bad':'warn')}>{statusNames[d.status]||d.status}</span></td></tr>)}</tbody></table>{!deliveries.length&&<p className="notification-empty">Aún no se han registrado entregas con esta versión.</p>}</div>
 </section>;
}
