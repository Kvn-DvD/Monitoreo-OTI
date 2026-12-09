"""Tests para reportes ejecutivos de disponibilidad y SLA (Acción A13)."""
import io
import json
from datetime import datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app import Settings, create_app
from backend.reports import (
    SLAReport, DeviceSLA, FacultySLA, build_excel, build_pdf, classify_sla,
    downtime_minutes, parse_period,
)

PASSWORD = "Inventario-redes-2026!"


@pytest.fixture
def portal(tmp_path):
    """App de prueba con Prometheus simulado y respuestas dinámicas por equipo."""
    seed = tmp_path / "bootstrap.json"
    seed.write_text(json.dumps({"users": [
        {"username": "admin.test", "name": "Admin", "role": "admin", "password": PASSWORD},
        {"username": "operator.test", "name": "Operator", "role": "operator", "password": PASSWORD},
        {"username": "viewer.test", "name": "Viewer", "role": "viewer", "password": PASSWORD},
    ]}), encoding="utf-8")

    state = {"ids": []}

    def payload(values):
        return {
            "status": "success",
            "data": {
                "result": [
                    {"metric": {"device_id": device_id, "mode": "real"}, "value": [1700000000, str(value)]}
                    for device_id, value in zip(state["ids"], values)
                ]
            },
        }

    def upstream(request):
        if request.url.path == "/api/v1/query":
            query = request.url.params.get("query", "")
            if "oti_device_uptime_centiseconds" in query:
                return httpx.Response(200, json=payload([0.999, 0.95]))
            if "oti_device_cpu_percent" in query:
                return httpx.Response(200, json=payload([35.5, 71.0] if "avg_over_time" in query else [62.0, 88.0]))
            if "oti_device_temperature_celsius" in query:
                return httpx.Response(200, json=payload([45.2, 55.0] if "avg_over_time" in query else [60.1, 68.0]))
            if "ALERTS" in query:
                return httpx.Response(200, json=payload([2, 1]))
            return httpx.Response(200, json={"status": "success", "data": {"result": []}})
        if request.url.path.endswith("access-point-oper-data"):
            return httpx.Response(200, json={"Cisco-IOS-XE-wireless-access-point-oper:access-point-oper-data": {"access-point": []}})
        return httpx.Response(200, json={"ok": True})

    settings = Settings(
        data_dir=tmp_path / "data",
        bootstrap_file=seed,
        testing=True,
        feed_token="equipment-test-token",
        prometheus_urls=["http://prometheus:9090"],
    )
    app = create_app(settings, httpx.MockTransport(upstream))
    with TestClient(app) as client:
        yield client, settings, state


def login(client, role="admin"):
    response = client.post("/api/auth/login", json={"username": role + ".test", "password": PASSWORD})
    assert response.status_code == 200
    client.headers["X-CSRF-Token"] = response.json()["csrf"]


def create_inventory(client, state):
    """Crea dos switches de FISI y publica sus identificadores al mock de Prometheus."""
    assert client.post("/api/faculties", json={"name": "FISI", "description": "Facultad de Ingeniería"}).status_code in (200, 201)
    for name, ip in (("SW-FISI-01", "10.40.0.10"), ("SW-FISI-02", "10.40.0.11")):
        response = client.post("/api/equipment", json={
            "name": name, "equipment_type": "Switch", "role": "Core",
            "vendor": "Cisco", "model": "C9300", "faculty": "FISI",
            "management_ip": ip, "subnet_or_vlan": "VLAN 40",
            "monitoring_port": 161, "protocol": "SNMPv2c", "community": "public",
            "vendor_profile": "cisco-ios-xe",
        })
        assert response.status_code == 201, response.text
    state["ids"] = [item["id"] for item in client.app.state.equipment.list_equipment()]


def sample_report() -> SLAReport:
    period = parse_period("7d", now=1_700_000_000)
    devices = [
        DeviceSLA(
            id="sw-1", name="SW-FISI-01", equipment_type="Switch", faculty="FISI",
            ip="10.40.0.10", vendor="Cisco", availability_pct=99.9,
            downtime_minutes=10.1, cpu_avg=35.5, cpu_max=70.0,
            temperature_avg=45.2, temperature_max=60.1, incidents=2,
            sla_status="Cumple SLA", monitored=True,
        ),
        DeviceSLA(
            id="sw-2", name="SW-FISI-02", equipment_type="Switch", faculty="FISI",
            ip="10.40.0.11", vendor="Cisco", availability_pct=95.0,
            downtime_minutes=504.0, cpu_avg=71.0, cpu_max=88.0,
            temperature_avg=55.0, temperature_max=68.0, incidents=1,
            sla_status="Crítico", monitored=True,
        ),
    ]
    return SLAReport(
        period=period.key, period_label=period.label, start=period.start, end=period.end,
        generated_at=1_700_000_100, global_availability=97.45,
        monitored_devices=2, total_devices=2, sla_compliance_pct=50.0,
        total_incidents=3, devices=devices,
        faculties=[FacultySLA("FISI", 2, 97.45, 514.1, 3, "Crítico")],
    )


class TestSLACalculations:
    def test_parse_predefined_period(self):
        period = parse_period("7d", now=1_700_000_000)
        assert period.label == "Últimos 7 días"
        assert period.range_seconds == 7 * 86400
        assert period.step == "30m"
        assert period.end == 1_700_000_000

    def test_parse_custom_period(self):
        period = parse_period("7d", start="2026-01-01", end="2026-01-31")
        assert period.key == "custom"
        assert "01/01/2026" in period.label
        assert period.range_seconds > 30 * 86400

    def test_invalid_period_is_rejected(self):
        with pytest.raises(ValueError):
            parse_period("1año")

    def test_sla_classification_boundaries(self):
        assert classify_sla(99.5) == "Cumple SLA"
        assert classify_sla(99.49) == "En observación"
        assert classify_sla(98.0) == "En observación"
        assert classify_sla(97.99) == "Crítico"

    def test_downtime_minutes(self):
        assert downtime_minutes(99.0, 86400) == pytest.approx(14.4)
        assert downtime_minutes(100.0, 86400) == 0
        assert downtime_minutes(0.0, 3600) == 60


class TestReportExports:
    def test_excel_export_has_expected_sheets(self):
        from openpyxl import load_workbook

        content = build_excel(sample_report())
        assert content[:2] == b"PK"
        workbook = load_workbook(io.BytesIO(content))
        assert workbook.sheetnames == ["Resumen Ejecutivo", "Detalle SLA", "Incidentes"]
        summary = workbook["Resumen Ejecutivo"]
        detail = workbook["Detalle SLA"]
        assert "Universidad Nacional de San Martín" in summary["A1"].value
        assert detail["A5"].value == "SW-FISI-02"  # ordenado por menor disponibilidad

    def test_pdf_export_is_not_empty(self):
        content = build_pdf(sample_report())
        assert content.startswith(b"%PDF")
        assert len(content) > 1500


class TestReportsAPI:
    def test_reports_require_authentication(self, portal):
        client, _, _ = portal
        response = client.get("/api/reports/sla?period=7d")
        assert response.status_code == 401

        response = client.get("/api/reports/export?format=pdf&period=7d")
        assert response.status_code == 401

    def test_sla_json_contains_devices_and_stats(self, portal):
        client, _, state = portal
        login(client)
        create_inventory(client, state)

        response = client.get("/api/reports/sla?period=7d")
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["period"] == "7d"
        assert data["total_devices"] == 2
        assert data["monitored_devices"] == 2
        assert data["sla_compliance_pct"] == 50.0
        assert data["global_availability"] == pytest.approx(97.45)
        assert data["total_incidents"] == 3
        assert len(data["devices"]) == 2
        assert any(item["sla_status"] == "Crítico" for item in data["devices"])

    def test_faculty_filter(self, portal):
        client, _, state = portal
        login(client)
        create_inventory(client, state)

        response = client.get("/api/reports/sla?period=7d&faculty=FISI")
        assert response.status_code == 200
        assert response.json()["total_devices"] == 2

        response = client.get("/api/reports/sla?period=7d&faculty=FCV")
        assert response.status_code == 200
        assert response.json()["total_devices"] == 0

    def test_export_returns_real_files(self, portal):
        client, _, state = portal
        login(client)
        create_inventory(client, state)

        pdf = client.get("/api/reports/export?format=pdf&period=7d")
        assert pdf.status_code == 200
        assert pdf.headers["content-type"].startswith("application/pdf")
        assert pdf.content.startswith(b"%PDF")

        excel = client.get("/api/reports/export?format=xlsx&period=7d")
        assert excel.status_code == 200
        assert "spreadsheetml" in excel.headers["content-type"]
        assert excel.content[:2] == b"PK"

    def test_invalid_export_format_is_rejected(self, portal):
        client, _, _ = portal
        login(client)
        response = client.get("/api/reports/export?format=csv&period=7d")
        assert response.status_code == 400

    def test_viewer_can_consult_reports(self, portal):
        client, _, state = portal
        login(client)
        create_inventory(client, state)
        login(client, "viewer")
        response = client.get("/api/reports/sla?period=24h")
        assert response.status_code == 200
        assert response.json()["period"] == "24h"
