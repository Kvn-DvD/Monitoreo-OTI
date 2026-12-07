import {useState} from 'react';
import {Check,CheckCircle2,ChevronRight,Cpu,FlaskConical,Mail,Network,PlugZap,RefreshCw,Thermometer,Trash2} from 'lucide-react';
import {api,can,User} from './api';
import {useLoad} from './useLoad';
import {ErrorBox,Notice} from './ui';

const scenarios=[
  {id:'normal',name:'Todo en orden',desc:'Restaurar las lecturas normales.',icon:CheckCircle2},
  {id:'cpu',name:'CPU elevada',desc:'Carga alta en Distribución FISI.',icon:Cpu},
  {id:'temperatura',name:'Temperatura alta',desc:'Temperatura alta en Core demo 01.',icon:Thermometer},
  {id:'sin_respuesta',name:'Sin respuesta',desc:'Pérdida de comunicación de un switch.',icon:PlugZap},
  {id:'puerto',name:'Puerto sin enlace',desc:'Un puerto habilitado queda inactivo.',icon:Network},
];

type MailMessage={id:string;subject:string;from:string;to:string;received_at:number;body:string};

export default function Demo({user}:{user:User}){
  const notificationState=useLoad<{mode:string;enabled:boolean}>('/notifications/status',5000);
  const {data,refresh,error}=useLoad<{scenario:string;scenario_name:string}>('/demo',5000);
  const mail=useLoad<{messages:MailMessage[]}>('/mail',5000);
  const [busy,setBusy]=useState(false),[clearing,setClearing]=useState(false);
  const [message,setMessage]=useState(''),[selected,setSelected]=useState<string|null>(null);
  const canChange=can(user,'demo','change_scenario'),canClear=can(user,'demo','clear_inbox');

  async function choose(id:string){
    if(!canChange)return;
    setBusy(true);
    try{
      await api('/demo','POST',{scenario:id});
      await refresh();
      setMessage('Escenario aplicado. Las lecturas se actualizan en unos segundos; el correo espera una condición sostenida.');
    }catch(e){setMessage((e as Error).message);}
    finally{setBusy(false);}
  }
  async function clearInbox(){
    if(!canClear||!window.confirm('¿Vaciar todos los correos del buzón de pruebas?'))return;
    setClearing(true);
    try{
      const result=await api<{cleared:number}>('/mail/clear','POST',{});
      setSelected(null);
      await mail.refresh();
      setMessage('Buzón de pruebas vaciado: '+result.cleared+' mensaje(s) eliminado(s).');
    }catch(e){setMessage((e as Error).message);}
    finally{setClearing(false);}
  }

  const messages=mail.data?.messages||[],chosen=messages.find(m=>m.id===selected);
  return <>
    <div className="page-intro"><div><span className="eyebrow">PRUEBA EL RECORRIDO COMPLETO</span><h1>De una incidencia a una alerta.</h1><p>Cambia un escenario y observa las métricas, los gráficos y el correo de prueba.</p></div><span className="count-pill"><FlaskConical size={15}/> Entorno de demostración</span></div>
    <ErrorBox text={error||mail.error}/>
    <section className="card demo-steps"><div><span>01</span><strong>Simula una incidencia</strong></div><ChevronRight/><div><span>02</span><strong>Observa el panel</strong></div><ChevronRight/><div><span>03</span><strong>Revisa la alerta y el correo</strong></div></section>
    <div className="scenario-grid">{scenarios.map(s=><button key={s.id} className={'scenario '+(data?.scenario===s.id?'active':'')} disabled={busy||!canChange} onClick={()=>choose(s.id)}><span className="scenario-icon"><s.icon size={24}/></span>{data?.scenario===s.id&&<span className="scenario-check"><Check size={14}/></span>}<strong>{s.name}</strong><p>{s.desc}</p></button>)}</div>
    {!canChange&&<Notice>Tu perfil permite consultar la demostración, pero no cambiar escenarios.</Notice>}
    {message&&<Notice>{message}</Notice>}
    <section className="card mailbox">
      <div className="card-heading">
        <div><h3><Mail size={19}/> Buzón de pruebas <span className="small-count">{messages.length}</span></h3><p>Correos generados por Grafana y capturados en este equipo.</p></div>
        <div className="mailbox-heading-actions">
          {canClear&&<button className="btn mailbox-clear" disabled={clearing||!messages.length} onClick={()=>void clearInbox()}><Trash2 size={15}/> {clearing?'Vaciando…':'Vaciar buzón'}</button>}
          <button className="icon-button" onClick={mail.refresh} aria-label="Actualizar buzón"><RefreshCw size={17}/></button>
        </div>
      </div>
      {messages.length?<div className="mail-layout">
        <div className="mail-list">{messages.map(m=><button key={m.id} className={selected===m.id?'selected':''} onClick={()=>setSelected(m.id)}><Mail size={17}/><div><strong>{m.subject}</strong><small>{new Date(m.received_at*1000).toLocaleString('es-PE')}</small></div><ChevronRight size={15}/></button>)}</div>
        <div className="mail-detail">{chosen?<><span className="eyebrow">MENSAJE DE DEMOSTRACIÓN</span><h3>{chosen.subject}</h3><p>De: {chosen.from}<br/>Para: {chosen.to}</p><pre>{chosen.body}</pre></>:<div className="empty"><Mail size={28}/><h3>Selecciona un mensaje</h3><p>Aquí podrás leer el contenido de la notificación.</p></div>}</div>
      </div>:<div className="empty"><Mail size={32}/><h3>Aún no llegaron mensajes</h3><p>Activa CPU elevada o temperatura alta y espera aproximadamente un minuto.</p></div>}
    </section>
    <Notice>{notificationState.data?.mode==='smtp'?'Está seleccionado el envío a correos reales. Las nuevas alertas usan el servicio y los destinatarios guardados en Configuración; este buzón conserva solo los mensajes capturados localmente.':'Está seleccionado el buzón local: los mensajes no salen de este entorno. El administrador puede configurar destinatarios y envío real en Configuración.'}{notificationState.data?.enabled===false&&' Los avisos automáticos están pausados.'}</Notice>
  </>;
}
