import {Dispatch,FormEvent,SetStateAction,useState} from 'react';
import {Activity,Check,Eye,KeyRound,LockKeyhole,Pencil,Plus,ShieldCheck,SlidersHorizontal,Trash2,X} from 'lucide-react';
import {api,can,Permissions,Role,RoleDef,User} from './api';
import {useLoad} from './useLoad';
import {ErrorBox,Modal,Notice} from './ui';

type ModuleDef={name:string;label:string;actions:{name:string;label:string}[]};

function emptyPermissions(modules:ModuleDef[]):Permissions{
  const result:Permissions={};
  modules.forEach(module=>{
    result[module.name]={};
    module.actions.forEach(action=>{result[module.name][action.name]=0;});
  });
  return result;
}

function normalizePermissions(modules:ModuleDef[],source?:Permissions):Permissions{
  const result:Permissions={};
  modules.forEach(module=>{
    result[module.name]={};
    module.actions.forEach(action=>{result[module.name][action.name]=source?.[module.name]?.[action.name]?1:0;});
  });
  return result;
}

function PermissionMatrix({modules,permissions,editable=false,onToggle}:{modules:ModuleDef[];permissions:Permissions;editable?:boolean;onToggle?:(module:string,action:string)=>void}){
  return <div className={'perm-matrix '+(editable?'is-editable':'')}>
    {modules.map(module=><div className="perm-row" key={module.name}>
      <div className="perm-module"><strong>{module.label}</strong></div>
      <div className="perm-actions">
        {module.actions.map(action=>{
          const allowed=!!permissions?.[module.name]?.[action.name];
          return editable
            ?<label className={'perm-toggle '+(allowed?'on':'')} key={action.name}>
                <input type="checkbox" checked={allowed} onChange={()=>onToggle?.(module.name,action.name)}/>
                <span>{action.label}</span>
              </label>
            :<span className={'perm-chip '+(allowed?'on':'off')} key={action.name}>
                {allowed?<Check size={12}/>:<X size={12}/>} {action.label}
              </span>;
        })}
      </div>
    </div>)}
  </div>;
}

function RoleIcon({role}:{role:RoleDef}){
  if(role.name==='admin')return <ShieldCheck/>;
  if(role.name==='operator')return <Activity/>;
  if(role.name==='viewer')return <Eye/>;
  return <SlidersHorizontal/>;
}

export default function UsersPage({self}:{self:User}){
  const usersLoad=useLoad<{users:User[]}>('/users');
  const rolesLoad=useLoad<{roles:RoleDef[];modules:ModuleDef[]}>('/roles');
  const roles=rolesLoad.data?.roles||[];
  const modules=rolesLoad.data?.modules||[];
  const [mode,setMode]=useState<'new'|'edit'|'password'|'role'|null>(null);
  const [target,setTarget]=useState<User|null>(null);
  const [targetRole,setTargetRole]=useState<RoleDef|null>(null);
  const [name,setName]=useState(''),[username,setUsername]=useState('');
  const [role,setRole]=useState<Role>('viewer'),[active,setActive]=useState(true);
  const [password,setPassword]=useState('');
  const [roleLabel,setRoleLabel]=useState(''),[roleDescription,setRoleDescription]=useState('');
  const [rolePermissions,setRolePermissions]=useState<Permissions>({});
  const [userPermissions,setUserPermissions]=useState<Permissions>({});
  const [msg,setMsg]=useState(''),[notice,setNotice]=useState(''),[busy,setBusy]=useState(false);

  const canCreate=can(self,'users','create'),canEdit=can(self,'users','edit');
  const canDelete=can(self,'users','delete'),canReset=can(self,'users','reset_password');

  function openUser(next:'new'|'edit'|'password',user?:User){
    setMode(next);setTarget(user||null);
    setName(user?.name||'');setUsername(user?.username||'');
    setRole(user?.role||roles[0]?.name||'viewer');setActive(!!user?.active);
    const assigned=user?roles.find(item=>item.name===user.role):undefined;
    setUserPermissions(normalizePermissions(modules,assigned?.permissions));
    setPassword('');setMsg('');setNotice('');
  }
  function openRole(roleDef?:RoleDef){
    setMode('role');setTargetRole(roleDef||null);
    setRoleLabel(roleDef?.label||'');setRoleDescription(roleDef?.description||'');
    setRolePermissions(roleDef?normalizePermissions(modules,roleDef.permissions):emptyPermissions(modules));
    setMsg('');setNotice('');
  }
  function togglePermission(setter:Dispatch<SetStateAction<Permissions>>,module:string,action:string){
    setter(current=>({...current,[module]:{...current[module],[action]:current[module]?.[action]?0:1}}));
  }
  function toggleRolePermission(module:string,action:string){togglePermission(setRolePermissions,module,action);}
  function toggleUserPermission(module:string,action:string){togglePermission(setUserPermissions,module,action);}
  function closeModal(){setMode(null);setMsg('');}

  async function submitUser(e:FormEvent){
    e.preventDefault();setBusy(true);setMsg('');
    try{
      let permissionsChanged=false;
      if(mode==='new')await api('/users','POST',{username,name,role,password});
      else if(mode==='edit'){
        const current=target!;
        const assigned=roles.find(item=>item.name===current.role);
        const currentPermissions=normalizePermissions(modules,assigned?.permissions);
        const normalized=normalizePermissions(modules,userPermissions);
        permissionsChanged=!!assigned&&current.role!=='admin'&&JSON.stringify(normalized)!==JSON.stringify(currentPermissions);
        if(assigned&&current.role!=='admin'&&permissionsChanged){
          await api('/roles/'+assigned.id,'PUT',{label:assigned.label,description:assigned.description,permissions:normalized});
        }
        await api('/users/'+current.id,'PATCH',{role:current.role,active});
      }
      else if(mode==='password')await api('/users/'+target!.id+'/password','POST',{password});
      setMode(null);await Promise.all([usersLoad.refresh(),rolesLoad.refresh()]);
      setNotice(mode==='password'?'Contraseña restablecida. Se cerraron las sesiones anteriores.':permissionsChanged?'Permisos del perfil actualizados y cuenta guardada.':'Cambios guardados correctamente.');
    }catch(e){setMsg((e as Error).message);}
    finally{setBusy(false);}
  }

  async function submitRole(e:FormEvent){
    e.preventDefault();setBusy(true);setMsg('');
    try{
      const payload={label:roleLabel,description:roleDescription,permissions:rolePermissions};
      if(targetRole)await api('/roles/'+targetRole.id,'PUT',payload);
      else await api('/roles','POST',payload);
      setMode(null);await Promise.all([rolesLoad.refresh(),usersLoad.refresh()]);
      setNotice(targetRole?'Perfil actualizado correctamente.':'Perfil creado correctamente.');
    }catch(e){setMsg((e as Error).message);}
    finally{setBusy(false);}
  }

  async function removeRole(roleDef:RoleDef){
    if(roleDef.name==='admin')return;
    if(!window.confirm('¿Eliminar el perfil «'+roleDef.label+'»? Solo es posible si no tiene usuarios asignados.'))return;
    setMsg('');setNotice('');
    try{
      await api('/roles/'+roleDef.id,'DELETE');
      await Promise.all([rolesLoad.refresh(),usersLoad.refresh()]);
      setNotice('Perfil eliminado.');
    }catch(e){setMsg((e as Error).message);}
  }

  const accessRole=target?roles.find(item=>item.name===target.role):undefined;
  const isAdminAccess=target?.role==='admin';
  const isAdminRole=targetRole?.name==='admin';

  return <>
    <div className="page-intro">
      <div><span className="eyebrow">CONTROL DE ACCESO</span><h1>Usuarios y permisos</h1><p>Cada persona accede con su cuenta y un perfil con permisos por módulo y acción.</p></div>
      <div className="page-actions">
        {canCreate&&<button className="btn" onClick={()=>openRole()}><Plus size={16}/> Nuevo perfil</button>}
        {canCreate&&<button className="btn primary" onClick={()=>openUser('new')}><Plus size={17}/> Nuevo usuario</button>}
      </div>
    </div>
    <ErrorBox text={usersLoad.error||rolesLoad.error}/>
    {msg&&<ErrorBox text={msg}/>}
    {notice&&<Notice>{notice}</Notice>}

    <div className="section-label"><h2>Perfiles disponibles</h2><span>{roles.length} perfiles</span></div>
    <div className="role-grid role-grid-wide">
      {roles.map(roleDef=><div className="card role-card role-card-detailed" key={roleDef.id}>
        <span><RoleIcon role={roleDef}/></span>
        <div className="role-card-copy">
          <h3>{roleDef.label}</h3>
          <p>{roleDef.description||'Perfil personalizado del sistema.'}</p>
          <div className="role-meta">
            <small>{roleDef.name==='admin'?'Perfil base · eliminación protegida':roleDef.is_system?'Perfil base':'Perfil personalizado'}</small>
            <small>{roleDef.users_count||0} usuario(s)</small>
          </div>
        </div>
        <div className="role-actions">
          {canEdit&&<button className="text-link" onClick={()=>openRole(roleDef)}><Pencil size={13}/> Editar perfil / permisos</button>}
          {canDelete&&<button className="text-link danger" disabled={roleDef.name==='admin'} title={roleDef.name==='admin'?'El perfil Administrador no se puede eliminar':undefined} onClick={()=>void removeRole(roleDef)}><Trash2 size={13}/> Eliminar perfil</button>}
        </div>
      </div>)}
      {!roles.length&&<div className="card empty"><SlidersHorizontal size={28}/><h3>Cargando perfiles</h3><p>Los perfiles disponibles aparecerán aquí.</p></div>}
    </div>

    <section className="card table-scroll">
      <div className="card-heading"><div><h3>Cuentas del sistema</h3><p>Perfil, estado y acciones de cada usuario.</p></div><span className="small-count">{usersLoad.data?.users.length||0}</span></div>
      <table>
        <thead><tr><th>Persona</th><th>Usuario</th><th>Perfil</th><th>Estado</th><th>Acciones</th></tr></thead>
        <tbody>{usersLoad.data?.users.map(user=><tr key={user.id}>
          <td><span className="user-cell"><span className="avatar">{user.name.charAt(0)}</span><strong>{user.name}</strong>{user.id===self.id&&<small>Tú</small>}</span></td>
          <td>{user.username}</td>
          <td><span className="role-pill">{user.role_label||user.role}</span></td>
          <td><span className={'status '+(user.active?'good':'bad')}><i/>{user.active?'Activo':'Desactivado'}</span></td>
          <td><div className="row-actions">
            {canEdit&&<button className="text-link" disabled={user.id===self.id} onClick={()=>openUser('edit',user)}>Editar acceso</button>}
            {canReset&&<button className="icon-button" disabled={user.id===self.id} title="Restablecer contraseña" aria-label={'Restablecer contraseña de '+user.name} onClick={()=>openUser('password',user)}><KeyRound size={16}/></button>}
          </div></td>
        </tr>)}</tbody>
      </table>
    </section>

    <Notice>Los permisos pertenecen al perfil y se comparten con todas las cuentas que lo tengan asignado. El perfil Administrador conserva acceso total y no se puede eliminar; Operador, Consulta y los perfiles personalizados se pueden editar y, si no tienen usuarios, eliminar.</Notice>

    {mode&&mode!=='role'&&<Modal wide={mode==='edit'} title={mode==='new'?'Crear usuario':mode==='edit'?'Editar acceso':'Restablecer contraseña'} onClose={closeModal}>
      <form className="modal-form" onSubmit={submitUser}>
        {mode==='new'?<>
          <label>Nombre completo<input value={name} onChange={e=>setName(e.target.value)} minLength={2} maxLength={80} required/></label>
          <label>Nombre de usuario<input value={username} onChange={e=>setUsername(e.target.value.toLowerCase())} pattern="[a-z0-9][a-z0-9._\-]{2,39}" minLength={3} maxLength={40} required/><small>Letras minúsculas, números, punto, guion o guion bajo.</small></label>
          <label>Perfil<select value={role} onChange={e=>setRole(e.target.value)}>{(roles.length?roles:[{name:'viewer',label:'Consulta'}]).map(roleDef=><option key={roleDef.name} value={roleDef.name}>{roleDef.label}</option>)}</select></label>
        </>:mode==='edit'?<div className="access-identity">
          <span className="avatar">{target?.name.charAt(0)}</span>
          <div className="access-copy"><strong>{target?.name}</strong><small>{target?.username} · Perfil: {accessRole?.label||target?.role}</small></div>
          <span className="role-pill">{accessRole?.label||target?.role}</span>
        </div>:<p className="muted">{target?.name} · {target?.username}</p>}
        {mode==='edit'&&<div className="perm-editor">
          <div className="perm-editor-head"><strong>Permisos del perfil {accessRole?.label||target?.role}</strong><small>{accessRole?.description||'Define los módulos y acciones disponibles para este perfil.'} Se aplican a {accessRole?.users_count||0} usuario(s) con este perfil.</small></div>
          {isAdminAccess
            ?<><PermissionMatrix modules={modules} permissions={normalizePermissions(modules,accessRole?.permissions)}/><p className="perm-note perm-lock-note"><LockKeyhole size={13}/> El perfil Administrador conserva acceso total por seguridad. Edita sus datos desde la tarjeta de perfil.</p></>
            :<><PermissionMatrix modules={modules} permissions={userPermissions} editable onToggle={toggleUserPermission}/><p className="perm-note">Activa o desactiva cada permiso. Al guardar, el cambio se aplica a todas las cuentas con el perfil «{accessRole?.label||target?.role}».</p></>}
        </div>}
        {mode==='edit'&&<label className="checkbox"><input type="checkbox" checked={active} onChange={e=>setActive(e.target.checked)}/> Cuenta activa</label>}
        {mode!=='edit'&&<label>Nueva contraseña<input type="password" autoComplete="new-password" minLength={12} maxLength={128} value={password} onChange={e=>setPassword(e.target.value)} required/><small>Al menos 12 caracteres. Compártela directamente con la persona.</small></label>}
        <ErrorBox text={msg}/>
        <div className="form-actions"><button type="button" className="btn" onClick={closeModal}>Cancelar</button><button className="btn primary" disabled={busy}>{busy?'Guardando…':'Guardar cambios'}</button></div>
      </form>
    </Modal>}

    {mode==='role'&&<Modal wide title={targetRole?(isAdminRole?'Editar perfil Administrador':'Editar perfil'):'Crear perfil'} onClose={closeModal}>
      <form className="modal-form" onSubmit={submitRole}>
        <label>Nombre del perfil<input value={roleLabel} onChange={e=>setRoleLabel(e.target.value)} minLength={2} maxLength={60} placeholder="Ej. Técnico de Campo" required/></label>
        <label>Descripción breve<input value={roleDescription} onChange={e=>setRoleDescription(e.target.value)} maxLength={200} placeholder="Responsabilidades del perfil"/></label>
        <div className="perm-editor">
          <div className="perm-editor-head"><strong>Acceso a módulos y permisos</strong><small>{isAdminRole?'El perfil Administrador mantiene acceso total; su matriz no se puede desactivar.':'Activa las acciones que podrá realizar este perfil en cada módulo.'}</small></div>
          {isAdminRole
            ?<><PermissionMatrix modules={modules} permissions={normalizePermissions(modules,targetRole?.permissions)}/><p className="perm-note perm-lock-note"><LockKeyhole size={13}/> Acceso total protegido. Puedes actualizar el nombre y la descripción del perfil.</p></>
            :<PermissionMatrix modules={modules} permissions={rolePermissions} editable onToggle={toggleRolePermission}/>}
        </div>
        <ErrorBox text={msg}/>
        <div className="form-actions"><button type="button" className="btn" onClick={closeModal}>Cancelar</button><button className="btn primary" disabled={busy}>{busy?'Guardando…':targetRole?'Guardar perfil':'Crear perfil'}</button></div>
      </form>
    </Modal>}
  </>;
}
