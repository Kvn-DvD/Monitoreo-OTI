#!/usr/bin/env python3
"""Prueba end-to-end real del pipeline gNMI/OpenConfig/gRPC.

No usa mocks: un servidor gNMI real (tests/integration/virtual-gnmi-switch)
entrega suscripciones OpenConfig por gRPC; Telegraf las recoge, el procesador
las unifica al esquema OTI y Prometheus las expone. Necesita el stack Docker
arriba y el contenedor virtual-gnmi-switch-01 (docker-compose.ci.yaml).
"""
import argparse
import json
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import quote

import httpx

ROOT = Path(__file__).resolve().parents[2]
DEVICE_NAME = 'virtual-gnmi-switch-01'
GNMI_PORT = 57400
GNMI_ALT_PORT = 6030
USERNAME = 'telemetry'
PASSWORD = 'gnmi-secret'
GNMI_PATHS = [
    'openconfig:/system/state',
    'openconfig:/components/component/cpu/utilization/state',
    'openconfig:/interfaces/interface/state',
    'openconfig:/interfaces/interface/state/counters',
]
# Recarga de Telegraf + primera muestra + scrape de Prometheus.
METRICS_TIMEOUT = 120


def log(message):
    print('[e2e-gnmi] ' + message, flush=True)


def docker(*args, check=False):
    result = subprocess.run(['docker', *args], capture_output=True, text=True)
    if check and result.returncode:
        raise RuntimeError('docker ' + ' '.join(args) + ' falló: ' + (result.stderr or result.stdout).strip())
    return result


def container_ip(name):
    result = docker('inspect', '-f', '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}', name)
    if result.returncode or not result.stdout.strip():
        raise RuntimeError('El contenedor ' + name + ' no está en ejecución.')
    return result.stdout.strip()


def published_endpoint(name, port):
    """Devuelve el extremo del puerto publicado (host, puerto) o None.

    En Windows/macOS el host no enruta a la red interna de Docker; la prueba de
    Capabilities usa el puerto publicado. En Linux se usa la IP del contenedor.
    """
    result = docker('port', name, f'{port}/tcp')
    if result.returncode:
        return None
    for line in result.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        address, _, published = line.rpartition(':')
        if not published.isdigit():
            continue
        host = address.strip('[]') or '127.0.0.1'
        if host in ('0.0.0.0', '::'):
            host = '127.0.0.1'
        return host, int(published)
    return None


def prometheus_container():
    result = docker('ps', '--filter', 'label=com.docker.compose.service=prometheus', '--format', '{{.Names}}')
    names = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    if not names:
        raise RuntimeError('No se encontró el contenedor de Prometheus.')
    return names[0]


def prom_query(container, expression):
    url = 'http://127.0.0.1:9090/api/v1/query?query=' + quote(expression, safe='')
    result = docker('exec', container, 'wget', '-qO-', url)
    if result.returncode:
        raise RuntimeError('Prometheus no respondió: ' + (result.stderr or result.stdout).strip())
    payload = json.loads(result.stdout)
    if payload.get('status') != 'success':
        raise RuntimeError('Prometheus devolvió un error: ' + str(payload)[:300])
    return payload['data']['result']


def wait_for(description, probe, timeout, interval=5):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        try:
            value = probe()
        except Exception as error:  # el servicio aún no está listo
            last = error
            value = None
        if value:
            log(description + ': OK')
            return value
        time.sleep(interval)
    raise RuntimeError('Tiempo agotado esperando: ' + description + ('' if last is None else ' (' + str(last) + ')'))


def read_credentials(args):
    if args.user and args.password:
        return args.user, args.password
    bootstrap = ROOT / '.runtime' / 'v2' / 'bootstrap.json'
    if bootstrap.exists():
        data = json.loads(bootstrap.read_text(encoding='utf-8'))
        admin = next((u for u in data.get('users', []) if u.get('role') == 'admin'), None)
        if admin:
            return admin['username'], admin['password']
    raise RuntimeError('Indica --user/--password o prepara .runtime/v2/bootstrap.json.')


def gnmi_capabilities(ip, port=GNMI_PORT):
    """Habla gNMI real (gRPC + TLS) antes de depender de Telegraf."""
    from pygnmi.client import gNMIclient

    with gNMIclient(
        target=(ip, port),
        username=USERNAME,
        password=PASSWORD,
        insecure=False,
        skip_verify=True,
        gnmi_timeout=10,
    ) as client:
        return client.capabilities()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--base-url', default='http://127.0.0.1:8080')
    parser.add_argument('--container', default=DEVICE_NAME)
    parser.add_argument('--device-ip', default='')
    parser.add_argument('--user', default='')
    parser.add_argument('--password', default='')
    parser.add_argument('--timeout', type=int, default=240)
    parser.add_argument('--start-container', action='store_true', help='Vuelve a iniciar el switch virtual al terminar.')
    args = parser.parse_args()

    user, password = read_credentials(args)
    client = httpx.Client(base_url=args.base_url, timeout=30)
    device_id = None
    summary = {}
    started = time.monotonic()

    try:
        wait_for('API /api/health', lambda: client.get('/api/health').status_code == 200, args.timeout, 3)

        login = client.post('/api/auth/login', json={'username': user, 'password': password})
        if login.status_code != 200:
            raise RuntimeError('Login falló: HTTP ' + str(login.status_code) + ' ' + login.text[:200])
        client.headers['X-CSRF-Token'] = login.json()['csrf']
        log('Sesión iniciada como ' + user)

        ip = args.device_ip or container_ip(args.container)
        summary['virtual_switch_ip'] = ip
        log('Switch gNMI virtual (gRPC + OpenConfig) en ' + ip + ':' + str(GNMI_PORT))

        # Capabilities se prueba desde el host: en Docker Desktop la IP interna
        # no es enrutable, así que se usa el puerto publicado si existe.
        host_port = published_endpoint(args.container, GNMI_PORT)
        probe_host, probe_port = host_port or (ip, GNMI_PORT)
        capabilities = wait_for(
            'Capabilities gNMI (gRPC + TLS) en ' + probe_host + ':' + str(probe_port),
            lambda: gnmi_capabilities(probe_host, probe_port),
            args.timeout,
            3,
        )
        models = [model.get('name') for model in capabilities.get('supported_models', []) if model.get('name')]
        if not models:
            raise RuntimeError('Capabilities no anunció modelos OpenConfig: ' + json.dumps(capabilities))
        summary['gnmi_version'] = capabilities.get('gnmi_version')
        summary['gnmi_models'] = models
        # El simulador también atiende el puerto gNMI alterno de otros fabricantes.
        alt_endpoint = published_endpoint(args.container, GNMI_ALT_PORT) or (ip, GNMI_ALT_PORT)
        alt = wait_for(
            'Capabilities gNMI en :' + str(alt_endpoint[1]),
            lambda: gnmi_capabilities(*alt_endpoint),
            args.timeout,
            3,
        )
        if alt.get('gnmi_version') != capabilities.get('gnmi_version'):
            raise RuntimeError('Los puertos gNMI no coinciden en versión: ' + json.dumps(alt))
        summary['gnmi_ports'] = [GNMI_PORT, GNMI_ALT_PORT]
        log('Modelos OpenConfig: ' + ', '.join(models))

        existing = client.get('/api/equipment').json().get('equipment', [])
        for item in existing:
            if item['name'] == DEVICE_NAME:
                client.delete('/api/equipment/' + item['id'])
                log('Equipo de prueba anterior eliminado')

        payload = {
            'name': DEVICE_NAME,
            'equipment_type': 'Switch',
            'role': 'Acceso',
            'vendor': 'Cisco',
            'model': 'Catalyst 9300 (virtual gNMI)',
            'faculty': 'Laboratorio CI',
            'management_ip': ip,
            'subnet_or_vlan': 'VLAN 999',
            'monitoring_port': GNMI_PORT,
            'protocol': 'gNMI',
            'username': USERNAME,
            'password': PASSWORD,
            'gnmi_tls_skip_verify': True,
            'gnmi_sample_interval': 5,
            'gnmi_paths': GNMI_PATHS,
        }
        created = client.post('/api/equipment', json=payload)
        if created.status_code != 201:
            raise RuntimeError('No se registró el equipo: HTTP ' + str(created.status_code) + ' ' + created.text[:300])
        item = created.json()
        device_id = item['id']
        summary['device_id'] = device_id
        summary['protocol'] = item['protocol']
        log('Equipo registrado con protocolo gNMI: ' + device_id)
        # Sin reinicio manual: el vigilante de Telegraf recarga la configuración.

        prometheus = prometheus_container()
        selector = '{device_id="' + device_id + '"}'

        def metrics_ready():
            uptime = prom_query(prometheus, 'oti_device_uptime_centiseconds' + selector)
            cpu = prom_query(prometheus, 'oti_device_cpu_percent' + selector)
            interfaces = prom_query(prometheus, 'oti_interface_oper_status' + selector)
            if not uptime or not cpu or not interfaces:
                return None
            return {'uptime': uptime, 'cpu': cpu, 'interfaces': interfaces}

        samples = wait_for('Muestras gNMI reales en Prometheus', metrics_ready, METRICS_TIMEOUT, 3)
        labels = samples['uptime'][0]['metric']
        if labels.get('job') != 'oti-telegraf':
            raise RuntimeError('La muestra no tiene job="oti-telegraf": ' + json.dumps(labels))
        if labels.get('device_id') != device_id:
            raise RuntimeError('La muestra no lleva el device_id del equipo: ' + json.dumps(labels))
        if 'mode' in labels:
            raise RuntimeError('La muestra todavía lleva la etiqueta mode: ' + json.dumps(labels))

        oper = samples['interfaces']
        if not any(entry['metric'].get('if_name') for entry in oper):
            raise RuntimeError('Las interfaces gNMI no llevan la etiqueta if_name: ' + json.dumps(oper[:1]))
        if not any(float(entry['value'][1]) == 2 for entry in oper):
            raise RuntimeError('El switch virtual envía una interfaz DOWN y no se ve oper_status=2.')
        counters = prom_query(prometheus, 'oti_interface_rx_bytes_total' + selector)
        if not counters:
            raise RuntimeError('No llegaron los contadores OpenConfig como oti_interface_rx_bytes_total.')

        summary['uptime_centiseconds'] = samples['uptime'][0]['value'][1]
        summary['cpu_percent'] = samples['cpu'][0]['value'][1]
        summary['interfaces'] = len(oper)
        summary['labels'] = {key: labels.get(key) for key in ('job', 'device', 'faculty', 'vendor')}
        summary['interface_example'] = {
            'if_name': oper[0]['metric'].get('if_name'),
            'oper_status': oper[0]['value'][1],
        }
        log('Muestras reales: uptime=' + str(summary['uptime_centiseconds']) +
            ', cpu=' + str(summary['cpu_percent']) + ', interfaces=' + str(summary['interfaces']))

        stopped_at = time.time()
        stop = docker('stop', args.container)
        if stop.returncode:
            raise RuntimeError('No se pudo detener el switch virtual: ' + stop.stderr.strip())
        log('Contenedor ' + args.container + ' detenido; esperando la detección de la caída')

        def unreachable_alert():
            response = client.get('/api/alerts')
            if response.status_code != 200:
                return None
            for alert in response.json().get('alerts', []):
                labels = alert.get('labels', {})
                if labels.get('device_id') == device_id and 'sin respuesta' in labels.get('alertname', '').lower():
                    return alert
            return None

        alert = wait_for('Alerta real "Equipo sin respuesta"', unreachable_alert, args.timeout, 5)
        summary['alert'] = {'alertname': alert['labels'].get('alertname'), 'state': alert.get('state')}

        def unreachable_event():
            response = client.get('/api/notifications/events')
            if response.status_code != 200:
                return None
            for event in response.json().get('events', []):
                if event.get('device_id') == device_id and event.get('state') == 'active':
                    return event
            return None

        event = wait_for('Evento de caída en /api/notifications/events', unreachable_event, 90, 3)
        summary['notification_event'] = {'alertname': event.get('alertname'), 'state': event.get('state')}

        def delivery_recorded():
            response = client.get('/api/notifications/deliveries')
            if response.status_code != 200:
                return None
            for delivery in response.json().get('deliveries', []):
                if delivery.get('created_at', 0) >= stopped_at and 'sin respuesta' in delivery.get('subject', '').lower():
                    return delivery
            return None

        delivery = wait_for('Notificación en el historial de entregas', delivery_recorded, 90, 3)
        summary['delivery'] = {'status': delivery.get('status'), 'mode': delivery.get('mode')}
        summary['elapsed_seconds'] = round(time.monotonic() - started, 1)

        print('\n=== RESULTADO E2E gNMI ===', flush=True)
        print(json.dumps(summary, indent=2, ensure_ascii=False), flush=True)
        return 0
    finally:
        if device_id:
            try:
                client.delete('/api/equipment/' + device_id)
                log('Equipo de prueba eliminado')
            except Exception:
                pass
        if args.start_container:
            docker('start', args.container)
        client.close()


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as error:
        print('\n[e2e-gnmi] FALLÓ: ' + str(error), file=sys.stderr, flush=True)
        sys.exit(1)
