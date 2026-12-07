"""Persistent equipment inventory and authenticated management-plane probes."""
from __future__ import annotations

from contextlib import contextmanager
from ipaddress import ip_address
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import time
from typing import Literal
from uuid import uuid4

import httpx
from cryptography.fernet import Fernet, InvalidToken
from pydantic import BaseModel, Field, SecretStr, field_validator, model_validator
from typing import Optional


DEFAULT_GNMI_PATHS = (
    "openconfig:/system/state",
    "openconfig:/system/memory/state",
    "openconfig:/components/component/cpu/utilization/state",
    "openconfig:/interfaces/interface/state",
)


def _parse_gnmi_subscription(raw_path: str) -> tuple[str, str]:
    value = raw_path.strip()
    if ":" in value and not value.startswith("/"):
        origin, path = value.split(":", 1)
        return origin.strip(), path.strip()
    return "openconfig", value


def _subscription_name(path: str, index: int) -> str:
    parts = [part for part in path.strip("/").split("/") if part and not part.startswith("[")]
    slug = "_".join(parts[-2:] if len(parts) >= 2 else parts)
    cleaned = "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in slug).strip("_")
    return cleaned or f"subscription_{index}"


class EquipmentInput(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    equipment_type: Literal["Switch", "Access Point"]
    role: Literal["Core", "Distribución", "Acceso", "AP"]
    vendor: str = Field(min_length=1, max_length=80)
    model: str = Field(default="", max_length=100)
    faculty: str = Field(min_length=1, max_length=120)
    management_ip: str = Field(min_length=2, max_length=45)
    subnet_or_vlan: str = Field(min_length=1, max_length=80)
    monitoring_port: int = Field(default=57400, ge=1, le=65535)
    protocol: Literal["gNMI", "SNMPv2c", "SNMPv3", "RESTCONF API"] = "gNMI"
    gnmi_tls_skip_verify: bool = False
    gnmi_sample_interval: int = Field(default=10, ge=5, le=300)
    gnmi_paths: list[str] = Field(default_factory=lambda: list(DEFAULT_GNMI_PATHS), max_length=20)
    cpu_oid: str | None = Field(default=None, max_length=100)
    temperature_oid: str | None = Field(default=None, max_length=100)
    username: str = Field(default="", max_length=128)
    password: SecretStr | None = Field(default=None, repr=False)
    community: SecretStr | None = Field(default=None, repr=False)
    auth_password: SecretStr | None = Field(default=None, repr=False)
    privacy_password: SecretStr | None = Field(default=None, repr=False)
    controller_id: str | None = Field(default=None, max_length=36)

    @field_validator("name", "vendor", "model", "faculty", "username")
    @classmethod
    def clean_text(cls, value: str) -> str:
        value = value.strip()
        if any(ord(char) < 32 or ord(char) == 127 for char in value):
            raise ValueError("No se permiten caracteres de control.")
        return value

    @field_validator("management_ip")
    @classmethod
    def valid_ip(cls, value: str) -> str:
        return str(ip_address(value.strip()))

    @field_validator("subnet_or_vlan")
    @classmethod
    def valid_vlan_or_subnet(cls, value: str) -> str:
        value = value.strip()
        if not value or any(ord(char) < 32 or ord(char) == 127 for char in value):
            raise ValueError("Indica una VLAN o subred válida.")
        return value

    @field_validator("cpu_oid", "temperature_oid")
    @classmethod
    def valid_optional_oid(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        value = value.strip().lstrip(".")
        if not all(part.isdigit() for part in value.split(".")) or not value:
            raise ValueError("El OID debe contener únicamente números separados por puntos.")
        return value

    @field_validator("gnmi_paths")
    @classmethod
    def valid_gnmi_paths(cls, values: list[str]) -> list[str]:
        cleaned: list[str] = []
        for raw in values:
            item = raw.strip()
            if not item:
                continue
            if len(item) > 240 or any(ord(char) < 32 or ord(char) == 127 or char.isspace() for char in item):
                raise ValueError("Cada ruta gNMI debe ser una ruta YANG/OpenConfig válida sin espacios.")
            origin, path = _parse_gnmi_subscription(item)
            if not origin or not path.startswith("/"):
                raise ValueError("Cada ruta gNMI debe tener el formato '/ruta' u 'origen:/ruta'.")
            cleaned.append(f"{origin}:{path}")
        return cleaned

    @model_validator(mode="after")
    def valid_credentials(self):
        if self.equipment_type == "Access Point" and self.role != "AP":
            raise ValueError("Un Access Point debe tener el rol AP.")
        if self.equipment_type == "Switch" and self.role == "AP":
            raise ValueError("Un switch no puede tener el rol AP.")
        if self.equipment_type == "Access Point" and self.controller_id and (
            self.protocol != "RESTCONF API"
        ):
            raise ValueError("Los AP administrados deben usar el controlador RESTCONF.")
        if self.protocol == "gNMI" and not self.gnmi_paths:
            self.gnmi_paths = list(DEFAULT_GNMI_PATHS)
        return self

    def secret_values(self) -> dict[str, str]:
        values = {}
        for key in ("password", "community", "auth_password", "privacy_password"):
            secret = getattr(self, key)
            if secret is not None:
                values[key] = secret.get_secret_value()
        return values


class ControllerInput(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    management_ip: str = Field(min_length=2, max_length=45)
    port: int = Field(default=443, ge=1, le=65535)
    username: str = Field(min_length=1, max_length=128)
    password: SecretStr | None = Field(default=None, repr=False)
    access_point_path: str = Field(
        default="/restconf/data/Cisco-IOS-XE-wireless-access-point-oper:access-point-oper-data",
        min_length=1,
        max_length=300,
    )

    @field_validator("management_ip")
    @classmethod
    def valid_ip(cls, value: str) -> str:
        return str(ip_address(value.strip()))

    @field_validator("name", "username", "access_point_path")
    @classmethod
    def valid_text(cls, value: str) -> str:
        value = value.strip()
        if any(ord(char) < 32 or ord(char) == 127 for char in value):
            raise ValueError("No se permiten caracteres de control.")
        return value

    @field_validator("access_point_path")
    @classmethod
    def valid_access_point_path(cls, value: str) -> str:
        value = value.strip()
        if any(ord(char) < 32 or ord(char) == 127 for char in value):
            raise ValueError("No se permiten caracteres de control.")
        if value.startswith("//") or not value.startswith("/restconf/data/") or ".." in value.split("/"):
            raise ValueError("La ruta RESTCONF no es válida.")
        return value


class FacultyInput(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    description: str = Field(default="", max_length=500)

    @field_validator("name", "description")
    @classmethod
    def clean_text(cls, value: str) -> str:
        value = value.strip()
        if any(ord(char) < 32 or ord(char) == 127 for char in value):
            raise ValueError("No se permiten caracteres de control.")
        return value


class ZoneInput(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    faculty_id: str = Field(min_length=1, max_length=36)
    description: str = Field(default="", max_length=500)
    building: str = Field(default="", max_length=120)
    floor: str = Field(default="", max_length=50)

    @field_validator("name", "description", "building", "floor")
    @classmethod
    def clean_text(cls, value: str) -> str:
        value = value.strip()
        if any(ord(char) < 32 or ord(char) == 127 for char in value):
            raise ValueError("No se permiten caracteres de control.")
        return value

    @field_validator("faculty_id")
    @classmethod
    def valid_faculty_id(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Selecciona una facultad.")
        return value


class Faculty(BaseModel):
    id: str
    name: str
    description: str
    created_at: float
    updated_at: float
    zones_count: int = 0
    equipment_count: int = 0


class Zone(BaseModel):
    id: str
    name: str
    faculty_id: str
    faculty_name: str
    description: str
    building: str
    floor: str
    created_at: float
    updated_at: float
    equipment_count: int = 0


class EquipmentStore:
    def __init__(self, data_dir: Path):
        self.data_dir = data_dir
        self.path = data_dir / "oti.sqlite3"
        self.cipher: Fernet | None = None

    @contextmanager
    def db(self):
        con = sqlite3.connect(self.path, timeout=10)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys=ON")
        try:
            yield con
            con.commit()
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()

    def initialize(self):
        (self.data_dir / "telegraf.d").mkdir(parents=True, exist_ok=True)
        with self.db() as con:
            con.executescript(
                """
                CREATE TABLE IF NOT EXISTS equipment(
                  id TEXT PRIMARY KEY, name TEXT NOT NULL, equipment_type TEXT NOT NULL,
                  role TEXT NOT NULL, vendor TEXT NOT NULL, model TEXT NOT NULL,
                  faculty TEXT NOT NULL, management_ip TEXT NOT NULL,
                  subnet_or_vlan TEXT NOT NULL, monitoring_port INTEGER NOT NULL,
                  protocol TEXT NOT NULL, cpu_oid TEXT, temperature_oid TEXT,
                  gnmi_tls_skip_verify INTEGER NOT NULL DEFAULT 0,
                  gnmi_sample_interval INTEGER NOT NULL DEFAULT 10,
                  gnmi_paths TEXT NOT NULL DEFAULT '[]',
                  username TEXT NOT NULL DEFAULT '',
                  controller_id TEXT, secret_cipher TEXT NOT NULL DEFAULT '',
                  last_probe REAL, last_probe_status TEXT NOT NULL DEFAULT 'unknown',
                  controller_state TEXT NOT NULL DEFAULT '', connected_clients INTEGER,
                  created_at REAL NOT NULL, updated_at REAL NOT NULL,
                  UNIQUE(management_ip, monitoring_port)
                );
                CREATE TABLE IF NOT EXISTS wireless_controllers(
                  id TEXT PRIMARY KEY, name TEXT NOT NULL, management_ip TEXT NOT NULL UNIQUE,
                  port INTEGER NOT NULL, username TEXT NOT NULL, access_point_path TEXT NOT NULL,
                  secret_cipher TEXT NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS faculties(
                  id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE, description TEXT NOT NULL DEFAULT '',
                  created_at REAL NOT NULL, updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS zones(
                  id TEXT PRIMARY KEY, name TEXT NOT NULL, faculty_id TEXT NOT NULL,
                  description TEXT NOT NULL DEFAULT '', building TEXT NOT NULL DEFAULT '',
                  floor TEXT NOT NULL DEFAULT '', created_at REAL NOT NULL, updated_at REAL NOT NULL,
                  FOREIGN KEY(faculty_id) REFERENCES faculties(id) ON DELETE CASCADE
                );
                """
            )
            columns = {row["name"] for row in con.execute("PRAGMA table_info(equipment)")}
            if "controller_state" not in columns:
                con.execute("ALTER TABLE equipment ADD COLUMN controller_state TEXT NOT NULL DEFAULT ''")
            if "connected_clients" not in columns:
                con.execute("ALTER TABLE equipment ADD COLUMN connected_clients INTEGER")
            if "cpu_oid" not in columns:
                con.execute("ALTER TABLE equipment ADD COLUMN cpu_oid TEXT")
            if "temperature_oid" not in columns:
                con.execute("ALTER TABLE equipment ADD COLUMN temperature_oid TEXT")
            if "gnmi_tls_skip_verify" not in columns:
                con.execute("ALTER TABLE equipment ADD COLUMN gnmi_tls_skip_verify INTEGER NOT NULL DEFAULT 0")
            if "gnmi_sample_interval" not in columns:
                con.execute("ALTER TABLE equipment ADD COLUMN gnmi_sample_interval INTEGER NOT NULL DEFAULT 10")
            if "gnmi_paths" not in columns:
                con.execute("ALTER TABLE equipment ADD COLUMN gnmi_paths TEXT NOT NULL DEFAULT '[]'")
        keyfile = self.data_dir / "equipment.key"
        if not keyfile.exists():
            try:
                fd = os.open(keyfile, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "wb") as stream:
                    stream.write(Fernet.generate_key())
            except FileExistsError:
                pass
        self.cipher = Fernet(keyfile.read_bytes())
        if os.name != "nt":
            keyfile.chmod(0o600)
        self.regenerate_telegraf()

    def _encrypt(self, values: dict[str, str]) -> str:
        if not self.cipher:
            raise RuntimeError("El almacén de credenciales no está inicializado.")
        return self.cipher.encrypt(json.dumps(values).encode()).decode() if values else ""

    def _decrypt(self, ciphertext: str) -> dict[str, str]:
        if not ciphertext:
            return {}
        if not self.cipher:
            raise RuntimeError("El almacén de credenciales no está inicializado.")
        try:
            return json.loads(self.cipher.decrypt(ciphertext.encode()))
        except (InvalidToken, ValueError, UnicodeError) as error:
            raise RuntimeError("No se pudo descifrar una credencial; restaura equipment.key.") from error

    @staticmethod
    def _decode_gnmi_fields(item: dict) -> dict:
        item["gnmi_tls_skip_verify"] = bool(item.get("gnmi_tls_skip_verify", 0))
        item["gnmi_sample_interval"] = int(item.get("gnmi_sample_interval") or 10)
        raw_paths = item.get("gnmi_paths")
        if isinstance(raw_paths, str):
            try:
                parsed = json.loads(raw_paths) if raw_paths.strip() else []
            except ValueError:
                parsed = []
            item["gnmi_paths"] = parsed if isinstance(parsed, list) and parsed else list(DEFAULT_GNMI_PATHS)
        elif not raw_paths:
            item["gnmi_paths"] = list(DEFAULT_GNMI_PATHS)
        return item

    @staticmethod
    def public_equipment(row: sqlite3.Row) -> dict:
        item = EquipmentStore._decode_gnmi_fields(dict(row))
        item.pop("secret_cipher", None)
        item.pop("username", None)
        item["credentials_set"] = bool(row["secret_cipher"])
        return item

    @staticmethod
    def public_controller(row: sqlite3.Row) -> dict:
        item = dict(row)
        item.pop("secret_cipher", None)
        item.pop("username", None)
        item["credentials_set"] = True
        return item

    def list_equipment(self, equipment_type: str | None = None) -> list[dict]:
        with self.db() as con:
            if equipment_type:
                rows = con.execute(
                    "SELECT * FROM equipment WHERE equipment_type=? ORDER BY name",
                    (equipment_type,),
                ).fetchall()
            else:
                rows = con.execute("SELECT * FROM equipment ORDER BY name").fetchall()
        return [self.public_equipment(row) for row in rows]

    def get_equipment(self, ident: str) -> dict | None:
        with self.db() as con:
            row = con.execute("SELECT * FROM equipment WHERE id=?", (ident,)).fetchone()
        return self._decode_gnmi_fields(dict(row)) if row else None

    def save_equipment(self, body: EquipmentInput, ident: str | None = None, regenerate: bool = True) -> dict:
        now = time.time()
        if body.controller_id and not self.get_controller(body.controller_id):
            raise ValueError("El controlador seleccionado no existe.")
        supplied = {key: value for key, value in body.secret_values().items() if value}
        existing = self.get_equipment(ident) if ident else None
        if ident and not existing:
            return None
        secrets = self._decrypt(existing["secret_cipher"]) if existing else {}
        secrets.update(supplied)
        if body.protocol == "SNMPv2c" and not secrets.get("community"):
            raise ValueError("Indica la comunidad SNMPv2c.")
        if body.protocol == "SNMPv3" and (
            not body.username or not secrets.get("auth_password") or not secrets.get("privacy_password")
        ):
            raise ValueError("SNMPv3 requiere usuario y contraseñas de autenticación y privacidad.")
        if body.protocol in ("gNMI", "RESTCONF API") and not body.controller_id and (
            not body.username or not secrets.get("password")
        ):
            raise ValueError("Indica el usuario y la contraseña de acceso.")
        cipher = self._encrypt(secrets)
        fields = (
            body.name, body.equipment_type, body.role, body.vendor, body.model,
            body.faculty, body.management_ip, body.subnet_or_vlan, body.monitoring_port,
            body.protocol, body.cpu_oid, body.temperature_oid,
            int(body.gnmi_tls_skip_verify), body.gnmi_sample_interval,
            json.dumps(body.gnmi_paths, ensure_ascii=True),
            body.username, body.controller_id, cipher, now,
        )
        with self.db() as con:
            if ident:
                changed = con.execute(
                    """UPDATE equipment SET name=?,equipment_type=?,role=?,vendor=?,model=?,
                    faculty=?,management_ip=?,subnet_or_vlan=?,monitoring_port=?,protocol=?,
                    cpu_oid=?,temperature_oid=?,gnmi_tls_skip_verify=?,gnmi_sample_interval=?,
                    gnmi_paths=?,username=?,controller_id=?,secret_cipher=?,updated_at=? WHERE id=?""",
                    (*fields, ident),
                ).rowcount
                if not changed:
                    return None
                device_id = ident
            else:
                device_id = str(uuid4())
                con.execute(
                    """INSERT INTO equipment(id,name,equipment_type,role,vendor,model,faculty,
                    management_ip,subnet_or_vlan,monitoring_port,protocol,cpu_oid,temperature_oid,
                    gnmi_tls_skip_verify,gnmi_sample_interval,gnmi_paths,
                    username,controller_id,secret_cipher,created_at,updated_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (device_id, *fields[:-1], now, now),
                )
            row = con.execute("SELECT * FROM equipment WHERE id=?", (device_id,)).fetchone()
        result = self.public_equipment(row)
        if regenerate:
            self.regenerate_telegraf()
        return result

    def delete_equipment(self, ident: str) -> bool:
        with self.db() as con:
            deleted = con.execute("DELETE FROM equipment WHERE id=?", (ident,)).rowcount > 0
        if deleted:
            self.regenerate_telegraf()
        return deleted

    def credentials(self, ident: str) -> dict[str, str]:
        with self.db() as con:
            row = con.execute("SELECT secret_cipher FROM equipment WHERE id=?", (ident,)).fetchone()
        if not row:
            raise KeyError(ident)
        return self._decrypt(row["secret_cipher"])

    def record_probe(self, ident: str, ok: bool):
        with self.db() as con:
            con.execute(
                "UPDATE equipment SET last_probe=?,last_probe_status=?,updated_at=? WHERE id=?",
                (time.time(), "available" if ok else "unavailable", time.time(), ident),
            )

    def save_controller(self, body: ControllerInput, ident: str | None = None) -> dict:
        old = None
        if ident:
            with self.db() as con:
                old = con.execute(
                    "SELECT * FROM wireless_controllers WHERE id=?", (ident,)
                ).fetchone()
            if not old:
                return None
        password = body.password.get_secret_value() if body.password else None
        if password is None and old:
            secret_cipher = old["secret_cipher"]
        elif password:
            secret_cipher = self._encrypt({"password": password})
        else:
            raise ValueError("Indica la contraseña del controlador.")
        now = time.time()
        with self.db() as con:
            if ident:
                con.execute(
                    """UPDATE wireless_controllers SET name=?,management_ip=?,port=?,username=?,
                    access_point_path=?,secret_cipher=?,updated_at=? WHERE id=?""",
                    (body.name, body.management_ip, body.port, body.username,
                     body.access_point_path, secret_cipher, now, ident),
                )
                controller_id = ident
            else:
                controller_id = str(uuid4())
                con.execute(
                    """INSERT INTO wireless_controllers(id,name,management_ip,port,username,
                    access_point_path,secret_cipher,created_at,updated_at)
                    VALUES(?,?,?,?,?,?,?,?,?)""",
                    (controller_id, body.name, body.management_ip, body.port, body.username,
                     body.access_point_path, secret_cipher, now, now),
                )
            row = con.execute(
                "SELECT * FROM wireless_controllers WHERE id=?", (controller_id,)
            ).fetchone()
        return self.public_controller(row)

    def list_controllers(self) -> list[dict]:
        with self.db() as con:
            rows = con.execute("SELECT * FROM wireless_controllers ORDER BY name").fetchall()
        return [self.public_controller(row) for row in rows]

    def get_controller(self, ident: str) -> dict | None:
        with self.db() as con:
            row = con.execute("SELECT * FROM wireless_controllers WHERE id=?", (ident,)).fetchone()
        return dict(row) if row else None

    def controller_credentials(self, ident: str) -> dict[str, str]:
        with self.db() as con:
            row = con.execute(
                "SELECT secret_cipher FROM wireless_controllers WHERE id=?", (ident,)
            ).fetchone()
        if not row:
            raise KeyError(ident)
        return self._decrypt(row["secret_cipher"])

    async def probe(self, equipment: dict, credentials: dict[str, str], http: httpx.AsyncClient):
        protocol = equipment["protocol"]
        if protocol == "RESTCONF API":
            url = f"https://{equipment['management_ip']}:{equipment['monitoring_port']}/restconf/data"
            try:
                response = await http.get(
                    url,
                    auth=(equipment["username"], credentials["password"]),
                    headers={"Accept": "application/yang-data+json, application/json"},
                    timeout=6,
                )
                if response.status_code in (401, 403):
                    return False, "El equipo rechazó las credenciales RESTCONF."
                if response.is_success:
                    return True, "Conexión RESTCONF autenticada."
                return False, f"RESTCONF respondió HTTP {response.status_code}."
            except httpx.HTTPError:
                return False, "No se pudo establecer una conexión HTTPS RESTCONF verificada."
        if protocol in ("SNMPv2c", "SNMPv3"):
            return await self._snmp_probe(equipment, credentials)
        if protocol == "gNMI":
            return await self._gnmi_probe(equipment, credentials)
        return False, "Protocolo de monitoreo no reconocido."

    @staticmethod
    async def _snmp_probe(equipment: dict, credentials: dict[str, str]):
        try:
            from pysnmp.hlapi.v3arch.asyncio import (
                CommunityData, ContextData, ObjectIdentity, ObjectType, SnmpEngine,
                UdpTransportTarget, UsmUserData, get_cmd, usmAesCfb128Protocol,
                usmHMACSHAAuthProtocol,
            )
            target = await UdpTransportTarget.create(
                (equipment["management_ip"], equipment["monitoring_port"]), timeout=3, retries=0
            )
            if equipment["protocol"] == "SNMPv2c":
                auth = CommunityData(credentials["community"], mpModel=1)
            else:
                auth = UsmUserData(
                    equipment["username"], credentials["auth_password"], credentials["privacy_password"],
                    authProtocol=usmHMACSHAAuthProtocol, privProtocol=usmAesCfb128Protocol,
                )
            result = await get_cmd(
                SnmpEngine(), auth, target, ContextData(),
                ObjectType(ObjectIdentity("1.3.6.1.2.1.1.3.0")),
            )
            indication, status, _, values = result
            if indication or status or not values:
                return False, "No se obtuvo una respuesta SNMP autenticada."
            return True, "Respuesta SNMP autenticada (sysUpTime)."
        except ImportError as error:
            raise RuntimeError("Falta la dependencia pysnmp para comprobar SNMP.") from error
        except (OSError, ValueError, TimeoutError):
            return False, "No se pudo autenticar la consulta SNMP."

    @staticmethod
    async def _gnmi_probe(equipment: dict, credentials: dict[str, str]):
        import asyncio
        skip_verify = bool(equipment.get("gnmi_tls_skip_verify"))

        def capabilities():
            from pygnmi.client import gNMIclient
            target = (equipment["management_ip"], equipment["monitoring_port"])
            with gNMIclient(
                target=target,
                username=equipment["username"],
                password=credentials["password"],
                insecure=False,
                skip_verify=skip_verify,
                gnmi_timeout=5,
            ) as client:
                return client.capabilities()

        try:
            result = await asyncio.to_thread(capabilities)
            if not result:
                return False, "El servidor gNMI no devolvió capabilities."
            if skip_verify:
                return True, "Conexión gNMI autenticada (TLS sin verificación de certificado)."
            return True, "Conexión gNMI autenticada y TLS verificado."
        except ImportError as error:
            raise RuntimeError("Falta la dependencia pygnmi para comprobar gNMI.") from error
        except Exception:
            return False, "No se pudo autenticar la conexión gNMI o verificar su TLS."

    async def sync_controller(self, ident: str, http: httpx.AsyncClient, regenerate: bool = True):
        controller = self.get_controller(ident)
        if not controller:
            raise KeyError(ident)
        secret = self.controller_credentials(ident)
        url = f"https://{controller['management_ip']}:{controller['port']}{controller['access_point_path']}"
        try:
            response = await http.get(
                url,
                auth=(controller["username"], secret["password"]),
                headers={"Accept": "application/yang-data+json, application/json"},
                timeout=10,
            )
            response.raise_for_status()
            records = self._ap_records(response.json())
        except httpx.HTTPStatusError as error:
            raise ValueError(f"El controlador respondió HTTP {error.response.status_code}.") from error
        except (httpx.HTTPError, ValueError) as error:
            raise ValueError("No se pudo consultar o interpretar la respuesta RESTCONF del controlador.") from error
        imported = []
        for row in records:
            name = self._record_value(row, "ap-name", "name", "hostname")
            address = self._record_value(row, "ap-ip", "ip-address", "management-ip")
            model = self._record_value(row, "ap-model", "model", "product-id")
            state = self._record_value(row, "ap-state", "state", "status")
            clients = self._record_value(row, "client-count", "clients", "client-count-total")
            if not name or not address:
                continue
            try:
                address = str(ip_address(address))
            except ValueError:
                continue
            with self.db() as con:
                existing = con.execute(
                    "SELECT id FROM equipment WHERE management_ip=? AND equipment_type='Access Point'",
                    (address,),
                ).fetchone()
            body = EquipmentInput(
                name=name, equipment_type="Access Point", role="AP",
                vendor="Cisco", model=model or "Desconocido",
                faculty="Sin asignar", management_ip=address, subnet_or_vlan="Sin asignar",
                monitoring_port=161, protocol="RESTCONF API", username=controller["username"],
                controller_id=ident,
            )
            imported.append(self.save_equipment(body, existing["id"] if existing else None, regenerate=False))
            try:
                client_count = max(0, int(clients)) if clients else None
            except ValueError:
                client_count = None
            with self.db() as con:
                con.execute(
                    "UPDATE equipment SET controller_state=?,connected_clients=? WHERE id=?",
                    (state[:80], client_count, imported[-1]["id"]),
                )
            imported[-1]["controller_state"] = state[:80]
            imported[-1]["connected_clients"] = client_count
        if regenerate:
            self.regenerate_telegraf()
        return {"imported": len(imported), "devices": imported}

    # ===== FACULTIES CRUD =====
    def list_faculties(self) -> list[dict]:
        with self.db() as con:
            rows = con.execute("""
                SELECT f.*, 
                       (SELECT count(*) FROM zones WHERE faculty_id = f.id) as zones_count,
                       (SELECT count(*) FROM equipment WHERE faculty = f.name) as equipment_count
                FROM faculties f
                ORDER BY f.name
            """).fetchall()
        return [dict(row) for row in rows]

    def get_faculty(self, ident: str) -> dict | None:
        with self.db() as con:
            row = con.execute("""
                SELECT f.*, 
                       (SELECT count(*) FROM zones WHERE faculty_id = f.id) as zones_count,
                       (SELECT count(*) FROM equipment WHERE faculty = f.name) as equipment_count
                FROM faculties f WHERE f.id = ?
            """, (ident,)).fetchone()
        return dict(row) if row else None

    def save_faculty(self, body: FacultyInput, ident: str | None = None) -> dict:
        now = time.time()
        with self.db() as con:
            if ident:
                changed = con.execute(
                    "UPDATE faculties SET name=?, description=?, updated_at=? WHERE id=?",
                    (body.name, body.description, now, ident),
                ).rowcount
                if not changed:
                    return None
                faculty_id = ident
            else:
                faculty_id = str(uuid4())
                con.execute(
                    "INSERT INTO faculties(id, name, description, created_at, updated_at) VALUES(?,?,?,?,?)",
                    (faculty_id, body.name, body.description, now, now),
                )
            row = con.execute("SELECT * FROM faculties WHERE id=?", (faculty_id,)).fetchone()
        return dict(row)

    def delete_faculty(self, ident: str) -> bool:
        with self.db() as con:
            # Verificar si hay equipos asociados
            faculty = con.execute("SELECT name FROM faculties WHERE id=?", (ident,)).fetchone()
            if not faculty:
                return False
            equipment_count = con.execute(
                "SELECT count(*) FROM equipment WHERE faculty=?", (faculty["name"],)
            ).fetchone()[0]
            if equipment_count > 0:
                raise ValueError(
                    f"La facultad '{faculty['name']}' tiene {equipment_count} equipo(s) asociado(s). "
                    "Reasígnalos o elimínalos antes de borrar la facultad."
                )
            # Verificar zonas
            zones_count = con.execute(
                "SELECT count(*) FROM zones WHERE faculty_id=?", (ident,)
            ).fetchone()[0]
            if zones_count > 0:
                raise ValueError(
                    f"La facultad tiene {zones_count} zona(s) asociada(s). "
                    "Elimina primero las zonas."
                )
            deleted = con.execute("DELETE FROM faculties WHERE id=?", (ident,)).rowcount > 0
        return deleted

    # ===== ZONES CRUD =====
    def list_zones(self, faculty_id: str | None = None) -> list[dict]:
        with self.db() as con:
            if faculty_id:
                rows = con.execute("""
                    SELECT z.*, f.name as faculty_name,
                           (SELECT count(*) FROM equipment WHERE faculty = f.name AND subnet_or_vlan = z.name) as equipment_count
                    FROM zones z
                    JOIN faculties f ON f.id = z.faculty_id
                    WHERE z.faculty_id = ?
                    ORDER BY z.name
                """, (faculty_id,)).fetchall()
            else:
                rows = con.execute("""
                    SELECT z.*, f.name as faculty_name,
                           (SELECT count(*) FROM equipment WHERE faculty = f.name AND subnet_or_vlan = z.name) as equipment_count
                    FROM zones z
                    JOIN faculties f ON f.id = z.faculty_id
                    ORDER BY f.name, z.name
                """).fetchall()
        return [dict(row) for row in rows]

    def get_zone(self, ident: str) -> dict | None:
        with self.db() as con:
            row = con.execute("""
                SELECT z.*, f.name as faculty_name,
                       (SELECT count(*) FROM equipment WHERE faculty = f.name AND subnet_or_vlan = z.name) as equipment_count
                FROM zones z
                JOIN faculties f ON f.id = z.faculty_id
                WHERE z.id = ?
            """, (ident,)).fetchone()
        return dict(row) if row else None

    def save_zone(self, body: ZoneInput, ident: str | None = None) -> dict:
        # Verificar que la facultad existe
        faculty = self.get_faculty(body.faculty_id)
        if not faculty:
            raise ValueError("La facultad seleccionada no existe.")
        now = time.time()
        with self.db() as con:
            if ident:
                changed = con.execute(
                    "UPDATE zones SET name=?, faculty_id=?, description=?, building=?, floor=?, updated_at=? WHERE id=?",
                    (body.name, body.faculty_id, body.description, body.building, body.floor, now, ident),
                ).rowcount
                if not changed:
                    return None
                zone_id = ident
            else:
                zone_id = str(uuid4())
                con.execute(
                    """INSERT INTO zones(id, name, faculty_id, description, building, floor, created_at, updated_at)
                       VALUES(?,?,?,?,?,?,?,?)""",
                    (zone_id, body.name, body.faculty_id, body.description, body.building, body.floor, now, now),
                )
            row = con.execute("""
                SELECT z.*, f.name as faculty_name
                FROM zones z JOIN faculties f ON f.id = z.faculty_id
                WHERE z.id = ?
            """, (zone_id,)).fetchone()
        return dict(row)

    def delete_zone(self, ident: str) -> bool:
        with self.db() as con:
            zone = con.execute("SELECT name, faculty_id FROM zones WHERE id=?", (ident,)).fetchone()
            if not zone:
                return False
            # Verificar equipos asociados (por faculty + subnet_or_vlan = zone name)
            faculty = con.execute("SELECT name FROM faculties WHERE id=?", (zone["faculty_id"],)).fetchone()
            if faculty:
                equipment_count = con.execute(
                    "SELECT count(*) FROM equipment WHERE faculty=? AND subnet_or_vlan=?",
                    (faculty["name"], zone["name"])
                ).fetchone()[0]
                if equipment_count > 0:
                    raise ValueError(
                        f"La zona '{zone['name']}' tiene {equipment_count} equipo(s) asociado(s) en la facultad '{faculty['name']}'. "
                        "Reasígnalos o elimínalos antes de borrar la zona."
                    )
            deleted = con.execute("DELETE FROM zones WHERE id=?", (ident,)).rowcount > 0
        return deleted

    @staticmethod
    def _toml(value: str) -> str:
        return json.dumps(value, ensure_ascii=True)

    def regenerate_telegraf(self):
        with self.db() as con:
            devices = [dict(row) for row in con.execute("SELECT * FROM equipment ORDER BY name")]
        blocks = []
        for item in devices:
            if item.get("controller_id"):
                continue
            secrets = self.credentials(item["id"])
            tags = {
                "device_id": item["id"],
                "device": item["name"],
                "faculty": item["faculty"],
                "vendor": item["vendor"],
                "role": item["role"],
                "mode": "real",
            }
            if item["protocol"] in ("SNMPv2c", "SNMPv3"):
                lines = [
                    "[[inputs.snmp]]",
                    f"  agents = [{self._toml(f'udp://{item['management_ip']}:{item['monitoring_port']}')}]",
                    f"  version = {2 if item['protocol'] == 'SNMPv2c' else 3}",
                    '  timeout = "3s"',
                    "  retries = 1",
                    f"  name = {self._toml('oti_device')}",
                    f"  sec_name = {self._toml(item['username'])}",
                    "  agent_host_tag = \"source\"",
                ]
                if item["protocol"] == "SNMPv2c":
                    lines.append(f"  community = {self._toml(secrets['community'])}")
                else:
                    lines.extend([
                        '  sec_level = "authPriv"',
                        '  auth_protocol = "SHA"',
                        f"  auth_password = {self._toml(secrets['auth_password'])}",
                        '  priv_protocol = "AES"',
                        f"  priv_password = {self._toml(secrets['privacy_password'])}",
                    ])
                lines.append("  [inputs.snmp.tags]")
                lines.extend(f"    {key} = {self._toml(value)}" for key, value in tags.items())
                lines.extend([
                    "",
                    "  [[inputs.snmp.field]]",
                    '    name = "uptime_centiseconds"',
                    '    oid = "1.3.6.1.2.1.1.3.0"',
                    "",
                    "  [[inputs.snmp.field]]",
                    '    name = "sys_name"',
                    '    oid = "1.3.6.1.2.1.1.5.0"',
                    "",
                    "  [[inputs.snmp.table]]",
                    '    name = "oti_interface"',
                    "    [[inputs.snmp.table.field]]",
                    '      name = "interface_index"',
                    '      oid = "1.3.6.1.2.1.2.2.1.1"',
                    "      is_tag = true",
                    "    [[inputs.snmp.table.field]]",
                    '      name = "interface"',
                    '      oid = "1.3.6.1.2.1.2.2.1.2"',
                    "      is_tag = true",
                    "    [[inputs.snmp.table.field]]",
                    '      name = "admin_status"',
                    '      oid = "1.3.6.1.2.1.2.2.1.7"',
                    "    [[inputs.snmp.table.field]]",
                    '      name = "oper_status"',
                    '      oid = "1.3.6.1.2.1.2.2.1.8"',
                    "    [[inputs.snmp.table.field]]",
                    '      name = "rx_bytes_total"',
                    '      oid = "1.3.6.1.2.1.31.1.1.1.6"',
                    "    [[inputs.snmp.table.field]]",
                    '      name = "tx_bytes_total"',
                    '      oid = "1.3.6.1.2.1.31.1.1.1.10"',
                ])
                for field, oid in (("cpu_percent", item["cpu_oid"]), ("temperature_celsius", item["temperature_oid"])):
                    if oid:
                        lines.extend([
                            "",
                            "  [[inputs.snmp.field]]",
                            f"    name = {self._toml(field)}",
                            f"    oid = {self._toml(oid)}",
                        ])
                blocks.append("\n".join(lines))
            elif item["protocol"] == "gNMI":
                item = self._decode_gnmi_fields(item)
                skip_verify = "true" if item["gnmi_tls_skip_verify"] else "false"
                sample_interval = f"{max(5, min(300, item['gnmi_sample_interval']))}s"
                lines = [
                    "[[inputs.gnmi]]",
                    f"  addresses = [{self._toml(f'{item['management_ip']}:{item['monitoring_port']}')}]",
                    f"  username = {self._toml(item['username'])}",
                    f"  password = {self._toml(secrets['password'])}",
                    "  enable_tls = true",
                    f"  insecure_skip_verify = {skip_verify}",
                    '  encoding = "json_ietf"',
                    '  redial = "10s"',
                    "  [inputs.gnmi.tags]",
                ]
                lines.extend(f"    {key} = {self._toml(value)}" for key, value in tags.items())
                for index, raw_path in enumerate(item["gnmi_paths"], start=1):
                    origin, sub_path = _parse_gnmi_subscription(raw_path)
                    sub_name = _subscription_name(sub_path, index)
                    lines.extend([
                        "",
                        "  [[inputs.gnmi.subscription]]",
                        f"    name = {self._toml(sub_name)}",
                        f"    origin = {self._toml(origin)}",
                        f"    path = {self._toml(sub_path)}",
                        '    subscription_mode = "sample"',
                        f"    sample_interval = {self._toml(sample_interval)}",
                    ])
                blocks.append("\n".join(lines))
            elif item["protocol"] == "RESTCONF API":
                url = f"https://{item['management_ip']}:{item['monitoring_port']}/restconf/data"
                lines = [
                    "[[inputs.http]]",
                    f"  urls = [{self._toml(url)}]",
                    f"  username = {self._toml(item['username'])}",
                    f"  password = {self._toml(secrets['password'])}",
                    '  timeout = "5s"',
                    '  name_override = "oti_device"',
                    '  data_format = "json"',
                    "  [inputs.http.tags]",
                ]
                lines.extend(f"    {key} = {self._toml(value)}" for key, value in tags.items())
                blocks.append("\n".join(lines))
        target = self.data_dir / "telegraf.d" / "equipment.conf"
        content = "\n\n".join(blocks) + ("\n" if blocks else "")
        fd, temporary = tempfile.mkstemp(prefix="equipment-", suffix=".conf", dir=target.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            if os.name != "nt":
                os.chmod(temporary, 0o600)
            os.replace(temporary, target)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    @classmethod
    def _ap_records(cls, payload):
        found = []
        def walk(value):
            if isinstance(value, dict):
                if any(key.lower() in ("ap-name", "ap_name") for key in value):
                    found.append(value)
                for child in value.values():
                    walk(child)
            elif isinstance(value, list):
                for child in value:
                    walk(child)
        walk(payload)
        return found

    @staticmethod
    def _record_value(record, *keys):
        normalized = {key.lower().replace("_", "-"): value for key, value in record.items()}
        for key in keys:
            value = normalized.get(key.lower().replace("_", "-"))
            if value is not None and str(value).strip():
                return str(value).strip()
        return ""
