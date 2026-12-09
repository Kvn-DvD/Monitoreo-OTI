"""Pruebas de la Acción A14: correlación jerárquica y supresión en cascada."""
import json
import time

import pytest
from fastapi.testclient import TestClient

from backend.app import Settings, create_app

PASSWORD = 'Prueba-local-correlacion-2026!'


@pytest.fixture
def portal(tmp_path):
    bootstrap = tmp_path / 'bootstrap.json'
    bootstrap.write_text(json.dumps({'users': [
        {'username': 'admin.test', 'name': 'Administrador', 'role': 'admin', 'password': PASSWORD},
    ]}), encoding='utf-8')
    settings = Settings(
        data_dir=tmp_path / 'data',
        bootstrap_file=bootstrap,
        testing=True,
        feed_token='correlation-test-token',
    )
    app = create_app(settings)
    with TestClient(app) as client:
        yield client, app.state.notifications, app.state.equipment


def login(client):
    response = client.post('/api/auth/login', json={'username': 'admin.test', 'password': PASSWORD})
    assert response.status_code == 200, response.text
    client.headers['X-CSRF-Token'] = response.json()['csrf']


def create_equipment(client, name, role, faculty, ip, vlan, equipment_type='Switch', protocol='RESTCONF API'):
    response = client.post('/api/equipment', json={
        'name': name,
        'equipment_type': equipment_type,
        'role': role,
        'vendor': 'Cisco',
        'model': 'C9300' if equipment_type == 'Switch' else 'C9120',
        'faculty': faculty,
        'management_ip': ip,
        'subnet_or_vlan': vlan,
        'monitoring_port': 443,
        'protocol': protocol,
        'username': 'reader',
        'password': 'equipo-secreto',
        'vendor_profile': 'generic',
    })
    assert response.status_code == 201, response.text
    return response.json()


def track(service, device, active):
    labels = {
        'mode': 'real',
        'device': device['name'],
        'device_id': device['id'],
        'management_ip': device['management_ip'],
        'faculty': device['faculty'],
        'alertname': 'Equipo sin respuesta',
    }
    return service.track_equipment_event(
        device['id'] + ':unreachable',
        active,
        labels,
        'Equipo sin respuesta' if active else 'Equipo recuperado',
    )


def build_faculty(client, faculty='FISI', prefix='10.10'):
    core = create_equipment(client, f'CORE-{faculty}', 'Core', faculty, prefix + '.0.1', 'VLAN 100')
    access = create_equipment(client, f'SW-ACCESO-{faculty}', 'Acceso', faculty, prefix + '.0.2', 'VLAN 100')
    aps = [
        create_equipment(client, f'AP-{faculty}-{index}', 'AP', faculty, prefix + f'.1.{index}',
                         'VLAN 100', equipment_type='Access Point')
        for index in range(1, 4)
    ]
    return core, access, aps


def test_core_down_suppresses_all_children_in_cascade(portal):
    client, service, _ = portal
    login(client)
    core, access, aps = build_faculty(client)

    root_result = track(service, core, True)
    assert root_result['queued'] == 1 and root_result['suppressed'] == 0

    for child in [access, *aps]:
        result = track(service, child, True)
        assert result['queued'] == 0
        assert result['suppressed'] == 1

    events = {event['device_id']: event for event in service.correlation_events()}
    root = events[core['id']]
    assert root['is_root_cause'] is True
    assert root['suppressed_count'] == 4
    assert root['suppressed_by'] is None
    for child in [access, *aps]:
        item = events[child['id']]
        assert item['state'] == 'suppressed'
        assert item['suppressed_by']['device_id'] == core['id']
        assert item['suppressed_by']['hostname'] == core['name']
        assert item['correlation_reason']

    summary = client.get('/api/alerts/correlated-summary')
    assert summary.status_code == 200, summary.text
    body = summary.json()
    assert body['total'] == 1
    incident = body['incidents'][0]
    assert incident['root']['device_id'] == core['id']
    assert incident['suppressed_count'] == 4
    assert {child['device_id'] for child in incident['affected_devices']} == {
        access['id'], *(ap['id'] for ap in aps)
    }

    api_events = client.get('/api/notifications/events')
    assert api_events.status_code == 200, api_events.text
    payload = api_events.json()['events']
    assert all('is_root_cause' in item and 'suppressed_count' in item for item in payload)
    assert any(item['is_root_cause'] and item['suppressed_count'] == 4 for item in payload)


def test_root_firing_suppresses_children_that_were_already_active(portal):
    client, service, _ = portal
    login(client)
    core, _, aps = build_faculty(client)

    # El AP reporta la caída antes que el core.
    assert track(service, aps[0], True)['queued'] == 1
    assert track(service, core, True)['suppressed'] == 0

    events = {event['device_id']: event for event in service.correlation_events()}
    assert events[aps[0]['id']]['state'] == 'suppressed'
    assert events[aps[0]['id']]['suppressed_by']['device_id'] == core['id']


def test_device_in_another_faculty_is_not_suppressed(portal):
    client, service, _ = portal
    login(client)
    core, _, _ = build_faculty(client, faculty='FISI', prefix='10.10')
    other = create_equipment(client, 'AP-FIA-01', 'AP', 'FIA', '10.20.1.1', 'VLAN 200',
                             equipment_type='Access Point')

    assert track(service, core, True)['suppressed'] == 0
    result = track(service, other, True)
    assert result['suppressed'] == 0
    assert result['queued'] == 1

    events = {event['device_id']: event for event in service.correlation_events()}
    assert events[other['id']]['state'] == 'active'
    assert events[other['id']]['suppressed_by'] is None
    summary = client.get('/api/alerts/correlated-summary').json()
    assert all(
        other['id'] not in {item['device_id'] for item in incident['affected_devices']}
        for incident in summary['incidents']
    )


def test_core_recovery_releases_only_children_still_down_after_grace(portal):
    client, service, _ = portal
    login(client)
    core, access, aps = build_faculty(client)

    track(service, core, True)
    for child in [access, *aps]:
        assert track(service, child, True)['suppressed'] == 1

    # Este AP se recupera mientras el core sigue caído: su alerta se cierra.
    track(service, aps[0], False)

    # Al volver el core, la cascada entra en el periodo de gracia.
    service.correlation.grace_seconds = 0.05
    assert track(service, core, False)['queued'] >= 0

    time.sleep(0.1)
    result = service.release_expired_suppressions()
    assert result['released'] == 3
    assert result['queued'] == 3

    events = {event['device_id']: event for event in service.correlation_events()}
    for child in [access, aps[1], aps[2]]:
        assert events[child['id']]['state'] == 'active'
        assert events[child['id']]['suppressed_by'] is None
        assert 'Cascada liberada' in events[child['id']]['correlation_reason']
    assert events[aps[0]['id']]['state'] == 'resolved'
    assert events[core['id']]['state'] == 'resolved'
