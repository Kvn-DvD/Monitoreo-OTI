import {FormEvent,useState} from 'react';
import {Globe,HeartPulse,RefreshCw,Timer,Trash2,Wifi} from 'lucide-react';
import {api,number} from './api';
import {useLoad} from './useLoad';
import {ErrorBox,Notice} from './ui';

type Check={
  id:string;name:string;check_type:'http'|'dns';target:string;expected_status:number|null;
  timeout_sec:number;faculty_zona:string;enabled:boolean;dns_server:string;
  state:'online'|'lento'|'caido'|'sin_datos';result_code:number|null;latency_ms:number|null;
};
type Payload={checks:Check[];summary:{total:number;enabled:number;online:number;slow:number;down:number;avg_latency_ms:number|null}};

const labels:{[key:string]:string}={online:'Online',lento:'Lento',caido:'Caído',sin_datos:'Sin datos'};
const tones:{[key:string]:string}={online:'good',lento:'warn',caido:'bad',sin_datos:''};

function Badge({state}:{state:string}){return <span className={'status '+(tones[state]??'')}><i/>{labels[state]??state}</span>;}

export default function SyntheticChecks({canEdit}:{canEdit:boolean}){
  const {data,error,refresh}=useLoad<Payload>('/synthetic-checks',10000);
  const [name,setName]=useState(''),[type,setType]=useState<'http'|'dns'>('http');
  const [target,setTarget]=useState('https://unsm.edu.pe'),[expected,setExpected]=useState('200');
  const [timeout,setTimeout]=useState('5'),[zona,setZona]=useState(''),[dnsServer,setDnsServer]=useState('1.1.1.1');
  const [busy,setBusy]=useState(false),[message,setMessage]=useState(''),[formError,setFormError]=useState('');

  async function submit(event:FormEvent){
    event.preventDefault();setBusy(true);setMessage('');setFormError('');
    try{
      await api('/synthetic-checks','POST',{
        name,
        check_type:type,
        target:target.trim(),
        expected_status:type==='http'?Number(expected)||200:null,
        timeout_sec:Number(timeout)||5,
        faculty_zona:zona.trim(),
        dns_server:type==='dns'?dnsServer.trim():'',
        enabled:true,
      });
      setMessage('Check registrado. Telegraf lo tomará en el próximo ciclo de recolección.');
      setName('');
      await refresh();
    }catch(e){setFormError((e as Error).message);}
    finally{setBusy(false);}
  }

  async function remove(item:Check){
    if(!window.confirm('¿Eliminar el check "'+item.name+'"?'))return;
    setMessage('');setFormError('');
    try{await api('/synthetic-checks/'+item.id,'DELETE');await refresh();}
    catch(e){setFormError((e as Error).message);}
  }

  const summary=data?.summary;
  const checks=data?.checks||[];
  return <>
    <div className="page-intro">
      <div><span className="eyebrow">MONITOREO SINTÉTICO</span><h1>Servicios Web / DNS</h1><p>Comprobaciones HTTP, HTTPS y DNS ejecutadas por Telegraf desde la red de monitoreo.</p></div>
      <button className="btn" onClick={refresh}><RefreshCw size={16}/> Actualizar</button>
    </div>
    <ErrorBox text={error||formError}/>
    {message&&<Notice>{message}</Notice>}
    <div className="stats-grid" style={{gridTemplateColumns:'repeat(3,minmax(0,1fr))'}}>
      <div className="stat-card green"><div><p>Servicios activos</p><strong>{summary?.enabled??0}</strong><small>{summary?.online??0} responden con normalidad</small></div><span className="stat-icon"><Globe size={22}/></span></div>
      <div className="stat-card blue"><div><p>Latencia promedio</p><strong>{number(summary?.avg_latency_ms??null,' ms',0)}</strong><small>Media de las últimas muestras</small></div><span className="stat-icon"><Timer size={22}/></span></div>
      <div className="stat-card amber"><div><p>Caídos</p><strong>{summary?.down??0}</strong><small>{summary?.slow??0} en estado lento</small></div><span className="stat-icon"><HeartPulse size={22}/></span></div>
    </div>
    {canEdit&&<section className="card settings-card">
      <div className="card-heading"><div><h3>Nuevo check sintético</h3><p>Los checks HTTP esperan el código indicado; los DNS esperan una respuesta sin error.</p></div></div>
      <form onSubmit={submit} style={{display:'grid',gridTemplateColumns:'repeat(auto-fit,minmax(170px,1fr))',gap:'12px',alignItems:'end'}}>
        <label>Nombre<input value={name} onChange={e=>setName(e.target.value)} placeholder="Portal Web UNSM" minLength={2} maxLength={120} required/></label>
        <label>Tipo<select value={type} onChange={e=>{const value=e.target.value as 'http'|'dns';setType(value);setTarget(value==='http'?'https://unsm.edu.pe':'unsm.edu.pe');}}><option value="http">HTTP / HTTPS</option><option value="dns">DNS</option></select></label>
        <label>{type==='http'?'URL':'Dominio'}<input value={target} onChange={e=>setTarget(e.target.value)} placeholder={type==='http'?'https://unsm.edu.pe':'unsm.edu.pe'} required/></label>
        {type==='http'
          ?<label>Código esperado<input type="number" min={100} max={599} value={expected} onChange={e=>setExpected(e.target.value)}/></label>
          :<label>Servidor DNS<input value={dnsServer} onChange={e=>setDnsServer(e.target.value)} placeholder="1.1.1.1"/></label>}
        <label>Tiempo límite (s)<input type="number" min={1} max={60} value={timeout} onChange={e=>setTimeout(e.target.value)}/></label>
        <label>Facultad / zona (opcional)<input value={zona} onChange={e=>setZona(e.target.value)} maxLength={120} placeholder="FISI"/></label>
        <button className="btn primary" disabled={busy}>{busy?'Guardando':'Registrar check'}</button>
      </form>
    </section>}
    <section className="card">
      <div className="card-heading"><div><h3>Checks configurados</h3><p>Estado actual consultado en Prometheus.</p></div><span className="small-count">{checks.length} registrados</span></div>
      <div className="table-scroll"><table className="device-table">
        <thead><tr><th>Servicio</th><th>Tipo</th><th>Destino</th><th>Estado</th><th>Código</th><th>Latencia</th><th>Zona</th>{canEdit&&<th/>}</tr></thead>
        <tbody>{checks.map(item=><tr key={item.id}>
          <td><span className="device-name"><span className="device-icon">{item.check_type==='http'?<Globe size={18}/>:<Wifi size={18}/>}</span><span><strong>{item.name}</strong><small>{item.enabled?'Activo':'Deshabilitado'}</small></span></span></td>
          <td>{item.check_type.toUpperCase()}</td>
          <td className="muted">{item.target}</td>
          <td><Badge state={item.state}/></td>
          <td>{item.result_code==null?'—':item.result_code}</td>
          <td>{number(item.latency_ms,' ms',1)}</td>
          <td>{item.faculty_zona||'—'}</td>
          {canEdit&&<td><button className="icon-button" aria-label={'Eliminar '+item.name} onClick={()=>remove(item)}><Trash2 size={16}/></button></td>}
        </tr>)}</tbody>
      </table>{!checks.length&&<div className="empty"><Globe/><h3>Sin checks sintéticos</h3><p>Registra un portal, el portal cautivo o el DNS interno para vigilarlos.</p></div>}</div>
    </section>
  </>;
}
