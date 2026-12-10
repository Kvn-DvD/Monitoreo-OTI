import {FormEvent,useEffect,useState} from 'react';
import {AlertTriangle,CheckCircle2,Mail,Plus,QrCode,RefreshCw,Send,ShieldCheck,Trash2,Unlink,X} from 'lucide-react';
import {api} from './api';
import './notifications.css';

type Recipient={email:string;name:string;active:boolean};
type Smtp={host:string;port:number;security:'starttls'|'tls';username:string;from_address:string;from_name:string;password_set:boolean};
type Config={enabled:boolean;mode:'local'|'smtp';recipients:Recipient[];events:string[];notify_recovery:boolean;smtp:Smtp;revision:number;whatsapp_enabled:boolean;whatsapp_phone:string};
type Delivery={id:number;updated_at:number;kind:string;mode:string;subject:string;status:string;detail:string;attempts:number};
type WaState='CONNECTED'|'SCAN_QR'|'DISCONNECTED';
type WaStatus={provider:string;configured:boolean;instance:string;state:WaState;phone:string|null;qr:string|null;detail:string|null};
const eventOptions=[['cpu','CPU elevada'],['temperature','Temperatura alta'],['unreachable','Equipo sin respuesta o lecturas vencidas'],['collection','Problemas en la recolección de métricas']];
const eventLabels:Record<string,string>=Object.fromEntries(eventOptions);
const statusNames:Record<string,string>={sent:'Aceptado',partial:'Entrega parcial',failed:'No enviado',queued:'Pendiente',sending:'Enviando',skipped:'Omitido',silenced:'Silenciada',local_logged:'Registrado local'};
function formatPhone(phone?:string|null){
 if(!phone)return '';
 if(/^\+51\d{9}$/.test(phone))return `+51 ${phone.slice(3,6)} ${phone.slice(6,9)} ${phone.slice(9)}`;
 return phone;
}

export default function Notifications({canEdit=true,demoEnabled=true}:{canEdit?:boolean;demoEnabled?:boolean}){
 const [form,setForm]=useState<Config|null>(null),[saved,setSaved]=useState<Config|null>(null);
 const [password,setPassword]=useState(''),[clearPassword,setClearPassword]=useState(false);
 const [dirty,setDirty]=useState(false),[busy,setBusy]=useState(false),[testing,setTesting]=useState(false),[testingWhatsapp,setTestingWhatsapp]=useState(false);
 const [error,setError]=useState(''),[message,setMessage]=useState(''),[testMessage,setTestMessage]=useState('');
 const [testRecipient,setTestRecipient]=useState(''),[deliveries,setDeliveries]=useState<Delivery[]>([]);
 const [wa,setWa]=useState<WaStatus|null>(null),[waOpen,setWaOpen]=useState(false),[waBusy,setWaBusy]=useState(false),[waPoll,setWaPoll]=useState(false),[waError,setWaError]=useState('');
 async function history(){try{setDeliveries((await api<{deliveries:Delivery[]}>('/notifications/deliveries')).deliveries);}catch{/* La carga principal muestra los errores de acceso. */}}
 async function refreshWhatsapp(){
  try{
   const status=await api<WaStatus>('/whatsapp/status');setWa(status);
   if(status.state==='CONNECTED'){
    const c=await api<Config>('/notifications/settings');
    setForm(f=>f?{...f,whatsapp_phone:c.whatsapp_phone,whatsapp_enabled:c.whatsapp_enabled}:c);setSaved(c);
   }
  }catch{/* El estado se reintenta al abrir el vínculo. */}
 }
 useEffect(()=>{
  let mounted=true;
  api<Config>('/notifications/settings').then(c=>{if(mounted){setForm(c);setSaved(c);setTestRecipient(c.recipients.find(r=>r.active)?.email||'');}}).catch(e=>{if(mounted)setError(e.message);});
  void history();void refreshWhatsapp();const timer=setInterval(history,6000);return()=>{mounted=false;clearInterval(timer);};
 },[]);
 useEffect(()=>{
  if(!waOpen||!waPoll)return;
  let alive=true;
  async function tick(){
   try{
    const status=await api<WaStatus>('/whatsapp/status');
    if(!alive)return;setWa(previous=>status.qr||!previous?.qr?status:{...status,qr:previous.qr});
    if(status.state==='CONNECTED'){
     setWaPoll(false);setWaError('');
     setMessage('WhatsApp vinculado: '+(formatPhone(status.phone)||'número detectado')+'. Los avisos y la prueba usarán este número.');
     try{
      const c=await api<Config>('/notifications/settings');
      setForm(f=>f?{...f,whatsapp_phone:c.whatsapp_phone,whatsapp_enabled:c.whatsapp_enabled}:c);setSaved(c);
     }catch{/* El estado ya quedó vinculado; el formulario se recarga al guardar. */}
     setWaOpen(false);
    }
   }catch(e){if(alive)setWaError((e as Error).message);}
  }
  void tick();const timer=setInterval(tick,3000);
  return()=>{alive=false;clearInterval(timer);};
 },[waOpen,waPoll]);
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
  try{
   const result=await api<{delivery:Delivery;ok:boolean;error:string|null}>('/notifications/whatsapp/test','POST',{});
   if(result.ok)setTestMessage(result.delivery?.detail||'Prueba WhatsApp aceptada por el proveedor.');
   else setError(result.error||result.delivery?.detail||'No se pudo enviar la prueba de WhatsApp.');
   await history();
  }
  catch(e){setError((e as Error).message);}finally{setTestingWhatsapp(false);}
 }
 function openWhatsapp(){setWaError('');setWaPoll(false);setWaOpen(true);void refreshWhatsapp();}
 function closeWhatsapp(){if(waBusy)return;setWaOpen(false);setWaPoll(false);setWaError('');}
 async function linkWhatsapp(){
  setWaBusy(true);setWaError('');setMessage('');
  try{const status=await api<WaStatus>('/whatsapp/vincular','POST',{});setWa(status);setWaPoll(true);
   setForm(f=>f?{...f,whatsapp_phone:'',whatsapp_enabled:false}:f);
   setSaved(s=>s?{...s,whatsapp_phone:'',whatsapp_enabled:false}:s);}
  catch(e){setWaError((e as Error).message);}
  finally{setWaBusy(false);}
 }
 async function unlinkWhatsapp(){
  if(!window.confirm('¿Desvincular WhatsApp? Se cerrará la sesión y el número dejará de recibir avisos.'))return;
  setWaBusy(true);setWaError('');setMessage('');
  try{
   const status=await api<WaStatus>('/whatsapp/desvincular','POST',{});
   setWa(status);setWaPoll(false);
   const c=await api<Config>('/notifications/settings');
   setForm(f=>f?{...f,whatsapp_phone:c.whatsapp_phone,whatsapp_enabled:c.whatsapp_enabled}:c);setSaved(c);
   setMessage('WhatsApp desvinculado. No se enviarán avisos por ese canal hasta vincular un número.');
  }catch(e){setWaError((e as Error).message);}
  finally{setWaBusy(false);}
 }
 const waLinked=wa?.state==='CONNECTED',waPhone=wa?.phone||form?.whatsapp_phone||'';
 if(!form)return <section className="card notification-settings"><div className="card-heading"><h3><Mail size={18}/> Notificaciones por correo</h3></div><p className={error?'error':'loading'}>{error||'Cargando la configuración del correo…'}</p></section>;
 return <section className="card notification-settings" aria-labelledby="notifications-title">
  <div className="card-heading"><div><h3 id="notifications-title"><Mail size={19}/> Notificaciones por correo y WhatsApp</h3><p>Los avisos se envían en paralelo por los canales habilitados.</p></div><span className={'notification-badge '+(saved?.mode==='smtp'?'real':'')}>{!saved?.enabled?'Avisos pausados':saved?.mode==='smtp'?'Correo SMTP':'Correo local'}</span></div>
  <form onSubmit={save} className="notification-form">
   <label className="notification-check notification-enable"><input type="checkbox" checked={form.enabled} onChange={e=>change({enabled:e.target.checked})}/><span><strong>Activar avisos automáticos</strong><small>Las pruebas manuales siguen disponibles aunque pauses los avisos.</small></span></label>
   <fieldset><legend>Modo de entrega</legend><div className="notification-modes">
    <label className={'notification-mode '+(form.mode==='local'?'selected':'')}><input type="radio" name="notification-mode" value="local" checked={form.mode==='local'} onChange={()=>change({mode:'local'})}/><span><strong>Buzón local de pruebas</strong><small>{demoEnabled?'Los mensajes se leen en Demostración. No salen de este entorno.':'Modo de prueba local: no envía correos reales ni simula equipos. Requiere el servicio de demostración activo para leer los mensajes.'}</small></span></label>
    <label className={'notification-mode '+(form.mode==='smtp'?'selected':'')}><input type="radio" name="notification-mode" value="smtp" checked={form.mode==='smtp'} onChange={()=>change({mode:'smtp'})}/><span><strong>Correos reales</strong><small>Entrega mediante el servicio SMTP autorizado por la OTI.</small></span></label>
   </div></fieldset>
   {form.mode==='smtp'&&<div className="notification-notice"><AlertTriangle size={18}/><span>{demoEnabled?'El panel continúa con datos simulados. Al guardar este modo, sus alertas también se enviarán a las direcciones activas.':'Las alertas de la red se enviarán a las direcciones activas mediante el servicio SMTP autorizado por la OTI.'}</span></div>}
   <fieldset><legend>Destinatarios</legend><p className="notification-help">Puedes registrar hasta 30 direcciones. Solo recibirán avisos las que estén activas.</p>
    <div className="notification-recipients">{form.recipients.map((r,index)=><div className="notification-recipient" key={index}>
     <div className="recipient-contact">
      <label>Correo / Teléfono<input type="email" value={r.email} maxLength={254} placeholder="correo@destino.com" required onChange={e=>recipient(index,{email:e.target.value})}/></label>
      <label className="recipient-name">Nombre o área<input value={r.name} maxLength={80} placeholder="Ej. Responsable de redes" onChange={e=>recipient(index,{name:e.target.value})}/></label>
     </div>
     <div className="recipient-severity">
      <span>Severidades</span>
      <div className="recipient-chips">{form.events.map(id=><span key={id}>{eventLabels[id]||id}</span>)}</div>
     </div>
     <label className="notification-check"><input type="checkbox" checked={r.active} onChange={e=>recipient(index,{active:e.target.checked})}/> Activo</label>
     <button className="icon-button" type="button" aria-label={'Retirar destinatario '+(r.email||String(index+1))} onClick={()=>change({recipients:form.recipients.filter((_,i)=>i!==index)})}><Trash2 size={17}/></button>
    </div>)}</div>
    <button type="button" className="btn" disabled={form.recipients.length>=30} onClick={()=>change({recipients:[...form.recipients,{name:'',email:'',active:true}]})}><Plus size={16}/> Agregar destinatario</button>
   </fieldset>
   <fieldset className="notification-whatsapp"><legend>WhatsApp</legend>
    <div className={'whatsapp-status '+(waLinked?'linked':'')}>
     <span className="whatsapp-status-icon"><QrCode size={20}/></span>
     <div className="whatsapp-status-copy">
      <strong>{waLinked?formatPhone(waPhone)+' · Conectado':'Sin número vinculado'}</strong>
      <small>{wa?.configured?(waLinked?'Los avisos y la prueba se envían solo a este número.':'Vincula el número que recibirá los avisos desde la interfaz.'):'El proveedor de WhatsApp no está configurado en el servidor.'}</small>
     </div>
     <span className={'notification-badge '+(waLinked?'real':'')}>{waLinked?'Conectado':wa?.state==='SCAN_QR'?'Esperando QR':'Desconectado'}</span>
    </div>
    <div className="whatsapp-actions">
     <button type="button" className="btn" disabled={!canEdit||waBusy||!wa?.configured} onClick={openWhatsapp}><QrCode size={16}/>{waLinked?'Cambiar número':'Vincular WhatsApp'}</button>
     {waLinked&&<button type="button" className="btn" disabled={!canEdit||waBusy} onClick={()=>void unlinkWhatsapp()}><Unlink size={16}/>Desvincular</button>}
    </div>
    <label className="notification-check notification-enable"><input type="checkbox" checked={form.whatsapp_enabled} disabled={!waLinked&&!form.whatsapp_phone} onChange={e=>change({whatsapp_enabled:e.target.checked})}/><span><strong>Enviar también por WhatsApp</strong><small>Solo se usa el número vinculado; no se escribe manualmente.</small></span></label>
    {waError&&!waOpen&&<div className="error" role="alert"><AlertTriangle size={17}/>{waError}</div>}
    <div className="notification-notice"><ShieldCheck size={17}/><span>La sesión y el QR se administran en el servidor. El contenedor de WhatsApp nunca se expone a la red.</span></div>
   </fieldset>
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
   <div className="notification-save"><span><ShieldCheck size={16}/> {canEdit?'Solo un perfil con permiso de configuración puede modificar estos datos.':'Solo lectura: tu perfil no permite modificar estos datos.'}</span><button className="btn primary" disabled={!canEdit||busy||testing}>{busy?'Guardando…':'Guardar notificaciones'}</button></div>
  </form>
  <div className="notification-test"><h3>Comprobar el envío</h3><p>Prueba los canales con la configuración guardada.</p>
  <form onSubmit={test}><label>Destinatario de correo<select required value={testRecipient} onChange={e=>setTestRecipient(e.target.value)}><option value="" disabled>Selecciona una dirección</option>{saved?.recipients.filter(r=>r.active).map(r=><option value={r.email} key={r.email}>{r.name?r.name+' · ':''}{r.email}</option>)}</select></label><button className="btn" disabled={!canEdit||testing||busy||dirty||!testRecipient}><Send size={16}/>{testing?'Enviando…':'Probar correo'}</button><button type="button" className="btn" disabled={!canEdit||testingWhatsapp||busy||dirty||!saved?.whatsapp_enabled||!saved.whatsapp_phone} onClick={()=>void testWhatsapp()}><Send size={16}/>{testingWhatsapp?'Enviando…':'Probar WhatsApp'}</button></form>
   {dirty&&<p className="notification-help">Guarda los cambios antes de probar el envío.</p>}{testMessage&&<div className="notification-notice" role="status">{testMessage}</div>}
  </div>
  <div className="card-heading notification-history-heading"><div><h3>Últimos intentos de entrega</h3><p>“Aceptado” indica que el servidor recibió el mensaje; para correo real, confirma su llegada en el buzón de destino.</p></div><button type="button" className="icon-button" aria-label="Actualizar historial de correo" onClick={history}><RefreshCw size={16}/></button></div>
  <div className="table-scroll"><table><thead><tr><th>Fecha y hora</th><th>Mensaje</th><th>Entrega</th><th>Resultado</th></tr></thead><tbody>{deliveries.slice(0,8).map(d=><tr key={d.id}><td>{new Date(d.updated_at*1000).toLocaleString('es-PE')}</td><td><strong>{d.subject}</strong><small className="notification-history-detail">{d.detail}</small></td><td>{d.mode==='local'?'Buzón local':d.mode==='whatsapp'?'WhatsApp':'SMTP'}</td><td><span className={'status '+(d.status==='sent'?'good':d.status==='failed'||d.status==='partial'?'bad':'warn')}>{statusNames[d.status]||d.status}</span>{d.status==='silenced'&&d.detail?<small className="notification-history-detail">{d.detail}</small>:null}</td></tr>)}</tbody></table>{!deliveries.length&&<p className="notification-empty">Aún no se han registrado entregas con esta versión.</p>}</div>
  {waOpen&&<div className="whatsapp-modal-backdrop" role="presentation" onMouseDown={e=>{if(e.target===e.currentTarget)closeWhatsapp();}}>
   <div className="whatsapp-modal" role="dialog" aria-modal="true" aria-labelledby="whatsapp-modal-title">
    <div className="whatsapp-modal-head"><h3 id="whatsapp-modal-title"><QrCode size={19}/>{waPoll?'Escanea el código QR':'Vincular WhatsApp'}</h3><button type="button" className="icon-button" aria-label="Cerrar" disabled={waBusy} onClick={closeWhatsapp}><X size={18}/></button></div>
    {waBusy?<p className="whatsapp-loading"><RefreshCw size={18}/> Cerrando la sesión anterior y generando el código QR…</p>:<>
     <div className="notification-notice"><AlertTriangle size={18}/><span>Al vincular se cerrará la sesión actual y se reemplazará el número registrado. Solo puede haber un número activo recibiendo avisos.</span></div>
     {waError&&<div className="error" role="alert"><AlertTriangle size={17}/>{waError}</div>}
     {waPoll&&wa?.qr?<>
      <div className="whatsapp-qr"><img src={wa.qr} alt="Código QR para vincular WhatsApp"/></div>
      <p className="whatsapp-instructions">Abre WhatsApp en el teléfono, entra a <strong>Dispositivos vinculados</strong> y elige <strong>Vincular un dispositivo</strong>. La ventana se cerrará sola al conectar.</p>
      <p className="notification-help">El código se renueva cada pocos segundos. Si vence, genera uno nuevo.</p>
      <div className="whatsapp-modal-actions"><button type="button" className="btn" disabled={waBusy} onClick={()=>void linkWhatsapp()}><RefreshCw size={16}/>Generar un QR nuevo</button><button type="button" className="btn" onClick={closeWhatsapp}>Cancelar</button></div>
     </>:waPoll?<>
      <p className="whatsapp-loading"><RefreshCw size={18}/> Esperando el código QR del servidor…</p>
      <div className="whatsapp-modal-actions"><button type="button" className="btn" onClick={()=>void linkWhatsapp()}><RefreshCw size={16}/>Reintentar</button><button type="button" className="btn" onClick={closeWhatsapp}>Cancelar</button></div>
     </>:<>
      <p className="whatsapp-instructions">Genera el código QR y escanéalo con el WhatsApp del número que debe recibir las alertas.</p>
      <div className="whatsapp-modal-actions"><button type="button" className="btn primary" disabled={!wa?.configured} onClick={()=>void linkWhatsapp()}><QrCode size={16}/>Generar código QR</button><button type="button" className="btn" onClick={closeWhatsapp}>Cancelar</button></div>
     </>}
    </>}
   </div>
  </div>}
 </section>;
}
