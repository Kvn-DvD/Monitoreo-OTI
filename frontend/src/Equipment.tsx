import {FormEvent,useEffect,useState} from 'react';
import {Link} from 'react-router-dom';
import {Activity,ChevronRight,ChevronDown,Edit2,RefreshCw,Plus,Radio,Trash2,Wifi,AlertCircle,CheckCircle2,Zap,Network,Search,RotateCcw,X,Loader2,Download,Key,Shield,Upload,FileText,Check,AlertTriangle,Eye} from 'lucide-react';
import {api} from './api';
import './equipment.css';

type Kind='Switch'|'Access Point';
type Protocol='gNMI'|'SNMPv2c'|'SNMPv3'|'RESTCONF API';
type VendorProfile={
	id:string;label:string;vendor:string;device_type:'switch'|'ap'|'both';
	default_protocol:string;oids:{cpu_oid:string|null;temperature_oid:string|null;psu_oids:string[]|null;fan_oids:string[]|null;clients_oid:string|null};
	scale_factors:{temperature:number;cpu:number};description:string;
};
type Equipment={
	id:string;name:string;equipment_type:Kind;role:string;vendor:string;model:string;faculty:string;
	management_ip:string;subnet_or_vlan:string;monitoring_port:number;protocol:Protocol;
	gnmi_tls_skip_verify:boolean;gnmi_sample_interval:number;gnmi_paths:string[];
	cpu_oid:string|null;temperature_oid:string|null;vendor_profile:string;
	controller_id:string|null;credentials_set:boolean;controller_state:string;connected_clients:number|null;
	last_probe:number|null;last_probe_status:string;
};
type Controller={id:string;name:string;vendor:string;management_ip:string;port:number;api_path:string;site_id:string;access_point_path:string;credentials_set:boolean};
type Faculty={id:string;name:string;description:string;zones_count:number;equipment_count:number};
type Zone={id:string;name:string;faculty_id:string;faculty_name:string;description:string;building:string;floor:string;equipment_count:number};
type Draft=Omit<Equipment,'id'|'credentials_set'|'controller_state'|'connected_clients'|'last_probe'|'last_probe_status'> & {
	username:string;password:string;community:string;auth_password:string;privacy_password:string;vendor_profile:string;
};
type ControllerVendor='Cisco'|'TP-Link Omada'|'Aruba'|'Huawei'|'Meraki';
type ControllerDraft={name:string;vendor:ControllerVendor;management_ip:string;port:number;username:string;password:string;api_path:string;site_id:string;access_point_path:string};
const DEFAULT_GNMI_PATHS=[
	'openconfig:/system/state',
	'openconfig:/system/memory/state',
	'openconfig:/components/component/cpu/utilization/state',
	'openconfig:/interfaces/interface/state',
];
const defaults:Record<Protocol,number>={'gNMI':57400,'SNMPv2c':161,'SNMPv3':161,'RESTCONF API':443};
const initial=(kind:Kind):Draft=>({name:'',equipment_type:kind,role:kind==='Switch'?'Acceso':'AP',vendor:'',model:'',faculty:'',management_ip:'',subnet_or_vlan:'',monitoring_port:57400,protocol:'gNMI',gnmi_tls_skip_verify:false,gnmi_sample_interval:10,gnmi_paths:[...DEFAULT_GNMI_PATHS],cpu_oid:null,temperature_oid:null,vendor_profile:'generic',controller_id:null,username:'',password:'',community:'',auth_password:'',privacy_password:''});
const controllerInitial=():ControllerDraft=>({name:'',vendor:'Cisco',management_ip:'',port:443,username:'',password:'',api_path:'/restconf/data/Cisco-IOS-XE-wireless-access-point-oper:access-point-oper-data',site_id:'',access_point_path:'/restconf/data/Cisco-IOS-XE-wireless-access-point-oper:access-point-oper-data'});
const vendorPortDefaults:Record<ControllerVendor,number>={'Cisco':443,'TP-Link Omada':8043,'Aruba':443,'Huawei':443,'Meraki':443};
const vendorApiPathDefaults:Record<ControllerVendor,string>={
	'Cisco':'/restconf/data/Cisco-IOS-XE-wireless-access-point-oper:access-point-oper-data',
	'TP-Link Omada':'https://{ip}:8043',
	'Aruba':'',
	'Huawei':'',
	'Meraki':'',
};
const vendorLabels:Record<ControllerVendor,string>={
	'Cisco':'Cisco (WLC / Catalyst 9800 / EWC)',
	'TP-Link Omada':'TP-Link Omada Controller',
	'Aruba':'Aruba Central / Mobility Controller',
	'Huawei':'Huawei AC / AirEngine',
	'Meraki':'Cisco Meraki',
};
const cleanDraft=(item:Equipment):Draft=>({...initial(item.equipment_type),...item,gnmi_paths:item.gnmi_paths?.length?item.gnmi_paths:[...DEFAULT_GNMI_PATHS],vendor_profile:item.vendor_profile||'generic',username:'',password:'',community:'',auth_password:'',privacy_password:''});
const errorText=(error:unknown)=>error instanceof Error?error.message:'No se pudo completar la operación.';

export default function EquipmentList({kind,canCreate,canEdit,canDelete,canSync}:{kind:Kind;canCreate:boolean;canEdit:boolean;canDelete:boolean;canSync:boolean}){
	const [items,setItems]=useState<Equipment[]>([]),[controllers,setControllers]=useState<Controller[]>([]);
	const [faculties,setFaculties]=useState<Faculty[]>([]),[zones,setZones]=useState<Zone[]>([]);
	const [loading,setLoading]=useState(true),[error,setError]=useState(''),[notice,setNotice]=useState('');
	const [draft,setDraft]=useState<Draft|null>(null),[editing,setEditing]=useState<string|null>(null);
	const [controllerDraft,setControllerDraft]=useState<ControllerDraft|null>(null),[editingController,setEditingController]=useState<string|null>(null);
	const [busy,setBusy]=useState(false),[testing,setTesting]=useState(false),[query,setQuery]=useState('');
const [vendorProfiles,setVendorProfiles]=useState<VendorProfile[]>([]);
const [showAdvancedOids,setShowAdvancedOids]=useState(false);
// Verificación de métricas post-guardado
const [verifying,setVerifying]=useState<string|null>(null);
const [verificationResult,setVerificationResult]=useState<{status:string;message:string;metrics_found:string[]}|null>(null);
// Interfaces discovery modal
type InterfaceData={summary:string;interfaces:{if_index:string;name:string;alias:string;speed_mbps:number;admin_status:string;oper_status:string;status:string;rx_mbps:number;tx_mbps:number}[]};
type InterfaceModalState={open:boolean;deviceId:string|null;deviceName:string;loading:boolean;data:InterfaceData|null};
const [interfaceModal,setInterfaceModal]=useState<InterfaceModalState|null>(null);
// Importación masiva
type BulkImportRow = Record<string, string>;
type BulkImportResult = {total:number;created:number;updated:number;failed:number;errors:{row:number;hostname:string;error:string}[]};
const [bulkImportOpen,setBulkImportOpen]=useState(false);
const [bulkImportStep,setBulkImportStep]=useState<'upload'|'preview'|'confirm'|'result'>('upload');
const [bulkImportFile,setBulkImportFile]=useState<File|null>(null);
const [bulkImportRows,setBulkImportRows]=useState<BulkImportRow[]>([]);
const [bulkImportValidation,setBulkImportValidation]=useState<{valid:number;invalid:number;rows:{row:number;valid:boolean;error?:string;hostname?:string}[]}|null>(null);
const [bulkImportResult,setBulkImportResult]=useState<BulkImportResult|null>(null);
const [bulkImportLoading,setBulkImportLoading]=useState(false);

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
	useEffect(()=>{
		const deviceType=kind==='Switch'?'switch':'ap';
		api<{profiles:VendorProfile[]}>(`/equipment/vendor-profiles?device_type=${deviceType}`)
			.then(r=>setVendorProfiles(r.profiles))
			.catch(()=>setVendorProfiles([]));
	},[kind]);
	const filtered=items.filter(item=>(item.name+' '+item.model+' '+item.vendor+' '+item.faculty+' '+item.management_ip).toLowerCase().includes(query.toLowerCase()));
	function begin(item?:Equipment){setEditing(item?.id||null);setDraft(item?cleanDraft(item):initial(kind));setNotice('');setError('');}
	function editController(item?:Controller){setEditingController(item?.id||null);const v=(item?.vendor as ControllerVendor)||'Cisco';setControllerDraft(item?{...item,vendor:v,port:(item as any).port||vendorPortDefaults[v],api_path:(item as any).api_path||vendorApiPathDefaults[v],site_id:(item as any).site_id||'',username:'',password:''}:controllerInitial());setNotice('');setError('');}
	function change<K extends keyof Draft>(key:K,value:Draft[K]){setDraft(current=>current?{...current,[key]:value}:current);}
	function payload(value:Draft){return {...value,gnmi_paths:value.gnmi_paths.map(s=>s.trim()).filter(Boolean),password:value.password||undefined,community:value.community||undefined,auth_password:value.auth_password||undefined,privacy_password:value.privacy_password||undefined,vendor_profile:value.vendor_profile||'generic'};}
	async function testConnection(){
		if(!draft)return;setTesting(true);setError('');setNotice('');
		try{const result=await api<{available:boolean;message:string}>('/equipment/test-connection','POST',payload(draft));setNotice(result.message);if(!result.available)setError(result.message);}
		catch(e){setError(errorText(e));}finally{setTesting(false);}
	}
	async function verifyEquipment(deviceId: string){
		setVerifying(deviceId);
		setVerificationResult(null);
		try{
			const result = await api<{status:string;message:string;metrics_found:string[]}>(`/equipment/${deviceId}/verify`, 'POST', {});
			setVerificationResult(result);
			// Mostrar notificación según resultado
			if(result.status === 'ok'){
				setNotice('✅ ' + result.message);
			} else if(result.status === 'partial'){
				setError('⚠️ ' + result.message);
			} else {
				setError('❌ ' + result.message);
			}
		} catch(e){
			setError('No se pudo verificar las métricas: ' + errorText(e));
		} finally {
			setVerifying(null);
		}
	}
	async function openInterfaceModal(item: Equipment){
		setInterfaceModal({open:true, deviceId:item.id, deviceName:item.name, loading:true, data:null});
		try{
			const result = await api<InterfaceData>(`/equipment/${item.id}/interfaces`);
			setInterfaceModal((prev): InterfaceModalState | null => prev ? {...prev, loading:false, data:result} : null);
		} catch(e){
			setInterfaceModal((prev): InterfaceModalState | null => prev ? {...prev, loading:false, data:{summary:'Error cargando interfaces', interfaces:[]}} : null);
		}
	}
	async function discoverInterfaces(){
		if(!interfaceModal?.deviceId) return;
		setInterfaceModal((prev): InterfaceModalState | null => prev ? {...prev, loading:true} : null);
		try{
			const deviceId = interfaceModal!.deviceId;
			const result = await api<InterfaceData>(`/equipment/${deviceId}/discover-interfaces`, 'POST', {});
			setInterfaceModal((prev): InterfaceModalState | null => prev ? {...prev, loading:false, data:result} : null);
		} catch(e){
			setInterfaceModal((prev): InterfaceModalState | null => prev ? {...prev, loading:false} : null);
		}
	}
	
	async function downloadCACert(){
		try{
			const res=await fetch('/api/config/ca-cert',{credentials:'same-origin'});
			if(!res.ok)throw new Error('No se pudo descargar el certificado');
			const blob=await res.blob();
			const url=window.URL.createObjectURL(blob);
			const a=document.createElement('a');
			a.href=url;
			a.download='oti-ca.crt';
			document.body.appendChild(a);
			a.click();
			a.remove();
			window.URL.revokeObjectURL(url);
			setNotice('Certificado CA descargado (oti-ca.crt). Importe este archivo en sus switches/controladoras.');
		}catch(e){
			setError('Error descargando CA: '+(e as Error).message);
		}
	}
	
	// --- Importación masiva ---
	async function downloadBulkTemplate(){
		try{
			const res=await fetch('/api/equipment/bulk-template',{credentials:'same-origin'});
			if(!res.ok)throw new Error('No se pudo descargar la plantilla');
			const blob=await res.blob();
			const url=window.URL.createObjectURL(blob);
			const a=document.createElement('a');
			a.href=url;
			a.download='plantilla_equipos_oti.csv';
			document.body.appendChild(a);
			a.click();
			a.remove();
			window.URL.revokeObjectURL(url);
			setNotice('Plantilla CSV descargada (plantilla_equipos_oti.csv).');
		}catch(e){
			setError('Error descargando plantilla: '+(e as Error).message);
		}
	}
	
	function openBulkImportModal(){
		setBulkImportStep('upload');
		setBulkImportFile(null);
		setBulkImportRows([]);
		setBulkImportValidation(null);
		setBulkImportResult(null);
		setBulkImportOpen(true);
	}
	
	function closeBulkImportModal(){
		setBulkImportOpen(false);
		setBulkImportFile(null);
		setBulkImportRows([]);
		setBulkImportValidation(null);
		setBulkImportResult(null);
	}
	
	async function handleBulkFileSelect(file: File){
		setBulkImportFile(file);
		setError('');
		setNotice('');
		
		const text = await file.text();
		const lines = text.trim().split('\n');
		if(lines.length < 2){
			setError('El archivo CSV está vacío o solo tiene encabezados');
			return;
		}
		
		const headers = lines[0].split(',').map(h => h.trim().replace(/^"|"$/g, ''));
		const rows: BulkImportRow[] = [];
		for(let i=1; i<lines.length; i++){
			if(!lines[i].trim()) continue;
			// Parseo simple CSV (maneja comillas básicas)
			const values: string[] = [];
			let current = '';
			let inQuotes = false;
			for(let char of lines[i]){
				if(char === '"'){
					inQuotes = !inQuotes;
				}else if(char === ',' && !inQuotes){
					values.push(current);
					current = '';
				}else{
					current += char;
				}
			}
			values.push(current);
			const row: BulkImportRow = {};
			headers.forEach((h, idx) => row[h] = values[idx]?.trim().replace(/^"|"$/g, '') || '');
			rows.push(row);
		}
		setBulkImportRows(rows);
		setBulkImportStep('preview');
	}
	
	async function validateBulkImport(){
		if(bulkImportRows.length === 0) return;
		setBulkImportLoading(true);
		setError('');
		try{
			const result = await api<{total:number;created:number;updated:number;failed:number;errors:{row:number;hostname:string;error:string}[]}>(
				'/api/equipment/bulk?dry_run=true',
				'POST',
				{items: bulkImportRows}
			);
			const validationRows = bulkImportRows.map((row, idx) => {
				const err = result.errors.find(e => e.row === idx + 1);
				return {
					row: idx + 1,
					valid: !err,
					error: err?.error,
					hostname: row.hostname
				};
			});
			setBulkImportValidation({
				valid: result.created + result.updated,
				invalid: result.failed,
				rows: validationRows
			});
			setBulkImportStep('confirm');
		}catch(e){
			setError('Error validando: ' + errorText(e));
		}finally{
			setBulkImportLoading(false);
		}
	}
	
	async function executeBulkImport(){
		if(bulkImportRows.length === 0) return;
		setBulkImportLoading(true);
		setError('');
		try{
			const result = await api<{total:number;created:number;updated:number;failed:number;errors:{row:number;hostname:string;error:string}[]}>(
				'/api/equipment/bulk',
				'POST',
				{items: bulkImportRows}
			);
			setBulkImportResult(result);
			setBulkImportStep('result');
			if(result.created > 0 || result.updated > 0){
				setNotice(`Importación completada: ${result.created} creados, ${result.updated} actualizados`);
				await refresh();
			}else{
				setError(`Importación fallida: ${result.failed} errores`);
			}
		}catch(e){
			setError('Error en importación: ' + errorText(e));
		}finally{
			setBulkImportLoading(false);
		}
	}
	
	async function save(e:FormEvent){
		e.preventDefault();if(!draft)return;setBusy(true);setError('');setVerificationResult(null);
		try{
			const saved = await api<Equipment & {verification?:{status:string;message:string;metrics_found:string[]}}>('/equipment'+(editing?'/'+editing:'')+'?verify=true',editing?'PUT':'POST',payload(draft));
			setDraft(null);
			if(saved.verification){
				setVerificationResult(saved.verification);
				if(saved.verification.status === 'ok'){
					setNotice('✅ Equipo guardado y verificado: ' + saved.verification.message);
				} else if(saved.verification.status === 'partial'){
					setError('⚠️ Equipo guardado: ' + saved.verification.message);
				} else {
					setError('❌ Equipo guardado: ' + saved.verification.message);
				}
			} else {
				setNotice('Equipo guardado.');
			}
			await refresh();
		}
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
		<div className="card-heading"><div><h3>{kind==='Switch'?'Switches registrados':'Access Points registrados'}</h3><p>Inventario persistente y credenciales protegidas en el servidor.</p></div><div className="equipment-heading-actions"><button className="icon-button" aria-label="Actualizar equipos" onClick={()=>void refresh()}><RefreshCw size={17}/></button>{canCreate&&<button className="btn secondary" onClick={openBulkImportModal}><Upload size={16}/> Importar masivo (CSV)</button>}{canCreate&&<button className="btn primary" onClick={()=>begin()}><Plus size={16}/> Registrar equipo</button>}</div></div>
		{error&&<div className="error equipment-message" role="alert">{error}</div>}
		{notice&&<p className="equipment-notice" role="status">{notice}</p>}
		{verificationResult&&(
			<div className={`equipment-verification ${verificationResult.status}`} role="alert">
				<div className="equipment-verification-content">
					{verificationResult.status === 'ok' && <CheckCircle2 className="equipment-verification-icon" size={18}/>}
					{verificationResult.status === 'partial' && <AlertCircle className="equipment-verification-icon" size={18}/>}
					{verificationResult.status === 'unreachable' && <AlertCircle className="equipment-verification-icon" size={18}/>}
					<strong>{verificationResult.message}</strong>
					{verificationResult.metrics_found.length > 0 && (
						<div className="equipment-verification-metrics">
							Métricas detectadas: {' '}
							{verificationResult.metrics_found.map(m => <span key={m}>{m}</span>)}
						</div>
					)}
				</div>
			</div>
		)}
		<div className="equipment-toolbar"><input aria-label="Buscar en equipos" placeholder="Buscar nombre, marca, zona o IP…" value={query} onChange={event=>setQuery(event.target.value)}/><span>{filtered.length} equipos</span></div>
		<div className="table-scroll"><table className="device-table equipment-table"><thead><tr><th>Equipo</th><th>IP de gestión · VLAN</th><th>Facultad / zona</th><th>Estado / AP</th><th>Protocolo</th><th>Acciones</th></tr></thead><tbody>
			{filtered.map(item=><tr key={item.id}><td><Link className="device-name" to={'/equipo/'+item.id}><span className={'device-icon '+(kind==='Access Point'?'wifi':'')}>{kind==='Access Point'?<Wifi size={18}/>:<Radio size={18}/>}</span><span><strong>{item.name}</strong><small>{item.role} · {item.vendor} {item.model}</small></span></Link></td>
				<td><strong>{item.management_ip} · {item.subnet_or_vlan} · {item.protocol}</strong><small className="equipment-subline">Puerto {item.monitoring_port}{item.protocol==='gNMI'&&item.gnmi_tls_skip_verify?' · TLS Skip Verify':''}</small></td><td>{item.faculty}</td>
				<td>{kind==='Access Point'?<span>{item.controller_state||item.last_probe_status}{item.connected_clients!=null&&<small className="equipment-subline">{item.connected_clients} clientes</small>}</span>:item.last_probe_status==='available'?'Disponible':item.last_probe_status==='unavailable'?'Sin respuesta':'Sin prueba'}</td>
				<td>{item.protocol}{item.protocol==='gNMI'?` (${item.gnmi_sample_interval||10}s)`:''}</td><td><div className="equipment-row-actions">{canSync&&<button className="icon-button" title="Forzar lectura ahora" aria-label={'Forzar lectura de '+item.name} onClick={()=>void readNow(item)}><Activity size={16}/></button>}{canEdit&&<button className="icon-button" title="Editar equipo" aria-label={'Editar '+item.name} onClick={()=>begin(item)}><Edit2 size={16}/></button>}{canDelete&&<button className="icon-button danger" title="Eliminar equipo" aria-label={'Eliminar '+item.name} onClick={()=>void remove(item)}><Trash2 size={16}/></button>}{canSync&&<button className="icon-button" title="Verificar métricas" aria-label={'Verificar métricas de '+item.name} onClick={()=>void verifyEquipment(item.id)} disabled={verifying===item.id}><Zap size={16} style={{animation: verifying===item.id ? 'pulse 1s infinite' : 'none'}}/></button>}{canSync&&<button className="icon-button" title="Ver puertos / Descubrir" aria-label={'Ver puertos de '+item.name} onClick={()=>void openInterfaceModal(item)}><Network size={16}/></button>}<Link className="icon-button" aria-label={'Ver detalle de '+item.name} to={'/equipo/'+item.id}><ChevronRight size={18}/></Link></div></td>
			</tr>)}</tbody></table>{loading&&<p className="equipment-empty">Cargando equipos…</p>}{!loading&&!filtered.length&&<div className="equipment-empty">No hay equipos registrados{query?' con ese criterio.':'.'}</div>}</div>
		{kind==='Access Point'&&(canCreate||canEdit||canDelete||canSync)&&<section className="controller-panel"><div className="card-heading"><div><h3>Controladores Wi-Fi</h3><p>Registra controladoras multi-vendor (Cisco, TP-Link Omada, Aruba, Huawei, Meraki) y sincroniza sus AP.</p></div>{canCreate&&<button className="btn" onClick={()=>editController()}><Plus size={15}/> Registrar controlador</button>}</div>{controllers.map(controller=><div className="controller-row" key={controller.id}><span><strong>{controller.name}</strong><small>{controller.management_ip}:{controller.port}</small><span className="controller-vendor-badge">{(controller as any).vendor||'Cisco'}</span></span><div>{canSync&&<button className="btn" disabled={busy} onClick={()=>void sync(controller)}><RefreshCw size={15}/> Sincronizar APs</button>}{canEdit&&<button className="icon-button" aria-label={'Editar '+controller.name} onClick={()=>editController(controller)}><Edit2 size={16}/></button>}{canDelete&&<button className="icon-button danger" aria-label={'Eliminar '+controller.name} onClick={()=>void removeController(controller)}><Trash2 size={16}/></button>}</div></div>)}{!controllers.length&&<p className="equipment-empty">No hay controladores registrados.</p>}</section>}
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
			{draft.protocol==='gNMI'&&!draft.controller_id&&<><label>Intervalo de muestreo gNMI (s)<input type="number" min={5} max={300} value={draft.gnmi_sample_interval} onChange={e=>change('gnmi_sample_interval',Number(e.target.value)||10)} required/></label><div style={{display:'flex',alignItems:'center',gap:'12px',flexWrap:'wrap'}}><label className="checkbox equipment-checkbox"><input type="checkbox" checked={draft.gnmi_tls_skip_verify} onChange={e=>change('gnmi_tls_skip_verify',e.target.checked)}/> <span>TLS Skip Verify (omitir verificación de certificado autofirmado en laboratorio)</span></label><button type="button" className="btn secondary" onClick={downloadCACert}><Download size={14}/> Descargar CA raíz (oti-ca.crt)</button></div><label className="equipment-full-field">Rutas de suscripción gNMI (OpenConfig / Cisco YANG)<textarea rows={4} value={draft.gnmi_paths.join('\n')} onChange={e=>change('gnmi_paths',e.target.value.split(/\r?\n/))} placeholder={DEFAULT_GNMI_PATHS.join('\n')}/><small className="equipment-security-note">Una ruta por línea (ej. openconfig:/system/state o Cisco-IOS-XE-wireless-client-oper:/client-oper-data/common-oper-data).</small></label></>} 
			{(draft.protocol==='SNMPv2c'||draft.protocol==='SNMPv3')&&<>
				{/* Perfil de fabricante (Plantilla SNMP) */}
				<label>Perfil de fabricante (Plantilla SNMP)
					<select value={draft.vendor_profile||'generic'} onChange={e=>change('vendor_profile',e.target.value)}>
						{vendorProfiles.filter(p=>{
  const dt=draft.equipment_type==='Switch'?'switch':'ap';
  return p.device_type===dt||p.device_type==='both';
}).map(profile=>(
							<option key={profile.id} value={profile.id}>{profile.label}</option>
						))}
					</select>
				</label>
				{draft.vendor_profile&&draft.vendor_profile!=='generic'&&(()=>{
					const profile=vendorProfiles.find(p=>p.id===draft.vendor_profile);
					if(!profile)return null;
					const metrics=[];
					if(profile.oids.cpu_oid)metrics.push('CPU');
					if(profile.oids.temperature_oid)metrics.push('Temperatura');
					if(profile.oids.psu_oids?.length)metrics.push('Fuentes de poder (PSU)');
					if(profile.oids.fan_oids?.length)metrics.push('Ventiladores');
					if(profile.oids.clients_oid)metrics.push('Clientes conectados');
					return <p className="equipment-security-note" style={{color:'#2a9d82',marginTop:'4px'}}><strong>Recolecta automáticamente:</strong> {metrics.join(', ')}</p>;
				})()}
				
				{/* Opciones avanzadas de OIDs (colapsable) */}
				<div className="equipment-advanced-oids">
					<button type="button" className="equipment-advanced-toggle" onClick={()=>setShowAdvancedOids(!showAdvancedOids)}>
						<ChevronDown size={16} style={{transform:showAdvancedOids?'rotate(180deg)':'rotate(0deg)',transition:'transform 0.2s'}}/>
						<span>Opciones avanzadas de OIDs (opcional)</span>
					</button>
					{showAdvancedOids&&<div className="equipment-advanced-content">
						<label>OID CPU (opcional - override del perfil)<input value={draft.cpu_oid||''} onChange={e=>change('cpu_oid',e.target.value||null)} placeholder="1.3.6.1.4.1.…"/></label>
						<label>OID Temperatura (opcional - override del perfil)<input value={draft.temperature_oid||''} onChange={e=>change('temperature_oid',e.target.value||null)} placeholder="1.3.6.1.4.1.…"/></label>
						<p className="equipment-security-note">Los OID ingresados aquí tienen prioridad sobre los del perfil de fabricante seleccionado. Deja vacío para usar los valores del perfil.</p>
					</div>}
				</div>
			</>} 
			</div><p className="equipment-security-note">Las credenciales se cifran en el servidor y no vuelven a mostrarse. Solo se consulta la IP ingresada; no se exploran subredes.</p>{error&&<div className="error" role="alert">{error}</div>}{notice&&<p className="equipment-notice">{notice}</p>}<div className="form-actions"><button type="button" className="btn" disabled={testing||busy} onClick={()=>void testConnection()}>{testing?'Probando…':'Probar conexión'}</button><button type="button" className="btn" onClick={()=>setDraft(null)}>Cancelar</button><button className="btn primary" disabled={busy||testing}>{busy?'Guardando…':'Guardar equipo'}</button></div>
		</form></section></div>}
		{controllerDraft&&<div className="modal-backdrop" onMouseDown={event=>{if(event.target===event.currentTarget)setControllerDraft(null);}}><section className="modal equipment-modal" role="dialog" aria-modal="true" aria-label={editingController?'Editar controlador':'Registrar controlador'}><div className="card-heading"><h2>{editingController?'Editar controlador':'Registrar controlador'}</h2><button className="icon-button" onClick={()=>setControllerDraft(null)} aria-label="Cerrar">×</button></div><form className="modal-form equipment-form" onSubmit={saveController}><div className="equipment-fields"><label>Fabricante<select value={controllerDraft.vendor} onChange={e=>{const v=e.target.value as ControllerVendor;const port=vendorPortDefaults[v];const api_path=vendorApiPathDefaults[v];setControllerDraft({...controllerDraft,vendor:v,port,api_path});}}><option value="Cisco">Cisco (WLC / Catalyst 9800 / EWC)</option><option value="TP-Link Omada">TP-Link Omada Controller</option><option value="Aruba">Aruba Central / Mobility Controller</option><option value="Huawei">Huawei AC / AirEngine</option><option value="Meraki">Cisco Meraki</option></select></label><label>Nombre<input value={controllerDraft.name} onChange={e=>setControllerDraft({...controllerDraft,name:e.target.value})} required/></label><label>IP de gestión<input value={controllerDraft.management_ip} onChange={e=>setControllerDraft({...controllerDraft,management_ip:e.target.value})} required/></label><label>Puerto HTTPS<input type="number" min={1} max={65535} value={controllerDraft.port} onChange={e=>setControllerDraft({...controllerDraft,port:Number(e.target.value)})} required/></label><label>Usuario<input value={controllerDraft.username} onChange={e=>setControllerDraft({...controllerDraft,username:e.target.value})} required/></label><label>Contraseña<input type="password" autoComplete="new-password" value={controllerDraft.password} onChange={e=>setControllerDraft({...controllerDraft,password:e.target.value})} placeholder={editingController?'Guardada; deja vacío para conservar':'Contraseña'} required={!editingController}/></label>{controllerDraft.vendor==='Cisco'&&<label>Ruta RESTCONF de AP<input value={controllerDraft.api_path} onChange={e=>setControllerDraft({...controllerDraft,api_path:e.target.value})} required/><small className="equipment-security-note">Ruta YANG para APs (ej: /restconf/data/Cisco-IOS-XE-wireless-access-point-oper:access-point-oper-data)</small></label>}{controllerDraft.vendor==='TP-Link Omada'&&<><label>URL Base API Omada<input value={controllerDraft.api_path} onChange={e=>setControllerDraft({...controllerDraft,api_path:e.target.value})} placeholder="https://192.168.1.100:8043" required/><small className="equipment-security-note">URL base del controlador Omada (ej: https://192.168.1.100:8043)</small></label><label>Site ID / Nombre del Sitio<input value={controllerDraft.site_id} onChange={e=>setControllerDraft({...controllerDraft,site_id:e.target.value})} placeholder="default"/><small className="equipment-security-note">Nombre del sitio en Omada (ej: default, Ciudad-Universitaria)</small></label></>}{controllerDraft.vendor==='Meraki'&&<label>Network ID Meraki<input value={controllerDraft.api_path} onChange={e=>setControllerDraft({...controllerDraft,api_path:e.target.value})} placeholder="N_12345678" required/><small className="equipment-security-note">Network ID de Meraki Dashboard (se usa como api_path)</small></label>}{controllerDraft.vendor==='Aruba'&&<label>URL Base Aruba Central<input value={controllerDraft.api_path} onChange={e=>setControllerDraft({...controllerDraft,api_path:e.target.value})} placeholder="https://internal-apigw.central.arubanetworks.com" required/><small className="equipment-security-note">URL base de Aruba Central API</small></label>}{controllerDraft.vendor==='Huawei'&&<label>URL Base Huawei AC<input value={controllerDraft.api_path} onChange={e=>setControllerDraft({...controllerDraft,api_path:e.target.value})} placeholder="https://192.168.1.100" required/><small className="equipment-security-note">URL base del controlador Huawei AC (ej: https://192.168.1.100)</small></label>}<label>Usuario<input value={controllerDraft.username} onChange={e=>setControllerDraft({...controllerDraft,username:e.target.value})} required/></label><label>Contraseña / API Key<input type="password" autoComplete="new-password" value={controllerDraft.password} onChange={e=>setControllerDraft({...controllerDraft,password:e.target.value})} placeholder={editingController?'Guardada; deja vacío para conservar':'Contraseña / API Key'} required={!editingController}/></label></div><p className="equipment-security-note">{controllerDraft.vendor==='Cisco'?'Se exige HTTPS con verificación de certificado. La ruta YANG puede depender de la versión IOS XE.':controllerDraft.vendor==='TP-Link Omada'?'Autenticación por token Omada. Puerto por defecto 8043.':controllerDraft.vendor==='Meraki'?'API Key de Meraki Dashboard. Network ID requerido.':controllerDraft.vendor==='Aruba'?'Client ID/Secret de Aruba Central.':controllerDraft.vendor==='Huawei'?'Usuario/contraseña de Huawei AC.':'Configuración específica del fabricante.'}</p>{error&&<div className="error" role="alert">{error}</div>}<div className="form-actions"><button type="button" className="btn" disabled={testing||busy} onClick={()=>void testController()}>{testing?'Probando…':'Probar conexión'}</button><button type="button" className="btn" onClick={()=>setControllerDraft(null)}>Cancelar</button><button className="btn primary" disabled={busy||testing}>{busy?'Guardando…':'Guardar controlador'}</button></div></form></section></div>}
		{(()=>{if(!interfaceModal?.open||!interfaceModal?.data)return null;const m = interfaceModal as InterfaceModalState & {data: NonNullable<InterfaceModalState['data']>};return <div className="modal-backdrop" onMouseDown={event=>{if(event.target===event.currentTarget)setInterfaceModal(null);}}><section className="modal equipment-modal" role="dialog" aria-modal="true" aria-label={`Interfaces de ${m.deviceName}`} style={{maxWidth:'1100px'}}><div className="card-heading"><h2><Network size={18}/> Puertos de {m.deviceName}</h2><button className="icon-button" onClick={()=>setInterfaceModal(null)} aria-label="Cerrar">×</button></div><div className="equipment-modal-body" style={{padding:'0 24px 24px'}}>
			<div style={{display:'flex',alignItems:'center',justifyContent:'space-between',marginBottom:'16px',flexWrap:'wrap',gap:'12px'}}>
				<p className="equipment-security-note" style={{margin:0}}>{m.data.summary}</p>
				<div style={{display:'flex',gap:'8px'}}>
					{m.loading&&<Loader2 size={16} style={{animation:'spin 1s linear infinite'}}/>}
					<button className="btn" disabled={m.loading} onClick={()=>void discoverInterfaces()}><RotateCcw size={14}/> Descubrir puertos ahora</button>
				</div>
			</div>
			{m.data.interfaces.length===0 && !m.loading && <p className="equipment-empty" style={{padding:'40px 0'}}>No se encontraron interfaces. Verifique que el equipo soporte SNMP y que Telegraf esté recolectando.</p>}
			<div className="table-scroll" style={{maxHeight:'500px'}}>
				<table className="device-table equipment-table">
					<thead>
						<tr>
							<th>Puerto</th>
							<th>Descripción / Alias</th>
							<th>Velocidad</th>
							<th>Estado</th>
							<th>Tráfico Rx / Tx</th>
						</tr>
					</thead>
					<tbody>
						{m.data.interfaces.map((iface)=><tr key={iface.if_index}>
							<td><code>{iface.name}</code><small className="equipment-subline">ifIndex: {iface.if_index}</small></td>
							<td><strong>{iface.alias||'—'}</strong></td>
							<td>{iface.speed_mbps>0?iface.speed_mbps+' Mbps':'—'}</td>
							<td>
								{iface.status==='up'&&<span className="status-badge up">UP</span>}
								{iface.status==='down'&&<span className="status-badge down">DOWN</span>}
								{iface.status==='admin_down'&&<span className="status-badge admin-down">Admin Down</span>}
							</td>
							<td><span className="traffic-rx">{iface.rx_mbps>0?iface.rx_mbps.toFixed(2)+' Mbps':'—'}</span> / <span className="traffic-tx">{iface.tx_mbps>0?iface.tx_mbps.toFixed(2)+' Mbps':'—'}</span></td>
						</tr>)}
					</tbody>
				</table>
			</div>
		</div></section></div>})()}
		{bulkImportOpen&&<div className="modal-backdrop" onMouseDown={event=>{if(event.target===event.currentTarget)closeBulkImportModal();}}><section className="modal equipment-modal" role="dialog" aria-modal="true" aria-label="Importación masiva de equipos" style={{maxWidth:'900px'}}><div className="card-heading"><h2><Upload size={18}/> Importación Masiva de Equipos</h2><button className="icon-button" onClick={closeBulkImportModal} aria-label="Cerrar">×</button></div><div className="equipment-modal-body" style={{padding:'24px'}}>
			{bulkImportStep === 'upload' && <div>
				<p className="equipment-security-note">Seleccione un archivo CSV con los equipos a importar. Use la plantilla oficial para asegurar compatibilidad.</p>
				<div style={{display:'flex',gap:'12px',marginBottom:'16px',flexWrap:'wrap'}}>
					<button type="button" className="btn secondary" onClick={downloadBulkTemplate}><FileText size={14}/> Descargar plantilla CSV</button>
				</div>
				<div className="file-drop-zone" onClick={()=>document.getElementById('bulk-import-file')?.click()} onDragOver={e=>e.preventDefault()} onDrop={e=>{e.preventDefault();if(e.dataTransfer.files[0])handleBulkFileSelect(e.dataTransfer.files[0])}}>
					<input type="file" id="bulk-import-file" accept=".csv" onChange={e=>{const file=e.target.files?.[0];if(file)handleBulkFileSelect(file)}} style={{display:'none'}}/>
					<Upload size={48} style={{color:'#64748b',marginBottom:'12px'}}/>
					<p><strong>Arrastre y suelte</strong> o haga clic para seleccionar un archivo <code>.csv</code></p>
					<p className="equipment-security-note">Máx. 1000 filas por importación</p>
				</div>
				{bulkImportFile&&<div style={{marginTop:'16px',padding:'12px',background:'#f1f5f9',borderRadius:'8px',display:'flex',alignItems:'center',justifyContent:'space-between'}}>
					<span><FileText size={16}/> {bulkImportFile.name} ({Math.round(bulkImportFile.size/1024)} KB)</span>
					<button type="button" className="btn secondary" onClick={()=>setBulkImportFile(null)}><X size={14}/> Quitar</button>
				</div>}
				{bulkImportRows.length>0&&<button type="button" className="btn primary" style={{marginTop:'16px',width:'100%'}} onClick={validateBulkImport} disabled={bulkImportLoading}><Eye size={14}/> Validar y previsualizar ({bulkImportRows.length} filas)</button>}
			</div>}
			{bulkImportStep === 'preview' && bulkImportValidation && <div>
				<p className="equipment-security-note">Resultado de la validación. Filas en <span style={{color:'#16a34a'}}>verde</span> son válidas, en <span style={{color:'#dc2626'}}>rojo</span> tienen errores.</p>
				<div style={{display:'flex',gap:'12px',marginBottom:'16px'}}>
					<div className="stat-card green"><CheckCircle2 size={20}/><div><strong>{bulkImportValidation.valid}</strong><small>Válidas</small></div></div>
					<div className="stat-card amber"><AlertTriangle size={20}/><div><strong>{bulkImportValidation.invalid}</strong><small>Con errores</small></div></div>
				</div>
				<div className="table-scroll" style={{maxHeight:'300px'}}>
					<table className="device-table equipment-table">
						<thead><tr><th>Fila</th><th>Hostname</th><th>Estado</th><th>Error</th></tr></thead>
						<tbody>
							{bulkImportValidation.rows.map(v=>(
								<tr key={v.row} style={{background:v.valid?'#f0fdf4':'#fef2f2'}}>
									<td>{v.row}</td>
									<td><code>{v.hostname}</code></td>
									<td>{v.valid?<span className="status-badge up">Válida</span>:<span className="status-badge down">Error</span>}</td>
									<td>{v.error||'—'}</td>
								</tr>
							))}
						</tbody>
					</table>
				</div>
				<div style={{display:'flex',gap:'12px',marginTop:'16px',justifyContent:'flex-end'}}>
					<button type="button" className="btn secondary" onClick={()=>setBulkImportStep('upload')}>← Volver</button>
					<button type="button" className="btn primary" onClick={executeBulkImport} disabled={bulkImportLoading||bulkImportValidation!.valid===0}>{bulkImportLoading?'Importando…':`Importar ${bulkImportValidation!.valid} equipos válidos`}</button>
				</div>
			</div>}
			{bulkImportStep === 'confirm' && <div>
				<p className="equipment-security-note">Confirmar importación de {bulkImportValidation?.valid} equipos válidos.</p>
				<div style={{display:'flex',gap:'12px',justifyContent:'flex-end',marginTop:'16px'}}>
					<button type="button" className="btn secondary" onClick={()=>setBulkImportStep('preview')}>← Volver</button>
					<button type="button" className="btn primary" onClick={executeBulkImport} disabled={bulkImportLoading}>Confirmar importación</button>
				</div>
			</div>}
			{bulkImportStep === 'result' && bulkImportResult && <div>
				<div style={{display:'flex',gap:'12px',marginBottom:'16px'}}>
					<div className={`stat-card ${bulkImportResult.created>0?'green':bulkImportResult.failed>0?'amber':'slate'}`}><CheckCircle2 size={20}/><div><strong>{bulkImportResult.created}</strong><small>Creados</small></div></div>
					<div className="stat-card blue"><RotateCcw size={20}/><div><strong>{bulkImportResult.updated}</strong><small>Actualizados</small></div></div>
					<div className="stat-card amber"><AlertTriangle size={20}/><div><strong>{bulkImportResult.failed}</strong><small>Fallidos</small></div></div>
				</div>
				{bulkImportResult.errors.length>0&&<div className="table-scroll" style={{maxHeight:'300px'}}>
					<table className="device-table equipment-table">
						<thead><tr><th>Fila</th><th>Hostname</th><th>Error</th></tr></thead>
						<tbody>
							{bulkImportResult.errors.map(e=>(
								<tr key={e.row} style={{background:'#fef2f2'}}>
									<td>{e.row}</td>
									<td><code>{e.hostname}</code></td>
									<td>{e.error}</td>
								</tr>
							))}
						</tbody>
					</table>
				</div>}
				<div style={{display:'flex',gap:'12px',justifyContent:'flex-end',marginTop:'16px'}}>
					<button type="button" className="btn primary" onClick={()=>{closeBulkImportModal();}}>Cerrar</button>
				</div>
			</div>}
		</div></section></div>}
	</section>;
}