"""Tests para el procesador de SNMP Traps (backend/traps.py)."""
import pytest
from backend.traps import (
    parse_snmptrapd_input,
    enrich_trap_with_inventory,
    map_trap_to_event,
    normalize_oid,
    parse_varbind_line,
    ParsedTrap,
)


class MockEquipmentStore:
    """Mock de EquipmentStore para tests."""
    def __init__(self, devices=None):
        self.devices = devices or []

    def db(self):
        class MockDB:
            def __init__(self, devices):
                self.devices = devices

            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

            def execute(self, query, params):
                class MockCursor:
                    def __init__(self, devices, params):
                        self.devices = devices
                        self.params = params

                    def fetchone(self):
                        for d in self.devices:
                            if d["management_ip"] == self.params[0]:
                                return d
                        return None
                return MockCursor(self.devices, params)
        return MockDB(self.devices)


# Entradas de ejemplo (formato snmptrapd stdin)
LINK_DOWN_TRAP = """UDP: [10.40.0.10]:54321->[0.0.0.0]:162
DISMAN-EVENT-MIB::sysUpTimeInstance.0 = Timeticks: (12345678) 1 day, 10:17:36.78
SNMPv2-MIB::snmpTrapOID.0 = OID: IF-MIB::linkDown
IF-MIB::ifIndex.5 = INTEGER: 5
IF-MIB::ifDescr.5 = STRING: "GigabitEthernet1/0/5"
IF-MIB::ifAlias.5 = STRING: "Uplink a Core"
IF-MIB::ifOperStatus.5 = INTEGER: 2
"""

LINK_UP_TRAP = """UDP: [10.40.0.10]:54322->[0.0.0.0]:162
DISMAN-EVENT-MIB::sysUpTimeInstance.0 = Timeticks: (12345789) 1 day, 10:17:37.89
SNMPv2-MIB::snmpTrapOID.0 = OID: IF-MIB::linkUp
IF-MIB::ifIndex.5 = INTEGER: 5
IF-MIB::ifDescr.5 = STRING: "GigabitEthernet1/0/5"
IF-MIB::ifAlias.5 = STRING: "Uplink a Core"
IF-MIB::ifOperStatus.5 = INTEGER: 1
"""

COLD_START_TRAP = """UDP: [10.40.0.20]:12345->[0.0.0.0]:162
DISMAN-EVENT-MIB::sysUpTimeInstance.0 = Timeticks: (100) 0:00:01.00
SNMPv2-MIB::snmpTrapOID.0 = OID: SNMPv2-MIB::coldStart
"""

WARM_START_TRAP = """UDP: [10.40.0.20]:12346->[0.0.0.0]:162
DISMAN-EVENT-MIB::sysUpTimeInstance.0 = Timeticks: (200) 0:00:02.00
SNMPv2-MIB::snmpTrapOID.0 = OID: SNMPv2-MIB::warmStart
"""

AUTH_FAILURE_TRAP = """UDP: [192.168.1.100]:50000->[0.0.0.0]:162
DISMAN-EVENT-MIB::sysUpTimeInstance.0 = Timeticks: (5000) 0:00:05.00
SNMPv2-MIB::snmpTrapOID.0 = OID: SNMPv2-MIB::authenticationFailure
"""

UNKNOWN_TRAP = """UDP: [10.40.0.30]:11111->[0.0.0.0]:162
DISMAN-EVENT-MIB::sysUpTimeInstance.0 = Timeticks: (1000) 0:00:01.00
SNMPv2-MIB::snmpTrapOID.0 = OID: 1.3.6.1.4.1.9.9.999.1.1
"""

NO_TRAP_OID = """UDP: [10.40.0.40]:11111->[0.0.0.0]:162
DISMAN-EVENT-MIB::sysUpTimeInstance.0 = Timeticks: (1000) 0:00:01.00
IF-MIB::ifIndex.1 = INTEGER: 1
"""


def test_normalize_oid():
    assert normalize_oid(".1.3.6.1.2.1.1.1.0") == "1.3.6.1.2.1.1.1.0"
    assert normalize_oid("1.3.6.1.2.1.1.1.0") == "1.3.6.1.2.1.1.1.0"
    assert normalize_oid("  .1.3.6.1.2.1.1.1.0  ") == "1.3.6.1.2.1.1.1.0"


def test_parse_varbind_line():
    # Con tipo (mantiene nombre MIB si no es numérico)
    oid, val = parse_varbind_line('IF-MIB::ifIndex.5 = INTEGER: 5')
    assert oid == "IF-MIB::ifIndex.5"
    assert val == "5"

    # String con comillas
    oid, val = parse_varbind_line('IF-MIB::ifDescr.5 = STRING: "GigabitEthernet1/0/5"')
    assert oid == "IF-MIB::ifDescr.5"
    assert val == "GigabitEthernet1/0/5"

    # Sin tipo - quita prefijo de tipo (Timeticks:)
    oid, val = parse_varbind_line('1.3.6.1.2.1.1.3.0 = Timeticks: (12345) 1 day, 10:17:36.78')
    assert oid == "1.3.6.1.2.1.1.3.0"
    assert val == "(12345) 1 day, 10:17:36.78"

    # OID numérico
    oid, val = parse_varbind_line('.1.3.6.1.2.1.2.2.1.8.5 = INTEGER: 2')
    assert oid == "1.3.6.1.2.1.2.2.1.8.5"
    assert val == "2"


def test_parse_link_down_trap():
    trap = parse_snmptrapd_input(LINK_DOWN_TRAP)
    assert trap is not None
    assert trap.source_ip == "10.40.0.10"
    # trap_oid mantiene el nombre MIB (no se resuelve a numérico sin MIBs cargados)
    assert trap.trap_oid == "IF-MIB::linkDown"
    assert trap.trap_name == "linkDown"
    assert trap.sys_uptime == "(12345678) 1 day, 10:17:36.78"
    assert trap.varbinds["IF-MIB::ifIndex.5"] == "5"
    assert trap.varbinds["IF-MIB::ifDescr.5"] == "GigabitEthernet1/0/5"
    assert trap.varbinds["IF-MIB::ifAlias.5"] == "Uplink a Core"
    assert trap.varbinds["IF-MIB::ifOperStatus.5"] == "2"


def test_parse_link_up_trap():
    trap = parse_snmptrapd_input(LINK_UP_TRAP)
    assert trap is not None
    assert trap.source_ip == "10.40.0.10"
    assert trap.trap_oid == "IF-MIB::linkUp"
    assert trap.trap_name == "linkUp"
    assert trap.varbinds["IF-MIB::ifOperStatus.5"] == "1"


def test_parse_cold_start_trap():
    trap = parse_snmptrapd_input(COLD_START_TRAP)
    assert trap is not None
    assert trap.source_ip == "10.40.0.20"
    assert trap.trap_oid == "SNMPv2-MIB::coldStart"
    assert trap.trap_name == "coldStart"


def test_parse_warm_start_trap():
    trap = parse_snmptrapd_input(WARM_START_TRAP)
    assert trap is not None
    assert trap.trap_oid == "SNMPv2-MIB::warmStart"
    assert trap.trap_name == "warmStart"


def test_parse_auth_failure_trap():
    trap = parse_snmptrapd_input(AUTH_FAILURE_TRAP)
    assert trap is not None
    assert trap.trap_oid == "SNMPv2-MIB::authenticationFailure"
    assert trap.trap_name == "authenticationFailure"


def test_parse_unknown_trap():
    trap = parse_snmptrapd_input(UNKNOWN_TRAP)
    assert trap is not None
    assert trap.trap_oid == "1.3.6.1.4.1.9.9.999.1.1"
    assert trap.trap_name == "unknown_1.3.6.1.4.1.9.9.999.1.1"


def test_parse_no_trap_oid():
    trap = parse_snmptrapd_input(NO_TRAP_OID)
    assert trap is None


def test_enrich_trap_with_inventory():
    # Mock store con un equipo
    devices = [{
        "id": "dev-123",
        "name": "SW-Core-01",
        "management_ip": "10.40.0.10",
        "faculty": "FISI",
        "subnet_or_vlan": "VLAN 40",
    }]
    store = MockEquipmentStore(devices)

    trap = parse_snmptrapd_input(LINK_DOWN_TRAP)
    enriched = enrich_trap_with_inventory(trap, store)

    assert enriched.device_id == "dev-123"
    assert enriched.device_name == "SW-Core-01"
    assert enriched.faculty == "FISI"
    assert enriched.subnet_or_vlan == "VLAN 40"


def test_enrich_trap_no_match():
    # Equipo no registrado
    devices = [{
        "id": "dev-123",
        "name": "SW-Core-01",
        "management_ip": "10.40.0.10",
        "faculty": "FISI",
    }]
    store = MockEquipmentStore(devices)

    trap = ParsedTrap(
        trap_oid="1.3.6.1.6.3.1.1.5.3",
        trap_name="linkDown",
        source_ip="10.40.0.99",  # IP no registrada
        varbinds={},
    )
    enriched = enrich_trap_with_inventory(trap, store)

    assert enriched.device_id is None
    assert enriched.device_name is None


def test_map_link_down_to_event():
    trap = parse_snmptrapd_input(LINK_DOWN_TRAP)
    devices = [{
        "id": "dev-123",
        "name": "SW-Core-01",
        "management_ip": "10.40.0.10",
        "faculty": "FISI",
        "subnet_or_vlan": "VLAN 40",
    }]
    store = MockEquipmentStore(devices)
    trap = enrich_trap_with_inventory(trap, store)

    event = map_trap_to_event(trap)

    assert event["status"] == "firing"
    assert event["labels"]["oti_event"] == "link_down"
    assert event["labels"]["alertname"] == "Enlace caído"
    assert event["labels"]["severity"] == "critical"
    assert event["labels"]["device"] == "SW-Core-01"
    assert event["labels"]["management_ip"] == "10.40.0.10"
    assert event["labels"]["if_index"] == "5"
    assert event["labels"]["if_descr"] == "GigabitEthernet1/0/5"
    assert event["labels"]["if_alias"] == "Uplink a Core"
    assert event["labels"]["if_oper_status"] == "2"
    assert event["labels"]["faculty"] == "FISI"
    assert event["labels"]["subnet_or_vlan"] == "VLAN 40"
    assert event["labels"]["device_id"] == "dev-123"
    assert event["fingerprint"] == "10.40.0.10|IF-MIB::linkDown|5|GigabitEthernet1/0/5"


def test_map_link_up_to_event():
    trap = parse_snmptrapd_input(LINK_UP_TRAP)
    devices = [{
        "id": "dev-123",
        "name": "SW-Core-01",
        "management_ip": "10.40.0.10",
        "faculty": "FISI",
    }]
    store = MockEquipmentStore(devices)
    trap = enrich_trap_with_inventory(trap, store)

    event = map_trap_to_event(trap)

    assert event["status"] == "resolved"
    assert event["labels"]["oti_event"] == "link_up"
    assert event["labels"]["alertname"] == "Enlace recuperado"
    assert event["labels"]["severity"] == "info"


def test_map_cold_start_to_event():
    trap = parse_snmptrapd_input(COLD_START_TRAP)
    devices = [{
        "id": "dev-456",
        "name": "SW-Access-02",
        "management_ip": "10.40.0.20",
        "faculty": "FICA",
    }]
    store = MockEquipmentStore(devices)
    trap = enrich_trap_with_inventory(trap, store)

    event = map_trap_to_event(trap)

    assert event["status"] == "firing"
    assert event["labels"]["oti_event"] == "reboot"
    assert event["labels"]["alertname"] == "Reinicio en frío (coldStart)"
    assert event["labels"]["severity"] == "warning"
    assert event["labels"]["device"] == "SW-Access-02"


def test_map_warm_start_to_event():
    trap = parse_snmptrapd_input(WARM_START_TRAP)
    event = map_trap_to_event(trap)

    assert event["status"] == "firing"
    assert event["labels"]["oti_event"] == "reboot"
    assert event["labels"]["alertname"] == "Reinicio en caliente (warmStart)"


def test_map_auth_failure_to_event():
    trap = parse_snmptrapd_input(AUTH_FAILURE_TRAP)
    event = map_trap_to_event(trap)

    assert event["status"] == "firing"
    assert event["labels"]["oti_event"] == "auth_failure"
    assert event["labels"]["alertname"] == "Fallo de autenticación SNMP"
    assert event["labels"]["severity"] == "warning"


def test_map_unknown_trap_to_event():
    trap = parse_snmptrapd_input(UNKNOWN_TRAP)
    event = map_trap_to_event(trap)

    assert event["status"] == "resolved"  # Por defecto para unknown
    assert event["labels"]["oti_event"] == "snmp_trap"
    assert "Trap SNMP" in event["labels"]["alertname"]


# Test de integración completo (requiere backend.app y notifications)
# Se ejecuta con pytest -k integration si se desea
@pytest.mark.integration
def test_process_trap_integration():
    """Test de integración completo (mock de backend)."""
    pass  # Placeholder para test de integración real