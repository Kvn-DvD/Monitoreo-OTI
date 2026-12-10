#!/usr/bin/env python3
"""Servidor gNMI real (gRPC + OpenConfig) para la prueba de extremo a extremo.

No simula el protocolo con mocks: habla gNMI v0.10 sobre gRPC, responde
Capabilities y Subscribe (STREAM y ONCE) con valores JSON_IETF (RFC 7951) de un
switch Cisco Catalyst/Nexus virtual: openconfig-system, openconfig-platform
(CPU y temperatura) y openconfig-interfaces.
"""
from __future__ import annotations

import json
import logging
import os
import ssl
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import grpc
from concurrent import futures
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from pygnmi.spec.v080 import gnmi_pb2, gnmi_pb2_grpc

HOSTNAME = os.getenv('OTI_GNMI_HOSTNAME', 'virtual-gnmi-switch-01')
# Puertos estándar de gNMI: 57400 (IOS-XE/NX-OS) y 6030 (otros fabricantes).
PORTS = tuple(
    int(port)
    for port in os.getenv('OTI_GNMI_PORTS', os.getenv('OTI_GNMI_PORT', '57400,6030')).split(',')
    if port.strip()
)
TLS_ENABLED = os.getenv('OTI_GNMI_TLS', '1') not in ('0', 'false', 'no')
BOOT_OFFSET_NS = 3 * 24 * 3600 * 1_000_000_000  # 3 días encendido

INTERFACES = (
    {'name': 'GigabitEthernet1/0/1', 'ifindex': 1, 'oper': 'UP', 'admin': 'UP'},
    {'name': 'GigabitEthernet1/0/2', 'ifindex': 2, 'oper': 'DOWN', 'admin': 'UP'},
    {'name': 'GigabitEthernet1/0/3', 'ifindex': 3, 'oper': 'UP', 'admin': 'UP'},
    {'name': 'TenGigabitEthernet1/1/1', 'ifindex': 4, 'oper': 'UP', 'admin': 'UP'},
)

LOG = logging.getLogger('virtual-gnmi-switch')


def _parse_path(text: str) -> list[tuple[str, dict[str, str]]]:
    """Convierte /interfaces/interface[name=eth1]/state en elementos gNMI.

    No se puede partir por '/' a secas: el nombre de una interfaz Cisco
    (GigabitEthernet1/0/1) contiene barras dentro de la clave.
    """
    chunks: list[str] = []
    token = ''
    depth = 0
    for char in text.strip():
        if char == '[':
            depth += 1
        elif char == ']':
            depth = max(0, depth - 1)
        if char == '/' and depth == 0:
            if token:
                chunks.append(token)
            token = ''
            continue
        token += char
    if token:
        chunks.append(token)
    elements: list[tuple[str, dict[str, str]]] = []
    for chunk in chunks:
        name, _, rest = chunk.partition('[')
        keys: dict[str, str] = {}
        for item in [part for part in rest.rstrip(']').split('][') if part]:
            key, _, value = item.partition('=')
            keys[key] = value
        elements.append((name, keys))
    return elements


def _build_path(elements: list[tuple[str, dict[str, str]]]) -> gnmi_pb2.Path:
    return gnmi_pb2.Path(elem=[gnmi_pb2.PathElem(name=name, key=keys) for name, keys in elements])


def _path_text(path: gnmi_pb2.Path) -> str:
    parts = []
    for element in path.elem:
        suffix = ''.join(f'[{key}={value}]' for key, value in element.key.items())
        parts.append(element.name + suffix)
    return '/' + '/'.join(parts)


def _boot_time_ns() -> int:
    """openconfig-system boot-time: instante de arranque en ns desde la época."""
    return time.time_ns() - BOOT_OFFSET_NS


def _counters(slot: int, tick: int) -> dict:
    base_in = 185_000_000 + slot * 4_000_000
    base_out = 92_000_000 + slot * 3_000_000
    return {
        'in-octets': str(base_in + tick * 125_000 * (slot + 1)),
        'out-octets': str(base_out + tick * 98_000 * (slot + 1)),
        'in-errors': '0',
        'out-errors': str(tick // 90),
    }


def _interface_states() -> list[tuple[str, dict]]:
    output = []
    for slot, iface in enumerate(INTERFACES):
        state = {
            'name': iface['name'],
            'ifindex': iface['ifindex'],
            'oper-status': iface['oper'],
            'admin-status': iface['admin'],
            'enabled': iface['admin'] == 'UP',
            'mtu': 1500,
        }
        output.append((f"/interfaces/interface[name={iface['name']}]/state", state))
    return output


def _notifications_for(path: str, tick: int) -> list[gnmi_pb2.Update]:
    """Datos OpenConfig que el switch virtual entrega para una suscripción."""
    updates: list[gnmi_pb2.Update] = []
    if '/interfaces/interface' in path:
        counters = 'counters' in path
        for slot, (iface_path, state) in enumerate(_interface_states()):
            body = _counters(slot, tick) if counters else state
            updates.append(gnmi_pb2.Update(
                path=_build_path(_parse_path(iface_path + ('/counters' if counters else ''))),
                val=gnmi_pb2.TypedValue(json_ietf_val=json.dumps(body).encode()),
            ))
        return updates
    if '/cpu/utilization' in path:
        cpu = 34.5 + (tick % 7) * 1.5
        body = {'instant': round(cpu, 1), 'avg': 31.2, 'min': 18.0, 'max': 76.5, 'interval': '300s'}
    elif '/temperature' in path:
        body = {'instant': 41.5 + (tick % 5) * 0.4}
    elif path.endswith('/system/state'):
        body = {'hostname': HOSTNAME, 'boot-time': _boot_time_ns(), 'current-datetime': time.strftime('%Y-%m-%dT%H:%M:%SZ')}
    elif '/system/memory/state' in path:
        body = {'used': 402_653_184, 'free': 1_610_612_736, 'available': 1_073_741_824}
    else:
        body = {'hostname': HOSTNAME}
    updates.append(gnmi_pb2.Update(
        path=_build_path(_parse_path(path)),
        val=gnmi_pb2.TypedValue(json_ietf_val=json.dumps(body).encode()),
    ))
    return updates


class SwitchService(gnmi_pb2_grpc.gNMIServicer):
    def Capabilities(self, request, context):
        models = [
            gnmi_pb2.ModelData(name='openconfig-interfaces', organization='OpenConfig', version='3.1.0'),
            gnmi_pb2.ModelData(name='openconfig-platform', organization='OpenConfig', version='0.26.1'),
            gnmi_pb2.ModelData(name='openconfig-system', organization='OpenConfig', version='0.14.1'),
        ]
        return gnmi_pb2.CapabilityResponse(
            supported_models=models,
            supported_encodings=[gnmi_pb2.JSON_IETF],
            gNMI_version='0.10.0',
        )

    def Get(self, request, context):
        context.abort(grpc.StatusCode.UNIMPLEMENTED, 'Get no se usa en la prueba; usa Subscribe.')

    def Set(self, request, context):
        context.abort(grpc.StatusCode.UNIMPLEMENTED, 'El switch virtual es de solo lectura.')

    def Subscribe(self, request_iterator, context):
        first = next(request_iterator, None)
        if first is None or not first.HasField('subscribe'):
            context.abort(grpc.StatusCode.INVALID_ARGUMENT, 'Falta SubscriptionList.')
        listing = first.subscribe
        paths = [_path_text(sub.path) for sub in listing.subscription]
        interval = max(1.0, min(30.0, min((sub.sample_interval or 5_000_000_000) for sub in listing.subscription) / 1e9))
        LOG.info('Suscribiendo %s (modo=%s, intervalo=%.0fs)', paths, listing.mode, interval)

        stop = threading.Event()

        def drain():
            # El cliente mantiene el stream abierto; al cerrarlo se detiene el envío.
            try:
                for _ in request_iterator:
                    pass
            except Exception:
                pass
            finally:
                stop.set()

        threading.Thread(target=drain, daemon=True).start()

        tick = 0
        while context.is_active() and not stop.is_set():
            timestamp = time.time_ns()
            updates: list[gnmi_pb2.Update] = []
            for path in paths:
                updates.extend(_notifications_for(path, tick))
            yield gnmi_pb2.SubscribeResponse(update=gnmi_pb2.Notification(timestamp=timestamp, update=updates))
            if tick == 0:
                yield gnmi_pb2.SubscribeResponse(sync_response=True)
            if listing.mode == gnmi_pb2.SubscriptionList.ONCE:
                return
            tick += 1
            stop.wait(interval)


def _self_signed(directory: Path) -> tuple[bytes, bytes]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = issuer = x509.Name([
        x509.NameAttribute(NameOID.COMMON_NAME, HOSTNAME),
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, 'OTI Laboratorio'),
    ])
    certificate = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(datetime.now(timezone.utc) - timedelta(minutes=1))
        .not_valid_after(datetime.now(timezone.utc) + timedelta(days=365))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(HOSTNAME)]), critical=False)
        .sign(key, hashes.SHA256())
    )
    cert_bytes = certificate.public_bytes(serialization.Encoding.PEM)
    key_bytes = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.TraditionalOpenSSL,
        serialization.NoEncryption(),
    )
    (directory / 'server.crt').write_bytes(cert_bytes)
    (directory / 'server.key').write_bytes(key_bytes)
    return key_bytes, cert_bytes


def serve() -> None:
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    credentials = None
    if TLS_ENABLED:
        key, cert = _self_signed(Path(tempfile.mkdtemp(prefix='gnmi-tls-')))
        credentials = grpc.ssl_server_credentials([(key, cert)])

    servers: list[grpc.Server] = []
    for port in PORTS:
        server = grpc.server(futures.ThreadPoolExecutor(max_workers=8))
        gnmi_pb2_grpc.add_gNMIServicer_to_server(SwitchService(), server)
        address = f'[::]:{port}'
        if credentials is None:
            server.add_insecure_port(address)
        else:
            server.add_secure_port(address, credentials)
        server.start()
        servers.append(server)
        LOG.info('Switch gNMI virtual %s escuchando en :%s (TLS=%s)', HOSTNAME, port, TLS_ENABLED)

    if not servers:
        raise RuntimeError('OTI_GNMI_PORTS no define ningún puerto gNMI.')
    try:
        servers[0].wait_for_termination()
    except KeyboardInterrupt:
        pass
    finally:
        for server in servers:
            server.stop(grace=1)


if __name__ == '__main__':
    serve()
