import json
import os
import shutil
import sqlite3
import subprocess
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app import Settings, create_app

ROOT = Path(__file__).resolve().parents[2]
TELEGRAF_ENTRYPOINT = ROOT / "docker" / "telegraf" / "entrypoint.sh"
SH = shutil.which("sh")

PASSWORD = "Inventario-redes-2026!"


@pytest.fixture
def portal(tmp_path):
    seed = tmp_path / "bootstrap.json"
    seed.write_text(json.dumps({"users": [
        {"username": "admin.test", "name": "Admin", "role": "admin", "password": PASSWORD},
        {"username": "operator.test", "name": "Operator", "role": "operator", "password": PASSWORD},
        {"username": "viewer.test", "name": "Viewer", "role": "viewer", "password": PASSWORD},
    ]}), encoding="utf-8")
    ap_payload = {
        "Cisco-IOS-XE-wireless-access-point-oper:access-point-oper-data": {
            "access-point": [{
                "ap-name": "AP-Edificio-1", "ap-ip": "10.40.0.11", "ap-model": "C9115AXI",
                "ap-state": "Registered", "client-count": 8,
            }]
        }
    }

    def upstream(request):
        if request.url.path.endswith("access-point-oper-data"):
            return httpx.Response(200, json=ap_payload)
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
    with TestClient(app) as client:
        yield client, settings


def login(client, role="admin"):
    response = client.post("/api/auth/login", json={"username": role + ".test", "password": PASSWORD})
    assert response.status_code == 200
    client.headers["X-CSRF-Token"] = response.json()["csrf"]


def equipment_payload(**changes):
    value = {
        "name": "SW-Edificio-1",
        "equipment_type": "Switch",
        "role": "Acceso",
        "vendor": "Cisco",
        "model": "C9200",
        "faculty": "FISI",
        "management_ip": "10.40.0.2",
        "subnet_or_vlan": "VLAN 40",
        "monitoring_port": 443,
        "protocol": "RESTCONF API",
        "username": "reader",
        "password": "equipo-secreto",
    }
    value.update(changes)
    return value


def test_equipment_crud_encrypts_credentials_and_preserves_omitted_secret(portal):
    client, settings = portal
    login(client)
    created = client.post("/api/equipment", json=equipment_payload())
    assert created.status_code == 201, created.text
    item = created.json()
    assert item["management_ip"] == "10.40.0.2"
    assert item["subnet_or_vlan"] == "VLAN 40"
    assert item["credentials_set"] and "secret_cipher" not in item and "username" not in item

    with sqlite3.connect(settings.data_dir / "oti.sqlite3") as db:
        ciphertext = db.execute("SELECT secret_cipher FROM equipment WHERE id=?", (item["id"],)).fetchone()[0]
    assert "equipo-secreto" not in ciphertext

    edited = equipment_payload(name="SW-Edificio-1A", password="")
    response = client.put("/api/equipment/" + item["id"], json=edited)
    assert response.status_code == 200, response.text
    assert response.json()["name"] == "SW-Edificio-1A"
    assert client.get("/api/equipment").json()["equipment"][0]["management_ip"] == "10.40.0.2"

    assert client.delete("/api/equipment/" + item["id"]).status_code == 200
    assert client.get("/api/equipment").json()["equipment"] == []


def test_device_connection_test_checks_restconf_without_persisting(portal):
    client, _ = portal
    login(client)
    response = client.post("/api/equipment/test-connection", json=equipment_payload())
    assert response.status_code == 200
    assert response.json()["available"] is True
    assert "autenticada" in response.json()["message"]
    assert client.get("/api/equipment").json()["equipment"] == []


def test_snmp_inventory_accepts_vendor_oids_and_renders_metrics(portal):
    client, settings = portal
    login(client)
    payload = equipment_payload(
        protocol="SNMPv2c",
        monitoring_port=161,
        username="",
        password="",
        community="snmp-secret",
        cpu_oid=".1.3.6.1.4.1.9.2.1.57.0",
        temperature_oid="1.3.6.1.4.1.9.9.13.1.3.1.3.1",
    )
    created = client.post("/api/equipment", json=payload)
    assert created.status_code == 201, created.text
    device_id = created.json()["id"]
    config = (settings.data_dir / "telegraf.d" / "equipment.conf").read_text(encoding="utf-8")
    assert 'name = "cpu_percent"' in config
    assert 'oid = "1.3.6.1.4.1.9.2.1.57.0"' in config
    assert 'name = "temperature_celsius"' in config
    assert 'name = "interface"' in config
    # Verificar que usa referencia a variable de entorno, no secreto en texto plano
    env_var = f"${{OTI_DEV_{device_id.replace('-', '_')}_COMM}}"
    assert env_var in config, f"Esperaba referencia {env_var} en config"
    assert "snmp-secret" not in config, "No debe haber secretos en texto plano en equipment.conf"
    # Telegraf 1.40 no acepta inherit_tags booleano: el archivo completo no cargaría.
    assert "inherit_tags" not in config, "inherit_tags booleano rompe la carga de Telegraf"
    # Verificar archivo de secretos (dentro de data_dir)
    secrets_file = settings.data_dir / "telegraf.secrets.env"
    assert secrets_file.exists(), "Debe existir archivo de secretos telegraf.secrets.env"
    secrets_content = secrets_file.read_text(encoding="utf-8")
    assert f'OTI_DEV_{device_id.replace("-", "_")}_COMM="snmp-secret"' in secrets_content


def _wait_until(condition, timeout=20):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.25)
    return False


def test_snmp_credential_change_rewrites_telegraf_secrets(portal):
    """Registrar o editar un equipo reescribe telegraf.secrets.env (dispara la recarga)."""
    client, settings = portal
    login(client)
    payload = equipment_payload(
        protocol="SNMPv2c", monitoring_port=161, username="", password="",
        community="comunidad-uno",
    )
    created = client.post("/api/equipment", json=payload)
    assert created.status_code == 201, created.text
    device_id = created.json()["id"]
    env_name = "OTI_DEV_" + device_id.replace("-", "_") + "_COMM"
    secrets_file = settings.data_dir / "telegraf.secrets.env"
    first = secrets_file.read_text(encoding="utf-8")
    assert f'{env_name}="comunidad-uno"' in first

    response = client.put("/api/equipment/" + device_id, json=dict(payload, community="comunidad-dos"))
    assert response.status_code == 200, response.text
    second = secrets_file.read_text(encoding="utf-8")
    assert f'{env_name}="comunidad-dos"' in second
    assert "comunidad-uno" not in second
    config = (settings.data_dir / "telegraf.d" / "equipment.conf").read_text(encoding="utf-8")
    assert "comunidad-dos" not in config, "Las credenciales no van en texto plano a equipment.conf"


@pytest.mark.parametrize("name", ["compose.yaml", "compose.prod.yaml"])
def test_compose_telegraf_watches_secrets_file(name):
    """Telegraf corre con el vigilante que recarga los secretos, en dev y en prod."""
    text = (ROOT / name).read_text(encoding="utf-8")
    assert text.count('"/etc/telegraf/oti-entrypoint.sh"') == 2, "telegraf y telegraf-2 deben usar el vigilante"
    assert text.count("./docker/telegraf/entrypoint.sh:/etc/telegraf/oti-entrypoint.sh:ro") == 2
    assert ". /var/lib/oti-app-data/telegraf.secrets.env" not in text, "El arranque directo no recarga los secretos"


# En Windows, MSYS no entrega siempre TERM al proceso hijo y la prueba es inestable.
# La misma prueba corre en CI (Linux) y en el contenedor de Telegraf.
@pytest.mark.skipif(SH is None or os.name == "nt", reason="requiere señales POSIX (CI Linux)")
def test_telegraf_watcher_restarts_with_new_credentials(tmp_path):
    """El vigilante arranca Telegraf con el secreto actual y lo reinicia al cambiar el archivo."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "telegraf"
    # Proceso de shell (no sleep nativo) para que la señal TERM lo detenga bien.
    fake.write_text(
        "#!/bin/sh\nprintf '%s\\n' \"${OTI_DEV_PRUEBA_COMM:-sin-community}\" >> \"$FAKE_LOG\"\nwhile :; do sleep 1; done\n",
        encoding="utf-8",
    )
    fake.chmod(0o755)

    secrets_file = tmp_path / "telegraf.secrets.env"
    secrets_file.write_text('OTI_DEV_PRUEBA_COMM="primera"\n', encoding="utf-8")
    log = tmp_path / "arranques.log"
    env = {
        **os.environ,
        "PATH": str(bin_dir) + os.pathsep + os.environ.get("PATH", ""),
        "OTI_TELEGRAF_SECRETS": str(secrets_file),
        "OTI_TELEGRAF_CONFIG_DIR": str(tmp_path / "telegraf.d"),
        "OTI_TELEGRAF_MAIN_CONFIG": str(tmp_path / "telegraf.conf"),
        "OTI_TELEGRAF_POLL_INTERVAL": "1",
        "FAKE_LOG": str(log),
    }
    process = subprocess.Popen([SH, str(TELEGRAF_ENTRYPOINT)], env=env,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        assert _wait_until(lambda: log.exists() and "primera" in log.read_text(encoding="utf-8"))
        secrets_file.write_text('OTI_DEV_PRUEBA_COMM="segunda"\n', encoding="utf-8")
        assert _wait_until(lambda: "segunda" in log.read_text(encoding="utf-8"))
        assert "primera" in log.read_text(encoding="utf-8"), "El primer arranque quedó registrado"
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()


def test_restconf_probe_uses_stored_username(portal):
    """El sondeo recibe el equipo público (sin usuario) y debe autenticar con el guardado."""
    import asyncio
    import base64

    from backend.equipment import EquipmentStore

    client, settings = portal
    login(client)
    created = client.post("/api/equipment", json=equipment_payload())
    assert created.status_code == 201, created.text
    device_id = created.json()["id"]
    store = EquipmentStore(settings.data_dir)
    device = next(item for item in store.list_equipment() if item["id"] == device_id)
    assert "username" not in device, "La API no debe exponer el usuario de gestión"

    seen = {}

    def handler(request):
        seen["auth"] = request.headers.get("authorization", "")
        return httpx.Response(200, json={"ok": True})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            return await store.probe(device, store.credentials(device_id), http)

    available, message = asyncio.run(run())
    assert available is True, message
    assert "RESTCONF" in message
    assert seen["auth"].startswith("Basic ")
    assert base64.b64decode(seen["auth"].split(" ", 1)[1]).decode() == "reader:equipo-secreto"


def test_snmp_oids_reject_non_numeric_values(portal):
    client, _ = portal
    login(client)
    response = client.post("/api/equipment", json=equipment_payload(
        protocol="SNMPv2c",
        monitoring_port=161,
        community="snmp-secret",
        cpu_oid="1.3.6.invalid",
    ))
    assert response.status_code == 422


def test_controller_sync_imports_ap_state_and_client_count(portal):
    client, _ = portal
    login(client)
    controller = client.post("/api/controllers", json={
        "name": "WLC principal",
        "management_ip": "10.40.0.1",
        "port": 443,
        "username": "wlc-reader",
        "password": "controller-secret",
        "access_point_path": "/restconf/data/Cisco-IOS-XE-wireless-access-point-oper:access-point-oper-data",
    })
    assert controller.status_code == 201, controller.text
    result = client.post("/api/controllers/" + controller.json()["id"] + "/sync", json={})
    assert result.status_code == 200, result.text
    assert result.json()["imported"] == 1
    item = result.json()["devices"][0]
    assert item["name"] == "AP-Edificio-1"
    assert item["management_ip"] == "10.40.0.11"
    assert item["model"] == "C9115AXI"
    assert item["controller_state"] == "Registered"
    assert item["connected_clients"] == 8
    assert "secret_cipher" not in item
    assert client.delete("/api/controllers/" + controller.json()["id"]).status_code == 409


def test_equipment_writes_are_admin_only_and_csrf_protected(portal):
    client, _ = portal
    login(client, "operator")
    assert client.post("/api/equipment", json=equipment_payload()).status_code == 403
    login(client, "admin")
    del client.headers["X-CSRF-Token"]
    assert client.post("/api/equipment", json=equipment_payload()).status_code == 403


def test_gnmi_is_default_and_generates_telegraf_subscriptions(portal):
    client, settings = portal
    login(client)
    payload = {
        "name": "SW-Core-gNMI",
        "equipment_type": "Switch",
        "role": "Core",
        "vendor": "Cisco",
        "model": "C9300",
        "faculty": "FISI",
        "management_ip": "10.40.0.10",
        "subnet_or_vlan": "VLAN 40",
        "username": "telemetry",
        "password": "gnmi-secret-password",
        "gnmi_tls_skip_verify": True,
        "gnmi_sample_interval": 15,
        "gnmi_paths": [
            "openconfig:/system/state",
            "openconfig:/components/component/cpu/utilization/state",
            "openconfig:/system/memory/state",
            "openconfig:/interfaces/interface/state",
            "Cisco-IOS-XE-wireless-client-oper:/client-oper-data/common-oper-data",
        ],
    }
    created = client.post("/api/equipment", json=payload)
    assert created.status_code == 201, created.text
    item = created.json()
    assert item["protocol"] == "gNMI"
    assert item["monitoring_port"] == 57400
    assert item["gnmi_tls_skip_verify"] is True
    assert item["gnmi_sample_interval"] == 15
    assert len(item["gnmi_paths"]) == 5

    config = (settings.data_dir / "telegraf.d" / "equipment.conf").read_text(encoding="utf-8")
    assert "[[inputs.gnmi]]" in config
    assert 'addresses = ["10.40.0.10:57400"]' in config
    # Telegraf 1.40 usa tls_enable; enable_tls invalida todo el archivo.
    assert "tls_enable = true" in config
    assert "enable_tls" not in config
    assert "insecure_skip_verify = true" in config
    assert 'sample_interval = "15s"' in config
    assert 'origin = "openconfig"' in config
    assert 'path = "/components/component/cpu/utilization/state"' in config
    # La medición se unifica con el esquema SNMP que esperan backend y alertas.
    assert 'name = "oti_device_cpu"' in config
    assert 'name = "oti_interface"' in config
    assert 'path = "/interfaces/interface[name=*]/state"' in config
    assert 'name = "oti_device"' in config
    assert 'origin = "Cisco-IOS-XE-wireless-client-oper"' in config
    assert 'path = "/client-oper-data/common-oper-data"' in config
    # Verificar que usa referencia a variable de entorno para password gNMI
    device_id = item["id"]
    env_var = f"${{OTI_DEV_{device_id.replace('-', '_')}_PASS}}"
    assert env_var in config, f"Esperaba referencia {env_var} en config gNMI"
    assert "gnmi-secret-password" not in config, "No debe haber secretos en texto plano en equipment.conf"
    # Verificar archivo de secretos (dentro de data_dir)
    secrets_file = settings.data_dir / "telegraf.secrets.env"
    assert secrets_file.exists(), "Debe existir archivo de secretos telegraf.secrets.env"
    secrets_content = secrets_file.read_text(encoding="utf-8")
    assert f'OTI_DEV_{device_id.replace("-", "_")}_PASS="gnmi-secret-password"' in secrets_content


def test_gnmi_rejects_invalid_subscription_paths(portal):
    client, _ = portal
    login(client)
    response = client.post("/api/equipment", json=equipment_payload(
        protocol="gNMI",
        monitoring_port=9339,
        gnmi_paths=["invalid path without slash"],
    ))
    assert response.status_code == 422


def test_gnmi_connection_test_passes_skip_verify_and_timeout(portal, monkeypatch):
    client, _ = portal
    login(client)
    captured = {}

    class FakeGNMIClient:
        def __init__(self, target, username="", password="", insecure=False, skip_verify=False, gnmi_timeout=5, **_):
            captured["target"] = target
            captured["username"] = username
            captured["password"] = password
            captured["insecure"] = insecure
            captured["skip_verify"] = skip_verify
            captured["gnmi_timeout"] = gnmi_timeout

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def capabilities(self):
            return {"gnmi_version": "0.7.0", "supported_encodings": ["json_ietf"]}

    import pygnmi.client
    monkeypatch.setattr(pygnmi.client, "gNMIclient", FakeGNMIClient)

    response = client.post("/api/equipment/test-connection", json=equipment_payload(
        protocol="gNMI",
        monitoring_port=9339,
        gnmi_tls_skip_verify=True,
    ))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["available"] is True
    assert "sin verificación" in body["message"]
    assert captured == {
        "target": ("10.40.0.2", 9339),
        "username": "reader",
        "password": "equipo-secreto",
        "insecure": False,
        "skip_verify": True,
        "gnmi_timeout": 5,
    }
