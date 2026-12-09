#!/usr/bin/env python3
"""A20: prueba end-to-end real: Telegraf -> Prometheus -> Backend -> Alertas.

No usa mocks. Necesita el stack Docker arriba y el contenedor virtual-switch-01
(ver docker-compose.ci.yaml).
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
DEVICE_NAME = 'virtual-switch-01'
COMMUNITY = 'public'
CPU_OID = '1.3.6.1.4.1.9.9.109.1.1.1.1.5.1'
TEMP_OID = '1.3.6.1.4.1.9.9.13.1.3.1.3.1'
# En CI el primer ciclo (recarga de Telegraf + scrape de Prometheus) tarda 35-50 s.
METRICS_TIMEOUT = 90


def log(message):
    print('[e2e] ' + message, flush=True)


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


def prometheus_container():
    result = docker('ps', '--filter', 'label=com.docker.compose.service=prometheus', '--format', '{{.Names}}')
    names = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    if not names:
        raise RuntimeError('No se encontró el contenedor de Prometheus.')
    return names[0]


def service_containers(service):
    result = docker('ps', '--filter', 'label=com.docker.compose.service=' + service, '--format', '{{.Names}}')
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def reload_telegraf():
    """Reinicia Telegraf para que lea telegraf.d y telegraf.secrets.env de nuevo.

    Telegraf lee el archivo de secretos solo al arrancar, y el community de un
    equipo nuevo se escribe después. El reinicio aplica la configuración nueva.
    """
    names = service_containers('telegraf')
    if not names:
        raise RuntimeError('No se encontró el contenedor de Telegraf.')
    for name in names:
        result = docker('restart', name)
        if result.returncode:
            raise RuntimeError('No se pudo reiniciar Telegraf: ' + (result.stderr or result.stdout).strip())
        log('Telegraf reiniciado (' + name + ') para recargar telegraf.d y los secretos')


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
        log('Switch SNMP virtual en ' + ip)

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
            'model': 'C2960 (virtual)',
            'faculty': 'Laboratorio CI',
            'management_ip': ip,
            'subnet_or_vlan': 'VLAN 999',
            'monitoring_port': 161,
            'protocol': 'SNMPv2c',
            'community': COMMUNITY,
            'vendor_profile': 'generic',
            'cpu_oid': CPU_OID,
            'temperature_oid': TEMP_OID,
        }
        created = client.post('/api/equipment', json=payload)
        if created.status_code != 201:
            raise RuntimeError('No se registró el equipo: HTTP ' + str(created.status_code) + ' ' + created.text[:300])
        device_id = created.json()['id']
        summary['device_id'] = device_id
        log('Equipo registrado con perfil SNMP real: ' + device_id)
        reload_telegraf()

        prometheus = prometheus_container()
        selector = '{device_id="' + device_id + '"}'

        def metrics_ready():
            uptime = prom_query(prometheus, 'oti_device_uptime_centiseconds' + selector)
            interfaces = prom_query(prometheus, 'oti_interface_oper_status' + selector)
            if not uptime or not interfaces:
                return None
            return {'uptime': uptime, 'interfaces': interfaces}

        samples = wait_for('Métricas SNMP reales en Prometheus', metrics_ready, METRICS_TIMEOUT, 3)
        labels = samples['uptime'][0]['metric']
        if labels.get('job') != 'oti-telegraf':
            raise RuntimeError('La muestra no tiene job="oti-telegraf": ' + json.dumps(labels))
        if 'mode' in labels:
            raise RuntimeError('La muestra todavía lleva la etiqueta mode: ' + json.dumps(labels))
        leaked = prom_query(prometheus, '{__name__=~"oti_device_.*",device_id="' + device_id + '",mode!=""}')
        if leaked:
            raise RuntimeError('Hay series con etiqueta mode en producción: ' + json.dumps(leaked[:1]))
        summary['uptime_centiseconds'] = samples['uptime'][0]['value'][1]
        summary['interfaces'] = len(samples['interfaces'])
        summary['job'] = labels.get('job')
        cpu = prom_query(prometheus, 'oti_device_cpu_percent' + selector)
        summary['cpu_percent'] = cpu[0]['value'][1] if cpu else None
        log('Muestras reales: uptime=' + str(summary['uptime_centiseconds']) +
            ', interfaces=' + str(summary['interfaces']) + ', cpu=' + str(summary['cpu_percent']))

        stopped_at = time.time()
        stop = docker('stop', args.container)
        if stop.returncode:
            raise RuntimeError('No se pudo detener el switch virtual: ' + stop.stderr.strip())
        log('Contenedor ' + args.container + ' detenido; esperando la detección de la caída')

        def unreachable_alert():
            response = client.get('/api/alerts')
            if response.status_code != 200:
                return None
            alerts = response.json().get('alerts', [])
            for alert in alerts:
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

        event = wait_for('Evento de caída en /api/notifications/events', unreachable_event, 60, 3)
        summary['notification_event'] = {'alertname': event.get('alertname'), 'state': event.get('state')}

        def delivery_recorded():
            response = client.get('/api/notifications/deliveries')
            if response.status_code != 200:
                return None
            for delivery in response.json().get('deliveries', []):
                if delivery.get('created_at', 0) >= stopped_at and 'sin respuesta' in delivery.get('subject', '').lower():
                    return delivery
            return None

        delivery = wait_for('Notificación en el historial de entregas', delivery_recorded, 60, 3)
        summary['delivery'] = {'status': delivery.get('status'), 'mode': delivery.get('mode')}
        summary['elapsed_seconds'] = round(time.monotonic() - started, 1)

        print('\n=== RESULTADO E2E A20 ===', flush=True)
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
        print('\n[e2e] FALLÓ: ' + str(error), file=sys.stderr, flush=True)
        sys.exit(1)
