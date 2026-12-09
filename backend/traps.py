"""Procesador de SNMP Traps para OTI Monitoreo.
Parsea varbinds de traps SNMPv2c/v3, mapea OIDs estándar a eventos internos
y enriquece con información del inventario (EquipmentStore)."""
from __future__ import annotations
import re
import json
import logging
from typing import Literal
from dataclasses import dataclass
from ipaddress import ip_address

logger = logging.getLogger(__name__)

# OIDs estándar de traps SNMP (RFC 3418 / RFC 2863)
# Soporta tanto OIDs numéricos como nombres MIB simbólicos
TRAP_OIDS = {
    # Cold/Warm Start (RFC 3418)
    "1.3.6.1.6.3.1.1.5.1": "coldStart",
    "SNMPv2-MIB::coldStart": "coldStart",
    "1.3.6.1.6.3.1.1.5.2": "warmStart",
    "SNMPv2-MIB::warmStart": "warmStart",
    # Link Up/Down (RFC 2863 - IF-MIB)
    "1.3.6.1.6.3.1.1.5.3": "linkDown",
    "IF-MIB::linkDown": "linkDown",
    "1.3.6.1.6.3.1.1.5.4": "linkUp",
    "IF-MIB::linkUp": "linkUp",
    # Authentication Failure (RFC 3418)
    "1.3.6.1.6.3.1.1.5.5": "authenticationFailure",
    "SNMPv2-MIB::authenticationFailure": "authenticationFailure",
    # BGP (RFC 4273)
    "1.3.6.1.6.3.1.1.4.1.0": "bgpEstablished",
    "1.3.6.1.6.3.1.1.4.1.1": "bgpBackwardTransition",
}

# OIDs comunes en varbinds de traps
VARBIND_OIDS = {
    # IF-MIB
    "1.3.6.1.2.1.2.2.1.1": "ifIndex",
    "1.3.6.1.2.1.2.2.1.2": "ifDescr",
    "1.3.6.1.2.1.2.2.1.3": "ifType",
    "1.3.6.1.2.1.2.2.1.7": "ifAdminStatus",
    "1.3.6.1.2.1.2.2.1.8": "ifOperStatus",
    "1.3.6.1.2.1.31.1.1.1.1": "ifName",
    "1.3.6.1.2.1.31.1.1.1.18": "ifAlias",
    # SNMPv2-MIB
    "1.3.6.1.2.1.1.3.0": "sysUpTime",
    "1.3.6.1.6.3.1.1.4.1.0": "snmpTrapOID",
    # SNMP-COMMUNITY-MIB
    "1.3.6.1.6.3.18.1.3.0": "snmpTrapAddress",
    "1.3.6.1.6.3.18.1.4.0": "snmpTrapCommunity",
}


@dataclass
class ParsedTrap:
    """Trap parseado con información estructurada."""
    trap_oid: str
    trap_name: str
    source_ip: str
    varbinds: dict[str, str]
    sys_uptime: str | None = None
    # Información enriquecida del inventario
    device_id: str | None = None
    device_name: str | None = None
    faculty: str | None = None
    subnet_or_vlan: str | None = None


def normalize_oid(oid: str) -> str:
    """Normaliza OID quitando punto inicial y espacios."""
    return oid.strip().lstrip('.')


def parse_varbind_line(line: str) -> tuple[str, str] | None:
    """
    Parsea una línea de varbind de snmptrapd.
    Formato típico: 'OID = TYPE: VALUE' o 'OID = VALUE'
    """
    line = line.strip()
    if not line or '=' not in line:
        return None
    oid_part, value_part = line.split('=', 1)
    oid = normalize_oid(oid_part.strip())
    # Quitar tipo si existe (ej: "INTEGER: 1" -> "1", "STRING: "eth0"" -> "eth0")
    value = value_part.strip()
    if ':' in value and not value.startswith('"'):
        # Tipo: valor
        _, value = value.split(':', 1)
        value = value.strip()
    # Quitar comillas de strings
    if value.startswith('"') and value.endswith('"'):
        value = value[1:-1]
    return oid, value


def parse_snmptrapd_input(stdin_text: str) -> ParsedTrap | None:
    """
    Parsea la entrada completa de snmptrapd (stdin).
    Formato típico:
    UDP: [10.0.0.1]:xxxxx->[0.0.0.0]:162
    DISMAN-EVENT-MIB::sysUpTimeInstance.0 = Timeticks: (12345) 0:02:03.45
    SNMPv2-MIB::snmpTrapOID.0 = OID: IF-MIB::linkDown
    IF-MIB::ifIndex.5 = INTEGER: 5
    IF-MIB::ifDescr.5 = STRING: "GigabitEthernet1/0/5"
    ...
    """
    lines = stdin_text.strip().split('\n')
    if not lines:
        return None

    source_ip = "unknown"
    # Primera línea: UDP: [IP]:port->[IP]:port
    first_line = lines[0].strip()
    ip_match = re.search(r'\[([0-9.:]+)\]', first_line)
    if ip_match:
        source_ip = ip_match.group(1)

    varbinds = {}
    sys_uptime = None
    trap_oid = None

    for line in lines[1:]:
        parsed = parse_varbind_line(line)
        if not parsed:
            continue
        oid, value = parsed
        varbinds[oid] = value

        # Identificar campos especiales (soporta OID numérico y nombre MIB)
        if oid in ("1.3.6.1.2.1.1.3.0", "DISMAN-EVENT-MIB::sysUpTimeInstance.0"):  # sysUpTime
            sys_uptime = value
        elif oid in ("1.3.6.1.6.3.1.1.4.1.0", "SNMPv2-MIB::snmpTrapOID.0"):  # snmpTrapOID
            trap_oid = normalize_oid(value)

    if not trap_oid:
        logger.warning("Trap recibido sin snmpTrapOID: %s", varbinds)
        return None

    trap_name = TRAP_OIDS.get(trap_oid, f"unknown_{trap_oid}")

    return ParsedTrap(
        trap_oid=trap_oid,
        trap_name=trap_name,
        source_ip=source_ip,
        varbinds=varbinds,
        sys_uptime=sys_uptime,
    )


def enrich_trap_with_inventory(trap: ParsedTrap, equipment_store) -> ParsedTrap:
    """Busca el equipo en el inventario por IP de origen y enriquece el trap."""
    try:
        # Buscar por management_ip
        with equipment_store.db() as con:
            row = con.execute(
                "SELECT id, name, faculty, subnet_or_vlan FROM equipment WHERE management_ip=?",
                (trap.source_ip,)
            ).fetchone()
        if row:
            trap.device_id = row["id"]
            trap.device_name = row["name"]
            trap.faculty = row["faculty"]
            trap.subnet_or_vlan = row["subnet_or_vlan"]
    except Exception as e:
        logger.warning("Error enriqueciendo trap con inventario: %s", e)
    return trap


def map_trap_to_event(trap: ParsedTrap) -> dict:
    """
    Mapea un trap parseado a un evento interno para el sistema de alertas.
    Retorna dict compatible con GrafanaNotification/GrafanaAlert.
    """
    # Extraer información de interfaz de los varbinds (soporta tanto OIDs numéricos como nombres MIB con sufijo de instancia)
    def _find_varbind(varbinds, *keys):
        """Busca una clave exacta o que empiece por la clave base (para sufijos de instancia .N)."""
        for key in keys:
            # Coincidencia exacta
            if key in varbinds:
                return varbinds[key]
            # Coincidencia con sufijo de instancia (ej: IF-MIB::ifIndex.5)
            prefix = key + "."
            for k, v in varbinds.items():
                if k.startswith(prefix):
                    return v
        return None

    if_index = _find_varbind(trap.varbinds, "1.3.6.1.2.1.2.2.1.1", "IF-MIB::ifIndex")
    if_descr = _find_varbind(trap.varbinds, "1.3.6.1.2.1.2.2.1.2", "IF-MIB::ifDescr")
    if_alias = _find_varbind(trap.varbinds, "1.3.6.1.2.1.31.1.1.1.18", "IF-MIB::ifAlias")
    if_oper_status = _find_varbind(trap.varbinds, "1.3.6.1.2.1.2.2.1.8", "IF-MIB::ifOperStatus")

    iface_info = ""
    if if_descr:
        iface_info = f" (Interfaz: {if_descr}"
        if if_alias:
            iface_info += f" - {if_alias}"
        if if_index:
            iface_info += f" [ifIndex={if_index}]"
        iface_info += ")"

    # Determinar tipo de evento, severidad y etiquetas
    event_mapping = {
        "linkDown": {
            "oti_event": "link_down",
            "alertname": "Enlace caído",
            "severity": "critical",
            "summary": f"Enlace caído en {trap.device_name or trap.source_ip}{iface_info}",
        },
        "linkUp": {
            "oti_event": "link_up",
            "alertname": "Enlace recuperado",
            "severity": "info",
            "summary": f"Enlace recuperado en {trap.device_name or trap.source_ip}{iface_info}",
        },
        "coldStart": {
            "oti_event": "reboot",
            "alertname": "Reinicio en frío (coldStart)",
            "severity": "warning",
            "summary": f"Reinicio en frío detectado en {trap.device_name or trap.source_ip}",
        },
        "warmStart": {
            "oti_event": "reboot",
            "alertname": "Reinicio en caliente (warmStart)",
            "severity": "warning",
            "summary": f"Reinicio en caliente detectado en {trap.device_name or trap.source_ip}",
        },
        "authenticationFailure": {
            "oti_event": "auth_failure",
            "alertname": "Fallo de autenticación SNMP",
            "severity": "warning",
            "summary": f"Fallo de autenticación SNMP desde {trap.source_ip}",
        },
    }

    event_info = event_mapping.get(trap.trap_name, {
        "oti_event": "snmp_trap",
        "alertname": f"Trap SNMP: {trap.trap_name}",
        "severity": "info",
        "summary": f"Trap SNMP {trap.trap_name} recibido de {trap.source_ip}",
    })

    # Construir labels para GrafanaNotification
    labels = {
        "alertname": event_info["alertname"],
        "severity": event_info["severity"],
        "oti_event": event_info["oti_event"],
        "device": trap.device_name or trap.source_ip,
        "management_ip": trap.source_ip,
        "trap_oid": trap.trap_oid,
        "trap_name": trap.trap_name,
    }

    # Añadir información de interfaz si está disponible
    if if_index:
        labels["if_index"] = if_index
    if if_descr:
        labels["if_descr"] = if_descr
    if if_alias:
        labels["if_alias"] = if_alias
    if if_oper_status:
        labels["if_oper_status"] = if_oper_status

    # Añadir información del inventario
    if trap.faculty:
        labels["faculty"] = trap.faculty
    if trap.subnet_or_vlan:
        labels["subnet_or_vlan"] = trap.subnet_or_vlan
    if trap.device_id:
        labels["device_id"] = trap.device_id

    # Fingerprint único para deduplicación
    fingerprint_parts = [
        trap.source_ip,
        trap.trap_oid,
        if_index or "",
        if_descr or "",
    ]
    fingerprint = "|".join(fingerprint_parts)

    return {
        "status": "firing" if trap.trap_name in ("linkDown", "coldStart", "warmStart", "authenticationFailure") else "resolved",
        "labels": labels,
        "annotations": {
            "summary": event_info["summary"],
            "description": (
                f"Trap SNMP recibido: {trap.trap_name} (OID: {trap.trap_oid})\n"
                f"Origen: {trap.source_ip}\n"
                f"Equipo: {trap.device_name or 'No registrado'}\n"
                f"Facultad/Zona: {trap.faculty or 'No indicada'}\n"
                f"sysUpTime: {trap.sys_uptime or 'N/A'}"
            ),
        },
        "startsAt": "",  # Se llenará en el endpoint con timestamp actual
        "fingerprint": fingerprint,
    }


async def process_trap(stdin_text: str, equipment_store, notification_service, trap_token: str) -> dict:
    """
    Procesa un trap completo: parsea, enriquece, mapea a evento y notifica.
    Retorna dict con resultado del procesamiento.
    """
    try:
        # 1. Parsear
        trap = parse_snmptrapd_input(stdin_text)
        if not trap:
            return {"ok": False, "error": "No se pudo parsear el trap"}

        # 2. Enriquecer con inventario
        trap = enrich_trap_with_inventory(trap, equipment_store)

        # 3. Mapear a evento
        event = map_trap_to_event(trap)

        # 4. Enviar a sistema de notificaciones (reutiliza NotificationService)
        from backend.notifications import GrafanaAlert, GrafanaNotification
        import time
        event["startsAt"] = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())

        alert = GrafanaAlert(**event)
        payload = GrafanaNotification(alerts=[alert])
        result = notification_service.receive(payload)

        return {
            "ok": True,
            "trap_name": trap.trap_name,
            "source_ip": trap.source_ip,
            "device_id": trap.device_id,
            "device_name": trap.device_name,
            "event": event["labels"]["oti_event"],
            "notification_result": result,
        }

    except Exception as e:
        logger.exception("Error procesando trap: %s", e)
        return {"ok": False, "error": str(e)}