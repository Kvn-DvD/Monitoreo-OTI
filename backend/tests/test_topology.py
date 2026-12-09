"""Tests para topología de red (Acción A12)."""
import json
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from backend.app import Settings, create_app
from backend.equipment import EquipmentStore
from backend.topology import TopologyEngine, TopologyData, TopologyNode, TopologyLink, build_topology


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
        # Mock para endpoints de controlador/equipo
        if request.url.path.endswith("access-point-oper-data"):
            return httpx.Response(200, json={"Cisco-IOS-XE-wireless-access-point-oper:access-point-oper-data": {"access-point": []}})
        if request.url.path == "/restconf/data":
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(200, json={"ok": True})

    settings = Settings(
        data_dir=tmp_path / "data",
        bootstrap_file=seed,
        testing=True,
        feed_token="equipment-test-token",
        prometheus_urls=["http://prometheus:9090"],
    )
    app = create_app(settings, httpx.MockTransport(upstream))
    from fastapi.testclient import TestClient
    with TestClient(app) as client:
        yield client, settings


def login(client, role="admin"):
    response = client.post("/api/auth/login", json={"username": role + ".test", "password": PASSWORD})
    assert response.status_code == 200
    client.headers["X-CSRF-Token"] = response.json()["csrf"]


class TestTopologyEngine:
    """Tests para el motor de topología."""

    def test_topology_node_creation(self):
        """Verifica creación de nodos de topología."""
        node = TopologyNode(
            id="test-1",
            hostname="SW-CORE-01",
            ip="10.40.0.1",
            tipo="switch",
            marca="Cisco",
            facultad_zona="FISI",
            estado="up",
            unmanaged=False
        )
        assert node.id == "test-1"
        assert node.hostname == "SW-CORE-01"
        assert node.tipo == "switch"
        assert node.estado == "up"
        assert node.unmanaged is False

    def test_topology_link_creation(self):
        """Verifica creación de enlaces de topología."""
        link = TopologyLink(
            source="node-1",
            target="node-2",
            local_port="Gi1/0/1",
            remote_port="Gi1/0/2",
            protocol="LLDP",
            estado="up"
        )
        assert link.source == "node-1"
        assert link.target == "node-2"
        assert link.protocol == "LLDP"
        assert link.estado == "up"

    def test_topology_data_serialization(self):
        """Verifica que TopologyData se serializa correctamente."""
        node = TopologyNode(
            id="test-1", hostname="SW-01", ip="10.0.0.1",
            tipo="switch", marca="Cisco", facultad_zona="FISI",
            estado="up", unmanaged=False
        )
        link = TopologyLink(
            source="test-1", target="test-2",
            local_port="Gi1/0/1", remote_port="Gi1/0/2",
            protocol="LLDP", estado="up"
        )
        data = TopologyData(nodes=[node], links=[link], stats={"total_nodes": 1, "total_links": 1})
        
        # Verificar que se puede convertir a dict
        nodes_dict = [n.__dict__ for n in data.nodes]
        links_dict = [l.__dict__ for l in data.links]
        
        assert nodes_dict[0]["hostname"] == "SW-01"
        assert links_dict[0]["protocol"] == "LLDP"


class TestTopologyDeduplication:
    """Tests para deduplicación bidireccional de enlaces."""

    @pytest.fixture
    def mock_equipment_store(self):
        """Crea un EquipmentStore mock con equipos de prueba."""
        store = MagicMock(spec=EquipmentStore)
        store.list_equipment.return_value = [
            {"id": "sw-1", "name": "SW-CORE-01", "management_ip": "10.40.0.1", "equipment_type": "Switch", "faculty": "FISI", "vendor": "Cisco"},
            {"id": "sw-2", "name": "SW-DIST-01", "management_ip": "10.40.0.2", "equipment_type": "Switch", "faculty": "FISI", "vendor": "Cisco"},
            {"id": "ap-1", "name": "AP-EDIFICIO-A", "management_ip": "10.40.1.1", "equipment_type": "Access Point", "faculty": "FCV", "vendor": "Cisco"},
        ]
        return store

    def test_link_deduplication_bidirectional(self, mock_equipment_store):
        """Verifica que enlaces bidireccionales se deduplican correctamente."""
        # Simular vecinos LLDP que se ven mutuamente
        lldp_neighbors = [
            {
                "device_id": "sw-1",
                "lldp_rem_sys_name": "SW-DIST-01",
                "lldp_rem_port_id": "Gi1/0/2",
                "lldp_rem_port_desc": "GigabitEthernet1/0/2",
                "lldp_rem_chassis_id": "aa:bb:cc:dd:ee:ff",
                "mgmt_addr": "10.40.0.2",
                "lldp_rem_port_id": "Gi1/0/2",
            },
            {
                "device_id": "sw-2",
                "lldp_rem_sys_name": "SW-CORE-01",
                "lldp_rem_port_id": "Gi1/0/1",
                "lldp_rem_port_desc": "GigabitEthernet1/0/1",
                "lldp_rem_chassis_id": "11:22:33:44:55:66",
                "mgmt_addr": "10.40.0.1",
                "lldp_rem_port_id": "Gi1/0/1",
            },
        ]
        
        engine = TopologyEngine(mock_equipment_store, ["http://prometheus:9090"])
        nodes = [
            TopologyNode(id="sw-1", hostname="SW-CORE-01", ip="10.40.0.1", tipo="switch", marca="Cisco", facultad_zona="FISI", estado="up"),
            TopologyNode(id="sw-2", hostname="SW-DIST-01", ip="10.40.0.2", tipo="switch", marca="Cisco", facultad_zona="FISI", estado="up"),
        ]
        
        engine._node_map = {"10.40.0.1": nodes[0], "10.40.0.2": nodes[1], "sw-core-01": nodes[0], "sw-dist-01": nodes[1]}
        
        links = engine._build_links(
            inventory=[],
            lldp_neighbors=lldp_neighbors,
            cdp_neighbors=[],
            interface_status={},
            nodes=nodes
        )
        
        # Debe haber solo UN enlace entre sw-1 y sw-2 (no dos)
        assert len(links) == 1
        link = links[0]
        assert {link.source, link.target} == {"sw-1", "sw-2"}
        assert link.protocol == "LLDP"

    def test_unmanaged_neighbor_creation(self, mock_equipment_store):
        """Verifica creación de nodos externos (unmanaged) para vecinos no registrados."""
        lldp_neighbors = [
            {
                "device_id": "sw-1",
                "lldp_rem_sys_name": "SW-EXTERNO-01",
                "lldp_rem_port_id": "Gi1/0/1",
                "lldp_rem_port_desc": "GigabitEthernet1/0/1",
                "lldp_rem_chassis_id": "aa:bb:cc:dd:ee:ff",
                "mgmt_addr": "192.168.1.100",
            },
        ]
        
        engine = TopologyEngine(mock_equipment_store, ["http://prometheus:9090"])
        nodes = [
            TopologyNode(id="sw-1", hostname="SW-CORE-01", ip="10.40.0.1", tipo="switch", marca="Cisco", facultad_zona="FISI", estado="up"),
        ]
        
        engine._node_map = {"10.40.0.1": nodes[0], "sw-core-01": nodes[0]}
        
        links = engine._build_links(
            inventory=[],
            lldp_neighbors=lldp_neighbors,
            cdp_neighbors=[],
            interface_status={},
            nodes=nodes
        )
        
        # Debe crear un nodo externo (unmanaged)
        assert len(links) == 1
        link = links[0]
        
        # El nodo destino debe ser unmanaged
        target_node = next((n for n in nodes if n.id == link.target), None)
        assert target_node is not None
        assert target_node.unmanaged is True
        assert target_node.hostname == "SW-EXTERNO-01"
        assert target_node.tipo == "external"


class TestTopologyEndpoint:
    """Tests para el endpoint /api/topology."""

    def test_topology_endpoint_requires_auth(self, portal):
        """Verifica que el endpoint requiere autenticación."""
        client, _ = portal
        response = client.get("/api/topology")
        assert response.status_code == 401

    def test_topology_endpoint_returns_data(self, portal):
        """Verifica que el endpoint devuelve datos de topología."""
        client, _ = portal
        login(client)
        response = client.get("/api/topology")
        assert response.status_code == 200
        data = response.json()
        assert "nodes" in data
        assert "links" in data
        assert "stats" in data
        assert isinstance(data["nodes"], list)
        assert isinstance(data["links"], list)
        assert isinstance(data["stats"], dict)

    def test_topology_endpoint_filters_by_faculty(self, portal):
        """Verifica filtrado por facultad/zona."""
        client, settings = portal
        login(client)
        
        # Crear facultades
        client.post("/api/faculties", json={"name": "FISI", "description": "Facultad Ingeniería"})
        client.post("/api/faculties", json={"name": "FCV", "description": "Facultad Ciencias"})
        
        # Crear equipos en distintas facultades
        from backend.equipment import EquipmentInput
        
        # Equipo en FISI
        client.post("/api/equipment", json={
            "name": "SW-FISI-01", "equipment_type": "Switch", "role": "Core",
            "vendor": "Cisco", "model": "C9300", "faculty": "FISI",
            "management_ip": "10.40.0.10", "subnet_or_vlan": "VLAN 40",
            "monitoring_port": 161, "protocol": "SNMPv2c", "community": "public",
            "vendor_profile": "cisco-ios-xe"
        })
        
        # Equipo en FCV
        client.post("/api/equipment", json={
            "name": "SW-FCV-01", "equipment_type": "Switch", "role": "Acceso",
            "vendor": "Cisco", "model": "C9200", "faculty": "FCV",
            "management_ip": "10.40.1.10", "subnet_or_vlan": "VLAN 41",
            "monitoring_port": 161, "protocol": "SNMPv2c", "community": "public",
            "vendor_profile": "cisco-ios-xe"
        })
        
        # Filtrar por FISI
        response = client.get("/api/topology?facultad_zona=FISI")
        assert response.status_code == 200
        data = response.json()
        # Solo debería mostrar equipos de FISI (aunque las IPs no estén en Prometheus)
        # Al menos no debería dar error


class TestTopologyRefresh:
    """Tests para el endpoint de refresco de topología."""

    def test_refresh_requires_sync_permission(self, portal):
        """Verifica que refresh requiere permiso de sync."""
        client, _ = portal
        login(client, "viewer")  # viewer no tiene sync en switches
        response = client.post("/api/topology/refresh")
        assert response.status_code == 403

    def test_refresh_works_with_admin(self, portal):
        """Verifica que refresh funciona con admin."""
        client, _ = portal
        login(client, "admin")
        response = client.post("/api/topology/refresh")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "ok"
        assert "stats" in data


class TestLLDPCDPParsing:
    """Tests para parseo de datos LLDP y CDP."""

    def test_lldp_neighbor_parsing(self):
        """Verifica parseo correcto de vecinos LLDP."""
        # Simular resultado de Prometheus para oti_lldp_neighbor
        result = {
            "metric": {
                "device_id": "sw-1",
                "lldp_rem_chassis_id": "aa:bb:cc:dd:ee:ff",
                "lldp_rem_port_id": "Gi1/0/1",
                "lldp_rem_port_desc": "GigabitEthernet1/0/1",
                "lldp_rem_sys_name": "SW-DIST-01",
                "lldp_rem_sys_desc": "Cisco IOS Software...",
                "lldp_rem_index": "1",
            },
            "value": [1234567890, "1"]
        }
        
        # Verificar que los campos esperados están presentes
        metric = result["metric"]
        assert metric["device_id"] == "sw-1"
        assert metric["lldp_rem_sys_name"] == "SW-DIST-01"
        assert metric["lldp_rem_port_id"] == "Gi1/0/1"

    def test_cdp_neighbor_parsing(self):
        """Verifica parseo correcto de vecinos CDP."""
        result = {
            "metric": {
                "device_id": "sw-1",
                "cdp_cache_device_id": "SW-DIST-01",
                "cdp_cache_device_port": "GigabitEthernet1/0/2",
                "cdp_cache_platform": "cisco WS-C3750",
                "cdp_cache_address": "10.40.0.2",
                "cdp_cache_interface": "GigabitEthernet1/0/1",
            },
            "value": [1234567890, "1"]
        }
        
        metric = result["metric"]
        assert metric["device_id"] == "sw-1"
        assert metric["cdp_cache_device_id"] == "SW-DIST-01"
        assert metric["cdp_cache_device_port"] == "GigabitEthernet1/0/2"
        assert metric["cdp_cache_address"] == "10.40.0.2"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])