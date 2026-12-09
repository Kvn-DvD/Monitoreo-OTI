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
    # Crear archivo de secretos de Telegraf (vacío inicialmente) con permisos 0600
    # Se guarda DENTRO del volumen app-data para que sea accesible por telegraf
    secrets_path = directory / 'telegraf.secrets.env'
    if not secrets_path.exists():
        fd = os.open(secrets_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as stream:
                stream.write('# Telegraf secrets - managed by OTI\n')
        finally:
            try:
                os.close(fd)
            except OSError:
                pass
        os.chown(secrets_path, uid, gid)
        secrets_path.chmod(0o600)
    # Inicializar PKI (CA interna) si no existe
    pki_dir = directory / 'pki'
    ca_cert = pki_dir / 'ca.crt'
    if not ca_cert.exists():
        # Importar y ejecutar init-ca
        import sys
        sys.path.insert(0, '/app/scripts')
        from pki import PKIManager
        mgr = PKIManager(pki_dir)
        mgr.init_ca()
        # Ajustar propietario de archivos PKI
        for p in pki_dir.rglob('*'):
            if p.is_file():
                os.chown(p, uid, gid)
                p.chmod(0o600 if p.suffix == '.key' else 0o644)

if __name__=='__main__':
    initialize('/run/secrets/bootstrap','/app/data/v2/app')
