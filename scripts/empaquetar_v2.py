"""Copia compartible sin claves, cuentas, historial ni bibliotecas descargadas."""
from pathlib import Path
import json,os,zipfile
ROOT=Path(__file__).resolve().parents[1]
SKIP={'.runtime','data','logs','node_modules','__pycache__','.git','.pytest_cache','.vite'}
def main():
    out=ROOT.parent/'outputs/sistema-monitoreo-v2-fuentes.zip';out.parent.mkdir(exist_ok=True)
    files=[]
    for directory,dirs,names in os.walk(ROOT):
        dirs[:]=[d for d in dirs if d not in SKIP]
        for name in names:
            p=Path(directory)/name;rel=p.relative_to(ROOT)
            if name.endswith(('.pyc','.local','.zip')) or name=='.env':continue
            if rel.parts[0]=='evidencias' and not (name.startswith('v2-') or name=='VERIFICACION_V2.md'):continue
            files.append((p,rel))
    private=ROOT/'.runtime/v2/bootstrap.json'
    sensitive=[]
    if private.exists():
        data=json.loads(private.read_text(encoding='utf-8'))
        sensitive=[u['password'].encode() for u in data['users']]+[data['internal_token'].encode(),data['grafana_password'].encode()]
    for p,rel in files:
        raw=p.read_bytes()
        if any(secret in raw for secret in sensitive):raise RuntimeError('Archivo con clave privada detectado; no se empaquetó: '+str(rel))
    with zipfile.ZipFile(out,'w',zipfile.ZIP_DEFLATED) as z:
        for p,rel in files:z.write(p,'sistema-monitoreo/'+rel.as_posix())
    with zipfile.ZipFile(out) as z:assert z.testzip() is None
    print(f'Fuentes v2 preparadas: {len(files)} archivos; {out.stat().st_size} bytes. Claves locales excluidas.')
if __name__=='__main__':main()
