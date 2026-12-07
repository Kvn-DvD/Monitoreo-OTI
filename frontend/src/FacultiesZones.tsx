import {FormEvent,useEffect,useState} from 'react';
import {Building2,Plus,Edit2,Trash2,RefreshCw,Search,ChevronRight,MapPin} from 'lucide-react';
import {api} from './api';
import './equipment.css';

type Faculty={
  id:string;name:string;description:string;created_at:number;updated_at:number;
  zones_count:number;equipment_count:number;
};
type Zone={
  id:string;name:string;faculty_id:string;faculty_name:string;description:string;
  building:string;floor:string;created_at:number;updated_at:number;
  equipment_count:number;
};
type FacultyDraft={name:string;description:string};
type ZoneDraft={name:string;faculty_id:string;description:string;building:string;floor:string};
const errorText=(error:unknown)=>error instanceof Error?error.message:'No se pudo completar la operación.';

export default function FacultiesZones({canCreate,canEdit,canDelete}:{canCreate:boolean;canEdit:boolean;canDelete:boolean}){
  const [faculties,setFaculties]=useState<Faculty[]>([]);
  const [zones,setZones]=useState<Zone[]>([]);
  const [loading,setLoading]=useState(true);
  const [error,setError]=useState('');
  const [notice,setNotice]=useState('');
  const [query,setQuery]=useState('');
  const [activeTab,setActiveTab]=useState<'faculties'|'zones'>('faculties');

  const [facultyDraft,setFacultyDraft]=useState<FacultyDraft|null>(null);
  const [editingFaculty,setEditingFaculty]=useState<string|null>(null);

  const [zoneDraft,setZoneDraft]=useState<ZoneDraft|null>(null);
  const [editingZone,setEditingZone]=useState<string|null>(null);
  const [busy,setBusy]=useState(false);

  async function refresh(){
    try{
      const [fRes,zRes]=await Promise.all([
        api<{faculties:Faculty[]}>('/faculties'),
        api<{zones:Zone[]}>('/zones'),
      ]);
      setFaculties(fRes.faculties);
      setZones(zRes.zones);
      setError('');
    }catch(e){
      setError(errorText(e));
    }finally{
      setLoading(false);
    }
  }
  useEffect(()=>{void refresh();},[]);

  const filteredFaculties=faculties.filter(f=>(f.name+' '+f.description).toLowerCase().includes(query.toLowerCase()));
  const filteredZones=zones.filter(z=>(z.name+' '+z.faculty_name+' '+z.building+' '+z.description).toLowerCase().includes(query.toLowerCase()));

  function beginFaculty(item?:Faculty){
    setEditingFaculty(item?.id||null);
    setFacultyDraft(item?{name:item.name,description:item.description}:{name:'',description:''});
    setNotice('');setError('');
  }
  function beginZone(item?:Zone){
    setEditingZone(item?.id||null);
    setZoneDraft(item?{name:item.name,faculty_id:item.faculty_id,description:item.description,building:item.building,floor:item.floor}:{name:'',faculty_id:'',description:'',building:'',floor:''});
    setNotice('');setError('');
  }
  function changeFaculty<K extends keyof FacultyDraft>(key:K,value:FacultyDraft[K]){setFacultyDraft(c=>c?{...c,[key]:value}:c);}
  function changeZone<K extends keyof ZoneDraft>(key:K,value:ZoneDraft[K]){setZoneDraft(c=>c?{...c,[key]:value}:c);}

  async function saveFaculty(e:FormEvent){
    e.preventDefault();if(!facultyDraft)return;setBusy(true);setError('');
    try{
      await api('/faculties'+(editingFaculty?'/'+editingFaculty:''),editingFaculty?'PUT':'POST',facultyDraft);
      setFacultyDraft(null);setNotice(editingFaculty?'Facultad actualizada.':'Facultad creada.');await refresh();
    }catch(e){setError(errorText(e));}finally{setBusy(false);}
  }
  async function saveZone(e:FormEvent){
    e.preventDefault();if(!zoneDraft)return;setBusy(true);setError('');
    try{
      await api('/zones'+(editingZone?'/'+editingZone:''),editingZone?'PUT':'POST',zoneDraft);
      setZoneDraft(null);setNotice(editingZone?'Zona actualizada.':'Zona creada.');await refresh();
    }catch(e){setError(errorText(e));}finally{setBusy(false);}
  }
  async function removeFaculty(item:Faculty){
    if(!window.confirm(`¿Eliminar la facultad "${item.name}"? Se verificarán equipos y zonas asociados.`))return;
    try{await api('/faculties/'+item.id,'DELETE',{});setNotice('Facultad eliminada.');await refresh();}catch(e){setError(errorText(e));}
  }
  async function removeZone(item:Zone){
    if(!window.confirm(`¿Eliminar la zona "${item.name}" (${item.faculty_name})? Se verificarán equipos asociados.`))return;
    try{await api('/zones/'+item.id,'DELETE',{});setNotice('Zona eliminada.');await refresh();}catch(e){setError(errorText(e));}
  }

  return <section className="card equipment-panel">
    <div className="card-heading">
      <div><h3>Facultades y zonas</h3><p>Organiza el inventario por ubicación: facultades (sedes/campus) y zonas (edificios/áreas).</p></div>
      <div className="equipment-heading-actions">
        <button className="icon-button" aria-label="Actualizar" onClick={()=>void refresh()}><RefreshCw size={17}/></button>
        {canCreate&&activeTab==='faculties'&&<button className="btn primary" onClick={()=>beginFaculty()}><Plus size={16}/> Nueva facultad</button>}
        {canCreate&&activeTab==='zones'&&<button className="btn primary" onClick={()=>beginZone()}><Plus size={16}/> Nueva zona</button>}
      </div>
    </div>
    {error&&<div className="error equipment-message" role="alert">{error}</div>}
    {notice&&<p className="equipment-notice" role="status">{notice}</p>}

    <div className="equipment-toolbar" style={{borderBottom:'1px solid var(--border)',paddingBottom:'12px',marginBottom:'8px'}}>
      <div style={{display:'flex',gap:'8px'}}>
        <button className={'btn '+(activeTab==='faculties'?'primary':'')} onClick={()=>setActiveTab('faculties')}>
          <Building2 size={16}/> Facultades
        </button>
        <button className={'btn '+(activeTab==='zones'?'primary':'')} onClick={()=>setActiveTab('zones')}>
          <MapPin size={16}/> Zonas
        </button>
      </div>
      <div style={{display:'flex',alignItems:'center',gap:'12px',marginLeft:'auto'}}>
        <input aria-label="Buscar" placeholder={activeTab==='faculties'?'Buscar facultad…':'Buscar zona, facultad, edificio…'} value={query} onChange={e=>setQuery(e.target.value)} style={{width:'min(360px,100%)'}}/>
        <span style={{fontSize:'11px',color:'#758990'}}>{activeTab==='faculties'?filteredFaculties.length:filteredZones.length} {activeTab==='faculties'?'facultades':'zonas'}</span>
      </div>
    </div>

    {activeTab==='faculties' && (
      <div className="table-scroll">
        <table className="device-table equipment-table">
          <thead><tr><th>Facultad / Sede</th><th>Descripción</th><th>Zonas</th><th>Equipos</th><th>Acciones</th></tr></thead>
          <tbody>
            {filteredFaculties.map(item=><tr key={item.id}>
              <td><strong>{item.name}</strong></td>
              <td style={{maxWidth:'320px',whiteSpace:'nowrap',overflow:'hidden',textOverflow:'ellipsis'}}>{item.description||'—'}</td>
              <td><span className="status good">{item.zones_count}</span></td>
              <td><span className="status good">{item.equipment_count}</span></td>
              <td>
                <div className="equipment-row-actions">
                  {canEdit&&<button className="icon-button" title="Editar facultad" aria-label={'Editar '+item.name} onClick={()=>beginFaculty(item)}><Edit2 size={16}/></button>}
                  {canDelete&&<button className="icon-button danger" title="Eliminar facultad" aria-label={'Eliminar '+item.name} onClick={()=>void removeFaculty(item)}><Trash2 size={16}/></button>}
                  <button className="icon-button" title="Ver zonas" aria-label={'Ver zonas de '+item.name} onClick={()=>{setQuery(item.name);setActiveTab('zones');}}><ChevronRight size={18}/></button>
                </div>
              </td>
            </tr>)}
            {!loading&&!filteredFaculties.length&&<tr><td colSpan={5} className="equipment-empty">No hay facultades registradas{query?' con ese criterio.':'.'}</td></tr>}
          </tbody>
        </table>
        {loading&&<p className="equipment-empty">Cargando facultades…</p>}
      </div>
    )}

    {activeTab==='zones' && (
      <div className="table-scroll">
        <table className="device-table equipment-table">
          <thead><tr><th>Zona / Área</th><th>Facultad</th><th>Edificio / Piso</th><th>Equipos</th><th>Acciones</th></tr></thead>
          <tbody>
            {filteredZones.map(item=><tr key={item.id}>
              <td><strong>{item.name}</strong><small className="equipment-subline">{item.description||'—'}</small></td>
              <td>{item.faculty_name}</td>
              <td>{item.building||'—'}{item.floor&&' · Piso '+item.floor}</td>
              <td><span className="status good">{item.equipment_count}</span></td>
              <td>
                <div className="equipment-row-actions">
                  {canEdit&&<button className="icon-button" title="Editar zona" aria-label={'Editar '+item.name} onClick={()=>beginZone(item)}><Edit2 size={16}/></button>}
                  {canDelete&&<button className="icon-button danger" title="Eliminar zona" aria-label={'Eliminar '+item.name} onClick={()=>void removeZone(item)}><Trash2 size={16}/></button>}
                </div>
              </td>
            </tr>)}
            {!loading&&!filteredZones.length&&<tr><td colSpan={5} className="equipment-empty">No hay zonas registradas{query?' con ese criterio.':'.'}</td></tr>}
          </tbody>
        </table>
        {loading&&<p className="equipment-empty">Cargando zonas…</p>}
      </div>
    )}

    {facultyDraft&&<div className="modal-backdrop" onMouseDown={e=>{if(e.target===e.currentTarget)setFacultyDraft(null);}}><section className="modal equipment-modal" role="dialog" aria-modal="true" aria-label={editingFaculty?'Editar facultad':'Nueva facultad'}>
      <div className="card-heading"><h2>{editingFaculty?'Editar facultad':'Nueva facultad'}</h2><button className="icon-button" onClick={()=>setFacultyDraft(null)} aria-label="Cerrar">×</button></div>
      <form className="modal-form equipment-form" onSubmit={saveFaculty}>
        <div className="equipment-fields" style={{gridTemplateColumns:'1fr'}}>
          <label>Nombre de la facultad / sede<input value={facultyDraft.name} onChange={e=>changeFaculty('name',e.target.value)} maxLength={120} required/></label>
          <label className="equipment-full-field">Descripción<textarea rows={3} value={facultyDraft.description} onChange={e=>changeFaculty('description',e.target.value)} placeholder="Descripción, campus, observaciones…" maxLength={500}/></label>
        </div>
        {error&&<div className="error" role="alert">{error}</div>}
        <div className="form-actions"><button type="button" className="btn" onClick={()=>setFacultyDraft(null)}>Cancelar</button><button className="btn primary" disabled={busy}>{busy?'Guardando…':editingFaculty?'Actualizar':'Crear facultad'}</button></div>
      </form></section></div>}

    {zoneDraft&&<div className="modal-backdrop" onMouseDown={e=>{if(e.target===e.currentTarget)setZoneDraft(null);}}><section className="modal equipment-modal" role="dialog" aria-modal="true" aria-label={editingZone?'Editar zona':'Nueva zona'}>
      <div className="card-heading"><h2>{editingZone?'Editar zona':'Nueva zona'}</h2><button className="icon-button" onClick={()=>setZoneDraft(null)} aria-label="Cerrar">×</button></div>
      <form className="modal-form equipment-form" onSubmit={saveZone}>
        <div className="equipment-fields">
          <label>Nombre de la zona / área<input value={zoneDraft.name} onChange={e=>changeZone('name',e.target.value)} maxLength={120} required/></label>
          <label>Facultad<select value={zoneDraft.faculty_id} onChange={e=>changeZone('faculty_id',e.target.value)} required><option value="">Selecciona una facultad</option>{faculties.map(f=><option key={f.id} value={f.id}>{f.name}</option>)}</select></label>
          <label>Descripción<input value={zoneDraft.description} onChange={e=>changeZone('description',e.target.value)} maxLength={500} placeholder="Descripción, observaciones…"/></label>
          <label>Edificio<input value={zoneDraft.building} onChange={e=>changeZone('building',e.target.value)} maxLength={120} placeholder="Ej. Edificio A, Pabellón Central"/></label>
          <label>Piso<input value={zoneDraft.floor} onChange={e=>changeZone('floor',e.target.value)} maxLength={50} placeholder="Ej. 1, PB, Sótano"/></label>
        </div>
        <p className="equipment-security-note">La zona se asocia a equipos mediante el campo «Zona/VLAN» del equipo, que debe coincidir con el nombre de la zona.</p>
        {error&&<div className="error" role="alert">{error}</div>}
        <div className="form-actions"><button type="button" className="btn" onClick={()=>setZoneDraft(null)}>Cancelar</button><button className="btn primary" disabled={busy}>{busy?'Guardando…':editingZone?'Actualizar':'Crear zona'}</button></div>
      </form></section></div>}
  </section>;
}