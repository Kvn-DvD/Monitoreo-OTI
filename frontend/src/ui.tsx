import {ReactNode} from 'react';
import {AlertTriangle,Info,X} from 'lucide-react';

export function Notice({children,type='info'}:{children:ReactNode;type?:string}){
  return <div className={'notice '+type}><Info size={17}/><span>{children}</span></div>;
}

export function ErrorBox({text}:{text:string}){
  return text?<div className="error" role="alert"><AlertTriangle size={17}/>{text}</div>:null;
}

export function Modal({title,children,onClose,wide=false}:{title:string;children:ReactNode;onClose:()=>void;wide?:boolean}){
  return <div className="modal-backdrop" onMouseDown={e=>{if(e.target===e.currentTarget)onClose();}}>
    <section className={'modal '+(wide?'modal-wide':'')} role="dialog" aria-modal="true" aria-label={title}>
      <div className="card-heading"><h2>{title}</h2><button className="icon-button" onClick={onClose} aria-label="Cerrar"><X size={20}/></button></div>
      {children}
    </section>
  </div>;
}
