import {useCallback,useEffect,useState} from 'react';
import {
	AlertTriangle,Calendar,CheckCircle2,FileSpreadsheet,FileText,Loader2,
	RefreshCw,Search,Server,ShieldCheck,Activity,
} from 'lucide-react';
import {api,number,Faculty,Zone} from './api';

type DeviceSLA={
	id:string;
	name:string;
	equipment_type:string;
	faculty:string;
	ip:string;
	vendor:string;
	availability_pct:number;
	downtime_minutes:number;
	cpu_avg:number|null;
	cpu_max:number|null;
	temperature_avg:number|null;
	temperature_max:number|null;
	incidents:number;
	sla_status:string;
	monitored:boolean;
};
type FacultySLA={faculty:string;devices:number;availability_pct:number;downtime_minutes:number;incidents:number;sla_status:string};
type SLAReport={
	period:string;
	period_label:string;
	start:number;
	end:number;
	generated_at:number;
	global_availability:number;
	monitored_devices:number;
	total_devices:number;
	sla_compliance_pct:number;
	total_incidents:number;
	devices:DeviceSLA[];
	faculties:FacultySLA[];
};

const statusTone:Record<string,string>={ 'Cumple SLA':'ok','En observación':'warn','Crítico':'bad','Sin datos':'none' };

function pct(value:number){return `${value.toFixed(2)}%`;}
function downtime(minutes:number){
	if(minutes>=120)return `${(minutes/60).toFixed(1)} h`;
	if(minutes>=1)return `${minutes.toFixed(0)} min`;
	return '0 min';
}

function downloadBlob(blob:Blob,filename:string){
	const url=window.URL.createObjectURL(blob);
	const anchor=document.createElement('a');
	anchor.href=url;
	anchor.download=filename;
	document.body.appendChild(anchor);
	anchor.click();
	anchor.remove();
	window.URL.revokeObjectURL(url);
}

export default function Reports(){
	const [period,setPeriod]=useState('7d');
	const [faculty,setFaculty]=useState('.*');
	const [faculties,setFaculties]=useState<Faculty[]>([]);
	const [zones,setZones]=useState<Zone[]>([]);
	const [data,setData]=useState<SLAReport|null>(null);
	const [loading,setLoading]=useState(true);
	const [error,setError]=useState('');
	const [search,setSearch]=useState('');
	const [exporting,setExporting]=useState<'pdf'|'xlsx'|null>(null);

	useEffect(()=>{
		Promise.all([api<{faculties:Faculty[]}>('/faculties'),api<{zones:Zone[]}>('/zones')])
			.then(([fRes,zRes])=>{setFaculties(fRes.faculties);setZones(zRes.zones);})
			.catch(()=>{});
	},[]);

	const load=useCallback(async()=>{
		setLoading(true);
		setError('');
		try{
			const params=new URLSearchParams({period});
			if(faculty!=='.*')params.set('faculty',faculty);
			const result=await api<SLAReport>('/reports/sla?'+params.toString());
			setData(result);
		}catch(e){
			setError((e as Error).message);
		}finally{
			setLoading(false);
		}
	},[period,faculty]);

	useEffect(()=>{void load();},[load]);

	async function exportReport(format:'pdf'|'xlsx'){
		setExporting(format);
		setError('');
		try{
			const params=new URLSearchParams({format,period});
			if(faculty!=='.*')params.set('faculty',faculty);
			const response=await fetch('/api/reports/export?'+params.toString(),{credentials:'same-origin'});
			if(!response.ok){
				let detail='No se pudo generar el reporte.';
				try{const payload=await response.json();detail=typeof payload.detail==='string'?payload.detail:detail;}catch{}
				throw new Error(detail);
			}
			const blob=await response.blob();
			const disposition=response.headers.get('content-disposition')||'';
			const match=/filename="?([^";]+)"?/i.exec(disposition);
			downloadBlob(blob,match?.[1]?.trim()||`reporte_sla_${period}.${format}`);
		}catch(e){
			setError((e as Error).message);
		}finally{
			setExporting(null);
		}
	}

	const devices=(data?.devices||[]).filter(device=>{
		const term=search.trim().toLowerCase();
		if(!term)return true;
		return [device.name,device.faculty,device.ip,device.vendor,device.equipment_type]
			.some(value=>String(value||'').toLowerCase().includes(term));
	});

	return <div className="reports-page">
		<div className="page-intro">
			<div>
				<span className="eyebrow">DISPONIBILIDAD Y ACUERDOS DE SERVICIO</span>
				<h1>Reportes de disponibilidad y SLA</h1>
				<p>Disponibilidad real por equipo y por Facultad / Zona, con exportación institucional en PDF y Excel.</p>
			</div>
			<span className="health-chip"><Calendar size={14}/>{data?.period_label||'Últimos 7 días'}</span>
		</div>

		<section className="reports-toolbar" aria-label="Filtros del reporte">
			<div className="reports-filters">
				<label>Período
					<select value={period} onChange={e=>setPeriod(e.target.value)}>
						<option value="24h">Últimas 24 horas</option>
						<option value="7d">Últimos 7 días</option>
						<option value="30d">Últimos 30 días</option>
					</select>
				</label>
				<label>Facultad / Zona
					<select value={faculty} onChange={e=>setFaculty(e.target.value)}>
						<option value=".*">Todas las facultades y zonas</option>
						{faculties.map(item=><optgroup key={item.id} label={item.name}>
							<option value={item.name}>{item.name} (facultad)</option>
							{zones.filter(zone=>zone.faculty_id===item.id).map(zone=>
								<option key={zone.id} value={zone.name}>— {zone.name}{zone.building?` · ${zone.building}`:''}</option>
							)}
						</optgroup>)}
					</select>
				</label>
				<button type="button" className="btn" onClick={()=>void load()} disabled={loading}><RefreshCw size={15} className={loading?'spin':''}/> Actualizar</button>
			</div>
			<div className="reports-export">
				<button type="button" className="btn" onClick={()=>void exportReport('xlsx')} disabled={!!exporting||loading}>
					{exporting==='xlsx'?<Loader2 size={16} className="spin"/>:<FileSpreadsheet size={16}/>} Exportar Excel (.xlsx)
				</button>
				<button type="button" className="btn primary" onClick={()=>void exportReport('pdf')} disabled={!!exporting||loading}>
					{exporting==='pdf'?<Loader2 size={16} className="spin"/>:<FileText size={16}/>} Exportar PDF
				</button>
			</div>
		</section>

		{error&&<div className="error" role="alert"><AlertTriangle size={17}/>{error}</div>}

		<div className="stats-grid">
			<div className="stat-card green"><div><p>Disponibilidad global</p><strong>{data?pct(data.global_availability):'—'}</strong><small>Promedio de equipos con lecturas en el período</small></div><span className="stat-icon"><Activity size={22}/></span></div>
			<div className="stat-card blue"><div><p>Equipos monitoreados</p><strong>{data?number(data.monitored_devices):'—'}</strong><small>{data?`De ${data.total_devices} equipos registrados`:'Inventario en proceso'}</small></div><span className="stat-icon"><Server size={22}/></span></div>
			<div className="stat-card"><div><p>Cumplimiento SLA</p><strong>{data?pct(data.sla_compliance_pct):'—'}</strong><small>Equipos con disponibilidad ≥ 99.5 %</small></div><span className="stat-icon"><ShieldCheck size={22}/></span></div>
			<div className="stat-card amber"><div><p>Incidentes del período</p><strong>{data?number(data.total_incidents):'—'}</strong><small>Alertas registradas en Prometheus / Grafana</small></div><span className="stat-icon"><AlertTriangle size={22}/></span></div>
		</div>

		<section className="card">
			<div className="card-heading">
				<div>
					<h3>Detalle de disponibilidad por equipo</h3>
					<p>{data?`${data.period_label} · Generado ${new Date(data.generated_at*1000).toLocaleString('es-PE')}`:'Consultando métricas históricas…'}</p>
				</div>
				<div className="search-box" style={{maxWidth:'300px'}}>
					<Search size={16}/>
					<input value={search} onChange={e=>setSearch(e.target.value)} placeholder="Buscar equipo, IP o facultad" aria-label="Buscar equipo en el reporte"/>
				</div>
			</div>
			<div className="table-scroll">
				<table className="sla-table">
					<thead><tr>
						<th>Equipo</th><th>Facultad / Zona</th><th>Disponibilidad</th><th>Tiempo caído</th>
						<th>CPU prom. / máx.</th><th>Temperatura prom. / máx.</th><th>Incidentes</th><th>Estado SLA</th>
					</tr></thead>
					<tbody>
						{devices.map(device=>{
							const tone=device.availability_pct>=99.5?'':device.availability_pct>=98?'warn':'bad';
							return <tr key={device.id}>
								<td><div className="sla-device"><strong>{device.name}</strong><small>{device.equipment_type==='Access Point'?'AP':device.equipment_type} · {device.ip||'sin IP'} · {device.vendor||'sin marca'}</small></div></td>
								<td>{device.faculty||'Sin facultad'}</td>
								<td><div className={'sla-bar '+tone}><div><i style={{width:`${Math.max(0,Math.min(100,device.availability_pct))}%`}}/></div><span>{pct(device.availability_pct)}</span></div></td>
								<td>{downtime(device.downtime_minutes)}</td>
								<td>{device.cpu_avg==null?'—':`${device.cpu_avg.toFixed(1)} % / ${device.cpu_max?.toFixed(1)??'—'} %`}</td>
								<td>{device.temperature_avg==null?'—':`${device.temperature_avg.toFixed(1)} °C / ${device.temperature_max?.toFixed(1)??'—'} °C`}</td>
								<td>{device.incidents}</td>
								<td><span className={'sla-badge '+(statusTone[device.sla_status]||'none')}>{device.sla_status}</span></td>
							</tr>;
						})}
					</tbody>
				</table>
				{loading&&!data&&<div className="loading">Calculando disponibilidad y SLA…</div>}
				{!loading&&!devices.length&&<div className="empty reports-empty"><FileText size={30}/><h3>Sin datos para mostrar</h3><p>No hay equipos registrados para el período y la facultad seleccionados.</p></div>}
			</div>
			<p className="card-note">La disponibilidad se calcula con las muestras de uptime de Prometheus. Los equipos sin lecturas se muestran como «Sin datos» y no afectan el promedio global.</p>
		</section>

		{data&&data.faculties.length>0&&<section className="card">
			<div className="card-heading"><div><h3>Resumen ejecutivo por Facultad / Zona</h3><p>Disponibilidad agregada y cumplimiento del SLA institucional.</p></div></div>
			<div className="table-scroll">
				<table>
					<thead><tr><th>Facultad / Zona</th><th>Equipos</th><th>Disponibilidad</th><th>Tiempo caído</th><th>Incidentes</th><th>Estado SLA</th></tr></thead>
					<tbody>{data.faculties.map(item=><tr key={item.faculty}>
						<td><strong>{item.faculty||'Sin facultad'}</strong></td>
						<td>{item.devices}</td>
						<td>{pct(item.availability_pct)}</td>
						<td>{downtime(item.downtime_minutes)}</td>
						<td>{item.incidents}</td>
						<td><span className={'sla-badge '+(statusTone[item.sla_status]||'none')}>{item.sla_status}</span></td>
					</tr>)}</tbody>
				</table>
			</div>
		</section>}

		<div className="notice">
			<CheckCircle2 size={17}/>
			<span>Los reportes PDF y Excel incluyen el resumen por Facultad / Zona, el detalle por equipo y los equipos con mayor tiempo de indisponibilidad. La clasificación institucional es: Cumple SLA ≥ 99.5 %, En observación 98.0–99.49 % y Crítico &lt; 98.0 %.</span>
		</div>
	</div>;
}
