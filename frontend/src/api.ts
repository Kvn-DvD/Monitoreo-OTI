export type Role = string;
export type Permissions = Record<string,Record<string,number>>;
export type RoleDef = {id:number;name:Role;label:string;description:string;is_system:number;permissions:Permissions;users_count?:number};
export type PermissionModule = {name:string;label:string;actions:{name:string;label:string}[]};
export type User = {id:number;username:string;name:string;role:Role;role_label?:string;active:number;permissions?:Permissions};
export type Device = {id:string;name:string;role:string;faculty:string;vendor:string;model:string;ports:number;cpu:boolean;temp:boolean;cpu_percent:number|null;temperature_celsius:number|null;ports_active:number|null;ports_total:number|null;clients:number|null;status:string;fresh:boolean;last_success:number|null;ports_without_link:number|null};
export type Overview = {devices:Device[];faculties:string[];updated_at:number|null;source_healthy:boolean;mode:string};
export type Faculty = {id:string;name:string;description:string;zones_count:number;equipment_count:number};
export type Zone = {id:string;name:string;faculty_id:string;faculty_name:string;description:string;building:string;floor:string;equipment_count:number};
let csrf = '';
export function setCsrf(value:string){csrf=value;}
export async function api<T=any>(path:string,method='GET',body?:unknown,options?:{responseType?:'json'|'blob';headers?:Record<string,string>}):Promise<T>{
  const isFormData = body instanceof FormData;
  const headers:Record<string,string> = {
    ...(isFormData ? {} : (body?{'Content-Type':'application/json'}:{})),
    ...(method!=='GET'?{'X-CSRF-Token':csrf}:{}),
    ...(options?.headers || {}),
  };
  const res=await fetch('/api'+path,{
    method,
    credentials:'same-origin',
    headers,
    body: isFormData ? body : (body?JSON.stringify(body):undefined),
  });
  if(!res.ok){
    let msg='No se pudo completar la solicitud.';
    try{const data=await res.json();msg=typeof data.detail==='string'?data.detail:'Revisa los datos ingresados.';}catch{}
    if(res.status===401 && path!=='/auth/login')window.dispatchEvent(new Event('oti-session-expired'));
    throw new Error(msg);
  }
  if(options?.responseType === 'blob'){
    return res.blob() as Promise<T>;
  }
  return res.json();
}
export const roleName:Record<string,string>={admin:'Administrador',operator:'Operador',viewer:'Consulta'};
export function roleLabel(user?:User|null){return user?.role_label||roleName[user?.role||'']||user?.role||'';}
export function can(user:User|null|undefined,module:string,action:string){
  if(!user)return false;
  if(user.role==='admin')return true;
  return Boolean(user.permissions?.[module]?.[action]);
}
export function number(value:number|null|undefined,suffix='',digits=0){return value==null?'—':value.toLocaleString('es-PE',{maximumFractionDigits:digits})+suffix;}
export function clock(value:number|null|undefined){return value?new Date(value*1000).toLocaleTimeString('es-PE',{hour:'2-digit',minute:'2-digit',second:'2-digit'}):'Sin lectura';}
