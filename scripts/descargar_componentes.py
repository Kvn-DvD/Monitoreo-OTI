"""Descarga binarios oficiales portables; verifica SHA256 antes de extraer."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import hashlib,json,urllib.request,zipfile,tarfile,sys

ROOT=Path(__file__).resolve().parents[1]
RUNTIME=ROOT/'.runtime'
COMPONENTS=[
    dict(name='grafana',version='13.3.0',license='AGPL-3.0',repository='https://github.com/grafana/grafana',
         url='https://dl.grafana.com/grafana/release/13.3.0/grafana_13.3.0_40412481033_windows_amd64.tar.gz',
         sha256='748358c29405b50b28c67792f264b5a49c07faf4c2c353b652db3ab751bb874d'),
    dict(name='prometheus',version='3.16.0',license='Apache-2.0',repository='https://github.com/prometheus/prometheus',
         url='https://github.com/prometheus/prometheus/releases/download/v3.16.0/prometheus-3.16.0.windows-amd64.zip',
         sha256='89c03c2f24400fb58668440b6d7226f68564acda27d657e77acfbda42be32cb3'),
    dict(name='telegraf',version='1.40.3',license='MIT',repository='https://github.com/influxdata/telegraf',
         url='https://dl.influxdata.com/telegraf/releases/telegraf-1.40.3_windows_amd64.zip',
         sha256='273867d9bb070625b8fc8627f3189899b1221c2c6540dd98f6e526108a89c9c3'),
]

def request(url):
    return urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':'OTI-Local-Prototype/0.1'}),timeout=90)

def install(c):
    c=c.copy(); downloads=RUNTIME/'downloads';downloads.mkdir(parents=True,exist_ok=True)
    archive=downloads/c['url'].split('/')[-1]
    if 'sha256' not in c:
        with request(c['checksum_url']) as r:c['sha256']=r.read().decode().strip().split()[0]
    if len(c['sha256'])!=64:raise ValueError('Checksum no válido: '+c['name'])
    if not archive.exists():
        print('Descargando '+c['name']+' '+c['version'],flush=True)
        temp=archive.with_suffix(archive.suffix+'.part')
        with request(c['url']) as r,temp.open('wb') as f:
            while chunk:=r.read(1024*1024):f.write(chunk)
        temp.replace(archive)
    digest=hashlib.file_digest(archive.open('rb'),'sha256').hexdigest()
    if digest!=c['sha256']:raise RuntimeError('SHA256 no coincide: '+c['name'])
    dest=RUNTIME/c['name'];dest.mkdir(parents=True,exist_ok=True)
    if not (dest/'.verified').exists():
        if archive.suffix=='.zip':
            with zipfile.ZipFile(archive) as z:
                for item in z.infolist():
                    target=(dest/item.filename).resolve()
                    if not target.is_relative_to(dest.resolve()):raise ValueError('Ruta fuera del componente')
                z.extractall(dest)
        else:
            with tarfile.open(archive) as t:t.extractall(dest,filter='data')
        (dest/'.verified').write_text(digest,encoding='ascii')
    wanted='grafana.exe' if c['name']=='grafana' else c['name']+'.exe'
    exe=next(dest.rglob(wanted),None)
    if not exe:raise RuntimeError('No se encontró '+wanted)
    c['executable']=str(exe.relative_to(ROOT));print('Verificado '+c['name'],flush=True)
    return c

if __name__=='__main__':
    RUNTIME.mkdir(parents=True,exist_ok=True)
    results=list(ThreadPoolExecutor(3).map(install,COMPONENTS))
    (ROOT/'docs').mkdir(exist_ok=True)
    (ROOT/'docs/componentes.json').write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')
    (RUNTIME/'python-path.txt').write_text(sys.executable,encoding='utf-8')
    print('Componentes oficiales listos.',flush=True)
