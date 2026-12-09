"""
Reportes ejecutivos de disponibilidad y SLA (Acción A13).

El módulo combina el inventario de equipos con series de Prometheus para
calcular disponibilidad, tiempo fuera de línea, consumo de CPU, temperatura e
incidentes. También genera exportaciones listas para jefatura en PDF y XLSX.

Las funciones de cálculo y los generadores de archivos son independientes del
transporte HTTP, de modo que pueden probarse sin un Prometheus real.
"""
from __future__ import annotations

import asyncio
import io
import logging
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from typing import Optional
from xml.sax.saxutils import escape

import httpx

logger = logging.getLogger(__name__)

SLA_COMPLIANT = 99.5
SLA_OBSERVATION = 98.0

PERIOD_LABELS = {
    "24h": "Últimas 24 horas",
    "7d": "Últimos 7 días",
    "30d": "Últimos 30 días",
}


@dataclass(frozen=True)
class Period:
    """Rango temporal normalizado para consultas y reportes."""

    key: str
    label: str
    start: int
    end: int
    range_seconds: int
    range_str: str
    step: str
    resolution: str = "5m"


def _step_for(seconds: int) -> str:
    if seconds <= 2 * 86400:
        return "5m"
    if seconds <= 10 * 86400:
        return "30m"
    if seconds <= 45 * 86400:
        return "2h"
    return "6h"


def parse_period(
    period: str = "7d",
    start: Optional[str] = None,
    end: Optional[str] = None,
    now: Optional[int] = None,
) -> Period:
    """Normaliza un período predefinido o un rango de fechas personalizado."""
    key = (period or "7d").strip().lower()
    now_ts = int(now if now is not None else time.time())

    if start or end:
        if not start or not end:
            raise ValueError("Indica la fecha de inicio y la fecha de fin.")
        try:
            start_dt = datetime.strptime(start.strip()[:10], "%Y-%m-%d")
            end_dt = datetime.strptime(end.strip()[:10], "%Y-%m-%d")
        except ValueError as error:
            raise ValueError("Las fechas deben tener el formato AAAA-MM-DD.") from error
        if end_dt < start_dt:
            raise ValueError("La fecha de fin no puede ser anterior al inicio.")
        start_ts = int(start_dt.timestamp())
        end_ts = int((end_dt + timedelta(days=1)).timestamp()) - 1
        label = f"Del {start_dt.strftime('%d/%m/%Y')} al {end_dt.strftime('%d/%m/%Y')}"
        key = "custom"
    elif key in PERIOD_LABELS:
        seconds = {"24h": 86400, "7d": 7 * 86400, "30d": 30 * 86400}[key]
        start_ts = now_ts - seconds
        end_ts = now_ts
        label = PERIOD_LABELS[key]
    else:
        raise ValueError("Período no válido. Usa 24h, 7d, 30d o fechas personalizadas.")

    if end_ts <= start_ts:
        raise ValueError("El rango de fechas debe tener al menos un segundo.")

    seconds = end_ts - start_ts
    return Period(
        key=key,
        label=label,
        start=start_ts,
        end=end_ts,
        range_seconds=seconds,
        range_str=f"{seconds}s",
        step=_step_for(seconds),
    )


def classify_sla(availability_pct: float) -> str:
    """Clasifica un porcentaje de disponibilidad según el SLA institucional."""
    if availability_pct >= SLA_COMPLIANT:
        return "Cumple SLA"
    if availability_pct >= SLA_OBSERVATION:
        return "En observación"
    return "Crítico"


def downtime_minutes(availability_pct: float, range_seconds: int) -> float:
    """Convierte una disponibilidad porcentual en minutos fuera de línea."""
    pct = max(0.0, min(100.0, availability_pct))
    return round((range_seconds / 60) * (1 - pct / 100), 1)


@dataclass
class DeviceSLA:
    """Métricas de disponibilidad y rendimiento de un equipo."""

    id: str
    name: str
    equipment_type: str
    faculty: str
    ip: str
    vendor: str
    availability_pct: float
    downtime_minutes: float
    cpu_avg: Optional[float]
    cpu_max: Optional[float]
    temperature_avg: Optional[float]
    temperature_max: Optional[float]
    incidents: int
    sla_status: str
    monitored: bool = True


@dataclass
class FacultySLA:
    """Resumen agregado de una facultad o zona."""

    faculty: str
    devices: int
    availability_pct: float
    downtime_minutes: float
    incidents: int
    sla_status: str


@dataclass
class SLAReport:
    """Resultado completo de un reporte ejecutivo."""

    period: str
    period_label: str
    start: int
    end: int
    generated_at: int
    global_availability: float
    monitored_devices: int
    total_devices: int
    sla_compliance_pct: float
    total_incidents: int
    devices: list[DeviceSLA] = field(default_factory=list)
    faculties: list[FacultySLA] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def _values_by_device(results: list) -> dict[str, float]:
    values: dict[str, float] = {}
    for result in results or []:
        metric = result.get("metric", {}) if isinstance(result, dict) else {}
        device_id = metric.get("device_id")
        raw = result.get("value") if isinstance(result, dict) else None
        if not device_id or not isinstance(raw, list) or len(raw) < 2:
            continue
        try:
            values[device_id] = float(raw[1])
        except (TypeError, ValueError):
            continue
    return values


class ReportEngine:
    """Calcula el reporte combinando inventario y Prometheus."""

    def __init__(self, equipment_store, prometheus_urls: list[str], client: Optional[httpx.AsyncClient] = None):
        self.equipment_store = equipment_store
        self.prometheus_urls = [url.rstrip("/") for url in (prometheus_urls or []) if url]
        self.client = client

    async def _request(self, client: httpx.AsyncClient, url: str, expression: str) -> list:
        response = await client.get(
            f"{url}/api/v1/query",
            params={"query": expression},
        )
        response.raise_for_status()
        payload = response.json()
        if payload.get("status") != "success":
            raise ValueError("Prometheus no devolvió un resultado válido.")
        return payload.get("data", {}).get("result", [])

    async def _query(self, expression: str) -> list:
        urls = self.prometheus_urls or ["http://127.0.0.1:9090"]
        if self.client is not None:
            for url in urls:
                try:
                    return await self._request(self.client, url, expression)
                except Exception as error:  # noqa: BLE001 - se replica el fallback del panel
                    logger.warning("No se pudo consultar %s: %s", url, error)
            return []
        for url in urls:
            try:
                async with httpx.AsyncClient(timeout=20) as client:
                    return await self._request(client, url, expression)
            except Exception as error:  # noqa: BLE001
                logger.warning("No se pudo consultar %s: %s", url, error)
        return []

    def _inventory(self, faculty: Optional[str]) -> list[dict]:
        devices = self.equipment_store.list_equipment()
        if faculty and faculty not in (".*", "all", ""):
            devices = [
                device
                for device in devices
                if device.get("faculty") == faculty or device.get("subnet_or_vlan") == faculty
            ]
        return devices

    async def _metrics(self, period: Period) -> dict[str, dict[str, float]]:
        rng = period.range_str
        resolution = period.resolution
        expressions = {
            "uptime": f'avg_over_time((oti_device_uptime_centiseconds > 0)[{rng}:{resolution}])',
            "cpu_avg": f'avg_over_time(oti_device_cpu_percent[{rng}])',
            "cpu_max": f'max_over_time(oti_device_cpu_percent[{rng}])',
            "temperature_avg": f'avg_over_time(oti_device_temperature_celsius[{rng}])',
            "temperature_max": f'max_over_time(oti_device_temperature_celsius[{rng}])',
            "incidents": (
                f'count by (device_id) '
                f'(count_over_time(ALERTS{{alertstate="firing"}}[{rng}]) > 0)'
            ),
        }
        results = await asyncio.gather(*(self._query(expression) for expression in expressions.values()))
        return {
            name: _values_by_device(result)
            for name, result in zip(expressions.keys(), results)
        }

    def _device_report(self, item: dict, metrics: dict[str, dict[str, float]], period: Period) -> DeviceSLA:
        device_id = str(item.get("id") or "")
        uptime = metrics["uptime"].get(device_id)
        monitored = uptime is not None
        availability = max(0.0, min(100.0, uptime * 100)) if monitored else 0.0
        return DeviceSLA(
            id=device_id,
            name=str(item.get("name") or ""),
            equipment_type=str(item.get("equipment_type") or ""),
            faculty=str(item.get("faculty") or ""),
            ip=str(item.get("management_ip") or ""),
            vendor=str(item.get("vendor") or ""),
            availability_pct=round(availability, 2),
            downtime_minutes=(
                downtime_minutes(availability, period.range_seconds)
                if monitored
                else round(period.range_seconds / 60, 1)
            ),
            cpu_avg=round(metrics["cpu_avg"][device_id], 1) if device_id in metrics["cpu_avg"] else None,
            cpu_max=round(metrics["cpu_max"][device_id], 1) if device_id in metrics["cpu_max"] else None,
            temperature_avg=(
                round(metrics["temperature_avg"][device_id], 1)
                if device_id in metrics["temperature_avg"]
                else None
            ),
            temperature_max=(
                round(metrics["temperature_max"][device_id], 1)
                if device_id in metrics["temperature_max"]
                else None
            ),
            incidents=int(metrics["incidents"].get(device_id, 0)),
            sla_status=classify_sla(availability) if monitored else "Sin datos",
            monitored=monitored,
        )

    @staticmethod
    def _faculties(devices: list[DeviceSLA]) -> list[FacultySLA]:
        groups: dict[str, list[DeviceSLA]] = {}
        for device in devices:
            groups.setdefault(device.faculty or "Sin facultad", []).append(device)
        summaries: list[FacultySLA] = []
        for faculty, items in sorted(groups.items()):
            monitored = [item for item in items if item.monitored]
            availability = (
                round(sum(item.availability_pct for item in monitored) / len(monitored), 2)
                if monitored
                else 0.0
            )
            summaries.append(
                FacultySLA(
                    faculty=faculty,
                    devices=len(items),
                    availability_pct=availability,
                    downtime_minutes=round(sum(item.downtime_minutes for item in monitored), 1),
                    incidents=sum(item.incidents for item in items),
                    sla_status=classify_sla(availability) if monitored else "Sin datos",
                )
            )
        return summaries

    async def build(
        self,
        period: str = "7d",
        faculty: Optional[str] = None,
        start: Optional[str] = None,
        end: Optional[str] = None,
    ) -> SLAReport:
        window = parse_period(period, start, end)
        inventory = self._inventory(faculty)
        metrics = await self._metrics(window) if inventory else {
            "uptime": {},
            "cpu_avg": {},
            "cpu_max": {},
            "temperature_avg": {},
            "temperature_max": {},
            "incidents": {},
        }
        devices = [self._device_report(item, metrics, window) for item in inventory]
        monitored = [device for device in devices if device.monitored]
        global_availability = (
            round(sum(device.availability_pct for device in monitored) / len(monitored), 2)
            if monitored
            else 0.0
        )
        compliant = sum(1 for device in monitored if device.availability_pct >= SLA_COMPLIANT)
        compliance = round(compliant / len(monitored) * 100, 2) if monitored else 0.0
        return SLAReport(
            period=window.key,
            period_label=window.label,
            start=window.start,
            end=window.end,
            generated_at=int(time.time()),
            global_availability=global_availability,
            monitored_devices=len(monitored),
            total_devices=len(devices),
            sla_compliance_pct=compliance,
            total_incidents=sum(device.incidents for device in devices),
            devices=devices,
            faculties=self._faculties(devices),
        )


async def build_report(
    equipment_store,
    prometheus_urls: list[str],
    period: str = "7d",
    faculty: Optional[str] = None,
    start: Optional[str] = None,
    end: Optional[str] = None,
    client: Optional[httpx.AsyncClient] = None,
) -> SLAReport:
    """Función de conveniencia usada por los endpoints de la API."""
    return await ReportEngine(equipment_store, prometheus_urls, client).build(period, faculty, start, end)


# ---------------------------------------------------------------------------
# Exportaciones
# ---------------------------------------------------------------------------

_HEADER_FILL = "0F766E"
_ALT_FILL = "F1F7F5"
_BORDER_COLOR = "D6E4E0"


def _pct(value: float) -> str:
    return f"{value:.2f}%"


def _generated(report: SLAReport) -> str:
    return datetime.fromtimestamp(report.generated_at).strftime("%d/%m/%Y %H:%M")


def _period_dates(report: SLAReport) -> str:
    return (
        f"{datetime.fromtimestamp(report.start).strftime('%d/%m/%Y')} – "
        f"{datetime.fromtimestamp(report.end).strftime('%d/%m/%Y')}"
    )


def build_excel(report: SLAReport) -> bytes:
    """Genera un libro XLSX con resumen, detalle e incidentes."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

    thin = Side(style="thin", color=_BORDER_COLOR)
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    header_fill = PatternFill("solid", fgColor=_HEADER_FILL)
    header_font = Font(color="FFFFFF", bold=True, size=10)
    alt_fill = PatternFill("solid", fgColor=_ALT_FILL)
    title_font = Font(size=16, bold=True, color="123D37")
    subtitle_font = Font(size=9, color="5C737A")

    def style_header(sheet, row: int, columns: int):
        for column in range(1, columns + 1):
            cell = sheet.cell(row=row, column=column)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            cell.border = border
        sheet.row_dimensions[row].height = 26

    def style_body(sheet, first_row: int, last_row: int, columns: int, pct_columns: tuple[int, ...] = ()):
        for row in range(first_row, last_row + 1):
            for column in range(1, columns + 1):
                cell = sheet.cell(row=row, column=column)
                cell.border = border
                cell.alignment = Alignment(vertical="center")
                if (row - first_row) % 2 == 1:
                    cell.fill = alt_fill
                if column in pct_columns:
                    cell.number_format = "0.00%"
                elif column in (3,):
                    cell.number_format = "#,##0.0"
                elif column in (2, 5):
                    cell.number_format = "0"

    workbook = Workbook()

    # --- Resumen ejecutivo -------------------------------------------------
    summary = workbook.active
    summary.title = "Resumen Ejecutivo"
    summary.merge_cells("A1:F1")
    summary["A1"] = "OTI · Universidad Nacional de San Martín"
    summary["A1"].font = title_font
    summary.merge_cells("A2:F2")
    summary["A2"] = "Reporte Ejecutivo de Disponibilidad y SLA"
    summary["A2"].font = Font(size=12, bold=True, color="0F766E")
    summary.merge_cells("A3:F3")
    summary["A3"] = f"Período: {report.period_label} ({_period_dates(report)}) · Generado: {_generated(report)}"
    summary["A3"].font = subtitle_font

    kpis = [
        ("Disponibilidad global", report.global_availability / 100),
        ("Equipos monitoreados", report.monitored_devices),
        ("Cumplimiento SLA", report.sla_compliance_pct / 100),
        ("Incidentes", report.total_incidents),
    ]
    for index, (label, value) in enumerate(kpis, start=1):
        label_cell = summary.cell(row=5, column=index, value=label)
        label_cell.font = Font(size=9, color="5C737A", bold=True)
        label_cell.alignment = Alignment(horizontal="center")
        value_cell = summary.cell(row=6, column=index, value=value)
        value_cell.font = Font(size=15, bold=True, color="0F766E")
        value_cell.alignment = Alignment(horizontal="center")
        if index in (1, 3):
            value_cell.number_format = "0.00%"

    summary.append([])
    summary.append([])
    header_row = 8
    headers = ["Facultad / Zona", "Equipos", "Disponibilidad", "Tiempo caído (min)", "Incidentes", "Estado SLA"]
    for index, header in enumerate(headers, start=1):
        summary.cell(row=header_row, column=index, value=header)
    style_header(summary, header_row, len(headers))
    first_data = header_row + 1
    for faculty in report.faculties:
        summary.append(
            [
                faculty.faculty or "Sin facultad",
                faculty.devices,
                faculty.availability_pct / 100,
                faculty.downtime_minutes,
                faculty.incidents,
                faculty.sla_status,
            ]
        )
    last_data = summary.max_row
    if last_data >= first_data:
        style_body(summary, first_data, last_data, len(headers), pct_columns=(3,))
    else:
        summary.cell(row=first_data, column=1, value="Sin datos para el período seleccionado.")
    for column, width in zip("ABCDEF", (32, 11, 16, 20, 13, 18)):
        summary.column_dimensions[column].width = width
    summary.freeze_panes = "A9"

    # --- Detalle SLA -------------------------------------------------------
    detail = workbook.create_sheet("Detalle SLA")
    detail.merge_cells("A1:K1")
    detail["A1"] = "Detalle de disponibilidad por equipo"
    detail["A1"].font = title_font
    detail.merge_cells("A2:K2")
    detail["A2"] = f"{report.period_label} · {_period_dates(report)}"
    detail["A2"].font = subtitle_font
    detail_headers = [
        "Equipo", "Tipo", "IP de gestión", "Facultad / Zona", "Marca",
        "Disponibilidad", "Tiempo caído (min)", "CPU prom. (%)", "CPU máx. (%)",
        "Temp. prom. (°C)", "Temp. máx. (°C)", "Incidentes", "Estado SLA",
    ]
    for index, header in enumerate(detail_headers, start=1):
        detail.cell(row=4, column=index, value=header)
    style_header(detail, 4, len(detail_headers))
    for device in sorted(report.devices, key=lambda item: item.availability_pct):
        detail.append(
            [
                device.name,
                "AP" if device.equipment_type == "Access Point" else device.equipment_type,
                device.ip,
                device.faculty or "Sin facultad",
                device.vendor,
                device.availability_pct / 100,
                device.downtime_minutes,
                device.cpu_avg,
                device.cpu_max,
                device.temperature_avg,
                device.temperature_max,
                device.incidents,
                device.sla_status,
            ]
        )
    if detail.max_row >= 5:
        style_body(detail, 5, detail.max_row, len(detail_headers), pct_columns=(6,))
    for column, width in zip("ABCDEFGHIJKLM", (28, 13, 16, 24, 14, 15, 18, 14, 13, 15, 15, 12, 16)):
        detail.column_dimensions[column].width = width
    detail.freeze_panes = "A5"

    # --- Incidentes --------------------------------------------------------
    incidents = workbook.create_sheet("Incidentes")
    incidents.merge_cells("A1:F1")
    incidents["A1"] = "Historial de incidentes e indisponibilidad"
    incidents["A1"].font = title_font
    incidents.merge_cells("A2:F2")
    incidents["A2"] = f"Período: {report.period_label} · Ordenado por tiempo caído"
    incidents["A2"].font = subtitle_font
    incident_headers = ["Equipo", "Facultad / Zona", "Incidentes", "Tiempo caído (min)", "Disponibilidad", "Estado SLA"]
    for index, header in enumerate(incident_headers, start=1):
        incidents.cell(row=4, column=index, value=header)
    style_header(incidents, 4, len(incident_headers))
    affected = [
        device
        for device in report.devices
        if device.incidents > 0 or device.downtime_minutes > 0
    ]
    for device in sorted(affected, key=lambda item: item.downtime_minutes, reverse=True):
        incidents.append(
            [
                device.name,
                device.faculty or "Sin facultad",
                device.incidents,
                device.downtime_minutes,
                device.availability_pct / 100,
                device.sla_status,
            ]
        )
    if incidents.max_row >= 5:
        style_body(incidents, 5, incidents.max_row, len(incident_headers), pct_columns=(5,))
    else:
        incidents.cell(row=5, column=1, value="Sin incidentes registrados en el período.")
    for column, width in zip("ABCDEF", (32, 26, 13, 21, 16, 18)):
        incidents.column_dimensions[column].width = width
    incidents.freeze_panes = "A5"

    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def build_pdf(report: SLAReport) -> bytes:
    """Genera el reporte institucional en PDF con las tablas principales."""
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    buffer = io.BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=15 * mm,
        rightMargin=15 * mm,
        topMargin=15 * mm,
        bottomMargin=18 * mm,
        title="Reporte Ejecutivo de Disponibilidad y SLA",
        author="OTI · Universidad Nacional de San Martín",
    )
    base = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "ReportTitle", parent=base["Title"], fontName="Helvetica-Bold",
        fontSize=17, leading=21, textColor=colors.HexColor("#123D37"), spaceAfter=4,
    )
    subtitle_style = ParagraphStyle(
        "ReportSubtitle", parent=base["Normal"], fontName="Helvetica",
        fontSize=9, leading=12, textColor=colors.HexColor("#5C737A"), alignment=TA_CENTER,
    )
    section_style = ParagraphStyle(
        "Section", parent=base["Heading2"], fontName="Helvetica-Bold",
        fontSize=11, leading=14, textColor=colors.HexColor("#0F766E"), spaceBefore=12, spaceAfter=6,
    )
    body_style = ParagraphStyle(
        "Body", parent=base["Normal"], fontName="Helvetica", fontSize=8.5, leading=11,
        textColor=colors.HexColor("#334E56"),
    )

    teal = colors.HexColor("#0F766E")
    pale = colors.HexColor("#F1F7F5")
    border = colors.HexColor("#D6E4E0")

    def table(data, widths, *, header=True, align="LEFT"):
        result = Table(data, colWidths=widths, repeatRows=1 if header else 0)
        commands = [
            ("GRID", (0, 0), (-1, -1), 0.4, border),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("FONTSIZE", (0, 0), (-1, -1), 7.4),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ("LEFTPADDING", (0, 0), (-1, -1), 5),
            ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ]
        if header:
            commands += [
                ("BACKGROUND", (0, 0), (-1, 0), teal),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("ALIGN", (0, 0), (-1, 0), "CENTER"),
            ]
            for row in range(2, len(data), 2):
                commands.append(("BACKGROUND", (0, row), (-1, row), pale))
        else:
            commands += [
                ("FONTNAME", (0, 0), (-1, -1), "Helvetica-Bold"),
                ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                ("BACKGROUND", (0, 0), (-1, -1), pale),
            ]
        if align == "CENTER":
            commands.append(("ALIGN", (1, 0), (-1, -1), "CENTER"))
        result.setStyle(TableStyle(commands))
        return result

    story: list = [
        Paragraph("OTI · Universidad Nacional de San Martín", title_style),
        Paragraph("Reporte Ejecutivo de Disponibilidad y SLA", ParagraphStyle(
            "SubtitleStrong", parent=subtitle_style, fontName="Helvetica-Bold",
            fontSize=11, textColor=colors.HexColor("#334E56"),
        )),
        Spacer(1, 4),
        Paragraph(
            f"Período analizado: {escape(report.period_label)} · "
            f"{_period_dates(report)}<br/>Generado: {_generated(report)}",
            subtitle_style,
        ),
        Spacer(1, 10),
        table(
            [
                ["Disponibilidad global", "Equipos monitoreados", "Cumplimiento SLA", "Incidentes"],
                [
                    _pct(report.global_availability),
                    str(report.monitored_devices),
                    _pct(report.sla_compliance_pct),
                    str(report.total_incidents),
                ],
            ],
            [45 * mm, 45 * mm, 45 * mm, 45 * mm],
            header=False,
        ),
        Paragraph("Resumen por Facultad / Zona", section_style),
    ]

    if report.faculties:
        rows = [["Facultad / Zona", "Equipos", "Disponibilidad", "Tiempo caído (min)", "Incidentes", "Estado SLA"]]
        for faculty in report.faculties:
            rows.append([
                Paragraph(escape(faculty.faculty or "Sin facultad"), body_style),
                str(faculty.devices),
                _pct(faculty.availability_pct),
                f"{faculty.downtime_minutes:.1f}",
                str(faculty.incidents),
                escape(faculty.sla_status),
            ])
        story.append(table(rows, [52 * mm, 16 * mm, 27 * mm, 33 * mm, 22 * mm, 30 * mm], align="CENTER"))
    else:
        story.append(Paragraph("Sin datos para el período seleccionado.", body_style))

    story.append(Paragraph("Equipos con mayor tiempo de indisponibilidad", section_style))
    affected = sorted(report.devices, key=lambda item: item.downtime_minutes, reverse=True)[:12]
    if affected:
        rows = [["Equipo", "Facultad / Zona", "Disponibilidad", "Tiempo caído (min)", "Incidentes", "Estado SLA"]]
        for device in affected:
            rows.append([
                Paragraph(escape(device.name or device.ip or device.id), body_style),
                Paragraph(escape(device.faculty or "Sin facultad"), body_style),
                _pct(device.availability_pct),
                f"{device.downtime_minutes:.1f}",
                str(device.incidents),
                escape(device.sla_status),
            ])
        story.append(table(rows, [46 * mm, 42 * mm, 26 * mm, 32 * mm, 20 * mm, 28 * mm], align="CENTER"))
    else:
        story.append(Paragraph("No hay equipos registrados para el período seleccionado.", body_style))

    story.append(Spacer(1, 10))
    story.append(Paragraph(
        "El porcentaje de disponibilidad se calcula a partir de las muestras de "
        "oti_device_uptime_centiseconds. Los equipos sin muestras se reportan como "
        "«Sin datos» y se excluyen de la disponibilidad global.",
        ParagraphStyle("Note", parent=body_style, fontSize=7, textColor=colors.HexColor("#64748b")),
    ))

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setStrokeColor(border)
        canvas.setLineWidth(0.4)
        canvas.line(15 * mm, 14 * mm, A4[0] - 15 * mm, 14 * mm)
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(colors.HexColor("#64748b"))
        canvas.drawString(15 * mm, 9 * mm, "OTI · Universidad Nacional de San Martín")
        canvas.drawRightString(A4[0] - 15 * mm, 9 * mm, f"Página {doc.page}")
        canvas.restoreState()

    document.build(story, onFirstPage=footer, onLaterPages=footer)
    return buffer.getvalue()
