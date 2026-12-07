import {FormEvent,useEffect,useState} from 'react';
import {Link} from 'react-router-dom';
import {Activity,ChevronRight,Edit2,RefreshCw,Plus,Radio,Trash2,Wifi} from 'lucide-react';
import {api} from './api';
import './equipment.css';

type Kind='Switch'|'Access Point';
type Protocol='gNMI'|'SNMPv2c'|'SNMPv3'|'RESTCONF API';
type Equipment={
	id:string;name:string;equipment_type:Kind;role:string;vendor:string;model:string;faculty:string;
	management_ip:string;subnet_or_vlan:string;monitoring_port:number;protocol:Protocol;
	gnmi_tls_skip_verify:boolean;gnmi_sample_interval:number;gnmi_paths:string[];
	cpu_oid:string|null;temperature_oid:string|null;
	controller_id:string|null;credentials_set:boolean;controller_state:string;connected_clients:number|null;
	last_probe:number|null;last_probe_status:string;
};
type Controller={id:string;name:string;management_ip:string;port:number;access_point_path:string;credentials_set:boolean};
type Faculty={id:string;name:string;description:string;zones_count:number;equipment_count:number};
type Zone={id:string;name:string;faculty_id:string;faculty_name:string;description:string;building:string;floor:string;equipment_count:number};
type Draft=Omit<Equipment,'id'|'credentials_set'|'controller_state'|'connected_clients'|'last_probe'|'last_probe_status'> & {
	username:string;password:string;community:string;auth_password:string;privacy_password:string;
};
type ControllerDraft={name:string;management_ip:string;port:number;username:string;password:string;access_point_path:string};
const DEFAULT_GNMI_PATHS=[
	'openconfig:/system/state',
	'openconfig:/system/memory/state',
	'openconfig:/components/component/cpu/utilization/state',
	'openconfig:/interfaces/interface/state',
];
const defaults:Record<Protocol,number>={'gNMI':57400,'SNMPv2c':161,'SNMPv3':161,'RESTCONF API':443};
const initial=(kind:Kind):Draft=>({name:'',equipment_type:kind,role:kind==='Switch'?'Acceso':'AP',vendor:'',model:'',faculty:'',management_ip:'',subnet_or_vlan:'',monitoring_port:57400,protocol:'gNMI',gnmi_tls_skip_verify:false,gnmi_sample_interval:10,gnmi_paths:[...DEFAULT_GNMI_PATHS],cpu_oid:null,temperature_oid:null,controller_id:null,username:'',password:'',community:'',auth_password:'',privacy_password:''});
const controllerInitial=():ControllerDraft=>({name:'',management_ip:'',port:443,username:'',password:'',access_point_path:'/restconf/data/Cisco-IOS-XE-wireless-access-point-oper:access-point-oper-data'});
const cleanDraft=(item:Equipment):Draft=>({...initial(item.equipment_type),...item,gnmi_paths:item.gnmi_paths?.length?item.gnmi_paths:[...DEFAULT_GNMI_PATHS],username:'',password:'',community:'',auth_password:'',privacy_password:''});
const errorText=(error:unknown)=>error instanceof Error?error.message:'No se pudo completar la operación.';

export default function EquipmentList({kind,canCreate,canEdit,canDelete,canSync}:{kind:Kind;canCreate:boolean;canEdit:boolean;canDelete:boolean;canSync:boolean}){
	const [items,setItems]=useState<Equipment[]>([]),[controllers,setControllers]=useState<Controller[]>([]);
	const [faculties,setFaculties]=useState<Faculty[]>([]),[zones,setZones]=useState<Zone[]>([]);
	const [loading,setLoading]=useState(true),[error,setError]=useState(''),[notice,setNotice]=useState('');
	const [draft,setDraft]=useState<Draft|null>(null),[editing,setEditing]=useState<string|null>(null);
	const [controllerDraft,setControllerDraft]=useState<ControllerDraft|null>(null),[editingController,setEditingController]=useState<string|null>(null);
	const [busy,setBusy]=useState(false),[testing,setTesting]=useState(false),[query,setQuery]=useState('');
	async function refresh(){
		try{
			const response=await api<{equipment:Equipment[]}>('/equipment');
			setItems(response.equipment.filter(item=>item.equipment_type===kind));
			if((canCreate||canEdit||canDelete||canSync)&&kind==='Access Point')setControllers((await api<{controllers:Controller[]}>('/controllers')).controllers);
			const [fRes,zRes]=await Promise.all([
				api<{faculties:Faculty[]}>('/faculties'),
				api<{zones:Zone[]}>('/zones'),
			]);
			setFaculties(fRes.faculties);
			setZones(zRes.zones);
			setError('');
		}
		catch(e){setError(errorText(e));}finally{setLoading(false);}
	}
	useEffect(()=>{void refresh();},[kind,canEdit]);
	const filtered=items.filter(item=>(item.name+' '+item.model+' '+item.vendor+' '+item.faculty+' '+item.management_ip).toLowerCase().includes(query.toLowerCase()));
	function begin(item?:Equipment){setEditing(item?.id||null);setDraft(item?cleanDraft(item):initial(kind));setNotice('');setError('');}
	function editController(item?:Controller){setEditingController(item?.id||null);setControllerDraft(item?{...item,username:'',password:''}:controllerInitial());setNotice('');setError('');}
	function change<K extends keyof Draft>(key:K,value:Draft[K]){setDraft(current=>current?{...current,[key]:value}:current);}
	function payload(value:Draft){return {...value,gnmi_paths:value.gnmi_paths.map(s=>s.trim()).filter(Boolean),password:value.password||undefined,community:value.community||undefined,auth_password:value.auth_password||undefined,privacy_password:value.privacy_password||undefined};}
	async function testConnection(){
		if(!draft)return;setTesting(true);setError('');setNotice('');
		try{const result=await api<{available:boolean;message:string}>('/equipment/test-connection','POST',payload(draft));setNotice(result.message);if(!result.available)setError(result.message);}
		catch(e){setError(errorText(e));}finally{setTesting(false);}
	}
	async function save(e:FormEvent){
		e.preventDefault();if(!draft)return;setBusy(true);setError('');
		try{await api('/equipment'+(editing?'/'+editing:''),editing?'PUT':'POST',payload(draft));setDraft(null);setNotice('Equipo guardado.');await refresh();}
		catch(e){setError(errorText(e));}finally{setBusy(false);}
	}
	async function remove(item:Equipment){
		if(!window.confirm('¿Eliminar '+item.name+' del inventario?'))return;
		try{await api('/equipment/'+item.id,'DELETE',{});setNotice('Equipo eliminado.');await refresh();}catch(e){setError(errorText(e));}
	}
	async function readNow(item:Equipment){
		setError('');setNotice('');
		try{const result=await api<{available:boolean;message:string}>('/equipment/'+item.id+'/read-now','POST',{});setNotice(item.name+': '+result.message);await refresh();}
		catch(e){setError(errorText(e));}
	}
	async function saveController(e:FormEvent){
		e.preventDefault();if(!controllerDraft)return;setBusy(true);setError('');
		try{await api('/controllers'+(editingController?'/'+editingController:''),editingController?'PUT':'POST',{...controllerDraft,password:controllerDraft.password||undefined});setControllerDraft(null);setNotice('Controlador guardado.');await refresh();}
		catch(e){setError(errorText(e));}finally{setBusy(false);}
	}
	async function testController(){
		if(!controllerDraft)return;setTesting(true);setError('');setNotice('');
		try{const result=await api<{available:boolean;message:string}>('/controllers/test-connection','POST',controllerDraft);setNotice(result.message);if(!result.available)setError(result.message);}
		catch(e){setError(errorText(e));}finally{setTesting(false);}
	}
	async function sync(controller:Controller){
		setBusy(true);setError('');setNotice('');
		try{const result=await api<{imported:number}>('/controllers/'+controller.id+'/sync','POST',{});setNotice('Sincronización terminada: '+result.imported+' AP importados o actualizados.');await refresh();}
		catch(e){setError(errorText(e));}finally{setBusy(false);}
	}
	async function removeController(controller:Controller){
		if(!window.confirm('¿Eliminar el controlador '+controller.name+'?'))return;
		try{await api('/controllers/'+controller.id,'DELETE',{});setNotice('Controlador eliminado.');await refresh();}catch(e){setError(errorText(e));}
	}
	return <section className="card equipment-panel">
		<div className="card-heading"><div><h3>{kind==='Switch'?'Switches registrados':'Access Points registrados'}</h3><p>Inventario persistente y credenciales protegidas en el servidor.</p></div><div className="equipment-heading-actions"><button className="icon-button" aria-label="Actualizar equipos" onClick={()=>void refresh()}><RefreshCw size={17}/></button>{canCreate&&<button className="btn primary" onClick={()=>begin()}><Plus size={16}/> Registrar equipo</button>}</div></div>
		{error&&<div className="error equipment-message" role="alert">{error}</div>}{notice&&<p className="equipment-notice" role="status">{notice}</p>}
		<div className="equipment-toolbar"><input aria-label="Buscar en equipos" placeholder="Buscar nombre, marca, zona o IP…" value={query} onChange={event=>setQuery(event.target.value)}/><span>{filtered.length} equipos</span></div>
		<div className="table-scroll"><table className="device-table equipment-table"><thead><tr><th>Equipo</th><th>IP de gestión · VLAN</th><th>Facultad / zona</th><th>Estado / AP</th><th>Protocolo</th><th>Acciones</th></tr></thead><tbody>
			{filtered.map(item=><tr key={item.id}><td><Link className="device-name" to={'/equipo/'+item.id}><span className={'device-icon '+(kind==='Access Point'?'wifi':'')}>{kind==='Access Point'?<Wifi size={18}/>:<Radio size={18}/>}</span><span><strong>{item.name}</strong><small>{item.role} · {item.vendor} {item.model}</small></span></Link></td>
				<td><strong>{item.management_ip} · {item.subnet_or_vlan} · {item.protocol}</strong><small className="equipment-subline">Puerto {item.monitoring_port}{item.protocol==='gNMI'&&item.gnmi_tls_skip_verify?' · TLS Skip Verify':''}</small></td><td>{item.faculty}</td>
				<td>{kind==='Access Point'?<span>{item.controller_state||item.last_probe_status}{item.connected_clients!=null&&<small className="equipment-subline">{item.connected_clients} clientes</small>}</span>:item.last_probe_status==='available'?'Disponible':item.last_probe_status==='unavailable'?'Sin respuesta':'Sin prueba'}</td>
				<td>{item.protocol}{item.protocol==='gNMI'?` (${item.gnmi_sample_interval||10}s)`:''}</td><td><div className="equipment-row-actions">{canSync&&<button className="icon-button" title="Forzar lectura ahora" aria-label={'Forzar lectura de '+item.name} onClick={()=>void readNow(item)}><Activity size={16}/></button>}{canEdit&&<button className="icon-button" title="Editar equipo" aria-label={'Editar '+item.name} onClick={()=>begin(item)}><Edit2 size={16}/></button>}{canDelete&&<button className="icon-button danger" title="Eliminar equipo" aria-label={'Eliminar '+item.name} onClick={()=>void remove(item)}><Trash2 size={16}/></button>}<Link className="icon-button" aria-label={'Ver detalle de '+item.name} to={'/equipo/'+item.id}><ChevronRight size={18}/></Link></div></td>
			</tr>)}</tbody></table>{loading&&<p className="equipment-empty">Cargando equipos…</p>}{!loading&&!filtered.length&&<div className="equipment-empty">No hay equipos registrados{query?' con ese criterio.':'.'}</div>}</div>
		{kind==='Access Point'&&(canCreate||canEdit||canDelete||canSync)&&<section className="controller-panel"><div className="card-heading"><div><h3>Controladores Cisco</h3><p>Registra un EWC o Catalyst 9800 y sincroniza sus AP mediante RESTCONF.</p></div>{canCreate&&<button className="btn" onClick={()=>editController()}><Plus size={15}/> Registrar controlador</button>}</div>{controllers.map(controller=><div className="controller-row" key={controller.id}><span><strong>{controller.name}</strong><small>{controller.management_ip}:{controller.port}</small></span><div>{canSync&&<button className="btn" disabled={busy} onClick={()=>void sync(controller)}><RefreshCw size={15}/> Sincronizar APs</button>}{canEdit&&<button className="icon-button" aria-label={'Editar '+controller.name} onClick={()=>editController(controller)}><Edit2 size={16}/></button>}{canDelete&&<button className="icon-button danger" aria-label={'Eliminar '+controller.name} onClick={()=>void removeController(controller)}><Trash2 size={16}/></button>}</div></div>)}{!controllers.length&&<p className="equipment-empty">No hay controladores registrados.</p>}</section>}
		{draft&&<div className="modal-backdrop" onMouseDown={event=>{if(event.target===event.currentTarget)setDraft(null);}}><section className="modal equipment-modal" role="dialog" aria-modal="true" aria-label={editing?'Editar equipo':'Registrar equipo'}><div className="card-heading"><h2>{editing?'Editar equipo':'Registrar equipo'}</h2><button className="icon-button" onClick={()=>setDraft(null)} aria-label="Cerrar">×</button></div><form className="modal-form equipment-form" onSubmit={save}>
			<div className="equipment-fields"><label>Nombre / Hostname<input value={draft.name} onChange={e=>change('name',e.target.value)} maxLength={100} required/></label><label>Tipo<select value={draft.equipment_type} disabled onChange={e=>{const type=e.target.value as Kind;change('equipment_type',type);change('role',type==='Switch'?'Acceso':'AP');}}><option>Switch</option><option>Access Point</option></select></label><label>Rol<select value={draft.role} onChange={e=>change('role',e.target.value)}>{(draft.equipment_type==='Switch'?['Core','Distribución','Acceso']:['AP']).map(role=><option key={role}>{role}</option>)}</select></label><label>Marca<input value={draft.vendor} onChange={e=>change('vendor',e.target.value)} maxLength={80} required/></label><label>Modelo<input value={draft.model} onChange={e=>change('model',e.target.value)} maxLength={100}/></label><label>Facultad / zona<select value={draft.faculty} onChange={e=>change('faculty',e.target.value)} required><option value="">Selecciona facultad / zona</option>{faculties.map(f=>(
				<optgroup key={f.id} label={f.name}>
					<option value={f.name}>{f.name} (facultad)</option>
					{zones.filter(z=>z.faculty_id===f.id).map(z=>(
						<option key={z.id} value={z.name}>{'— ' + z.name + (z.building ? ' · ' + z.building : '') + (z.floor ? ' · Piso ' + z.floor : '')}</option>
					))}
				</optgroup>
			))}{zones.filter(z=>!faculties.some(f=>f.id===z.faculty_id)).map(z=>(
				<option key={z.id} value={z.name}>{z.faculty_name} — {z.name} (zona sin facultad asociada)</option>
			))}</select></label><label>IP de gestión<input value={draft.management_ip} onChange={e=>change('management_ip',e.target.value)} placeholder="192.168.40.11" inputMode="url" required/></label><label>Máscara/subred o VLAN<input value={draft.subnet_or_vlan} onChange={e=>change('subnet_or_vlan',e.target.value)} placeholder="VLAN 40 o 255.255.255.0" required/></label><label>{draft.protocol==='gNMI'?'Puerto gNMI (57400 / 9339)':'Puerto monitoreo'}<input type="number" min={1} max={65535} value={draft.monitoring_port} onChange={e=>change('monitoring_port',Number(e.target.value))} required/></label><label>Protocolo<select value={draft.protocol} onChange={e=>{const protocol=e.target.value as Protocol;change('protocol',protocol);change('monitoring_port',defaults[protocol]);}}>{(['gNMI','SNMPv2c','SNMPv3','RESTCONF API'] as Protocol[]).map(protocol=><option key={protocol}>{protocol}</option>)}</select></label>
			{draft.controller_id?<p className="equipment-security-note">La prueba de conexión se realizará mediante el controlador maestro registrado; no se duplican sus credenciales en este AP.</p>:draft.protocol==='SNMPv2c'?<label>Comunidad SNMP<input type="password" autoComplete="new-password" value={draft.community} onChange={e=>change('community',e.target.value)} placeholder={editing?'Guardada; deja vacío para conservar':'Comunidad SNMP'} required={!editing}/></label>:<><label>Usuario<input autoComplete="off" value={draft.username} onChange={e=>change('username',e.target.value)} required={!editing||draft.protocol==='SNMPv3'}/></label>{draft.protocol==='SNMPv3'?<><label>Contraseña autenticación<input type="password" autoComplete="new-password" value={draft.auth_password} onChange={e=>change('auth_password',e.target.value)} placeholder={editing?'Guardada; deja vacío para conservar':'Contraseña auth'} required={!editing}/></label><label>Contraseña privacidad<input type="password" autoComplete="new-password" value={draft.privacy_password} onChange={e=>change('privacy_password',e.target.value)} placeholder={editing?'Guardada; deja vacío para conservar':'Contraseña privacy'} required={!editing}/></label></>:<label>Contraseña<input type="password" autoComplete="new-password" value={draft.password} onChange={e=>change('password',e.target.value)} placeholder={editing?'Guardada; deja vacío para conservar':'Contraseña'} required={!editing}/></label>}</>} 
			{draft.equipment_type==='Access Point'&&<label>Controlador maestro<select value={draft.controller_id||''} onChange={e=>{const controllerId=e.target.value||null;change('controller_id',controllerId);if(controllerId){change('protocol','RESTCONF API');change('monitoring_port',443);}}}><option value="">Acceso directo al AP</option>{controllers.map(controller=><option key={controller.id} value={controller.id}>{controller.name} · {controller.management_ip}</option>)}</select></label>}
			{draft.protocol==='gNMI'&&!draft.controller_id&&<><label>Intervalo de muestreo gNMI (s)<input type="number" min={5} max={300} value={draft.gnmi_sample_interval} onChange={e=>change('gnmi_sample_interval',Number(e.target.value)||10)} required/></label><label className="checkbox equipment-checkbox"><input type="checkbox" checked={draft.gnmi_tls_skip_verify} onChange={e=>change('gnmi_tls_skip_verify',e.target.checked)}/> <span>TLS Skip Verify (omitir verificación de certificado autofirmado en laboratorio)</span></label><label className="equipment-full-field">Rutas de suscripción gNMI (OpenConfig / Cisco YANG)<textarea rows={4} value={draft.gnmi_paths.join('\n')} onChange={e=>change('gnmi_paths',e.target.value.split(/\r?\n/))} placeholder={DEFAULT_GNMI_PATHS.join('\n')}/><small className="equipment-security-note">Una ruta por línea (ej. openconfig:/system/state o Cisco-IOS-XE-wireless-client-oper:/client-oper-data/common-oper-data).</small></label></>} 
			{(draft.protocol==='SNMPv2c'||draft.protocol==='SNMPv3')&&<><label>OID CPU (opcional)<input value={draft.cpu_oid||''} onChange={e=>change('cpu_oid',e.target.value||null)} placeholder="1.3.6.1.4.1.…"/></label><label>OID temperatura (opcional)<input value={draft.temperature_oid||''} onChange={e=>change('temperature_oid',e.target.value||null)} placeholder="1.3.6.1.4.1.…"/></label><p className="equipment-security-note">Los OID de CPU y temperatura varían por fabricante/modelo; consulta la MIB correspondiente antes de configurarlos.</p></>} 
			</div><p className="equipment-security-note">Las credenciales se cifran en el servidor y no vuelven a mostrarse. Solo se consulta la IP ingresada; no se exploran subredes.</p>{error&&<div className="error" role="alert">{error}</div>}{notice&&<p className="equipment-notice">{notice}</p>}<div className="form-actions"><button type="button" className="btn" disabled={testing||busy} onClick={()=>void testConnection()}>{testing?'Probando…':'Probar conexión'}</button><button type="button" className="btn" onClick={()=>setDraft(null)}>Cancelar</button><button className="btn primary" disabled={busy||testing}>{busy?'Guardando…':'Guardar equipo'}</button></div>
		</form></section></div>}
		{controllerDraft&&<div className="modal-backdrop" onMouseDown={event=>{if(event.target===event.currentTarget)setControllerDraft(null);}}><section className="modal equipment-modal" role="dialog" aria-modal="true" aria-label="Configurar controlador Cisco"><div className="card-heading"><h2>{editingController?'Editar controlador':'Registrar controlador Cisco'}</h2><button className="icon-button" onClick={()=>setControllerDraft(null)} aria-label="Cerrar">×</button></div><form className="modal-form equipment-form" onSubmit={saveController}><div className="equipment-fields"><label>Nombre<input value={controllerDraft.name} onChange={e=>setControllerDraft({...controllerDraft,name:e.target.value})} required/></label><label>IP de gestión<input value={controllerDraft.management_ip} onChange={e=>setControllerDraft({...controllerDraft,management_ip:e.target.value})} required/></label><label>Puerto HTTPS<input type="number" min={1} max={65535} value={controllerDraft.port} onChange={e=>setControllerDraft({...controllerDraft,port:Number(e.target.value)})} required/></label><label>Usuario RESTCONF<input value={controllerDraft.username} onChange={e=>setControllerDraft({...controllerDraft,username:e.target.value})} required/></label><label>Contraseña RESTCONF<input type="password" autoComplete="new-password" value={controllerDraft.password} onChange={e=>setControllerDraft({...controllerDraft,password:e.target.value})} placeholder={editingController?'Guardada; deja vacío para conservar':'Contraseña RESTCONF'} required={!editingController}/></label><label>Ruta RESTCONF de AP<input value={controllerDraft.access_point_path} onChange={e=>setControllerDraft({...controllerDraft,access_point_path:e.target.value})} required/></label></div><p className="equipment-security-note">Se exige HTTPS con verificación de certificado. La ruta YANG puede depender de la versión IOS XE.</p>{error&&<div className="error" role="alert">{error}</div>}<div className="form-actions"><button type="button" className="btn" disabled={testing||busy} onClick={()=>void testController()}>{testing?'Probando…':'Probar conexión'}</button><button type="button" className="btn" onClick={()=>setControllerDraft(null)}>Cancelar</button><button className="btn primary" disabled={busy||testing}>{busy?'Guardando…':'Guardar controlador'}</button></div></form></section></div>}
	</section>;
}