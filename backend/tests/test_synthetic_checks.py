"""A16: monitoreo sintético HTTP/DNS y generación de Telegraf."""
import json

import pytest
from fastapi.testclient import TestClient

from backend.app import Settings, create_app

PASSWORD = 'Prueba-sintetica-2026!'


@pytest.fixture
def portal(tmp_path):
    bootstrap = tmp_path / 'bootstrap.json'
    bootstrap.write_text(json.dumps({'users': [
        {'username': role + '.test', 'name': role, 'role': role, 'password': PASSWORD}
        for role in ('admin', 'operator', 'viewer')
    ]}), encoding='utf-8')
    settings = Settings(
        data_dir=tmp_path / 'data',
        bootstrap_file=bootstrap,
        testing=True,
        prometheus_urls=['http://127.0.0.1:9'],
    )
    app = create_app(settings)
    with TestClient(app) as client:
        yield client, settings


def login(client, role='admin'):
    response = client.post('/api/auth/login', json={'username': role + '.test', 'password': PASSWORD})
    assert response.status_code == 200
    client.headers['X-CSRF-Token'] = response.json()['csrf']


def create(client, **overrides):
    body = {
        'name': 'Portal Web UNSM',
        'check_type': 'http',
        'target': 'https://unsm.edu.pe',
        'expected_status': 200,
        'timeout_sec': 5,
        'faculty_zona': 'FISI',
        'enabled': True,
    }
    body.update(overrides)
    return client.post('/api/synthetic-checks', json=body)


def test_http_check_creates_telegraf_block(portal):
    client, settings = portal
    login(client)
    response = create(client)
    assert response.status_code == 201, response.text
    item = response.json()
    assert item['check_type'] == 'http' and item['enabled'] is True

    config = (settings.data_dir / 'telegraf.d' / 'synthetic.conf').read_text(encoding='utf-8')
    assert '[[inputs.http_response]]' in config
    assert 'urls = ["https://unsm.edu.pe"]' in config
    assert 'response_timeout = "5s"' in config
    assert 'follow_redirects = true' in config
    assert 'job = "oti-telegraf"' in config
    assert 'check_id = "' + item['id'] + '"' in config
    assert 'check_name = "Portal Web UNSM"' in config
    assert 'faculty_zona = "FISI"' in config

    listed = client.get('/api/synthetic-checks')
    assert listed.status_code == 200
    body = listed.json()
    assert body['summary']['total'] == 1
    assert body['checks'][0]['state'] == 'sin_datos'


def test_dns_check_generates_dns_query(portal):
    client, settings = portal
    login(client)
    response = create(
        client,
        name='DNS Interno OTI',
        check_type='dns',
        target='unsm.edu.pe',
        expected_status=None,
        dns_server='10.40.0.5',
    )
    assert response.status_code == 201, response.text
    config = (settings.data_dir / 'telegraf.d' / 'synthetic.conf').read_text(encoding='utf-8')
    assert '[[inputs.dns_query]]' in config
    assert 'servers = ["10.40.0.5"]' in config
    assert 'domains = ["unsm.edu.pe"]' in config
    assert 'record_type = "A"' in config
    assert 'job = "oti-telegraf"' in config


def test_delete_check_removes_config(portal):
    client, settings = portal
    login(client)
    item = create(client).json()
    assert client.delete('/api/synthetic-checks/' + item['id']).status_code == 200
    config = (settings.data_dir / 'telegraf.d' / 'synthetic.conf').read_text(encoding='utf-8')
    assert item['id'] not in config
    assert client.delete('/api/synthetic-checks/' + item['id']).status_code == 404


def test_viewer_cannot_manage_checks(portal):
    client, _ = portal
    login(client, 'viewer')
    assert client.get('/api/synthetic-checks').status_code == 403
    assert create(client).status_code == 403


def test_invalid_http_target_is_rejected(portal):
    client, _ = portal
    login(client)
    assert create(client, target='unsm.edu.pe').status_code == 422


def test_disabled_check_is_not_generated(portal):
    client, settings = portal
    login(client)
    response = create(client, name='Portal cautivo', target='https://cautivo.unsm.edu.pe', enabled=False)
    assert response.status_code == 201
    config = (settings.data_dir / 'telegraf.d' / 'synthetic.conf').read_text(encoding='utf-8')
    assert 'cautivo.unsm.edu.pe' not in config
