"""Acciones A12 y A15: ventanas de mantenimiento y separación de métricas."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import Settings, create_app

PASSWORD = 'Prueba-mantenimiento-2026!'
FEED_TOKEN = 'maintenance-test-token'
ROOT = Path(__file__).resolve().parents[2]


def _iso(value):
    return value.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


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
        feed_token=FEED_TOKEN,
    )
    app = create_app(settings)
    with TestClient(app) as client:
        yield client, app.state.notifications, settings


def login(client, role='admin'):
    response = client.post('/api/auth/login', json={'username': role + '.test', 'password': PASSWORD})
    assert response.status_code == 200
    client.headers['X-CSRF-Token'] = response.json()['csrf']


def enable_notifications(client):
    config = client.get('/api/notifications/settings').json()
    config.update(
        enabled=True,
        mode='local',
        events=['cpu', 'temperature', 'unreachable', 'collection'],
        notify_recovery=True,
        recipients=[{'email': 'redes@example.test', 'name': 'Redes', 'active': True}],
    )
    response = client.put('/api/notifications/settings', json=config)
    assert response.status_code == 200, response.text


def window_body(**overrides):
    now = datetime.now(timezone.utc)
    body = {
        'name': 'Mantenimiento programado',
        'start_at': _iso(now - timedelta(minutes=5)),
        'end_at': _iso(now + timedelta(minutes=30)),
        'recurring': 'none',
        'device_ids': [],
        'faculty_ids': [],
        'active': True,
    }
    body.update(overrides)
    return body


def alert_payload(device_id, faculty, fingerprint):
    return {'alerts': [{
        'status': 'firing',
        'labels': {
            'alertname': 'CPU elevada',
            'device': 'Equipo ' + device_id,
            'device_id': device_id,
            'faculty': faculty,
            'oti_event': 'cpu',
        },
        'annotations': {'summary': 'CPU sobre el umbral'},
        'startsAt': _iso(datetime.now(timezone.utc)),
        'fingerprint': fingerprint,
    }]}


def send_event(client, body):
    response = client.post('/api/notifications/events', json=body, headers={'Authorization': 'Bearer ' + FEED_TOKEN})
    assert response.status_code == 200, response.text
    return response.json()


def test_maintenance_endpoints_require_config_permission(portal):
    client, _, _ = portal
    assert client.get('/api/maintenance-windows').status_code == 401
    assert client.post('/api/maintenance-windows', json=window_body()).status_code == 401
    for role in ('viewer', 'operator'):
        login(client, role)
        assert client.get('/api/maintenance-windows').status_code == 403
        assert client.post('/api/maintenance-windows', json=window_body()).status_code == 403


def test_create_window_by_faculty_and_list_active(portal):
    client, _, _ = portal
    login(client)
    created = client.post('/api/maintenance-windows', json=window_body(
        name='Cambio de firmware FISI', faculty_ids=['FISI'],
    ))
    assert created.status_code == 201, created.text
    window = created.json()
    assert window['faculty_ids'] == ['FISI']
    assert window['device_ids'] == []
    assert window['currently_active'] is True
    assert window['created_by'] == 'admin.test'

    listing = client.get('/api/maintenance-windows').json()['windows']
    assert [(item['id'], item['currently_active']) for item in listing] == [(window['id'], True)]

    assert client.delete('/api/maintenance-windows/' + window['id']).status_code == 200
    assert client.get('/api/maintenance-windows').json()['windows'] == []
    assert client.delete('/api/maintenance-windows/' + window['id']).status_code == 404


def test_create_window_by_device(portal):
    client, _, _ = portal
    login(client)
    created = client.post('/api/maintenance-windows', json=window_body(
        name='Reinicio switch acceso', device_ids=['sw-acceso-01'],
    ))
    assert created.status_code == 201, created.text
    assert created.json()['device_ids'] == ['sw-acceso-01']


def test_weekly_window_is_active_in_its_current_occurrence(portal):
    client, _, _ = portal
    login(client)
    start = datetime.now(timezone.utc) - timedelta(days=7, hours=1)
    created = client.post('/api/maintenance-windows', json=window_body(
        name='Ventana semanal', recurring='weekly',
        start_at=_iso(start), end_at=_iso(start + timedelta(hours=2)),
    ))
    assert created.status_code == 201, created.text
    assert created.json()['currently_active'] is True


def test_active_window_silences_alerts_and_records_history(portal):
    client, _, _ = portal
    login(client)
    enable_notifications(client)
    created = client.post('/api/maintenance-windows', json=window_body(
        name='Silencio por facultad', faculty_ids=['FISI'],
    )).json()

    result = send_event(client, alert_payload('sw-acceso-01', 'FISI', 'silenced-device'))
    assert result['silenced'] == 1
    assert result['queued'] == 0
    assert result['filtered'] == 1

    history = client.get('/api/notifications/deliveries').json()['deliveries']
    assert history[0]['status'] == 'silenced'
    assert history[0]['silenced_by_maintenance'] is True
    assert history[0]['maintenance_window_name'] == created['name']
    assert 'Silenciada por ventana de mantenimiento' in history[0]['detail']


def test_window_scope_by_device_does_not_silence_other_devices(portal):
    client, _, _ = portal
    login(client)
    enable_notifications(client)
    client.post('/api/maintenance-windows', json=window_body(
        name='Solo un equipo', device_ids=['sw-acceso-01'], faculty_ids=[],
    ))
    result = send_event(client, alert_payload('sw-dist-02', 'FISI', 'outside-device'))
    assert result['queued'] == 1
    assert result['silenced'] == 0


def test_alert_outside_window_is_sent_normally(portal):
    client, _, _ = portal
    login(client)
    enable_notifications(client)
    client.post('/api/maintenance-windows', json=window_body(
        name='Otra zona', faculty_ids=['FIC'],
    ))
    result = send_event(client, alert_payload('sw-acceso-01', 'FISI', 'sent-device'))
    assert result['queued'] == 1
    assert result['silenced'] == 0
    history = client.get('/api/notifications/deliveries').json()['deliveries']
    assert history[0]['status'] == 'queued'
    assert history[0]['silenced_by_maintenance'] is False


def test_generated_telegraf_config_has_no_mode_labels(portal):
    client, _, settings = portal
    login(client)
    payload = {
        'name': 'SW-SNMP-Metricas',
        'equipment_type': 'Switch',
        'role': 'Acceso',
        'vendor': 'Cisco',
        'model': 'C9200',
        'faculty': 'FISI',
        'management_ip': '10.40.0.30',
        'subnet_or_vlan': 'VLAN 40',
        'protocol': 'SNMPv2c',
        'username': 'monitor',
        'community': 'comunidad-de-prueba',
    }
    created = client.post('/api/equipment', json=payload)
    assert created.status_code == 201, created.text
    config = (settings.data_dir / 'telegraf.d' / 'equipment.conf').read_text(encoding='utf-8')
    assert 'oti_device' in config
    assert 'mode = "demo"' not in config
    assert 'mode = "real"' not in config
    assert 'mode =' not in config


def test_production_scrape_uses_oti_telegraf_without_mode():
    content = (ROOT / 'config' / 'v2' / 'prometheus-docker.yml').read_text(encoding='utf-8')
    assert 'job_name: oti-telegraf' in content
    assert 'mode=' not in content


def test_production_alert_rules_have_no_mode_label():
    provisioned = json.loads(
        (ROOT / 'config' / 'v2' / 'grafana' / 'provisioning' / 'alerting' / 'oti.yaml')
        .read_text(encoding='utf-8')
    )
    rules = provisioned['groups'][0]['rules']
    assert rules
    for rule in rules:
        assert 'mode' not in rule['labels'], rule['uid']
        for query in rule['data']:
            expression = query.get('model', {}).get('expr', '')
            assert 'mode=' not in expression, rule['uid']
