export type Role = 'admin'|'operator'|'viewer';
export type User = {id:number;username:string;name:string;role:Role;active:number};
export type Device = {id:string;name:string;role:string;faculty:string;vendor:string;model:string;ports:number;cpu:boolean;temp:boolean;cpu_percent:number|null;temperature_celsius:number|null;ports_active:number|null;ports_total:number|null;clients:number|null;status:string;fresh:boolean;last_success:number|null;ports_without_link:number|null};
export type Overview = {devices:Device[];faculties:string[];updated_at:number|null;source_healthy:boolean;mode:string};
export type Faculty = {id:string;name:string;description:string;zones_count:number;equipment_count:number};
export type Zone = {id:string;name:string;faculty_id:string;faculty_name:string;description:string;building:string;floor:string;equipment_count:number};
let csrf = '';
export function setCsrf(value:string){csrf=value;}
export async function api<T=any>(path:string,method='GET',body?:unknown):Promise<T>{
  const res=await fetch('/api'+path,{method,credentials:'same-origin',headers:{...(body?{'Content-Type':'application/json'}:{}),...(method!=='GET'?{'X-CSRF-Token':csrf}:{})},body:body?JSON.stringify(body):undefined});
  if(!res.ok){let msg='No se pudo completar la solicitud.';try{const data=await res.json();msg=typeof data.detail==='string'?data.detail:'Revisa los datos ingresados.';}catch{}if(res.status===401 && path!=='/auth/login')window.dispatchEvent(new Event('oti-session-expired'));throw new Error(msg);}
  return res.json();
}
export const roleName:Record<Role,string>={admin:'Administrador',operator:'Operador',viewer:'Consulta'};
export function number(value:number|null|undefined,suffix='',digits=0){return value==null?'—':value.toLocaleString('es-PE',{maximumFractionDigits:digits})+suffix;}
export function clock(value:number|null|undefined){return value?new Date(value*1000).toLocaleTimeString('es-PE',{hour:'2-digit',minute:'2-digit',second:'2-digit'}):'Sin lectura';}
