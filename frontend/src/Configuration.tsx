import {ChangeEvent,FormEvent,useEffect,useState} from 'react';
import {
	Building2,CalendarClock,Download,FlaskConical,HardDrive,KeyRound,Loader2,Plus,RefreshCw,Save,Shield,Trash2,Upload,
} from 'lucide-react';
import {api} from './api';
import Notifications from './Notifications';

type Prefs={organization:string;subtitle:string};
type KeyInfo={equipment_key:string|null;notification_key:string|null;ca_cert:string|null};
type AuditEvent={id:number;at:number;action:string;detail:string;name?:string|null};
type Recurring='none'|'weekly'|'monthly';
type MaintenanceWindow={id:string;name:string;start_at:string;end_at:string;recurring:Recurring;device_ids:string[];faculty_ids:string[];created_by:string;active:boolean;currently_active:boolean;occurrence_start:string;occurrence_end:string};
const recurringNames:Record<Recurring,string>={none:'Una vez',weekly:'Semanal',monthly:'Mensual'};
const toLocalInput=(value:string)=>value?new Date(value).toISOString().slice(0,16):'';
const toUtc=(value:string)=>new Date(value).toISOString();

function MaintenanceWindows({canEdit}:{canEdit:boolean}){
	const [windows,setWindows]=useState<MaintenanceWindow[]>([]);
	const [faculties,setFaculties]=useState<string[]>([]);
	const [devices,setDevices]=useState<{id:string;name:string;faculty:string}[]>([]);
	const [name,setName]=useState('');
	const [start,setStart]=useState('');
	const [end,setEnd]=useState('');
	const [recurring,setRecurring]=useState<Recurring>('none');
	const [facultyScope,setFacultyScope]=useState<string[]>([]);
	const [deviceScope,setDeviceScope]=useState<string[]>([]);
	const [busy,setBusy]=useState(false);
	const [error,setError]=useState('');
	const [notice,setNotice]=useState('');

	async function load(){
		try{
			const result=await api<{windows:MaintenanceWindow[]}>('/maintenance-windows');
			setWindows(result.windows);
		}catch(e){setError('No se pudieron cargar las ventanas: '+(e as Error).message);}
	}
	useEffect(()=>{
		void load();
		api<{faculties:{name:string}[]}>('/faculties').then(r=>setFaculties(r.faculties.map(f=>f.name))).catch(()=>{});
		api<{equipment:{id:string;name:string;faculty:string}[]}>('/equipment').then(r=>setDevices(r.equipment.map(d=>({id:d.id,name:d.name,faculty:d.faculty})))).catch(()=>{});
	},[]);

	function toggle(list:string[],value:string){return list.includes(value)?list.filter(v=>v!==value):[...list,value];}
	async function create(e:FormEvent){
		e.preventDefault();
		if(!canEdit||busy)return;
		setBusy(true);setError('');setNotice('');
		try{
			await api<MaintenanceWindow>('/maintenance-windows','POST',{
				name,start_at:toUtc(start),end_at:toUtc(end),recurring,
				faculty_ids:facultyScope,device_ids:deviceScope,active:true,
			});
			setName('');setStart('');setEnd('');setRecurring('none');setFacultyScope([]);setDeviceScope([]);
			setNotice('Ventana de mantenimiento creada. Los avisos internos quedan silenciados durante su vigencia.');
			await load();
		}catch(e){setError('No se pudo crear la ventana: '+(e as Error).message);}
		finally{setBusy(false);}
	}
	async function remove(item:MaintenanceWindow){
		if(!canEdit||!window.confirm(`¿Eliminar la ventana “${item.name}”?`))return;
		setError('');setNotice('');
		try{await api('/maintenance-windows/'+item.id,'DELETE');setNotice('Ventana eliminada.');await load();}
		catch(e){setError('No se pudo eliminar la ventana: '+(e as Error).message);}
	}

	return <section className="card settings-card" aria-labelledby="maintenance-title">
		<div className="settings-card-heading">
			<span className="settings-icon"><CalendarClock size={19}/></span>
			<div>
				<h3 id="maintenance-title">Ventanas de Mantenimiento (Silenciamiento de Alertas)</h3>
				<p>Durante una ventana activa, las alertas del alcance elegido no envían correo ni WhatsApp. El evento queda registrado en el historial.</p>
			</div>
		</div>
		{error&&<div className="error" role="alert">{error}</div>}
		{notice&&<p className="settings-notice" role="status">{notice}</p>}
		<form className="settings-form" onSubmit={create}>
			<div className="settings-grid two">
				<label>Motivo<input value={name} minLength={3} maxLength={120} required disabled={!canEdit} placeholder="Ej. Cambio de firmware en Core FISI" onChange={e=>setName(e.target.value)}/></label>
				<label>Recurrencia<select value={recurring} disabled={!canEdit} onChange={e=>setRecurring(e.target.value as Recurring)}>
					<option value="none">Una vez</option><option value="weekly">Semanal</option><option value="monthly">Mensual</option>
				</select></label>
				<label>Inicio<input type="datetime-local" value={start} required disabled={!canEdit} onChange={e=>setStart(e.target.value)}/></label>
				<label>Fin<input type="datetime-local" value={end} required disabled={!canEdit} onChange={e=>setEnd(e.target.value)}/></label>
			</div>
			<div className="settings-grid two">
				<label>Alcance por Facultad / Zona<select multiple size={4} value={facultyScope} disabled={!canEdit} onChange={e=>setFacultyScope(Array.from(e.target.selectedOptions).map(o=>o.value))}>
					{faculties.map(f=><option key={f} value={f}>{f}</option>)}
				</select><small>Sin selección y sin equipos: la ventana cubre toda la red.</small></label>
				<label>Equipos específicos<select multiple size={4} value={deviceScope} disabled={!canEdit} onChange={e=>setDeviceScope(Array.from(e.target.selectedOptions).map(o=>o.value))}>
					{devices.map(d=><option key={d.id} value={d.id}>{d.name} · {d.faculty}</option>)}
				</select></label>
			</div>
			<div className="settings-actions end">
				<button type="submit" className="btn primary" disabled={!canEdit||busy}>{busy?<Loader2 size={16} className="spin"/>:<Plus size={16}/>} Crear ventana</button>
			</div>
		</form>
		<div className="table-scroll">
			<table>
				<thead><tr><th>Motivo</th><th>Inicio</th><th>Fin</th><th>Recurrencia</th><th>Alcance</th><th>Estado</th><th/></tr></thead>
				<tbody>
					{windows.map(w=><tr key={w.id}>
						<td><strong>{w.name}</strong><small className="muted">{w.created_by?'Creada por '+w.created_by:''}</small></td>
						<td>{new Date(w.start_at).toLocaleString('es-PE')}</td>
						<td>{new Date(w.end_at).toLocaleString('es-PE')}</td>
						<td>{recurringNames[w.recurring]||w.recurring}</td>
						<td className="muted">{w.device_ids.length||w.faculty_ids.length?[...w.faculty_ids,...w.device_ids.map(id=>devices.find(d=>d.id===id)?.name||id)].join(', '):'Toda la red'}</td>
						<td>{w.currently_active?<span className="status good">En curso</span>:<span className="muted">Programada</span>}</td>
						<td><button type="button" className="icon-button" aria-label={'Eliminar ventana '+w.name} disabled={!canEdit} onClick={()=>void remove(w)}><Trash2 size={16}/></button></td>
					</tr>)}
				</tbody>
			</table>
			{!windows.length&&<p className="settings-empty">No hay ventanas de mantenimiento registradas.</p>}
		</div>
	</section>;
}

export default function Configuration({prefs,onSaved,canEdit,demoEnabled=true}:{prefs:Prefs;onSaved:()=>void;canEdit:boolean;demoEnabled?:boolean}){
	const [organization,setOrganization]=useState(prefs.organization);
	const [subtitle,setSubtitle]=useState(prefs.subtitle);
	const [saving,setSaving]=useState(false);
	const [error,setError]=useState('');
	const [notice,setNotice]=useState('');
	const [keysInfo,setKeysInfo]=useState<KeyInfo|null>(null);
	const [showKeys,setShowKeys]=useState(false);
	const [keysLoading,setKeysLoading]=useState(false);
	const [downloading,setDownloading]=useState(false);
	const [restoring,setRestoring]=useState(false);
	const [restoreFile,setRestoreFile]=useState<File|null>(null);
	const [audit,setAudit]=useState<AuditEvent[]>([]);
	const [auditLoading,setAuditLoading]=useState(false);

	useEffect(()=>{setOrganization(prefs.organization);setSubtitle(prefs.subtitle);},[prefs.organization,prefs.subtitle]);
	useEffect(()=>{void loadAudit();},[]);

	async function loadAudit(){
		setAuditLoading(true);
		try{
			const result=await api<{events:AuditEvent[]}>('/audit');
			setAudit(result.events);
		}catch{
			// El registro es informativo: no debe bloquear el resto de la configuración.
		}finally{
			setAuditLoading(false);
		}
	}

	async function loadKeys(){
		setKeysLoading(true);
		setError('');
		try{
			const result=await api<KeyInfo>('/config/keys-info');
			setKeysInfo(result);
			setShowKeys(true);
		}catch(e){
			setError('No se pudo consultar el estado de las claves: '+(e as Error).message);
		}finally{
			setKeysLoading(false);
		}
	}

	async function downloadCACert(){
		setError('');
		try{
			const response=await fetch('/api/config/ca-cert',{credentials:'same-origin'});
			if(!response.ok)throw new Error('No se pudo descargar el certificado');
			const blob=await response.blob();
			const url=window.URL.createObjectURL(blob);
			const anchor=document.createElement('a');
			anchor.href=url;
			anchor.download='oti-ca.crt';
			document.body.appendChild(anchor);
			anchor.click();
			anchor.remove();
			window.URL.revokeObjectURL(url);
			setNotice('Certificado CA descargado (oti-ca.crt). Impórtalo en sus switches y controladoras.');
		}catch(e){
			setError('Error descargando la CA: '+(e as Error).message);
		}
	}

	async function savePreferences(e:FormEvent){
		e.preventDefault();
		if(!canEdit)return;
		setSaving(true);
		setError('');
		setNotice('');
		try{
			await api('/preferences','PUT',{organization,subtitle});
			setNotice('Preferencias de presentación guardadas.');
			onSaved();
			void loadAudit();
		}catch(e){
			setError('No se pudieron guardar las preferencias: '+(e as Error).message);
		}finally{
			setSaving(false);
		}
	}

	async function downloadBackup(){
		if(!canEdit)return;
		setDownloading(true);
		setError('');
		setNotice('');
		try{
			const blob=await api<Blob>('/system/backup','POST',{}, {responseType:'blob'});
			const url=window.URL.createObjectURL(blob);
			const anchor=document.createElement('a');
			anchor.href=url;
			anchor.download=`oti-backup-${new Date().toISOString().replace(/[:.]/g,'-')}.tar.gz`;
			document.body.appendChild(anchor);
			anchor.click();
			anchor.remove();
			window.URL.revokeObjectURL(url);
			setNotice('Backup completo descargado (base de datos, claves y secretos de Telegraf).');
			void loadAudit();
		}catch(e){
			setError('Error descargando el backup: '+(e as Error).message);
		}finally{
			setDownloading(false);
		}
	}

	function selectRestoreFile(event:ChangeEvent<HTMLInputElement>){
		setRestoreFile(event.target.files?.[0]||null);
	}

	async function restoreBackup(){
		if(!restoreFile||!canEdit)return;
		if(!window.confirm('¿Restaurar este backup? Se reemplazarán la base de datos, las claves y los secretos actuales. Esta acción no se puede deshacer.'))return;
		setRestoring(true);
		setError('');
		setNotice('');
		try{
			const formData=new FormData();
			formData.append('file',restoreFile);
			const result=await api<{status:string;message:string}>('/system/restore','POST',formData);
			setNotice('Restauración completada: '+result.message+' Recargue la página para ver los cambios.');
			setRestoreFile(null);
			void loadAudit();
		}catch(e){
			setError('Error restaurando el backup: '+(e as Error).message);
		}finally{
			setRestoring(false);
		}
	}

	return <div className="settings-page">
		<div className="page-intro">
			<div>
				<span className="eyebrow">ADMINISTRACIÓN DEL SISTEMA</span>
				<h1>Configuración</h1>
				<p>Notificaciones, WhatsApp institucional, PKI interno, respaldos y presentación del panel.</p>
			</div>
			<button type="button" className="btn" onClick={()=>{void loadAudit();void loadKeys();}}><RefreshCw size={16}/> Actualizar estado</button>
		</div>

		{error&&<div className="error settings-message" role="alert">{error}</div>}
		{notice&&<p className="settings-notice" role="status">{notice}</p>}

		<section className={`card settings-demo-status ${demoEnabled?'is-on':'is-off'}`} aria-labelledby="demo-status-title">
			<div className="settings-card-heading">
				<span className="settings-icon"><FlaskConical size={19}/></span>
				<div>
					<h3 id="demo-status-title">Entorno de demostración</h3>
					<p>{demoEnabled
						?'Habilitado: los escenarios y equipos ficticios están disponibles para pruebas controladas.'
						:'Deshabilitado en modo producción (OTI_ENABLE_DEMO=false). No se muestran equipos ni escenarios simulados.'}</p>
				</div>
				<span className={`status-chip ${demoEnabled?'on':'off'}`}>{demoEnabled?'Habilitado':'Deshabilitado'}</span>
			</div>
		</section>

		<Notifications canEdit={canEdit} demoEnabled={demoEnabled}/>

		<MaintenanceWindows canEdit={canEdit}/>

		<section className="card settings-card" aria-labelledby="pki-title">
			<div className="settings-card-heading">
				<span className="settings-icon"><Shield size={19}/></span>
				<div>
					<h3 id="pki-title">PKI / TLS Interno (OTI / UNSM)</h3>
					<p>La CA interna firma los certificados de gNMI y RESTCONF. Descargue el certificado raíz para configurar switches y controladoras.</p>
				</div>
			</div>
			<div className="settings-actions">
				<button type="button" className="btn primary" onClick={downloadCACert}><Download size={16}/> Descargar CA raíz (oti-ca.crt)</button>
				<button type="button" className="btn" onClick={loadKeys} disabled={keysLoading}>
					{keysLoading?<Loader2 size={16} className="spin"/>:<KeyRound size={16}/>} {showKeys?'Ocultar':'Ver'} estado de llaves
				</button>
			</div>
			{showKeys&&keysInfo&&<div className="keys-info">
				<h4>Estado de claves y certificados</h4>
				<div className="key-grid">
					<div className="key-item"><span>CA raíz</span><strong>{keysInfo.ca_cert?'Instalada':'No generada'}</strong>{keysInfo.ca_cert&&<small>{keysInfo.ca_cert==='present'?'Certificado instalado':`Expira: ${new Date(keysInfo.ca_cert).toLocaleDateString('es-PE')}`}</small>}</div>
					<div className="key-item"><span>Clave de equipos</span><strong>{keysInfo.equipment_key?'Presente':'No generada'}</strong><small>equipment.key</small></div>
					<div className="key-item"><span>Clave de notificaciones</span><strong>{keysInfo.notification_key?'Presente':'No generada'}</strong><small>notification.key</small></div>
				</div>
			</div>}
		</section>

		<section className="card settings-card" aria-labelledby="backup-title">
			<div className="settings-card-heading">
				<span className="settings-icon"><HardDrive size={19}/></span>
				<div>
					<h3 id="backup-title">Respaldo y Recuperación</h3>
					<p>Genere un respaldo completo con verificación SHA-256: base de datos, claves de cifrado y secretos de Telegraf.</p>
				</div>
			</div>
			<div className="settings-actions">
				<button type="button" className="btn primary" onClick={downloadBackup} disabled={!canEdit||downloading||restoring}>
					{downloading?<Loader2 size={16} className="spin"/>:<Download size={16}/>} Descargar Backup Completo (.tar.gz)
				</button>
				<input type="file" id="backup-restore-file" accept=".tar.gz" onChange={selectRestoreFile} hidden/>
				<button type="button" className="btn" disabled={!canEdit||restoring||downloading} onClick={()=>document.getElementById('backup-restore-file')?.click()}>
					<Upload size={16}/> Seleccionar Backup
				</button>
				<button type="button" className="btn danger" disabled={!canEdit||restoring||!restoreFile} onClick={restoreBackup}>
					{restoring?<Loader2 size={16} className="spin"/>:<RefreshCw size={16}/>} Restaurar desde Backup
				</button>
				{restoreFile&&<span className="settings-file">Seleccionado: {restoreFile.name}</span>}
			</div>
			<p className="settings-help">La restauración reemplaza toda la configuración actual. Úsela solo con un backup verificado de esta instalación.</p>
		</section>

		<section className="card settings-card" aria-labelledby="prefs-title">
			<div className="settings-card-heading">
				<span className="settings-icon"><Building2 size={19}/></span>
				<div>
					<h3 id="prefs-title">Preferencias de presentación</h3>
					<p>Organización y subtítulo institucional visibles en la cabecera del panel.</p>
				</div>
			</div>
			<form className="settings-form" onSubmit={savePreferences}>
				<div className="settings-grid two">
					<label>Organización<input value={organization} onChange={e=>setOrganization(e.target.value)} minLength={3} maxLength={90} disabled={!canEdit} required/></label>
					<label>Subtítulo institucional<input value={subtitle} onChange={e=>setSubtitle(e.target.value)} minLength={3} maxLength={120} disabled={!canEdit} required/></label>
				</div>
				<div className="settings-actions end">
					<button type="submit" className="btn primary" disabled={!canEdit||saving}>{saving?<Loader2 size={16} className="spin"/>:<Save size={16}/>} Guardar preferencias</button>
				</div>
			</form>
		</section>

		<section className="card settings-card" aria-labelledby="audit-title">
			<div className="settings-card-heading">
				<span className="settings-icon"><RefreshCw size={19}/></span>
				<div>
					<h3 id="audit-title">Actividad reciente</h3>
					<p>Últimos accesos y cambios administrativos registrados por el sistema.</p>
				</div>
				<button type="button" className="icon-button" aria-label="Actualizar actividad" onClick={loadAudit} disabled={auditLoading}><RefreshCw size={16}/></button>
			</div>
			<div className="table-scroll">
				<table>
					<thead><tr><th>Fecha y hora</th><th>Persona</th><th>Acción</th><th>Detalle</th></tr></thead>
					<tbody>
						{audit.slice(0,30).map(event=><tr key={event.id}>
							<td>{new Date(event.at*1000).toLocaleString('es-PE')}</td>
							<td>{event.name||'Sistema'}</td>
							<td><strong>{event.action}</strong></td>
							<td className="muted">{event.detail||'—'}</td>
						</tr>)}
					</tbody>
				</table>
				{!audit.length&&!auditLoading&&<p className="settings-empty">Aún no hay actividad registrada.</p>}
				{auditLoading&&<p className="settings-empty">Cargando actividad…</p>}
			</div>
		</section>
	</div>;
}
