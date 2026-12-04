"""Copias de datos de un volumen, conservando propietarios de Linux."""
from pathlib import Path,PurePosixPath
import argparse,sys,tarfile

def allowed(info):
    path=PurePosixPath(info.name)
    if path.is_absolute() or '..' in path.parts or '\\' in info.name or ':' in info.name:
        raise ValueError('La copia contiene una ruta no permitida.')
    if not info.isdir() and not info.isfile():raise ValueError('La copia contiene enlaces o archivos especiales no admitidos.')
    if not 0<=info.uid<2**31 or not 0<=info.gid<2**31:raise ValueError('Propietario inválido en la copia.')
    return info
def inspect_archive(path):
    count=total=0;seen=set()
    with tarfile.open(path,'r:*') as archive:
        for info in archive:
            allowed(info)
            if info.name in seen:raise ValueError('La copia contiene rutas duplicadas.')
            seen.add(info.name);count+=1;total+=info.size
            if count>1_000_000 or total>1_000_000_000_000:raise ValueError('La copia supera los límites de restauración.')
    return {'files':count,'uncompressed_bytes':total}
def export_volume(root,stream):
    with tarfile.open(fileobj=stream,mode='w|gz',dereference=False) as archive:
        archive.add(root,arcname='.',recursive=False,filter=allowed)
        for child in sorted(Path(root).iterdir()):
            archive.add(child,arcname=child.name,filter=allowed)
def restore_filter(info,destination):
    allowed(info)
    result=tarfile.data_filter(info,destination)
    return result.replace(uid=info.uid,gid=info.gid,uname=None,gname=None,mode=info.mode & 0o777)
def restore_volume(root,stream):
    root=Path(root)
    if any(root.iterdir()):raise ValueError('El volumen de destino contiene datos. No se sobrescribió.')
    with tarfile.open(fileobj=stream,mode='r|gz') as archive:
        archive.extractall(root,filter=restore_filter)
def main():
    parser=argparse.ArgumentParser();parser.add_argument('action',choices=['export','restore','empty']);parser.add_argument('root');args=parser.parse_args()
    if args.action=='export':export_volume(args.root,sys.stdout.buffer)
    elif args.action=='restore':restore_volume(args.root,sys.stdin.buffer)
    elif any(Path(args.root).iterdir()):raise SystemExit(3)
if __name__=='__main__':main()
