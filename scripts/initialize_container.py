"""Preparación breve del volumen. El servidor web continúa con UID 10001."""
from pathlib import Path
import json,os

def initialize(source,directory,uid=10001,gid=10001):
    directory=Path(directory)
    if directory.is_symlink():raise RuntimeError('Directorio de datos inválido.')
    directory.mkdir(parents=True,exist_ok=True)
    os.chown(directory,uid,gid)
    managed=directory/'telegraf.d'
    managed.mkdir(mode=0o700,exist_ok=True)
    os.chown(managed,uid,gid)
    seed=directory/'bootstrap.seed.json'
    flags=os.O_WRONLY|os.O_CREAT|os.O_TRUNC|getattr(os,'O_NOFOLLOW',0)
    data=json.loads(Path(source).read_text(encoding='utf-8'))
    # Solo se copia la semilla de usuarios; no la clave de Grafana ni la clave interna.
    fd=os.open(seed,flags,0o600)
    with os.fdopen(fd,'w',encoding='utf-8') as stream:json.dump({'users':data['users']},stream)
    os.chown(seed,uid,gid);seed.chmod(0o600)

if __name__=='__main__':
    initialize('/run/secrets/bootstrap','/app/data/v2/app')
