import hashlib,io,json,sys,tarfile
from pathlib import Path
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'scripts'))
from deployment_config import DEFAULTS,read_env,write_env,validate
from volume_archive import export_volume,restore_volume,inspect_archive
from docker_ops import checked_backup,VOLUMES,require_own_volume

def test_ubuntu_origin_and_secret_values_survive_repeated_preparation(tmp_path):
    values={**DEFAULTS,'OTI_PUBLIC_ORIGIN':'https://monitor.example.test','OTI_COOKIE_SECURE':'true','OTI_FEED_TOKEN':'test-interno','OTI_GRAFANA_PASSWORD':'test-local'}
    target=tmp_path/'docker.env';write_env(target,values)
    assert read_env(target)==values
    assert validate(read_env(target))['OTI_PUBLIC_ORIGIN']=='https://monitor.example.test'
@pytest.mark.parametrize('changes',[
    {'OTI_PUBLIC_ORIGIN':'http://admin:clave@example.test'},
    {'OTI_PUBLIC_ORIGIN':'http://example.test/ruta'},
    {'OTI_PUBLIC_ORIGIN':'https://example.test','OTI_COOKIE_SECURE':'false'},
    {'OTI_HTTP_PORT':'70000'},{'OTI_RETENTION':'0d'},{'OTI_BIND_ADDRESS':'no-es-ip'},
])
def test_invalid_deployment_settings_are_rejected(changes):
    with pytest.raises(ValueError):validate({**DEFAULTS,**changes})
def test_volume_round_trip_and_root_metadata(tmp_path):
    source=tmp_path/'source';source.mkdir();(source/'nested').mkdir()
    (source/'nested/oti.sqlite3').write_bytes(b'datos-de-prueba\x00\x01')
    output=io.BytesIO();export_volume(source,output)
    archive=tmp_path/'volume.tar.gz';archive.write_bytes(output.getvalue())
    assert inspect_archive(archive)['files']==3
    with tarfile.open(archive) as tar:assert tar.getmembers()[0].name=='.' and tar.getmembers()[0].isdir()
    destination=tmp_path/'destination';destination.mkdir()
    restore_volume(destination,io.BytesIO(output.getvalue()))
    assert (destination/'nested/oti.sqlite3').read_bytes()==b'datos-de-prueba\x00\x01'
    with pytest.raises(ValueError):restore_volume(destination,io.BytesIO(output.getvalue()))
@pytest.mark.parametrize('name,kind',[('../escape',tarfile.REGTYPE),('/absolute',tarfile.REGTYPE),('link',tarfile.SYMTYPE),('pipe',tarfile.FIFOTYPE)])
def test_unsafe_archives_are_rejected_before_restore(tmp_path,name,kind):
    archive=tmp_path/'bad.tar.gz'
    with tarfile.open(archive,'w:gz') as tar:
        info=tarfile.TarInfo(name);info.type=kind;info.linkname='../../fuera';tar.addfile(info)
    with pytest.raises(ValueError):inspect_archive(archive)
def test_changed_backup_is_detected(tmp_path):
    folder=tmp_path/'backup';folder.mkdir();(folder/'private').mkdir()
    files={}
    source=tmp_path/'empty';source.mkdir()
    for name in VOLUMES:
        path=folder/(name+'.tar.gz')
        with path.open('wb') as stream:export_volume(source,stream)
        files[path.name]={'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}
    for name in ('bootstrap.json','docker.env'):
        p=folder/'private'/name;p.write_text('test',encoding='utf-8')
        files['private/'+name]={'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}
    (folder/'manifest.json').write_text(json.dumps({'format':1,'files':files}),encoding='utf-8')
    assert checked_backup(folder)[0]==folder
    (folder/'app-data.tar.gz').write_bytes(b'copia alterada')
    with pytest.raises(ValueError):checked_backup(folder)
def test_other_projects_volumes_are_never_used():
    class OtherDocker:
        def volume_info(self,name):return {'Labels':{'com.docker.compose.project':'otro-proyecto'}}
    with pytest.raises(RuntimeError):require_own_volume(OtherDocker(),'un-volumen','oti-monitoreo-v2')

def test_container_preparation_copies_only_user_seed(tmp_path,monkeypatch):
    import initialize_container
    monkeypatch.setattr(initialize_container.os,'chown',lambda *args:None,raising=False)
    source=tmp_path/'private.json'
    source.write_text(json.dumps({'users':[{'username':'test','password':'solo-prueba'}],'internal_token':'no-copiar','grafana_password':'tampoco'}),encoding='utf-8')
    target=tmp_path/'app'
    initialize_container.initialize(source,target)
    result=json.loads((target/'bootstrap.seed.json').read_text(encoding='utf-8'))
    assert set(result)=={'users'} and result['users'][0]['username']=='test'
