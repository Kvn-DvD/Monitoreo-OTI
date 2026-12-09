"""Tests para importación masiva de equipos (Acción A11)."""
import csv
import io
import json
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import Settings, create_app
from backend.equipment import EquipmentStore

PASSWORD = "Inventario-redes-2026!"


@pytest.fixture
def portal(tmp_path):
    """Fixture que crea una app de prueba con bootstrap y transporte mockeado."""
    seed = tmp_path / "bootstrap.json"
    seed.write_text(json.dumps({"users": [
        {"username": "admin.test", "name": "Admin", "role": "admin", "password": PASSWORD},
        {"username": "operator.test", "name": "Operator", "role": "operator", "password": PASSWORD},
        {"username": "viewer.test", "name": "Viewer", "role": "viewer", "password": PASSWORD},
    ]}), encoding="utf-8")

    def upstream(request):
        if request.url.path.endswith("access-point-oper-data"):
            return pytest.importorskip("httpx").Response(200, json={"Cisco-IOS-XE-wireless-access-point-oper:access-point-oper-data": {"access-point": []}})
        if request.url.path == "/restconf/data":
            return pytest.importorskip("httpx").Response(200, json={"ok": True})
        return pytest.importorskip("httpx").Response(200, json={"ok": True})

    settings = Settings(
        data_dir=tmp_path / "data",
        bootstrap_file=seed,
        testing=True,
        feed_token="equipment-test-token",
    )
    app = create_app(settings, pytest.importorskip("httpx").MockTransport(upstream))
    with TestClient(app) as client:
        yield client, settings


def login(client, role="admin"):
    response = client.post("/api/auth/login", json={"username": role + ".test", "password": PASSWORD})
    assert response.status_code == 200
    client.headers["X-CSRF-Token"] = response.json()["csrf"]


class TestBulkTemplate:
    """Tests para descarga de plantilla CSV."""

    def test_bulk_template_download(self, portal):
        """Verifica que la plantilla CSV se descarga correctamente."""
        client, _ = portal
        login(client)
        
        response = client.get("/api/equipment/bulk-template")
        assert response.status_code == 200
        assert "text/csv" in response.headers["content-type"]
        assert "attachment; filename=plantilla_equipos_oti.csv" in response.headers["content-disposition"]
        
        # Verificar contenido
        content = response.text
        lines = content.strip().split('\n')
        assert len(lines) >= 3  # headers + 2 ejemplos
        
        headers = [h.strip().rstrip('\r') for h in lines[0].split(',')]
        expected_headers = [
            "hostname", "tipo", "marca", "modelo", "vendor_profile", "facultad_zona",
            "ip_gestion", "subred_vlan", "protocolo", "puerto", "comunidad_snmp",
            "usuario", "password", "rol"
        ]
        assert headers == expected_headers
        
        # Verificar ejemplos
        assert "SW-CORE-01" in lines[1]
        assert "AP-EDIFICIO-A" in lines[2]
        assert "cisco-ios-xe" in lines[1]
        assert "tp-link-omada-eap" in lines[2]


class TestBulkImportValidation:
    """Tests para validación dry-run de importación masiva."""

    def test_bulk_import_dry_run_valid_rows(self, portal):
        """Verifica validación de filas válidas en dry-run."""
        client, settings = portal
        login(client)
        
        # Crear facultades necesarias
        client.post("/api/faculties", json={"name": "FISI", "description": "Facultad de Ingeniería"})
        client.post("/api/faculties", json={"name": "FCV", "description": "Facultad de Ciencias"})
        
        # Datos válidos
        items = [
            {
                "hostname": "SW-TEST-01",
                "tipo": "Switch",
                "marca": "Cisco",
                "modelo": "Catalyst 9300",
                "vendor_profile": "cisco-ios-xe",
                "facultad_zona": "FISI",
                "ip_gestion": "10.40.0.100",
                "subred_vlan": "VLAN 40",
                "protocolo": "SNMPv2c",
                "puerto": "161",
                "comunidad_snmp": "public",
                "usuario": "",
                "password": "",
                "rol": "Core"
            },
            {
                "hostname": "AP-TEST-01",
                "tipo": "Access Point",
                "marca": "TP-Link",
                "modelo": "EAP670",
                "vendor_profile": "tp-link-omada-eap",
                "facultad_zona": "FCV",
                "ip_gestion": "10.40.1.100",
                "subred_vlan": "VLAN 41",
                "protocolo": "SNMPv2c",
                "puerto": "161",
                "comunidad_snmp": "public",
                "usuario": "",
                "password": "",
                "rol": "AP"
            }
        ]
        
        response = client.post("/api/equipment/bulk?dry_run=true", json={"items": items})
        assert response.status_code == 200
        data = response.json()
        
        assert data["total"] == 2
        assert data["validated"] == 2  # dry_run retorna 'validated'
        assert data["failed"] == 0
        assert len(data["errors"]) == 0

    def test_bulk_import_dry_run_invalid_rows(self, portal):
        """Verifica validación de filas inválidas en dry-run."""
        client, settings = portal
        login(client)
        
        # Crear facultad
        client.post("/api/faculties", json={"name": "FISI", "description": "Facultad de Ingeniería"})
        
        # Datos con errores
        items = [
            {
                "hostname": "SW-VALID-01",
                "tipo": "Switch",
                "marca": "Cisco",
                "modelo": "Catalyst 9300",
                "vendor_profile": "cisco-ios-xe",
                "facultad_zona": "FISI",
                "ip_gestion": "10.40.0.100",
                "subred_vlan": "VLAN 40",
                "protocolo": "SNMPv2c",
                "puerto": "161",
                "comunidad_snmp": "public",
                "usuario": "",
                "password": "",
                "rol": "Core"
            },
            {
                "hostname": "",  # Inválido: hostname vacío
                "tipo": "Switch",
                "marca": "Cisco",
                "modelo": "Catalyst 9200",
                "vendor_profile": "cisco-ios-xe",
                "facultad_zona": "FISI",
                "ip_gestion": "10.40.0.101",
                "subred_vlan": "VLAN 40",
                "protocolo": "SNMPv2c",
                "puerto": "161",
                "comunidad_snmp": "public",
                "usuario": "",
                "password": "",
                "rol": "Acceso"
            },
            {
                "hostname": "SW-INVALID-IP",
                "tipo": "Switch",
                "marca": "Cisco",
                "modelo": "Catalyst 9200",
                "vendor_profile": "cisco-ios-xe",
                "facultad_zona": "FISI",
                "ip_gestion": "999.999.999.999",  # IP inválida
                "subred_vlan": "VLAN 40",
                "protocolo": "SNMPv2c",
                "puerto": "161",
                "comunidad_snmp": "public",
                "usuario": "",
                "password": "",
                "rol": "Acceso"
            },
            {
                "hostname": "SW-INVALID-PROFILE",
                "tipo": "Switch",
                "marca": "Cisco",
                "modelo": "Catalyst 9200",
                "vendor_profile": "perfil-inexistente",  # Perfil inválido
                "facultad_zona": "FISI",
                "ip_gestion": "10.40.0.102",
                "subred_vlan": "VLAN 40",
                "protocolo": "SNMPv2c",
                "puerto": "161",
                "comunidad_snmp": "public",
                "usuario": "",
                "password": "",
                "rol": "Acceso"
            }
        ]
        
        response = client.post("/api/equipment/bulk?dry_run=true", json={"items": items})
        assert response.status_code == 200
        data = response.json()
        
        assert data["total"] == 4
        assert data["failed"] == 3
        assert data["validated"] == 1  # dry_run retorna 'validated'
        assert len(data["errors"]) == 3
        
        # Verificar que los errores contienen información útil
        for err in data["errors"]:
            assert "row" in err
            assert "error" in err

    def test_bulk_import_dry_run_missing_faculty(self, portal):
        """Verifica error cuando la facultad no existe."""
        client, settings = portal
        login(client)
        
        items = [
            {
                "hostname": "SW-TEST-01",
                "tipo": "Switch",
                "marca": "Cisco",
                "modelo": "Catalyst 9300",
                "vendor_profile": "cisco-ios-xe",
                "facultad_zona": "FACULTAD_INEXISTENTE",
                "ip_gestion": "10.40.0.100",
                "subred_vlan": "VLAN 40",
                "protocolo": "SNMPv2c",
                "puerto": "161",
                "comunidad_snmp": "public",
                "usuario": "",
                "password": "",
                "rol": "Core"
            }
        ]
        
        response = client.post("/api/equipment/bulk?dry_run=true", json={"items": items})
        assert response.status_code == 200
        data = response.json()
        
        assert data["failed"] == 1
        assert "no encontrada" in data["errors"][0]["error"].lower() or "inexistente" in data["errors"][0]["error"].lower()

    def test_bulk_import_dry_run_invalid_vendor_profile(self, portal):
        """Verifica error cuando vendor_profile no existe o no coincide con tipo."""
        client, settings = portal
        login(client)
        
        client.post("/api/faculties", json={"name": "FISI", "description": "Facultad de Ingeniería"})
        
        # vendor_profile para AP usado en Switch
        items = [
            {
                "hostname": "SW-TEST-01",
                "tipo": "Switch",
                "marca": "TP-Link",
                "modelo": "EAP670",
                "vendor_profile": "tp-link-omada-eap",  # Perfil de AP usado en Switch
                "facultad_zona": "FISI",
                "ip_gestion": "10.40.0.100",
                "subred_vlan": "VLAN 40",
                "protocolo": "SNMPv2c",
                "puerto": "161",
                "comunidad_snmp": "public",
                "usuario": "",
                "password": "",
                "rol": "Core"
            }
        ]
        
        response = client.post("/api/equipment/bulk?dry_run=true", json={"items": items})
        assert response.status_code == 200
        data = response.json()
        
        assert data["failed"] == 1
        assert "compatib" in data["errors"][0]["error"].lower()


class TestBulkImportReal:
    """Tests para importación real (no dry-run)."""

    def test_bulk_import_creates_new_equipment(self, portal):
        """Verifica que la importación real crea equipos nuevos."""
        client, settings = portal
        login(client)
        
        client.post("/api/faculties", json={"name": "FISI", "description": "Facultad de Ingeniería"})
        
        items = [
            {
                "hostname": "SW-BULK-01",
                "tipo": "Switch",
                "marca": "Cisco",
                "modelo": "Catalyst 9300",
                "vendor_profile": "cisco-ios-xe",
                "facultad_zona": "FISI",
                "ip_gestion": "10.40.0.200",
                "subred_vlan": "VLAN 40",
                "protocolo": "SNMPv2c",
                "puerto": "161",
                "comunidad_snmp": "public",
                "usuario": "",
                "password": "",
                "rol": "Core"
            }
        ]
        
        response = client.post("/api/equipment/bulk", json={"items": items})
        assert response.status_code == 200
        data = response.json()
        
        assert data["created"] == 1
        assert data["updated"] == 0
        assert data["failed"] == 0
        
        # Verificar que el equipo existe en la BD
        equipment = client.get("/api/equipment").json()["equipment"]
        assert any(e["name"] == "SW-BULK-01" for e in equipment)

    def test_bulk_import_updates_existing_equipment(self, portal):
        """Verifica que la importación actualiza equipos existentes (misma IP+puerto)."""
        client, settings = portal
        login(client)
        
        client.post("/api/faculties", json={"name": "FISI", "description": "Facultad de Ingeniería"})
        
        # Crear equipo inicial
        client.post("/api/equipment", json={
            "name": "SW-ORIGINAL",
            "equipment_type": "Switch",
            "role": "Acceso",
            "vendor": "Cisco",
            "model": "Catalyst 9200",
            "faculty": "FISI",
            "management_ip": "10.40.0.201",
            "subnet_or_vlan": "VLAN 40",
            "monitoring_port": 161,
            "protocol": "SNMPv2c",
            "community": "public",
            "vendor_profile": "cisco-ios-xe"
        })
        
        # Importar con misma IP+puerto pero nombre diferente
        items = [
            {
                "hostname": "SW-ACTUALIZADO",
                "tipo": "Switch",
                "marca": "Cisco",
                "modelo": "Catalyst 9300",
                "vendor_profile": "cisco-ios-xe",
                "facultad_zona": "FISI",
                "ip_gestion": "10.40.0.201",  # Misma IP
                "subred_vlan": "VLAN 40",
                "protocolo": "SNMPv2c",
                "puerto": "161",  # Mismo puerto
                "comunidad_snmp": "public",
                "usuario": "",
                "password": "",
                "rol": "Core"
            }
        ]
        
        response = client.post("/api/equipment/bulk", json={"items": items})
        assert response.status_code == 200
        data = response.json()
        
        assert data["updated"] == 1
        assert data["created"] == 0
        
        # Verificar que el nombre se actualizó
        equipment = client.get("/api/equipment").json()["equipment"]
        updated = next(e for e in equipment if e["management_ip"] == "10.40.0.201")
        assert updated["name"] == "SW-ACTUALIZADO"

    def test_bulk_import_mixed_create_update(self, portal):
        """Verifica importación mixta: crear nuevos y actualizar existentes."""
        client, settings = portal
        login(client)
        
        client.post("/api/faculties", json={"name": "FISI", "description": "Facultad de Ingeniería"})
        
        # Crear uno existente
        client.post("/api/equipment", json={
            "name": "SW-EXISTING",
            "equipment_type": "Switch",
            "role": "Acceso",
            "vendor": "Cisco",
            "model": "Catalyst 9200",
            "faculty": "FISI",
            "management_ip": "10.40.0.202",
            "subnet_or_vlan": "VLAN 40",
            "monitoring_port": 161,
            "protocol": "SNMPv2c",
            "community": "public",
            "vendor_profile": "cisco-ios-xe"
        })
        
        items = [
            {
                "hostname": "SW-EXISTING-UPDATED",  # Actualizar existente
                "tipo": "Switch",
                "marca": "Cisco",
                "modelo": "Catalyst 9300",
                "vendor_profile": "cisco-ios-xe",
                "facultad_zona": "FISI",
                "ip_gestion": "10.40.0.202",
                "subred_vlan": "VLAN 40",
                "protocolo": "SNMPv2c",
                "puerto": "161",
                "comunidad_snmp": "public",
                "usuario": "",
                "password": "",
                "rol": "Core"
            },
            {
                "hostname": "SW-NEW-01",  # Crear nuevo
                "tipo": "Switch",
                "marca": "Cisco",
                "modelo": "Catalyst 9300",
                "vendor_profile": "cisco-ios-xe",
                "facultad_zona": "FISI",
                "ip_gestion": "10.40.0.203",
                "subred_vlan": "VLAN 40",
                "protocolo": "SNMPv2c",
                "puerto": "161",
                "comunidad_snmp": "public",
                "usuario": "",
                "password": "",
                "rol": "Distribución"
            }
        ]
        
        response = client.post("/api/equipment/bulk", json={"items": items})
        assert response.status_code == 200
        data = response.json()
        
        assert data["created"] == 1
        assert data["updated"] == 1
        assert data["failed"] == 0


class TestEquipmentStoreBulkImport:
    """Tests directos al método bulk_import_equipment de EquipmentStore."""

    def test_generate_bulk_template(self, tmp_path):
        """Verifica generación de plantilla CSV."""
        store = EquipmentStore(tmp_path / "data")
        store._ensure_initialized()
        
        template = store.generate_bulk_template()
        
        # Verificar que es CSV válido
        reader = csv.reader(io.StringIO(template))
        rows = list(reader)
        
        assert len(rows) == 3  # headers + 2 ejemplos
        headers = rows[0]
        assert headers[0] == "hostname"
        assert headers[1] == "tipo"
        assert "vendor_profile" in headers
        
        # Verificar ejemplos
        assert rows[1][0] == "SW-CORE-01"
        assert rows[2][0] == "AP-EDIFICIO-A"
        assert rows[1][4] == "cisco-ios-xe"
        assert rows[2][4] == "tp-link-omada-eap"

    def test_validate_bulk_item_valid(self, tmp_path):
        """Verifica validación de item válido."""
        store = EquipmentStore(tmp_path / "data")
        store._ensure_initialized()
        
        # Crear facultad
        with store.db() as con:
            con.execute("INSERT INTO faculties(id, name, description, created_at, updated_at) VALUES(?,?,?,?,?)",
                       ("f1", "FISI", "Facultad", 0, 0))
        
        vendor_profiles = store._load_vendor_profiles()
        with store.db() as con:
            faculty_zone_map = {row["name"]: row["id"] for row in con.execute("SELECT id, name FROM faculties")}
        
        item = {
            "hostname": "SW-TEST",
            "tipo": "Switch",
            "marca": "Cisco",
            "modelo": "Catalyst 9300",
            "vendor_profile": "cisco-ios-xe",
            "facultad_zona": "FISI",
            "ip_gestion": "10.40.0.10",
            "subred_vlan": "VLAN 40",
            "protocolo": "SNMPv2c",
            "puerto": "161",
            "comunidad_snmp": "public",
            "usuario": "",
            "password": "",
            "rol": "Core"
        }
        
        validated = store._validate_bulk_item(item, vendor_profiles, faculty_zone_map, 1)
        
        assert validated["name"] == "SW-TEST"
        assert validated["equipment_type"] == "Switch"
        assert validated["management_ip"] == "10.40.0.10"
        assert validated["protocol"] == "SNMPv2c"

    def test_validate_bulk_item_invalid_ip(self, tmp_path):
        """Verifica error con IP inválida."""
        store = EquipmentStore(tmp_path / "data")
        store._ensure_initialized()
        
        with store.db() as con:
            con.execute("INSERT INTO faculties(id, name, description, created_at, updated_at) VALUES(?,?,?,?,?)",
                       ("f1", "FISI", "Facultad", 0, 0))
        
        vendor_profiles = store._load_vendor_profiles()
        with store.db() as con:
            faculty_zone_map = {row["name"]: row["id"] for row in con.execute("SELECT id, name FROM faculties")}
        
        item = {
            "hostname": "SW-TEST",
            "tipo": "Switch",
            "marca": "Cisco",
            "modelo": "Catalyst 9300",
            "vendor_profile": "cisco-ios-xe",
            "facultad_zona": "FISI",
            "ip_gestion": "999.999.999.999",
            "subred_vlan": "VLAN 40",
            "protocolo": "SNMPv2c",
            "puerto": "161",
            "comunidad_snmp": "public",
            "usuario": "",
            "password": "",
            "rol": "Core"
        }
        
        with pytest.raises(ValueError, match="IP de gestión inválida"):
            store._validate_bulk_item(item, vendor_profiles, faculty_zone_map, 1)

    def test_validate_bulk_item_missing_faculty(self, tmp_path):
        """Verifica error con facultad inexistente."""
        store = EquipmentStore(tmp_path / "data")
        store._ensure_initialized()
        
        vendor_profiles = store._load_vendor_profiles()
        faculty_zone_map = {}
        
        item = {
            "hostname": "SW-TEST",
            "tipo": "Switch",
            "marca": "Cisco",
            "modelo": "Catalyst 9300",
            "vendor_profile": "cisco-ios-xe",
            "facultad_zona": "INEXISTENTE",
            "ip_gestion": "10.40.0.10",
            "subred_vlan": "VLAN 40",
            "protocolo": "SNMPv2c",
            "puerto": "161",
            "comunidad_snmp": "public",
            "usuario": "",
            "password": "",
            "rol": "Core"
        }
        
        with pytest.raises(ValueError, match="Facultad/Zona no encontrada"):
            store._validate_bulk_item(item, vendor_profiles, faculty_zone_map, 1)

    def test_validate_bulk_item_vendor_profile_mismatch(self, tmp_path):
        """Verifica error cuando vendor_profile no coincide con tipo."""
        store = EquipmentStore(tmp_path / "data")
        store._ensure_initialized()
        
        with store.db() as con:
            con.execute("INSERT INTO faculties(id, name, description, created_at, updated_at) VALUES(?,?,?,?,?)",
                       ("f1", "FISI", "Facultad", 0, 0))
        
        vendor_profiles = store._load_vendor_profiles()
        with store.db() as con:
            faculty_zone_map = {row["name"]: row["id"] for row in con.execute("SELECT id, name FROM faculties")}
        
        # Perfil de AP usado en Switch
        item = {
            "hostname": "SW-TEST",
            "tipo": "Switch",
            "marca": "TP-Link",
            "modelo": "EAP670",
            "vendor_profile": "tp-link-omada-eap",
            "facultad_zona": "FISI",
            "ip_gestion": "10.40.0.10",
            "subred_vlan": "VLAN 40",
            "protocolo": "SNMPv2c",
            "puerto": "161",
            "comunidad_snmp": "public",
            "usuario": "",
            "password": "",
            "rol": "Core"
        }
        
        with pytest.raises(ValueError, match="compatib"):
            store._validate_bulk_item(item, vendor_profiles, faculty_zone_map, 1)


import io
if __name__ == "__main__":
    pytest.main([__file__, "-v"])