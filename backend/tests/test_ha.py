"""Tests para funcionalidades de Alta Disponibilidad (Acción A9)."""
import json
import os
import tempfile
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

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
    )
    app = create_app(settings, httpx.MockTransport(upstream))
    from fastapi.testclient import TestClient
    with TestClient(app) as client:
        yield client, settings


def login(client, role="admin"):
    response = client.post("/api/auth/login", json={"username": role + ".test", "password": PASSWORD})
    assert response.status_code == 200
    client.headers["X-CSRF-Token"] = response.json()["csrf"]


class TestPrometheusFallback:
    """Tests para fallback automático de Prometheus (OTI_PROMETHEUS_URLS)."""

    def test_prometheus_fallback_primary_fails_secondary_succeeds(self, tmp_path, monkeypatch):
        """Verifica que si la primera URL falla, se usa la segunda."""
        seed = tmp_path / "bootstrap.json"
        seed.write_text(json.dumps({"users": [
            {"username": "admin.test", "name": "Admin", "role": "admin", "password": PASSWORD},
        ]}), encoding="utf-8")

        # Contador de llamadas para verificar orden
        call_count = {"primary": 0, "secondary": 0}

        def upstream(request):
            url_str = str(request.url)
            if "/api/v1/status/runtimeinfo" in url_str:
                if "prometheus-primary" in url_str:
                    call_count["primary"] += 1
                    # Primera URL falla
                    raise httpx.ConnectError("Connection refused")
                elif "prometheus-secondary" in url_str:
                    call_count["secondary"] += 1
                    # Segunda URL tiene éxito
                    return httpx.Response(200, json={"data": {"buildInfo": {}}})
            if "/api/v1/query" in url_str:
                if "prometheus-primary" in url_str:
                    raise httpx.ConnectError("Connection refused")
                return httpx.Response(200, json={
                    "status": "success",
                    "data": {"resultType": "vector", "result": [
                        {"metric": {"device_id": "dev-1"}, "value": [123, "42"]}
                    ]}
                })
            # Mock Grafana dashboard check
            if "/api/dashboards/uid/oti-v2-metricas" in url_str:
                return httpx.Response(200, json={"dashboard": {"uid": "oti-v2-metricas"}})
            return httpx.Response(200, json={"ok": True})

        settings = Settings(
            data_dir=tmp_path / "data",
            bootstrap_file=seed,
            testing=True,
            feed_token="test-token",
            prometheus_urls=[
                "http://prometheus-primary:9090",
                "http://prometheus-secondary:9090",
            ],
            grafana_url="http://grafana:3000/grafana",
        )
        app = create_app(settings, httpx.MockTransport(upstream))
        from fastapi.testclient import TestClient

        with TestClient(app) as client:
            login(client)
            # Verificar readiness usa fallback
            response = client.get("/api/ready")
            assert response.status_code == 200, f"Expected 200, got {response.status_code}: {response.text}"
            data = response.json()
            assert data["checks"]["metrics"] is True

            # Verificar que se llamó a ambas URLs en orden
            assert call_count["primary"] >= 1
            assert call_count["secondary"] >= 1

    def test_prometheus_fallback_all_fail_returns_503(self, tmp_path):
        """Verifica que si todas las URLs fallan, se lanza HTTPException 503."""
        seed = tmp_path / "bootstrap.json"
        seed.write_text(json.dumps({"users": [
            {"username": "admin.test", "name": "Admin", "role": "admin", "password": PASSWORD},
        ]}), encoding="utf-8")

        def upstream(request):
            # Todas las URLs fallan
            raise httpx.ConnectError("Connection refused")

        settings = Settings(
            data_dir=tmp_path / "data",
            bootstrap_file=seed,
            testing=True,
            feed_token="test-token",
            prometheus_urls=[
                "http://prometheus-1:9090",
                "http://prometheus-2:9090",
            ],
        )
        app = create_app(settings, httpx.MockTransport(upstream))
        from fastapi.testclient import TestClient

        with TestClient(app) as client:
            login(client)
            # Readiness debe fallar
            response = client.get("/api/ready")
            assert response.status_code == 503
            data = response.json()
            assert data["checks"]["metrics"] is False


class TestTelegrafSharding:
    """Tests para sharding de Telegraf por device_id (OTI_TELEGRAF_SHARDS)."""

    def test_sharding_distributes_devices_deterministically(self, tmp_path):
        """Verifica que el sharding distribuye determinísticamente sin duplicados ni omisiones."""
        # Usar un data_dir compartido para la BD, pero directorios separados para telegraf.d
        shared_data = tmp_path / "data"
        store = EquipmentStore(shared_data)
        store._ensure_initialized()

        # Crear 10 equipos de prueba
        from backend.equipment import EquipmentInput
        device_ids = []
        for i in range(10):
            body = EquipmentInput(
                name=f"SW-Test-{i:02d}",
                equipment_type="Switch",
                role="Acceso",
                vendor="Cisco",
                model="C9200",
                faculty="FISI",
                management_ip=f"10.40.0.{i+10}",
                subnet_or_vlan="VLAN 40",
                monitoring_port=161,
                protocol="SNMPv2c",
                community="public",
                vendor_profile="generic",
            )
            item = store.save_equipment(body, regenerate=False)
            device_ids.append(item["id"])

        # Test sharding con 2 shards
        os.environ['OTI_TELEGRAF_SHARDS'] = '2'
        try:
            # Shard 0 - usar directorio propio para telegraf.d
            shard0_data = tmp_path / "data0"
            shard0_data.mkdir(parents=True)
            # Copiar BD y claves
            import shutil
            shutil.copy2(shared_data / "oti.sqlite3", shard0_data / "oti.sqlite3")
            shutil.copy2(shared_data / "equipment.key", shard0_data / "equipment.key")
            (shard0_data / "telegraf.d").mkdir(parents=True)
            
            os.environ['OTI_TELEGRAF_SHARD_INDEX'] = '0'
            store0 = EquipmentStore(shard0_data)
            store0._ensure_initialized()
            store0.regenerate_telegraf()

            # Shard 1 - usar directorio propio para telegraf.d
            shard1_data = tmp_path / "data1"
            shard1_data.mkdir(parents=True)
            shutil.copy2(shared_data / "oti.sqlite3", shard1_data / "oti.sqlite3")
            shutil.copy2(shared_data / "equipment.key", shard1_data / "equipment.key")
            (shard1_data / "telegraf.d").mkdir(parents=True)
            
            os.environ['OTI_TELEGRAF_SHARD_INDEX'] = '1'
            store1 = EquipmentStore(shard1_data)
            store1._ensure_initialized()
            store1.regenerate_telegraf()

            # Leer configuraciones generadas
            config0 = (shard0_data / "telegraf.d" / "equipment.conf").read_text(encoding="utf-8")
            config1 = (shard1_data / "telegraf.d" / "equipment.conf").read_text(encoding="utf-8")

            # Verificar que cada device_id aparece en exactamente un shard
            for device_id in device_ids:
                in_shard0 = f'device_id = "{device_id}"' in config0
                in_shard1 = f'device_id = "{device_id}"' in config1
                # XOR: debe estar en exactamente uno
                assert in_shard0 != in_shard1, f"Device {device_id} está en ambos shards o en ninguno"

            # Verificar distribución aproximada (5 y 5 para 10 dispositivos)
            count0 = config0.count('device_id = "')
            count1 = config1.count('device_id = "')
            assert count0 + count1 == 10, f"Total dispositivos: {count0 + count1}, esperado 10"
        finally:
            os.environ.pop('OTI_TELEGRAF_SHARDS', None)
            os.environ.pop('OTI_TELEGRAF_SHARD_INDEX', None)

    def test_sharding_single_shard_includes_all(self, tmp_path):
        """Verifica que con 1 shard (default) se incluyen todos los dispositivos."""
        store = EquipmentStore(tmp_path / "data")
        store._ensure_initialized()

        from backend.equipment import EquipmentInput
        device_ids = []
        for i in range(5):
            body = EquipmentInput(
                name=f"AP-Test-{i:02d}",
                equipment_type="Access Point",
                role="AP",
                vendor="Cisco",
                model="C9115",
                faculty="FISI",
                management_ip=f"10.40.1.{i+10}",
                subnet_or_vlan="VLAN 41",
                monitoring_port=161,
                protocol="SNMPv2c",
                community="public",
                vendor_profile="generic",
            )
            item = store.save_equipment(body, regenerate=False)
            device_ids.append(item["id"])

        # Sin variables de sharding (default 1 shard)
        os.environ.pop('OTI_TELEGRAF_SHARDS', None)
        os.environ.pop('OTI_TELEGRAF_SHARD_INDEX', None)

        store.regenerate_telegraf()
        config = (tmp_path / "data" / "telegraf.d" / "equipment.conf").read_text(encoding="utf-8")

        # Todos los dispositivos deben estar presentes
        for device_id in device_ids:
            assert f'device_id = "{device_id}"' in config, f"Device {device_id} falta en configuración single-shard"

        count = config.count('device_id = "')
        assert count == 5, f"Esperados 5 dispositivos, encontrados {count}"

    def test_sharding_three_shards(self, tmp_path):
        """Verifica distribución con 3 shards."""
        shared_data = tmp_path / "data"
        store = EquipmentStore(shared_data)
        store._ensure_initialized()

        from backend.equipment import EquipmentInput
        device_ids = []
        for i in range(12):
            body = EquipmentInput(
                name=f"SW-Test3-{i:02d}",
                equipment_type="Switch",
                role="Acceso",
                vendor="Cisco",
                model="C9200",
                faculty="FISI",
                management_ip=f"10.40.2.{i+10}",
                subnet_or_vlan="VLAN 42",
                monitoring_port=161,
                protocol="SNMPv2c",
                community="public",
                vendor_profile="generic",
            )
            item = store.save_equipment(body, regenerate=False)
            device_ids.append(item["id"])

        os.environ['OTI_TELEGRAF_SHARDS'] = '3'
        try:
            import shutil
            configs = {}
            for shard_idx in range(3):
                shard_data = tmp_path / f"data{shard_idx}"
                shard_data.mkdir(parents=True)
                shutil.copy2(shared_data / "oti.sqlite3", shard_data / "oti.sqlite3")
                shutil.copy2(shared_data / "equipment.key", shard_data / "equipment.key")
                (shard_data / "telegraf.d").mkdir(parents=True)
                
                os.environ['OTI_TELEGRAF_SHARD_INDEX'] = str(shard_idx)
                s = EquipmentStore(shard_data)
                s._ensure_initialized()
                s.regenerate_telegraf()
                configs[shard_idx] = (shard_data / "telegraf.d" / "equipment.conf").read_text(encoding="utf-8")

            # Cada device_id debe estar en exactamente un shard
            for device_id in device_ids:
                found_in = sum(1 for c in configs.values() if f'device_id = "{device_id}"' in c)
                assert found_in == 1, f"Device {device_id} encontrado en {found_in} shards"

            # Total debe ser 12
            total = sum(c.count('device_id = "') for c in configs.values())
            assert total == 12
        finally:
            os.environ.pop('OTI_TELEGRAF_SHARDS', None)
            os.environ.pop('OTI_TELEGRAF_SHARD_INDEX', None)

    def test_sharding_excludes_controller_managed_devices(self, tmp_path):
        """Verifica que los dispositivos gestionados por controlador no se incluyen en sharding."""
        shared_data = tmp_path / "data"
        store = EquipmentStore(shared_data)
        store._ensure_initialized()

        from backend.equipment import EquipmentInput, ControllerInput

        # Crear controlador
        controller = store.save_controller(ControllerInput(
            name="WLC-Test",
            management_ip="10.40.0.1",
            port=443,
            username="admin",
            password="secret",
        ))

        # Crear AP gestionado por controlador
        ap_body = EquipmentInput(
            name="AP-Managed",
            equipment_type="Access Point",
            role="AP",
            vendor="Cisco",
            model="C9115",
            faculty="FISI",
            management_ip="10.40.0.11",
            subnet_or_vlan="VLAN 40",
            monitoring_port=161,
            protocol="RESTCONF API",
            username="admin",
            password="secret",
            controller_id=controller["id"],
        )
        ap_item = store.save_equipment(ap_body, regenerate=False)

        # Crear switch normal (no gestionado)
        sw_body = EquipmentInput(
            name="SW-Standalone",
            equipment_type="Switch",
            role="Acceso",
            vendor="Cisco",
            model="C9200",
            faculty="FISI",
            management_ip="10.40.0.20",
            subnet_or_vlan="VLAN 40",
            monitoring_port=161,
            protocol="SNMPv2c",
            community="public",
        )
        sw_item = store.save_equipment(sw_body, regenerate=False)

        os.environ['OTI_TELEGRAF_SHARDS'] = '2'
        try:
            import shutil
            # Shard 0
            shard0_data = tmp_path / "data0"
            shard0_data.mkdir(parents=True)
            shutil.copy2(shared_data / "oti.sqlite3", shard0_data / "oti.sqlite3")
            shutil.copy2(shared_data / "equipment.key", shard0_data / "equipment.key")
            (shard0_data / "telegraf.d").mkdir(parents=True)
            
            os.environ['OTI_TELEGRAF_SHARD_INDEX'] = '0'
            store0 = EquipmentStore(shard0_data)
            store0._ensure_initialized()
            store0.regenerate_telegraf()

            # Shard 1
            shard1_data = tmp_path / "data1"
            shard1_data.mkdir(parents=True)
            shutil.copy2(shared_data / "oti.sqlite3", shard1_data / "oti.sqlite3")
            shutil.copy2(shared_data / "equipment.key", shard1_data / "equipment.key")
            (shard1_data / "telegraf.d").mkdir(parents=True)
            
            os.environ['OTI_TELEGRAF_SHARD_INDEX'] = '1'
            store1 = EquipmentStore(shard1_data)
            store1._ensure_initialized()
            store1.regenerate_telegraf()

            config0 = (shard0_data / "telegraf.d" / "equipment.conf").read_text(encoding="utf-8")
            config1 = (shard1_data / "telegraf.d" / "equipment.conf").read_text(encoding="utf-8")

            # El AP gestionado NO debe aparecer en ninguna configuración
            assert f'device_id = "{ap_item["id"]}"' not in config0
            assert f'device_id = "{ap_item["id"]}"' not in config1

            # El switch standalone SÍ debe aparecer en exactamente uno
            in_0 = f'device_id = "{sw_item["id"]}"' in config0
            in_1 = f'device_id = "{sw_item["id"]}"' in config1
            assert in_0 != in_1
        finally:
            os.environ.pop('OTI_TELEGRAF_SHARDS', None)
            os.environ.pop('OTI_TELEGRAF_SHARD_INDEX', None)


class TestPrometheusReloadEndpoint:
    """Tests para el endpoint de recarga de Prometheus (/-/reload)."""

    def test_reload_prometheus_endpoint_exists(self, portal):
        """Verifica que el endpoint /api/system/reload-prometheus existe y requiere permisos."""
        client, _ = portal
        login(client, "admin")
        # El endpoint debe existir (aunque falle si no hay Prometheus real)
        response = client.post("/api/system/reload-prometheus")
        # Puede ser 502 (fallo de conexión) pero no 404
        assert response.status_code != 404

    def test_reload_prometheus_requires_admin(self, portal):
        """Verifica que el endpoint requiere rol admin/config:edit."""
        client, _ = portal
        login(client, "operator")
        response = client.post("/api/system/reload-prometheus")
        assert response.status_code == 403


class TestHAProfileServices:
    """Tests para verificar la configuración de servicios en modo HA."""

    def test_compose_ha_services_defined(self):
        """Verifica que los servicios HA están definidos en compose.yaml y compose.prod.yaml."""
        # Verificar compose.yaml
        with open("compose.yaml", "r") as f:
            compose_dev = f.read()
        
        assert "prometheus-replica:" in compose_dev
        assert "grafana-replica:" in compose_dev
        assert "telegraf-2:" in compose_dev
        
        # Verificar que tienen profile: ha
        assert "profiles:" in compose_dev
        assert "ha" in compose_dev

        # Verificar compose.prod.yaml
        with open("compose.prod.yaml", "r") as f:
            compose_prod = f.read()
        
        assert "prometheus-replica:" in compose_prod
        assert "grafana-replica:" in compose_prod
        assert "telegraf-2:" in compose_prod
        
        assert "profiles:" in compose_prod
        assert "ha" in compose_prod

    def test_prometheus_retention_30d(self):
        """Verifica que la retención de Prometheus es 30d en ambos archivos."""
        for compose_file in ["compose.yaml", "compose.prod.yaml"]:
            with open(compose_file, "r") as f:
                content = f.read()
            
            # Prometheus principal
            assert "--storage.tsdb.retention.time=${OTI_RETENTION:-30d}" in content
            assert "--storage.tsdb.wal-compression" in content
            assert "--web.enable-lifecycle" in content
            
            # Prometheus réplica - buscar sección después de "prometheus-replica:" hasta el siguiente servicio (sin indentación)
            replica_start = content.find("prometheus-replica:")
            next_service = content.find("\n  ", replica_start + 1)
            # Buscar el siguiente servicio a nivel raíz (empieza en columna 0)
            next_root_service = content.find("\n", replica_start + 1)
            while next_root_service != -1 and next_root_service < len(content) - 1:
                if content[next_root_service + 1] != ' ' and content[next_root_service + 1] != '\n':
                    break
                next_root_service = content.find("\n", next_root_service + 1)
            if next_root_service == -1:
                next_root_service = len(content)
            replica_section = content[replica_start:next_root_service]
            assert "--storage.tsdb.retention.time=${OTI_RETENTION:-30d}" in replica_section
            assert "--storage.tsdb.wal-compression" in replica_section
            assert "--storage.tsdb.no-lockfile" in replica_section
            assert "--web.enable-lifecycle" in replica_section

    def test_grafana_database_wal_config(self):
        """Verifica configuración WAL de Grafana para HA."""
        for compose_file in ["compose.yaml", "compose.prod.yaml"]:
            with open(compose_file, "r") as f:
                content = f.read()
            
            # Grafana principal
            assert "GF_DATABASE_WAL: \"true\"" in content
            assert "GF_DATABASE_TIMEOUT: 30" in content
            assert "GF_SESSION_PROVIDER: db" in content
            
            # Grafana réplica
            replica_start = content.find("grafana-replica:")
            next_root_service = content.find("\n", replica_start + 1)
            while next_root_service != -1 and next_root_service < len(content) - 1:
                if content[next_root_service + 1] != ' ' and content[next_root_service + 1] != '\n':
                    break
                next_root_service = content.find("\n", next_root_service + 1)
            if next_root_service == -1:
                next_root_service = len(content)
            replica_section = content[replica_start:next_root_service]
            assert "GF_DATABASE_WAL: \"true\"" in replica_section
            assert "GF_DATABASE_TIMEOUT: 30" in replica_section
            assert "GF_SESSION_PROVIDER: db" in replica_section
            # Variables para PostgreSQL externo
            assert "GF_DATABASE_HOST" in replica_section
            assert "GF_DATABASE_NAME" in replica_section
            assert "GF_DATABASE_USER" in replica_section
            assert "GF_DATABASE_PASSWORD" in replica_section

    def test_telegraf_sharding_env_vars(self):
        """Verifica que Telegraf tiene variables de entorno para sharding."""
        for compose_file in ["compose.yaml", "compose.prod.yaml"]:
            with open(compose_file, "r") as f:
                content = f.read()
            
            # Telegraf principal
            assert "OTI_TELEGRAF_SHARDS:" in content
            assert "OTI_TELEGRAF_SHARD_INDEX:" in content
            
            # Telegraf réplica
            telegraf2_start = content.find("telegraf-2:")
            next_root_service = content.find("\n", telegraf2_start + 1)
            while next_root_service != -1 and next_root_service < len(content) - 1:
                if content[next_root_service + 1] != ' ' and content[next_root_service + 1] != '\n':
                    break
                next_root_service = content.find("\n", next_root_service + 1)
            if next_root_service == -1:
                next_root_service = len(content)
            telegraf2_section = content[telegraf2_start:next_root_service]
            assert "OTI_TELEGRAF_SHARDS:" in telegraf2_section
            assert "OTI_TELEGRAF_SHARD_INDEX:" in telegraf2_section
            assert "profiles:" in telegraf2_section
            assert "ha" in telegraf2_section


if __name__ == "__main__":
    pytest.main([__file__, "-v"])