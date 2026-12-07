import {useCallback,useEffect,useState} from 'react';
import {api} from './api';

export function useLoad<T>(path:string,interval=0){
  const [data,setData]=useState<T|null>(null),[error,setError]=useState('');
  const refresh=useCallback(async()=>{
    try{setData(await api<T>(path));setError('');}
    catch(e){setData(null);setError((e as Error).message);}
  },[path]);
  useEffect(()=>{
    void refresh();
    if(interval){const id=setInterval(refresh,interval);return()=>clearInterval(id);}
  },[refresh,interval]);
  return {data,error,refresh};
}
