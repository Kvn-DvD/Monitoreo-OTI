"""Persistent equipment inventory and authenticated management-plane probes."""
from __future__ import annotations

from contextlib import contextmanager
from ipaddress import ip_address
import csv
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import time
from enum import Enum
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
    "openconfig:/interfaces/interface/state/counters",
)


def _gnmi_measurement(path: str) -> str:
    """Medición que emitirá Telegraf; el procesador la unifica al esquema OTI."""
    value = path.lower()
    if "/interfaces/interface" in value:
        return "oti_interface"
    if "/cpu/utilization" in value:
        return "oti_device_cpu"
    if "/temperature" in value:
        return "oti_device_temperature"
    if "/memory" in value:
        return "oti_device_memory"
    return "oti_device"


def _gnmi_subscription_path(path: str) -> str:
    """Las interfaces necesitan la clave comodín para una muestra por puerto."""
    if path.startswith("/interfaces/interface/") and "[name=" not in path:
        return path.replace("/interfaces/interface/", "/interfaces/interface[name=*]/", 1)
    return path


def _parse_gnmi_subscription(raw_path: str) -> tuple[str, str]:
    value = raw_path.strip()
    if ":" in value and not value.startswith("/"):
        origin, path = value.split(":", 1)
        return origin.strip(), path.strip()
    return "openconfig", value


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
    vendor_profile: str = Field(default="generic", max_length=60)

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


class ControllerVendor(str, Enum):
    CISCO = "Cisco"
    TP_LINK_OMADA = "TP-Link Omada"
    ARUBA = "Aruba"
    HUAWEI = "Huawei"
    MERAKI = "Meraki"


class ControllerInput(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    vendor: ControllerVendor = ControllerVendor.CISCO
    management_ip: str = Field(min_length=2, max_length=45)
    port: int = Field(default=443, ge=1, le=65535)
    username: str = Field(min_length=1, max_length=128)
    password: SecretStr | None = Field(default=None, repr=False)
    # Para Cisco: ruta RESTCONF; para Omada: api_base_url; para Meraki: network_id
    api_path: str = Field(
        default="/restconf/data/Cisco-IOS-XE-wireless-access-point-oper:access-point-oper-data",
        min_length=1,
        max_length=300,
    )
    # Para TP-Link Omada / Aruba Central: site_id / controller_scope
    site_id: str | None = Field(default=None, max_length=100)

    @field_validator("management_ip")
    @classmethod
    def valid_ip(cls, value: str) -> str:
        return str(ip_address(value.strip()))

    @field_validator("name", "username", "api_path", "site_id")
    @classmethod
    def valid_text(cls, value: str | None) -> str | None:
        if value is None:
            return value
        value = value.strip()
        if any(ord(char) < 32 or ord(char) == 127 for char in value):
            raise ValueError("No se permiten caracteres de control.")
        return value

    @model_validator(mode="after")
    def set_default_port_for_vendor(self):
        # Puertos por defecto por vendor
        vendor = self.vendor
        if vendor in (ControllerVendor.TP_LINK_OMADA, "TP-Link Omada") and self.port == 443:
            self.port = 8043  # Puerto por defecto Omada
        return self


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


class SyntheticCheckInput(BaseModel):
    """Servicio web o DNS que Telegraf comprueba de forma sintética (A16)."""
    name: str = Field(min_length=2, max_length=120)
    check_type: Literal["http", "dns"] = "http"
    target: str = Field(min_length=3, max_length=500)
    expected_status: int | None = Field(default=200, ge=100, le=599)
    timeout_sec: int = Field(default=5, ge=1, le=60)
    faculty_zona: str = Field(default="", max_length=120)
    enabled: bool = True
    dns_server: str = Field(default="", max_length=120)

    @field_validator("name", "faculty_zona")
    @classmethod
    def clean_text(cls, value: str) -> str:
        value = value.strip()
        if any(ord(char) < 32 or ord(char) == 127 for char in value):
            raise ValueError("No se permiten caracteres de control.")
        return value

    @field_validator("target")
    @classmethod
    def valid_target(cls, value: str) -> str:
        value = value.strip()
        if not value or any(ord(char) < 32 or ord(char) == 127 or char.isspace() for char in value):
            raise ValueError("Indica un destino sin espacios.")
        return value

    @field_validator("dns_server")
    @classmethod
    def valid_dns_server(cls, value: str) -> str:
        value = value.strip()
        if value and (any(ord(char) < 32 or ord(char) == 127 or char.isspace() for char in value)):
            raise ValueError("Indica un servidor DNS válido.")
        return value

    @model_validator(mode="after")
    def validate_target_shape(self):
        if self.check_type == "http":
            if not self.target.lower().startswith(("http://", "https://")):
                raise ValueError("Un check HTTP necesita una URL que empiece por http:// o https://.")
        else:
            if not re.fullmatch(r"[A-Za-z0-9]([A-Za-z0-9._-]*[A-Za-z0-9])?", self.target):
                raise ValueError("Un check DNS necesita un dominio válido, por ejemplo unsm.edu.pe.")
            if self.dns_server and not re.fullmatch(r"[A-Za-z0-9.:-]+", self.dns_server):
                raise ValueError("El servidor DNS debe ser una IP o un nombre sin espacios.")
        return self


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
    _instance_counter = 0
    def __init__(self, data_dir: Path):
        EquipmentStore._instance_counter += 1
        self.instance_id = EquipmentStore._instance_counter
        self.data_dir = data_dir
        self.path = data_dir / "oti.sqlite3"
        self.cipher: Fernet | None = None
        print(f"DEBUG EquipmentStore.__init__: instance_id={self.instance_id}, data_dir={data_dir}", flush=True)
        self._vendor_profiles: dict | None = None

    def _load_vendor_profiles(self) -> dict:
        """Carga los perfiles de fabricante desde el archivo JSON."""
        if self._vendor_profiles is not None:
            return self._vendor_profiles
        import json
        profiles_path = Path(__file__).resolve().parent / "vendor_profiles.json"
        if profiles_path.exists():
            with open(profiles_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                self._vendor_profiles = {p["id"]: p for p in data.get("profiles", [])}
        else:
            self._vendor_profiles = {}
        return self._vendor_profiles

    def get_vendor_profiles(self, device_type: str | None = None) -> list[dict]:
        """Devuelve la lista de perfiles de fabricante, opcionalmente filtrada por tipo de dispositivo."""
        profiles = list(self._load_vendor_profiles().values())
        if device_type:
            profiles = [p for p in profiles if p["device_type"] in (device_type, "both")]
        return profiles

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

    def _ensure_initialized(self):
        """Lazy initialization of database schema."""
        if getattr(self, "_initialized", False):
            return
        (self.data_dir / "telegraf.d").mkdir(parents=True, exist_ok=True)
        with self.db() as con:
            con.executescript(
                """
                CREATE TABLE IF NOT EXISTS synthetic_checks(
                  id TEXT PRIMARY KEY, name TEXT NOT NULL, check_type TEXT NOT NULL,
                  target TEXT NOT NULL, expected_status INTEGER, timeout_sec INTEGER NOT NULL DEFAULT 5,
                  faculty_zona TEXT NOT NULL DEFAULT '', enabled INTEGER NOT NULL DEFAULT 1,
                  dns_server TEXT NOT NULL DEFAULT '', created_at REAL NOT NULL, updated_at REAL NOT NULL
                );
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
                  controller_id TEXT, vendor_profile TEXT NOT NULL DEFAULT 'generic',
                  secret_cipher TEXT NOT NULL DEFAULT '',
                  last_probe REAL, last_probe_status TEXT NOT NULL DEFAULT 'unknown',
                  controller_state TEXT NOT NULL DEFAULT '', connected_clients INTEGER,
                  created_at REAL NOT NULL, updated_at REAL NOT NULL,
                  UNIQUE(management_ip, monitoring_port)
                );
                CREATE TABLE IF NOT EXISTS wireless_controllers(
                  id TEXT PRIMARY KEY, name TEXT NOT NULL, management_ip TEXT NOT NULL UNIQUE,
                  port INTEGER NOT NULL, username TEXT NOT NULL, access_point_path TEXT NOT NULL,
                  secret_cipher TEXT NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL,
                  vendor TEXT NOT NULL DEFAULT 'Cisco', api_path TEXT, site_id TEXT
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
            cols = [row['name'] for row in con.execute('PRAGMA table_info(equipment)')]
            print(f"DEBUG _ensure_initialized: equipment table columns: {cols}")
            # Migración wireless_controllers
            wc_cols = {row['name'] for row in con.execute('PRAGMA table_info(wireless_controllers)')}
            if 'vendor' not in wc_cols:
                con.execute("ALTER TABLE wireless_controllers ADD COLUMN vendor TEXT NOT NULL DEFAULT 'Cisco'")
            if 'api_path' not in wc_cols:
                con.execute("ALTER TABLE wireless_controllers ADD COLUMN api_path TEXT")
            if 'site_id' not in wc_cols:
                con.execute("ALTER TABLE wireless_controllers ADD COLUMN site_id TEXT")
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
        self._initialized = True

    def initialize(self):
        """Backward compatibility - calls lazy initialization."""
        self._ensure_initialized()
        self.regenerate_telegraf()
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

    def rotate_encryption_key(self, old_key: bytes, new_key: bytes) -> dict:
        """
        Rota la clave de cifrado de equipos: descifra con old_key y cifra con new_key.
        Retorna estadísticas de la operación.
        """
        from cryptography.fernet import Fernet
        old_fernet = Fernet(old_key)
        new_fernet = Fernet(new_key)
        self.cipher = new_fernet
        
        stats = {'total': 0, 'rotated': 0, 'errors': 0}
        with self.db() as con:
            rows = con.execute("SELECT id, secret_cipher FROM equipment WHERE secret_cipher != ''").fetchall()
            stats['total'] = len(rows)
            for row in rows:
                try:
                    if row['secret_cipher']:
                        decrypted = old_fernet.decrypt(row['secret_cipher'].encode())
                        re_encrypted = new_fernet.encrypt(decrypted).decode()
                        con.execute("UPDATE equipment SET secret_cipher=? WHERE id=?", (re_encrypted, row['id']))
                        stats['rotated'] += 1
                except Exception as e:
                    stats['errors'] += 1
                    print(f'Error rotando equipo {row["id"]}: {e}')
        # Regenerar telegraf.secrets.env con la nueva clave
        self.regenerate_telegraf()
        return stats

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
        self._ensure_initialized()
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
        self._ensure_initialized()
        with self.db() as con:
            row = con.execute("SELECT * FROM equipment WHERE id=?", (ident,)).fetchone()
        return self._decode_gnmi_fields(dict(row)) if row else None

    def save_equipment(self, body: EquipmentInput, ident: str | None = None, regenerate: bool = True) -> dict:
        self._ensure_initialized()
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
            body.username, body.controller_id, body.vendor_profile, cipher, now,
        )
        with self.db() as con:
            if ident:
                changed = con.execute(
                    """UPDATE equipment SET name=?,equipment_type=?,role=?,vendor=?,model=?,
                    faculty=?,management_ip=?,subnet_or_vlan=?,monitoring_port=?,protocol=?,
                    cpu_oid=?,temperature_oid=?,gnmi_tls_skip_verify=?,gnmi_sample_interval=?,
                    gnmi_paths=?,username=?,controller_id=?,vendor_profile=?,secret_cipher=?,updated_at=? WHERE id=?""",
                    (*fields, ident),
                ).rowcount
                if not changed:
                    return None
                device_id = ident
            else:
                device_id = str(uuid4())
                vals = (device_id, *fields[:-1], None, 'unknown', '', None, now, now)
                print(f"DEBUG save_equipment: fields={len(fields)}, fields[:-1]={len(fields[:-1])}, vals={len(vals)}", flush=True)
                # UNIQUE_MARKER_V2
                con.execute(
                    """INSERT INTO equipment(id,name,equipment_type,role,vendor,model,faculty,
                    management_ip,subnet_or_vlan,monitoring_port,protocol,cpu_oid,temperature_oid,
                    gnmi_tls_skip_verify,gnmi_sample_interval,gnmi_paths,
                    username,controller_id,vendor_profile,secret_cipher,
                    last_probe,last_probe_status,controller_state,connected_clients,
                    created_at,updated_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (device_id, *fields[:-1], None, 'unknown', '', None, now, now),
                )
            row = con.execute("SELECT * FROM equipment WHERE id=?", (device_id,)).fetchone()
        result = self.public_equipment(row)
        if regenerate:
            self.regenerate_telegraf()
        return result

    def delete_equipment(self, ident: str) -> bool:
        self._ensure_initialized()
        with self.db() as con:
            deleted = con.execute("DELETE FROM equipment WHERE id=?", (ident,)).rowcount > 0
        if deleted:
            self.regenerate_telegraf()
        return deleted

    def credentials(self, ident: str) -> dict[str, str]:
        self._ensure_initialized()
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
        self._ensure_initialized()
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
        # api_path es el nuevo campo (access_point_path se mantiene para compatibilidad en BD)
        api_path = body.api_path
        vendor = body.vendor.value if isinstance(body.vendor, ControllerVendor) else str(body.vendor)
        site_id = body.site_id
        with self.db() as con:
            if ident:
                con.execute(
                    """UPDATE wireless_controllers SET name=?,management_ip=?,port=?,username=?,
                    access_point_path=?,api_path=?,vendor=?,site_id=?,secret_cipher=?,updated_at=? WHERE id=?""",
                    (body.name, body.management_ip, body.port, body.username,
                     api_path, api_path, vendor, site_id, secret_cipher, now, ident),
                )
                controller_id = ident
            else:
                controller_id = str(uuid4())
                con.execute(
                    """INSERT INTO wireless_controllers(id,name,management_ip,port,username,
                    access_point_path,api_path,vendor,site_id,secret_cipher,created_at,updated_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (controller_id, body.name, body.management_ip, body.port, body.username,
                     api_path, api_path, vendor, site_id, secret_cipher, now, now),
                )
            row = con.execute(
                "SELECT * FROM wireless_controllers WHERE id=?", (controller_id,)
            ).fetchone()
        return self.public_controller(row)

    def list_controllers(self) -> list[dict]:
        self._ensure_initialized()
        with self.db() as con:
            rows = con.execute("SELECT * FROM wireless_controllers ORDER BY name").fetchall()
        return [self.public_controller(row) for row in rows]

    def get_controller(self, ident: str) -> dict | None:
        self._ensure_initialized()
        with self.db() as con:
            row = con.execute("SELECT * FROM wireless_controllers WHERE id=?", (ident,)).fetchone()
        return dict(row) if row else None

    def controller_credentials(self, ident: str) -> dict[str, str]:
        self._ensure_initialized()
        with self.db() as con:
            row = con.execute(
                "SELECT secret_cipher FROM wireless_controllers WHERE id=?", (ident,)
            ).fetchone()
        if not row:
            raise KeyError(ident)
        return self._decrypt(row["secret_cipher"])

    def probe_username(self, ident: str) -> str:
        """Usuario de gestión del equipo; no se expone en /api/equipment."""
        self._ensure_initialized()
        with self.db() as con:
            row = con.execute("SELECT username FROM equipment WHERE id=?", (ident,)).fetchone()
        return (row["username"] or "") if row else ""

    async def probe(self, equipment: dict, credentials: dict[str, str], http: httpx.AsyncClient):
        # Las respuestas públicas ocultan el usuario: se lee aquí para no romper el sondeo.
        if "username" not in equipment and equipment.get("id"):
            equipment = {**equipment, "username": self.probe_username(equipment["id"])}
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

    async def _fetch_cisco_aps(self, controller: dict, secret: dict, http: httpx.AsyncClient) -> list[dict]:
        """Obtiene APs de controlador Cisco (WLC/EWC/Catalyst 9800) via RESTCONF."""
        url = f"https://{controller['management_ip']}:{controller['port']}{controller['access_point_path']}"
        response = await http.get(
            url,
            auth=(controller["username"], secret["password"]),
            headers={"Accept": "application/yang-data+json, application/json"},
            timeout=10,
        )
        response.raise_for_status()
        return self._ap_records(response.json())

    async def _fetch_omada_aps(self, controller: dict, secret: dict, http: httpx.AsyncClient) -> list[dict]:
        """Obtiene APs de TP-Link Omada Controller via API REST."""
        base_url = controller.get("api_path") or f"https://{controller['management_ip']}:{controller['port']}"
        site_id = controller.get("site_id") or "default"
        # Login para obtener token
        login_url = f"{base_url}/api/v2/login"
        login_data = {"username": controller["username"], "password": secret["password"]}
        login_resp = await http.post(login_url, json=login_data, timeout=10)
        login_resp.raise_for_status()
        login_json = login_resp.json()
        token = login_json.get("result", {}).get("token") or login_json.get("token")
        if not token:
            raise ValueError("No se pudo obtener token de autenticación Omada")
        # Obtener APs del sitio
        aps_url = f"{base_url}/api/v2/sites/{site_id}/devices"
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        aps_resp = await http.get(aps_url, headers=headers, timeout=10)
        aps_resp.raise_for_status()
        aps_json = aps_resp.json()
        devices = aps_json.get("result", {}).get("data", []) if "result" in aps_json else aps_json.get("data", [])
        # Normalizar a formato interno
        records = []
        for d in devices:
            if d.get("type") in ("ap", "eap", "EAP"):
                records.append({
                    "ap-name": d.get("name", d.get("mac", "")),
                    "ap-ip": d.get("ip", ""),
                    "ap-model": d.get("model", "Omada AP"),
                    "ap-state": "online" if d.get("status") == 1 else "offline",
                    "client-count": d.get("client_count", 0),
                    "mac": d.get("mac", ""),
                    "firmware": d.get("firmware_version", ""),
                })
        return records

    async def _fetch_aruba_aps(self, controller: dict, secret: dict, http: httpx.AsyncClient) -> list[dict]:
        """Obtiene APs de Aruba Central / Mobility Controller via REST API."""
        base_url = controller.get("api_path") or f"https://{controller['management_ip']}:{controller['port']}"
        # Login para obtener token
        login_url = f"{base_url}/oauth2/token"
        login_data = {
            "grant_type": "password",
            "username": controller["username"],
            "password": secret["password"],
            "client_id": "aruba-central-api",
        }
        login_resp = await http.post(login_url, data=login_data, timeout=10)
        login_resp.raise_for_status()
        token = login_resp.json().get("access_token")
        if not token:
            raise ValueError("No se pudo obtener token de autenticación Aruba")
        # Obtener APs
        aps_url = f"{base_url}/monitoring/v1/aps"
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        aps_resp = await http.get(aps_url, headers=headers, timeout=10)
        aps_resp.raise_for_status()
        aps_json = aps_resp.json()
        devices = aps_json.get("aps", [])
        records = []
        for d in devices:
            records.append({
                "ap-name": d.get("name", d.get("mac", "")),
                "ap-ip": d.get("ip_address", ""),
                "ap-model": d.get("model", "Aruba AP"),
                "ap-state": "online" if d.get("status") == "Up" else "offline",
                "client-count": d.get("client_count", 0),
                "mac": d.get("mac", ""),
                "firmware": d.get("firmware_version", ""),
            })
        return records

    async def _fetch_huawei_aps(self, controller: dict, secret: dict, http: httpx.AsyncClient) -> list[dict]:
        """Obtiene APs de Huawei AC / AirEngine via REST API."""
        base_url = controller.get("api_path") or f"https://{controller['management_ip']}:{controller['port']}"
        # Login
        login_url = f"{base_url}/webacs/api/v1/login"
        login_resp = await http.post(
            login_url,
            auth=(controller["username"], secret["password"]),
            timeout=10,
        )
        login_resp.raise_for_status()
        token = login_resp.headers.get("X-Auth-Token") or login_resp.json().get("token")
        if not token:
            raise ValueError("No se pudo obtener token de autenticación Huawei")
        # Obtener APs
        aps_url = f"{base_url}/webacs/api/v1/data/AccessPointSummary"
        headers = {"X-Auth-Token": token, "Accept": "application/json"}
        aps_resp = await http.get(aps_url, headers=headers, timeout=10)
        aps_resp.raise_for_status()
        aps_json = aps_resp.json()
        devices = aps_json.get("queryResponse", {}).get("entity", [])
        records = []
        for d in devices:
            ap_data = d.get("accessPointSummary", {})
            records.append({
                "ap-name": ap_data.get("name", ap_data.get("macAddress", "")),
                "ap-ip": ap_data.get("ipAddress", ""),
                "ap-model": ap_data.get("model", "Huawei AP"),
                "ap-state": "online" if ap_data.get("status") == "Up" else "offline",
                "client-count": ap_data.get("clientCount", 0),
                "mac": ap_data.get("macAddress", ""),
                "firmware": ap_data.get("softwareVersion", ""),
            })
        return records

    async def _fetch_meraki_aps(self, controller: dict, secret: dict, http: httpx.AsyncClient) -> list[dict]:
        """Obtiene APs de Cisco Meraki via Dashboard API."""
        base_url = "https://api.meraki.com/api/v1"
        network_id = controller.get("api_path")  # network_id almacenado en api_path
        if not network_id:
            raise ValueError("Se requiere network_id para Meraki (se almacena en api_path)")
        headers = {
            "X-Cisco-Meraki-API-Key": secret["password"],
            "Accept": "application/json",
        }
        devices_url = f"{base_url}/networks/{network_id}/devices"
        resp = await http.get(devices_url, headers=headers, timeout=10)
        resp.raise_for_status()
        devices = resp.json()
        records = []
        for d in devices:
            if d.get("model", "").startswith(("MR", "CW")):  # Solo APs wireless
                records.append({
                    "ap-name": d.get("name", d.get("mac", "")),
                    "ap-ip": d.get("lanIp", ""),
                    "ap-model": d.get("model", "Meraki AP"),
                    "ap-state": "online" if d.get("status") == "online" else "offline",
                    "client-count": 0,  # Meraki no da client count en /devices
                    "mac": d.get("mac", ""),
                    "firmware": d.get("firmware", ""),
                })
        return records

    async def sync_controller(self, ident: str, http: httpx.AsyncClient, regenerate: bool = True):
        self._ensure_initialized()
        controller = self.get_controller(ident)
        if not controller:
            raise KeyError(ident)
        secret = self.controller_credentials(ident)
        vendor = controller.get("vendor", "Cisco")

        # Seleccionar fetcher según vendor
        fetchers = {
            "Cisco": self._fetch_cisco_aps,
            "TP-Link Omada": self._fetch_omada_aps,
            "Aruba": self._fetch_aruba_aps,
            "Huawei": self._fetch_huawei_aps,
            "Meraki": self._fetch_meraki_aps,
        }
        fetcher = fetchers.get(vendor)
        if not fetcher:
            raise ValueError(f"Fabricante de controladora no soportado: {vendor}")

        try:
            records = await fetcher(controller, secret, http)
        except httpx.HTTPStatusError as error:
            raise ValueError(f"El controlador respondió HTTP {error.response.status_code}.") from error
        except (httpx.HTTPError, ValueError) as error:
            raise ValueError(f"No se pudo consultar o interpretar la respuesta del controlador {vendor}.") from error

        imported = []
        new_count = 0
        updated_count = 0
        for row in records:
            name = self._record_value(row, "ap-name", "name", "hostname")
            address = self._record_value(row, "ap-ip", "ip-address", "management-ip", "lanIp")
            model = self._record_value(row, "ap-model", "model", "product-id")
            state = self._record_value(row, "ap-state", "state", "status")
            clients = self._record_value(row, "client-count", "clients", "client-count-total")
            mac = self._record_value(row, "mac", "macAddress")
            firmware = self._record_value(row, "firmware", "firmware_version", "softwareVersion")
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
            # Determinar vendor_profile según vendor del controlador
            vendor_profile_map = {
                "Cisco": "cisco-wireless-ap",
                "TP-Link Omada": "tplink-omada-eap",
                "Aruba": "aruba-wireless-ap",
                "Huawei": "huawei-wireless-ap",
                "Meraki": "meraki-wireless-ap",
            }
            vendor_profile = vendor_profile_map.get(controller.get("vendor", "Cisco"), "generic")
            # Determinar faculty/zona desde site_id o controller
            faculty = controller.get("site_id") or "Sin asignar"
            body = EquipmentInput(
                name=name, equipment_type="Access Point", role="AP",
                vendor=controller.get("vendor", "Cisco"), model=model or "Desconocido",
                faculty=faculty, management_ip=address, subnet_or_vlan="Sin asignar",
                monitoring_port=161, protocol="RESTCONF API", username=controller["username"],
                controller_id=ident, vendor_profile=vendor_profile,
            )
            is_new = not existing
            imported.append(self.save_equipment(body, existing["id"] if existing else None, regenerate=False))
            if is_new:
                new_count += 1
            else:
                updated_count += 1
            try:
                client_count = max(0, int(clients)) if clients else None
            except ValueError:
                client_count = None
            with self.db() as con:
                con.execute(
                    "UPDATE equipment SET controller_state=?,connected_clients=? WHERE id=?",
                    (state[:80] if state else "", client_count, imported[-1]["id"]),
                )
            imported[-1]["controller_state"] = state[:80] if state else ""
            imported[-1]["connected_clients"] = client_count
        if regenerate:
            self.regenerate_telegraf()
        return {"imported": len(imported), "new": new_count, "updated": updated_count, "devices": imported}

    # ===== FACULTIES CRUD =====
    def list_faculties(self) -> list[dict]:
        self._ensure_initialized()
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
        self._ensure_initialized()
        with self.db() as con:
            row = con.execute("""
                SELECT f.*, 
                       (SELECT count(*) FROM zones WHERE faculty_id = f.id) as zones_count,
                       (SELECT count(*) FROM equipment WHERE faculty = f.name) as equipment_count
                FROM faculties f WHERE f.id = ?
            """, (ident,)).fetchone()
        return dict(row) if row else None

    def save_faculty(self, body: FacultyInput, ident: str | None = None) -> dict:
        self._ensure_initialized()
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
        self._ensure_initialized()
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
        self._ensure_initialized()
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
        self._ensure_initialized()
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
        self._ensure_initialized()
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
        self._ensure_initialized()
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

    @staticmethod
    def _sanitize_env_name(device_id: str) -> str:
        """Convierte device_id (UUID) en nombre válido para variable de entorno."""
        return device_id.replace("-", "_")

    def _write_telegraf_secrets(self, secrets_map: dict[str, str]) -> None:
        """Escribe archivo de secretos para Telegraf con permisos restringidos (0600).
        Se guarda DENTRO del volumen app-data (self.data_dir) para que sea accesible
        por el contenedor telegraf que lo monta en /var/lib/oti-app-data.
        """
        secrets_path = self.data_dir / "telegraf.secrets.env"
        # Escritura atómica: Telegraf vigila este archivo y nunca debe leerlo a medias.
        fd, temporary = tempfile.mkstemp(prefix="telegraf-secrets-", suffix=".env", dir=secrets_path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
                for key, value in sorted(secrets_map.items()):
                    # Escape para .env: comillas dobles y backslashes
                    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
                    stream.write(f'{key}="{escaped}"\n')
                stream.flush()
                os.fsync(stream.fileno())
            if os.name != "nt":
                os.chmod(temporary, 0o600)
            os.replace(temporary, secrets_path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def _public_check(self, row) -> dict:
        item = dict(row)
        item["enabled"] = bool(item.get("enabled"))
        item["expected_status"] = item.get("expected_status")
        return item

    def list_synthetic_checks(self) -> list[dict]:
        self._ensure_initialized()
        with self.db() as con:
            rows = con.execute("SELECT * FROM synthetic_checks ORDER BY name").fetchall()
        return [self._public_check(row) for row in rows]

    def get_synthetic_check(self, ident: str) -> dict | None:
        self._ensure_initialized()
        with self.db() as con:
            row = con.execute("SELECT * FROM synthetic_checks WHERE id=?", (ident,)).fetchone()
        return self._public_check(row) if row else None

    def save_synthetic_check(self, body: SyntheticCheckInput, ident: str | None = None) -> dict | None:
        self._ensure_initialized()
        now = time.time()
        with self.db() as con:
            if ident:
                changed = con.execute(
                    """UPDATE synthetic_checks SET name=?,check_type=?,target=?,expected_status=?,
                    timeout_sec=?,faculty_zona=?,enabled=?,dns_server=?,updated_at=? WHERE id=?""",
                    (body.name, body.check_type, body.target, body.expected_status, body.timeout_sec,
                     body.faculty_zona, int(body.enabled), body.dns_server, now, ident),
                ).rowcount
                if not changed:
                    return None
                check_id = ident
            else:
                check_id = str(uuid4())
                con.execute(
                    """INSERT INTO synthetic_checks(id,name,check_type,target,expected_status,timeout_sec,
                    faculty_zona,enabled,dns_server,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                    (check_id, body.name, body.check_type, body.target, body.expected_status,
                     body.timeout_sec, body.faculty_zona, int(body.enabled), body.dns_server, now, now),
                )
            row = con.execute("SELECT * FROM synthetic_checks WHERE id=?", (check_id,)).fetchone()
        self.regenerate_telegraf()
        return self._public_check(row)

    def delete_synthetic_check(self, ident: str) -> bool:
        self._ensure_initialized()
        with self.db() as con:
            deleted = con.execute("DELETE FROM synthetic_checks WHERE id=?", (ident,)).rowcount > 0
        if deleted:
            self.regenerate_telegraf()
        return deleted

    @staticmethod
    def _write_telegraf_config(target, content: str) -> None:
        """Escribe un archivo de configuración de Telegraf de forma atómica."""
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix="telegraf-", suffix=".conf", dir=target.parent)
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

    def _write_synthetic_conf(self) -> None:
        """Escribe synthetic.conf (HTTP/DNS) junto a equipment.conf (A16)."""
        target = self.data_dir / "telegraf.d" / "synthetic.conf"
        target.parent.mkdir(parents=True, exist_ok=True)
        blocks: list[str] = []
        for item in self.list_synthetic_checks():
            if not item["enabled"]:
                continue
            tags = {
                "job": "oti-telegraf",
                "check_id": item["id"],
                "check_name": item["name"],
            }
            if item.get("faculty_zona"):
                tags["faculty_zona"] = item["faculty_zona"]
            timeout = f"{item['timeout_sec']}s"
            if item["check_type"] == "http":
                lines = [
                    "[[inputs.http_response]]",
                    f"  urls = [{self._toml(item['target'])}]",
                    '  method = "GET"',
                    f"  response_timeout = {self._toml(timeout)}",
                    "  follow_redirects = true",
                    "  [inputs.http_response.tags]",
                ]
            else:
                server = item.get("dns_server") or "1.1.1.1"
                lines = [
                    "[[inputs.dns_query]]",
                    f"  servers = [{self._toml(server)}]",
                    f"  domains = [{self._toml(item['target'])}]",
                    '  record_type = "A"',
                    f"  timeout = {self._toml(timeout)}",
                    "  [inputs.dns_query.tags]",
                ]
            lines.extend(f"    {key} = {self._toml(str(value))}" for key, value in tags.items())
            blocks.append("\n".join(lines))
        content = "\n\n".join(blocks) + ("\n" if blocks else "")
        fd, temporary = tempfile.mkstemp(prefix="synthetic-", suffix=".conf", dir=target.parent)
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

    def regenerate_telegraf(self):
        """Regenera configuración de Telegraf con soporte opcional de sharding.
        
        Variables de entorno:
        - OTI_TELEGRAF_SHARDS: número total de shards (default: 1)

        El sharding se basa en hash determinístico de device_id para distribución uniforme.
        Un solo proceso escribe los directorios de todos los shards; cada colector
        lee solo el suyo mediante OTI_TELEGRAF_CONFIG_DIR.
        """
        # Leer configuración de sharding
        try:
            total_shards = int(os.getenv('OTI_TELEGRAF_SHARDS', '1'))
        except ValueError:
            total_shards = 1
        # Validar rango
        total_shards = max(1, min(total_shards, 4))
        
        with self.db() as con:
            devices = [dict(row) for row in con.execute("SELECT * FROM equipment ORDER BY name")]
        
        # Un solo proceso de la app escribe la configuración de todos los
        # colectores: el shard 0 queda en telegraf.d y el shard N en
        # telegraf-<N+1>.d. Así ningún switch se consulta dos veces.
        import hashlib
        buckets: dict[int, list[str]] = {index: [] for index in range(total_shards)}

        def shard_of(item: dict) -> int:
            if total_shards == 1:
                return 0
            return int(hashlib.md5(item['id'].encode()).hexdigest(), 16) % total_shards

        secrets_map: dict[str, str] = {}
        vendor_profiles = self._load_vendor_profiles()
        for item in devices:
            if item.get("controller_id"):
                continue
            bucket = buckets[shard_of(item)]
            secrets = self.credentials(item["id"])
            tags = {
                "device_id": item["id"],
                "device": item["name"],
                "faculty": item["faculty"],
                "vendor": item["vendor"],
                "role": item["role"],
            }
            # Resolver perfil de fabricante para auto-inyectar OIDs
            vendor_profile_id = item.get("vendor_profile") or "generic"
            profile = vendor_profiles.get(vendor_profile_id, vendor_profiles.get("generic", {}))
            profile_oids = profile.get("oids", {}) if profile else {}
            scale_factors = profile.get("scale_factors", {}) if profile else {}

            # Determinar OIDs efectivos: manual > perfil > ninguno
            cpu_oid = item["cpu_oid"] or profile_oids.get("cpu_oid")
            temp_oid = item["temperature_oid"] or profile_oids.get("temperature_oid")
            psu_oids = profile_oids.get("psu_oids") or []
            fan_oids = profile_oids.get("fan_oids") or []
            clients_oid = profile_oids.get("clients_oid")

            env_prefix = f"OTI_DEV_{self._sanitize_env_name(item['id'])}"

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
                    comm_var = f"{env_prefix}_COMM"
                    lines.append(f"  community = \"${{{comm_var}}}\"")
                    if secrets.get("community"):
                        secrets_map[comm_var] = secrets["community"]
                else:
                    auth_var = f"{env_prefix}_AUTH"
                    priv_var = f"{env_prefix}_PRIV"
                    lines.extend([
                        '  sec_level = "authPriv"',
                        '  auth_protocol = "SHA"',
                        f"  auth_password = \"${{{auth_var}}}\"",
                        '  priv_protocol = "AES"',
                        f"  priv_password = \"${{{priv_var}}}\"",
                    ])
                    if secrets.get("auth_password"):
                        secrets_map[auth_var] = secrets["auth_password"]
                    if secrets.get("privacy_password"):
                        secrets_map[priv_var] = secrets["privacy_password"]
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
                    '      name = "if_name"',
                    '      oid = "1.3.6.1.2.1.31.1.1.1.1"',
                    "      is_tag = true",
                    "    [[inputs.snmp.table.field]]",
                    '      name = "if_alias"',
                    '      oid = "1.3.6.1.2.1.31.1.1.1.18"',
                    "    [[inputs.snmp.table.field]]",
                    '      name = "if_speed"',
                    '      oid = "1.3.6.1.2.1.2.2.1.5"',
                    "    [[inputs.snmp.table.field]]",
                    '      name = "if_high_speed"',
                    '      oid = "1.3.6.1.2.1.31.1.1.1.15"',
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
                    "    [[inputs.snmp.table.field]]",
                    '      name = "rx_errors_total"',
                    '      oid = "1.3.6.1.2.1.2.2.1.14"',
                    "    [[inputs.snmp.table.field]]",
                    '      name = "tx_errors_total"',
                    '      oid = "1.3.6.1.2.1.2.2.1.20"',
                    "    [[inputs.snmp.table.field]]",
                    '      name = "discovery"',
                    '      oid = "1.3.6.1.2.1.2.2.1.1"',
                ])
                # LLDP vecinos (LLDP-MIB::lldpRemTable - 1.0.8802.1.1.2.1.4.1.1)
                lines.extend([
                    "",
                    "  [[inputs.snmp.table]]",
                    '    name = "oti_lldp_neighbor"',
                    "    [[inputs.snmp.table.field]]",
                    '      name = "lldp_rem_index"',
                    '      oid = "1.0.8802.1.1.2.1.4.1.1.1"',
                    "      is_tag = true",
                    "    [[inputs.snmp.table.field]]",
                    '      name = "lldp_rem_chassis_id_subtype"',
                    '      oid = "1.0.8802.1.1.2.1.4.1.1.2"',
                    "      is_tag = true",
                    "    [[inputs.snmp.table.field]]",
                    '      name = "lldp_rem_chassis_id"',
                    '      oid = "1.0.8802.1.1.2.1.4.1.1.3"',
                    "      is_tag = true",
                    "    [[inputs.snmp.table.field]]",
                    '      name = "lldp_rem_port_id_subtype"',
                    '      oid = "1.0.8802.1.1.2.1.4.1.1.4"',
                    "      is_tag = true",
                    "    [[inputs.snmp.table.field]]",
                    '      name = "lldp_rem_port_id"',
                    '      oid = "1.0.8802.1.1.2.1.4.1.1.5"',
                    "      is_tag = true",
                    "    [[inputs.snmp.table.field]]",
                    '      name = "lldp_rem_port_desc"',
                    '      oid = "1.0.8802.1.1.2.1.4.1.1.6"',
                    "    [[inputs.snmp.table.field]]",
                    '      name = "lldp_rem_sys_name"',
                    '      oid = "1.0.8802.1.1.2.1.4.1.1.7"',
                    "    [[inputs.snmp.table.field]]",
                    '      name = "lldp_rem_sys_desc"',
                    '      oid = "1.0.8802.1.1.2.1.4.1.1.8"',
                    "    [[inputs.snmp.table.field]]",
                    '      name = "lldp_rem_sys_cap_supported"',
                    '      oid = "1.0.8802.1.1.2.1.4.1.1.9"',
                    "    [[inputs.snmp.table.field]]",
                    '      name = "lldp_rem_sys_cap_enabled"',
                    '      oid = "1.0.8802.1.1.2.1.4.1.1.10"',
                ])
                # LLDP Management Address (lldpRemManAddrTable)
                lines.extend([
                    "",
                    "  [[inputs.snmp.table]]",
                    '    name = "oti_lldp_mgmt_addr"',
                    "    [[inputs.snmp.table.field]]",
                    '      name = "lldp_rem_mgmt_addr_type"',
                    '      oid = "1.0.8802.1.1.2.1.4.2.1.2"',
                    "      is_tag = true",
                    "    [[inputs.snmp.table.field]]",
                    '      name = "lldp_rem_mgmt_addr"',
                    '      oid = "1.0.8802.1.1.2.1.4.2.1.3"',
                    "      is_tag = true",
                    "    [[inputs.snmp.table.field]]",
                    '      name = "lldp_rem_mgmt_addr_if_subtype"',
                    '      oid = "1.0.8802.1.1.2.1.4.2.1.4"',
                    "      is_tag = true",
                    "    [[inputs.snmp.table.field]]",
                    '      name = "lldp_rem_mgmt_addr_if_id"',
                    '      oid = "1.0.8802.1.1.2.1.4.2.1.5"',
                    "      is_tag = true",
                ])
                # LLDP Local Port (to map remote to local interface)
                lines.extend([
                    "",
                    "  [[inputs.snmp.table]]",
                    '    name = "oti_lldp_local_port"',
                    "    [[inputs.snmp.table.field]]",
                    '      name = "lldp_loc_port_id"',
                    '      oid = "1.0.8802.1.1.2.1.3.7.1.3"',
                    "      is_tag = true",
                    "    [[inputs.snmp.table.field]]",
                    '      name = "lldp_loc_port_desc"',
                    '      oid = "1.0.8802.1.1.2.1.3.7.1.4"',
                    "      is_tag = true",
                ])
                # CDP vecinos (CISCO-CDP-MIB::cdpCacheTable - 1.3.6.1.4.1.9.9.23.1.2.1.1)
                lines.extend([
                    "",
                    "  [[inputs.snmp.table]]",
                    '    name = "oti_cdp_neighbor"',
                    "    [[inputs.snmp.table.field]]",
                    '      name = "cdp_cache_index"',
                    '      oid = "1.3.6.1.4.1.9.9.23.1.2.1.1.1"',
                    "      is_tag = true",
                    "    [[inputs.snmp.table.field]]",
                    '      name = "cdp_cache_device_id"',
                    '      oid = "1.3.6.1.4.1.9.9.23.1.2.1.1.6"',
                    "      is_tag = true",
                    "    [[inputs.snmp.table.field]]",
                    '      name = "cdp_cache_device_port"',
                    '      oid = "1.3.6.1.4.1.9.9.23.1.2.1.1.7"',
                    "      is_tag = true",
                    "    [[inputs.snmp.table.field]]",
                    '      name = "cdp_cache_platform"',
                    '      oid = "1.3.6.1.4.1.9.9.23.1.2.1.1.8"',
                    "    [[inputs.snmp.table.field]]",
                    '      name = "cdp_cache_version"',
                    '      oid = "1.3.6.1.4.1.9.9.23.1.2.1.1.9"',
                    "    [[inputs.snmp.table.field]]",
                    '      name = "cdp_cache_address_type"',
                    '      oid = "1.3.6.1.4.1.9.9.23.1.2.1.1.10"',
                    "      is_tag = true",
                    "    [[inputs.snmp.table.field]]",
                    '      name = "cdp_cache_address"',
                    '      oid = "1.3.6.1.4.1.9.9.23.1.2.1.1.11"',
                    "      is_tag = true",
                    "    [[inputs.snmp.table.field]]",
                    '      name = "cdp_cache_interface"',
                    '      oid = "1.3.6.1.4.1.9.9.23.1.2.1.1.2"',
                    "      is_tag = true",
                    "    [[inputs.snmp.table.field]]",
                    '      name = "cdp_cache_capabilities"',
                    '      oid = "1.3.6.1.4.1.9.9.23.1.2.1.1.4"',
                ])
                # CPU
                if cpu_oid:
                    lines.extend([
                        "",
                        "  [[inputs.snmp.field]]",
                        f"    name = {self._toml('cpu_percent')}",
                        f"    oid = {self._toml(cpu_oid)}",
                    ])
                # Temperatura
                if temp_oid:
                    temp_scale = scale_factors.get("temperature", 1)
                    lines.extend([
                        "",
                        "  [[inputs.snmp.field]]",
                        f"    name = {self._toml('temperature_celsius')}",
                        f"    oid = {self._toml(temp_oid)}",
                    ])
                    if temp_scale != 1:
                        lines.append(f"    scale = {self._toml(str(temp_scale))}")
                # PSU
                for idx, psu_oid in enumerate(psu_oids, 1):
                    lines.extend([
                        "",
                        "  [[inputs.snmp.field]]",
                        f"    name = {self._toml(f'psu_status_{idx}')}",
                        f"    oid = {self._toml(psu_oid)}",
                    ])
                # Ventiladores
                for idx, fan_oid in enumerate(fan_oids, 1):
                    lines.extend([
                        "",
                        "  [[inputs.snmp.field]]",
                        f"    name = {self._toml(f'fan_status_{idx}')}",
                        f"    oid = {self._toml(fan_oid)}",
                    ])
                # Clientes (para APs)
                if clients_oid:
                    lines.extend([
                        "",
                        "  [[inputs.snmp.field]]",
                        f"    name = {self._toml('clients_connected')}",
                        f"    oid = {self._toml(clients_oid)}",
                    ])
                bucket.append("\n".join(lines))
            elif item["protocol"] == "gNMI":
                item = self._decode_gnmi_fields(item)
                skip_verify = "true" if item["gnmi_tls_skip_verify"] else "false"
                sample_interval = f"{max(5, min(300, item['gnmi_sample_interval']))}s"
                pass_var = f"{env_prefix}_PASS"
                lines = [
                    "[[inputs.gnmi]]",
                    f"  addresses = [{self._toml(f'{item['management_ip']}:{item['monitoring_port']}')}]",
                    f"  username = {self._toml(item['username'])}",
                    f"  password = \"${{{pass_var}}}\"",
                    # Telegraf 1.40 usa tls_enable; enable_tls no existe y rompe el archivo.
                    "  tls_enable = true",
                    f"  insecure_skip_verify = {skip_verify}",
                    '  encoding = "json_ietf"',
                    '  redial = "10s"',
                ]
                # Agregar rutas de certificados TLS si no se omite verificación
                if not item["gnmi_tls_skip_verify"]:
                    lines.extend([
                        '  tls_ca = "/var/lib/oti-app-data/pki/ca.crt"',
                        '  tls_cert = "/var/lib/oti-app-data/pki/telegraf.crt"',
                        '  tls_key = "/var/lib/oti-app-data/pki/telegraf.key"',
                    ])
                lines.append("  [inputs.gnmi.tags]")
                if secrets.get("password"):
                    secrets_map[pass_var] = secrets["password"]
                lines.extend(f"    {key} = {self._toml(value)}" for key, value in tags.items())
                for index, raw_path in enumerate(item["gnmi_paths"], start=1):
                    origin, sub_path = _parse_gnmi_subscription(raw_path)
                    sub_name = _gnmi_measurement(sub_path)
                    lines.extend([
                        "",
                        "  [[inputs.gnmi.subscription]]",
                        f"    name = {self._toml(sub_name)}",
                        f"    origin = {self._toml(origin)}",
                        f"    path = {self._toml(_gnmi_subscription_path(sub_path))}",
                        '    subscription_mode = "sample"',
                        f"    sample_interval = {self._toml(sample_interval)}",
                    ])
                bucket.append("\n".join(lines))
            elif item["protocol"] == "RESTCONF API":
                url = f"https://{item['management_ip']}:{item['monitoring_port']}/restconf/data"
                pass_var = f"{env_prefix}_PASS"
                lines = [
                    "[[inputs.http]]",
                    f"  urls = [{self._toml(url)}]",
                    f"  username = {self._toml(item['username'])}",
                    f"  password = \"${{{pass_var}}}\"",
                    '  timeout = "5s"',
                    '  name_override = "oti_device"',
                    '  data_format = "json"',
                    # TLS config para RESTCONF (HTTPS) usando PKI interna
                    '  tls_ca = "/var/lib/oti-app-data/pki/ca.crt"',
                    '  tls_cert = "/var/lib/oti-app-data/pki/telegraf.crt"',
                    '  tls_key = "/var/lib/oti-app-data/pki/telegraf.key"',
                    "  [inputs.http.tags]",
                ]
                if secrets.get("password"):
                    secrets_map[pass_var] = secrets["password"]
                lines.extend(f"    {key} = {self._toml(value)}" for key, value in tags.items())
                bucket.append("\n".join(lines))
        for index in range(total_shards):
            directory = self.data_dir / ("telegraf.d" if index == 0 else f"telegraf-{index + 1}.d")
            directory.mkdir(parents=True, exist_ok=True)
            content = "\n\n".join(buckets[index]) + ("\n" if buckets[index] else "")
            self._write_telegraf_config(directory / "equipment.conf", content)

        # Escribir archivo de secretos para Telegraf (compartido por los colectores)
        if secrets_map:
            self._write_telegraf_secrets(secrets_map)
        # Los checks sintéticos se generan una sola vez (shard 0) para no duplicar muestras.
        self._write_synthetic_conf()

    def generate_bulk_template(self) -> str:
        """
        Genera una plantilla CSV para importación masiva de equipos.
        Incluye encabezados claros y 2 filas de ejemplo (Switch Cisco y AP TP-Link).
        """
        headers = [
            "hostname", "tipo", "marca", "modelo", "vendor_profile", "facultad_zona",
            "ip_gestion", "subred_vlan", "protocolo", "puerto", "comunidad_snmp",
            "usuario", "password", "rol"
        ]
        
        # Ejemplos comentados
        example_switch = [
            "SW-CORE-01", "Switch", "Cisco", "Catalyst 9300", "cisco-ios-xe", "FISI",
            "10.40.0.10", "VLAN 40", "SNMPv2c", "161", "public", "", "", "Core"
        ]
        example_ap = [
            "AP-EDIFICIO-A", "Access Point", "TP-Link", "EAP670", "tp-link-omada-eap", "FCV",
            "10.40.1.10", "VLAN 41", "SNMPv2c", "161", "public", "", "", "AP"
        ]
        
        # Usar csv.writer para manejar comillas y escapes correctamente
        import io
        output = io.StringIO(newline='')  # Evita \r en Windows
        writer = csv.writer(output)
        writer.writerow(headers)
        writer.writerow(example_switch)
        writer.writerow(example_ap)
        
        return output.getvalue()

    def bulk_import_equipment(
        self,
        items: list[dict],
        dry_run: bool = False,
        user_id: int | None = None
    ) -> dict:
        """
        Importa múltiples equipos en una transacción.
        
        Args:
            items: Lista de diccionarios con datos de equipos (formato CSV mapeado)
            dry_run: Si True, solo valida sin guardar
            user_id: ID del usuario que realiza la importación (para auditoría)
        
        Returns:
            Dict con: total, created, updated, failed, errors[]
        """
        self._ensure_initialized()
        
        # Cargar perfiles de fabricante y facultades/zonas para validación
        vendor_profiles = self._load_vendor_profiles()
        with self.db() as con:
            faculties = {row["name"]: row["id"] for row in con.execute("SELECT id, name FROM faculties")}
            zones = {row["name"]: row["id"] for row in con.execute("SELECT id, name FROM zones")}
        
        # Mapeo de facultades/zones por nombre
        faculty_zone_map = {**faculties, **zones}
        
        results = {
            "total": len(items),
            "created": 0,
            "updated": 0,
            "failed": 0,
            "errors": []
        }
        
        # Validar todas las filas primero
        validated_items = []
        for idx, item in enumerate(items):
            row_num = idx + 1  # 1-indexed para reporte
            try:
                validated = self._validate_bulk_item(item, vendor_profiles, faculty_zone_map, row_num)
                validated_items.append(validated)
            except ValueError as e:
                results["failed"] += 1
                results["errors"].append({
                    "row": row_num,
                    "hostname": item.get("hostname", ""),
                    "error": str(e)
                })
        
        if dry_run:
            # Solo validación, no guardar
            results["validated"] = len(validated_items)
            return results
        
        # Procesar items válidos en una transacción
        if validated_items:
            with self.db() as con:
                for validated in validated_items:
                    try:
                        # Verificar si existe por management_ip + monitoring_port
                        existing = con.execute(
                            "SELECT id FROM equipment WHERE management_ip=? AND monitoring_port=?",
                            (validated["management_ip"], validated["monitoring_port"])
                        ).fetchone()
                        
                        # Preparar secretos
                        secrets = {}
                        if validated["protocol"] == "SNMPv2c" and validated.get("community"):
                            secrets["community"] = validated["community"]
                        elif validated["protocol"] == "SNMPv3":
                            if validated.get("auth_password"):
                                secrets["auth_password"] = validated["auth_password"]
                            if validated.get("privacy_password"):
                                secrets["privacy_password"] = validated["privacy_password"]
                        elif validated["protocol"] in ("gNMI", "RESTCONF API") and not validated.get("controller_id"):
                            if validated.get("password"):
                                secrets["password"] = validated["password"]
                        
                        cipher = self._encrypt(secrets)
                        now = time.time()
                        
                        fields = (
                            validated["name"], validated["equipment_type"], validated["role"],
                            validated["vendor"], validated["model"], validated["faculty"],
                            validated["management_ip"], validated["subnet_or_vlan"],
                            validated["monitoring_port"], validated["protocol"],
                            validated.get("cpu_oid"), validated.get("temperature_oid"),
                            int(validated.get("gnmi_tls_skip_verify", False)),
                            validated.get("gnmi_sample_interval", 10),
                            json.dumps(validated.get("gnmi_paths", DEFAULT_GNMI_PATHS), ensure_ascii=True),
                            validated.get("username", ""), validated.get("controller_id"),
                            validated.get("vendor_profile", "generic"), cipher, now
                        )
                        
                        if existing:
                            # Actualizar
                            device_id = existing["id"]
                            con.execute(
                                """UPDATE equipment SET name=?,equipment_type=?,role=?,vendor=?,model=?,
                                faculty=?,management_ip=?,subnet_or_vlan=?,monitoring_port=?,protocol=?,
                                cpu_oid=?,temperature_oid=?,gnmi_tls_skip_verify=?,gnmi_sample_interval=?,
                                gnmi_paths=?,username=?,controller_id=?,vendor_profile=?,secret_cipher=?,updated_at=? WHERE id=?""",
                                (*fields, device_id)
                            )
                            results["updated"] += 1
                        else:
                            # Insertar nuevo
                            device_id = str(uuid4())
                            con.execute(
                                """INSERT INTO equipment(id,name,equipment_type,role,vendor,model,faculty,
                                management_ip,subnet_or_vlan,monitoring_port,protocol,cpu_oid,temperature_oid,
                                gnmi_tls_skip_verify,gnmi_sample_interval,gnmi_paths,
                                username,controller_id,vendor_profile,secret_cipher,
                                last_probe,last_probe_status,controller_state,connected_clients,
                                created_at,updated_at)
                                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                                (device_id, *fields[:-1], None, 'unknown', '', None, now, now)
                            )
                            results["created"] += 1
                        
                    except Exception as e:
                        results["failed"] += 1
                        results["errors"].append({
                            "row": validated.get("_row_num", 0),
                            "hostname": validated.get("name", ""),
                            "error": f"Error de base de datos: {str(e)}"
                        })
            
            # Regenerar Telegraf una sola vez al final
            if results["created"] > 0 or results["updated"] > 0:
                # No llamar regenerate_telegraf aquí para evitar problemas de concurrencia
                # Se llamará después del commit
                pass
        
        # Regenerar Telegraf después de la transacción
        if results["created"] > 0 or results["updated"] > 0:
            self.regenerate_telegraf()
        
        return results

    def _validate_bulk_item(self, item: dict, vendor_profiles: dict, faculty_zone_map: dict, row_num: int) -> dict:
        """Valida un item de importación masiva y retorna datos normalizados."""
        # Mapeo de campos CSV a campos internos
        hostname = item.get("hostname", "").strip()
        if not hostname:
            raise ValueError("Falta hostname")
        
        tipo = item.get("tipo", "").strip()
        if tipo not in ("Switch", "Access Point"):
            raise ValueError(f"Tipo inválido: {tipo}. Debe ser 'Switch' o 'Access Point'")
        
        marca = item.get("marca", "").strip()
        if not marca:
            raise ValueError("Falta marca")
        
        modelo = item.get("modelo", "").strip()
        
        vendor_profile = item.get("vendor_profile", "generic").strip()
        if vendor_profile not in vendor_profiles:
            raise ValueError(f"vendor_profile inválido: {vendor_profile}")
        
        # Validar que el vendor_profile coincida con el tipo de dispositivo
        profile = vendor_profiles[vendor_profile]
        device_type = "switch" if tipo == "Switch" else "ap"
        if profile.get("device_type") not in (device_type, "both"):
            raise ValueError(f"vendor_profile {vendor_profile} no es compatible con {tipo}")
        
        facultad_zona = item.get("facultad_zona", "").strip()
        if not facultad_zona:
            raise ValueError("Falta facultad/zona")
        if facultad_zona not in faculty_zone_map:
            raise ValueError(f"Facultad/Zona no encontrada: {facultad_zona}")
        
        management_ip = item.get("ip_gestion", "").strip()
        if not management_ip:
            raise ValueError("Falta IP de gestión")
        try:
            management_ip = str(ip_address(management_ip))
        except ValueError:
            raise ValueError(f"IP de gestión inválida: {management_ip}")
        
        subnet_or_vlan = item.get("subred_vlan", "").strip()
        if not subnet_or_vlan:
            raise ValueError("Falta subred/VLAN")
        
        protocolo = item.get("protocolo", "").strip()
        if protocolo not in ("gNMI", "SNMPv2c", "SNMPv3", "RESTCONF API"):
            raise ValueError(f"Protocolo inválido: {protocolo}")
        
        try:
            monitoring_port = int(item.get("puerto", "57400"))
        except ValueError:
            raise ValueError(f"Puerto inválido: {item.get('puerto')}")
        
        # Validar credenciales según protocolo
        comunidad_snmp = item.get("comunidad_snmp", "").strip()
        username = item.get("usuario", "").strip()
        password = item.get("password", "").strip()
        
        if protocolo == "SNMPv2c" and not comunidad_snmp:
            raise ValueError("SNMPv2c requiere comunidad_snmp")
        if protocolo == "SNMPv3":
            auth_password = item.get("password", "").strip()  # En CSV usamos password para auth
            privacy_password = item.get("privacy_password", "").strip()
            if not username or not auth_password or not privacy_password:
                raise ValueError("SNMPv3 requiere usuario, auth_password y privacy_password")
        if protocolo in ("gNMI", "RESTCONF API") and not username and not password:
            raise ValueError(f"{protocolo} requiere usuario y contraseña")
        
        # Determinar rol según tipo
        rol = item.get("rol", "").strip()
        if tipo == "Switch" and rol not in ("Core", "Distribución", "Acceso"):
            rol = "Acceso"
        elif tipo == "Access Point" and rol != "AP":
            rol = "AP"
        
        # gNMI paths por defecto
        gnmi_paths = DEFAULT_GNMI_PATHS
        
        return {
            "_row_num": row_num,
            "name": hostname,
            "equipment_type": tipo,
            "role": rol,
            "vendor": marca,
            "model": modelo,
            "faculty": facultad_zona,
            "management_ip": management_ip,
            "subnet_or_vlan": subnet_or_vlan,
            "monitoring_port": monitoring_port,
            "protocol": protocolo,
            "gnmi_tls_skip_verify": item.get("gnmi_tls_skip_verify", "false").lower() == "true",
            "gnmi_sample_interval": int(item.get("gnmi_sample_interval", "10")),
            "gnmi_paths": gnmi_paths,
            "cpu_oid": item.get("cpu_oid") or None,
            "temperature_oid": item.get("temperature_oid") or None,
            "username": username,
            "community": comunidad_snmp,
            "password": password,
            "auth_password": item.get("auth_password", "").strip() if protocolo == "SNMPv3" else None,
            "privacy_password": item.get("privacy_password", "").strip() if protocolo == "SNMPv3" else None,
            "controller_id": None,
            "vendor_profile": vendor_profile,
        }

    async def verify_equipment_metrics(self, device_id: str, timeout_s: int = 15, http: httpx.AsyncClient | None = None) -> dict:
        """
        Verifica si el equipo está reportando métricas en Prometheus tras onboarding/regeneración.
        Retorna un dict con: status (ok|partial|unreachable), reachable (bool), metrics_found (list), message (str).
        """
        self._ensure_initialized()
        item = self.get_equipment(device_id)
        if not item:
            return {
                "status": "unreachable",
                "reachable": False,
                "metrics_found": [],
                "message": "Equipo no encontrado en la base de datos."
            }

        # Usar cliente HTTP proporcionado o crear uno temporal
        close_client = False
        if http is None:
            http = httpx.AsyncClient(timeout=timeout_s)
            close_client = True

        try:
            prometheus_url = os.getenv('OTI_PROMETHEUS_URL', 'http://prometheus:9090')
            base_query = f'device_id="{device_id}"'

            # 1. Verificar alcanzabilidad (uptime > 0)
            reachable = False
            try:
                uptime_query = f'oti_device_uptime_centiseconds{{{base_query}}}'
                r = await http.get(f'{prometheus_url}/api/v1/query', params={'query': uptime_query}, timeout=timeout_s)
                r.raise_for_status()
                data = r.json()
                if data.get('status') == 'success' and data['data']['result']:
                    # Si hay resultado y el valor > 0, el equipo responde
                    val = float(data['data']['result'][0]['value'][1])
                    reachable = val > 0
            except (httpx.HTTPError, ValueError, KeyError, IndexError):
                reachable = False

            metrics_found = []

            if reachable:
                metrics_found.append("reachable")

                # 2. Verificar métricas de telemetría según protocolo y perfil
                if item["protocol"] in ("SNMPv2c", "SNMPv3"):
                    # CPU
                    try:
                        cpu_query = f'oti_device_cpu_percent{{{base_query}}}'
                        r = await http.get(f'{prometheus_url}/api/v1/query', params={'query': cpu_query}, timeout=timeout_s)
                        r.raise_for_status()
                        data = r.json()
                        if data.get('status') == 'success' and data['data']['result']:
                            metrics_found.append("cpu")
                    except (httpx.HTTPError, ValueError, KeyError):
                        pass

                    # Temperatura
                    try:
                        temp_query = f'oti_device_temperature_celsius{{{base_query}}}'
                        r = await http.get(f'{prometheus_url}/api/v1/query', params={'query': temp_query}, timeout=timeout_s)
                        r.raise_for_status()
                        data = r.json()
                        if data.get('status') == 'success' and data['data']['result']:
                            metrics_found.append("temperature")
                    except (httpx.HTTPError, ValueError, KeyError):
                        pass

                    # Interfaces (oper_status == 1)
                    try:
                        iface_query = f'count by(device_id) (oti_interface_oper_status{{{base_query},oper_status="1"}})'
                        r = await http.get(f'{prometheus_url}/api/v1/query', params={'query': iface_query}, timeout=timeout_s)
                        r.raise_for_status()
                        data = r.json()
                        if data.get('status') == 'success' and data['data']['result']:
                            metrics_found.append("interfaces")
                    except (httpx.HTTPError, ValueError, KeyError):
                        pass

                elif item["protocol"] == "gNMI":
                    # gNMI/OpenConfig se unifica al esquema OTI en Telegraf: la
                    # serie real de referencia es uptime (boot-time -> uptime).
                    try:
                        gnmi_query = f'count by(device_id) (oti_device_uptime_centiseconds{{{base_query}}})'
                        r = await http.get(f'{prometheus_url}/api/v1/query', params={'query': gnmi_query}, timeout=timeout_s)
                        r.raise_for_status()
                        data = r.json()
                        if data.get('status') == 'success' and data['data']['result']:
                            metrics_found.append("gnmi")
                    except (httpx.HTTPError, ValueError, KeyError):
                        pass

                elif item["protocol"] == "RESTCONF API":
                    # Para RESTCONF, verificar métrica HTTP
                    try:
                        http_query = f'oti_device_restconf_up{{{base_query}}}'
                        r = await http.get(f'{prometheus_url}/api/v1/query', params={'query': http_query}, timeout=timeout_s)
                        r.raise_for_status()
                        data = r.json()
                        if data.get('status') == 'success' and data['data']['result']:
                            metrics_found.append("restconf")
                    except (httpx.HTTPError, ValueError, KeyError):
                        pass

            # Determinar status
            if not reachable:
                status = "unreachable"
                message = (
                    "El equipo no responde. Verifique: IP de gestión, puerto de monitoreo, "
                    "credenciales (comunidad SNMP / usuario+contraseña) y conectividad de red."
                )
            elif len(metrics_found) <= 1:
                # Solo reachable, sin métricas de telemetría
                status = "partial"
                message = (
                    "El equipo es alcanzable pero no llegan métricas de telemetría. "
                    "Verifique: perfil de fabricante seleccionado, OIDs configurados (CPU/temperatura), "
                    "y que el equipo soporte las métricas solicitadas."
                )
            else:
                status = "ok"
                message = "Equipo verificado: responde y envía métricas de telemetría correctamente."

            return {
                "status": status,
                "reachable": reachable,
                "metrics_found": metrics_found,
                "message": message
            }

        finally:
            if close_client:
                await http.aclose()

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
