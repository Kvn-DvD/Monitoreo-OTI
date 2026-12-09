"""Tests para la bandera OTI_ENABLE_DEMO (Acción A14).

Verifica que el entorno de demostración se pueda deshabilitar por completo en
producción sin afectar el buzón local de pruebas de correo.
"""
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app import Settings, create_app

PASSWORD = "Demostracion-segura-2026!"
DEMO_DISABLED = "El entorno de demostración está deshabilitado en producción."


def _seed(tmp_path):
    path = tmp_path / "bootstrap.json"
    path.write_text(json.dumps({"users": [
        {"username": "admin.test", "name": "Admin", "role": "admin", "password": PASSWORD},
        {"username": "viewer.test", "name": "Viewer", "role": "viewer", "password": PASSWORD},
    ]}), encoding="utf-8")
    return path


def _upstream(request):
    if request.url.path == "/api/state":
        return httpx.Response(200, json={"scenario": "normal", "scenario_name": "Todo en orden"})
    if request.url.path == "/api/scenario":
        body = json.loads(request.content or b"{}")
        return httpx.Response(200, json={"ok": True, "scenario": body.get("scenario", "normal")})
    return httpx.Response(200, json={"ok": True})


def _client(tmp_path, monkeypatch, enabled):
    monkeypatch.setenv("OTI_ENABLE_DEMO", "true" if enabled else "false")
    settings = Settings(
        data_dir=tmp_path / "data",
        bootstrap_file=_seed(tmp_path),
        testing=True,
        demo_url="http://demo:8766",
        feed_token="demo-test-token",
        prometheus_urls=["http://prometheus:9090"],
    )
    app = create_app(settings, httpx.MockTransport(_upstream))
    return TestClient(app), settings


def _login(client, username="admin.test"):
    response = client.post("/api/auth/login", json={"username": username, "password": PASSWORD})
    assert response.status_code == 200
    client.headers["X-CSRF-Token"] = response.json()["csrf"]


@pytest.mark.parametrize("enabled", [True, False])
def test_config_exposes_demo_flag(tmp_path, monkeypatch, enabled):
    client, settings = _client(tmp_path, monkeypatch, enabled)
    with client:
        assert settings.demo_enabled is enabled
        _login(client)
        response = client.get("/api/config")
        assert response.status_code == 200
        assert response.json()["demo_enabled"] is enabled
        assert "version" in response.json()


def test_demo_endpoints_return_403_when_disabled(tmp_path, monkeypatch):
    client, settings = _client(tmp_path, monkeypatch, False)
    with client:
        # La autenticación se valida primero: no se revela el estado del módulo.
        assert client.get("/api/demo").status_code == 401

        _login(client)
        get_response = client.get("/api/demo")
        assert get_response.status_code == 403
        assert get_response.json()["detail"] == DEMO_DISABLED

        post_response = client.post("/api/demo", json={"scenario": "cpu"})
        assert post_response.status_code == 403
        assert post_response.json()["detail"] == DEMO_DISABLED


def test_demo_endpoints_work_when_enabled(tmp_path, monkeypatch):
    client, _ = _client(tmp_path, monkeypatch, True)
    with client:
        _login(client)
        state = client.get("/api/demo")
        assert state.status_code == 200
        assert state.json() == {"scenario": "normal", "scenario_name": "Todo en orden"}

        changed = client.post("/api/demo", json={"scenario": "cpu"})
        assert changed.status_code == 200
        assert changed.json()["scenario"] == "cpu"


def test_demo_requires_authentication(tmp_path, monkeypatch):
    client, _ = _client(tmp_path, monkeypatch, True)
    with client:
        assert client.get("/api/demo").status_code == 401
        assert client.get("/api/config").status_code == 401


def test_local_mailbox_remains_available_when_demo_disabled(tmp_path, monkeypatch):
    """El buzón local de pruebas no es un escenario simulado: sigue operativo."""
    client, _ = _client(tmp_path, monkeypatch, False)
    with client:
        _login(client)
        response = client.get("/api/mail")
        assert response.status_code == 200
