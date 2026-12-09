"""Motor de correlación jerárquica y supresión en cascada de alertas.

La jerarquía se deduce del inventario institucional:

* ``rol``: Core > Distribución > Acceso > AP.
* ``faculty`` (facultad / zona).
* ``subnet_or_vlan``.
* Enlaces LLDP/CDP cuando la topología ya fue calculada.

El módulo es deliberadamente síncrono y sin dependencias de FastAPI para poder
usarse tanto desde el webhook de Grafana como desde los traps SNMP y el monitor
de conectividad.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Optional
import time
import unicodedata

ROOT_ROLES = {"core", "distribucion"}
CONNECTIVITY_EVENTS = {
    "unreachable", "link_down", "linkdown", "device_down", "devicedown",
    "down", "sin_respuesta", "caido", "caida",
}
CONNECTIVITY_NAME_HINTS = (
    "sin respuesta", "device down", "devicedown", "unreachable",
    "enlace caído", "enlace caido", "link down", "linkdown", "equipo caído",
    "equipo caido", "nodo caído", "nodo caido",
)


def _plain(value: Any) -> str:
    """Minúsculas sin acentos para comparar roles y textos del inventario."""
    text = unicodedata.normalize("NFKD", str(value or ""))
    return "".join(char for char in text if not unicodedata.combining(char)).strip().lower()


def normalize_role(role: Any, equipment_type: Any = "") -> str:
    value = _plain(role)
    if value in {"core", "nucleo", "núcleo"}:
        return "core"
    if value in {"distribucion", "distribution", "distribución"}:
        return "distribucion"
    if value in {"acceso", "access"}:
        return "acceso"
    if value in {"ap", "access point", "punto de acceso", "wifi"}:
        return "ap"
    if _plain(equipment_type) in {"access point", "ap", "punto de acceso"}:
        return "ap"
    return value


def role_rank(role: Any, equipment_type: Any = "") -> int:
    return {"core": 3, "distribucion": 2, "acceso": 1, "ap": 0}.get(
        normalize_role(role, equipment_type), 0
    )


def role_label(role: Any, equipment_type: Any = "") -> str:
    normalized = normalize_role(role, equipment_type)
    return {
        "core": "Core",
        "distribucion": "Distribución",
        "acceso": "Acceso",
        "ap": "AP",
    }.get(normalized, str(role or equipment_type or "Equipo"))


def is_connectivity_alert(labels: Mapping[str, Any], alertname: str = "") -> bool:
    """Determina si una alerta representa una caída de conectividad."""
    event = _plain(labels.get("oti_event", ""))
    trap = _plain(labels.get("trap_name", ""))
    alertname = _plain(alertname or labels.get("alertname", ""))
    if event in CONNECTIVITY_EVENTS or trap in {"linkdown", "unreachable"}:
        return True
    return any(hint in alertname for hint in CONNECTIVITY_NAME_HINTS)


@dataclass(frozen=True)
class Device:
    id: str
    hostname: str
    ip: str
    role: str
    faculty: str
    subnet: str
    equipment_type: str

    @property
    def normalized_role(self) -> str:
        return normalize_role(self.role, self.equipment_type)

    @property
    def rank(self) -> int:
        return role_rank(self.role, self.equipment_type)

    @property
    def is_switch(self) -> bool:
        return _plain(self.equipment_type) != "access point" and self.normalized_role != "ap"

    @property
    def label(self) -> str:
        return role_label(self.role, self.equipment_type)

    def as_ref(self) -> dict[str, str]:
        return {
            "device_id": self.id,
            "hostname": self.hostname,
            "faculty": self.faculty,
            "role": self.label,
        }

    def as_event(self) -> dict[str, Any]:
        return {
            **self.as_ref(),
            "subnet_or_vlan": self.subnet,
            "management_ip": self.ip,
            "equipment_type": self.equipment_type,
        }

    @classmethod
    def from_record(cls, item: Mapping[str, Any]) -> "Device":
        return cls(
            id=str(item.get("id", "")),
            hostname=str(item.get("name") or item.get("hostname") or ""),
            ip=str(item.get("management_ip") or item.get("ip") or ""),
            role=str(item.get("role") or ""),
            faculty=str(item.get("faculty") or item.get("facultad_zona") or ""),
            subnet=str(item.get("subnet_or_vlan") or item.get("subnet") or ""),
            equipment_type=str(item.get("equipment_type") or item.get("tipo") or ""),
        )


@dataclass
class CorrelationDecision:
    """Resultado de evaluar una alerta contra la jerarquía."""

    is_root_cause: bool = False
    suppressed: bool = False
    root: Optional[Device] = None
    reason: Optional[str] = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "is_root_cause": self.is_root_cause,
            "suppressed": self.suppressed,
            "suppressed_by": self.root.as_ref() if self.root else None,
            "correlation_reason": self.reason,
        }


class CorrelationEngine:
    """Construye y consulta la jerarquía de dependencias entre equipos."""

    def __init__(self, equipment_store=None, grace_seconds: Optional[float] = None):
        self.equipment_store = equipment_store
        self.grace_seconds = float(grace_seconds if grace_seconds is not None else 75)
        self._devices: dict[str, Device] = {}
        self._by_name: dict[str, Device] = {}
        self._by_ip: dict[str, Device] = {}
        self._parent: dict[str, Optional[str]] = {}
        self._children: dict[str, list[str]] = defaultdict(list)
        self._links: dict[str, set[str]] = defaultdict(set)
        self._loaded_at = 0.0

    # ------------------------------------------------------------------
    # Carga y enlaces
    # ------------------------------------------------------------------
    def refresh(self, force: bool = False) -> None:
        if not self.equipment_store:
            return
        now = time.time()
        if not force and self._devices and now - self._loaded_at < 5:
            return
        records = self.equipment_store.list_equipment()
        devices: dict[str, Device] = {}
        by_name: dict[str, Device] = {}
        by_ip: dict[str, Device] = {}
        for record in records:
            try:
                device = Device.from_record(record)
            except Exception:
                continue
            if not device.id:
                continue
            devices[device.id] = device
            if device.hostname:
                by_name[_plain(device.hostname)] = device
            if device.ip:
                by_ip[device.ip] = device
        self._devices = devices
        self._by_name = by_name
        self._by_ip = by_ip
        self._parent = {}
        self._children = defaultdict(list)
        for device in devices.values():
            parent = self._choose_parent(device, devices)
            self._parent[device.id] = parent.id if parent else None
            if parent:
                self._children[parent.id].append(device.id)
        self._loaded_at = now

    def _choose_parent(self, device: Device, devices: Mapping[str, Device]) -> Optional[Device]:
        """Elige el vecino aguas arriba más cercano y determinista."""
        candidates = [
            other for other in devices.values()
            if other.id != device.id
            and other.rank > device.rank
            and _plain(other.faculty) == _plain(device.faculty)
        ]
        if not candidates:
            return None
        linked = {item for item in self._links.get(device.id, set())}
        if linked:
            linked_candidates = [item for item in candidates if item.id in linked]
            if linked_candidates:
                candidates = linked_candidates
        same_subnet = [
            item for item in candidates
            if device.subnet and _plain(item.subnet) == _plain(device.subnet)
        ]
        if same_subnet:
            candidates = same_subnet
        # El salto inmediato aguas arriba: Acceso -> Distribución -> Core.
        return sorted(candidates, key=lambda item: (item.rank, _plain(item.hostname), item.id))[0]

    def set_links(self, links: Iterable[Any]) -> None:
        """Registra enlaces LLDP/CDP para desempatar la jerarquía."""
        adjacency: dict[str, set[str]] = defaultdict(set)
        for link in links or []:
            if isinstance(link, Mapping):
                source = link.get("source")
                target = link.get("target")
            else:
                source = getattr(link, "source", None)
                target = getattr(link, "target", None)
            if not source or not target:
                continue
            adjacency[str(source)].add(str(target))
            adjacency[str(target)].add(str(source))
        self._links = adjacency
        # Forzar reconstrucción para aplicar los enlaces recién conocidos.
        self._loaded_at = 0.0
        self.refresh(force=True)

    # ------------------------------------------------------------------
    # Consultas
    # ------------------------------------------------------------------
    def resolve(self, labels: Optional[Mapping[str, Any]] = None, *, ident: Optional[str] = None) -> Optional[Device]:
        labels = labels or {}
        candidates = [
            ident,
            labels.get("device_id"),
            labels.get("device"),
            labels.get("hostname"),
            labels.get("management_ip"),
            labels.get("ip"),
        ]
        for value in candidates:
            if not value:
                continue
            value = str(value)
            if value in self._devices:
                return self._devices[value]
            if value in self._by_ip:
                return self._by_ip[value]
            if _plain(value) in self._by_name:
                return self._by_name[_plain(value)]
        return None

    def parent_of(self, device_id: str) -> Optional[Device]:
        parent_id = self._parent.get(device_id)
        return self._devices.get(parent_id) if parent_id else None

    def children_of(self, device_id: str) -> list[Device]:
        return [self._devices[item] for item in self._children.get(device_id, []) if item in self._devices]

    def descendants(self, device_id: str) -> list[Device]:
        output: list[Device] = []
        pending = list(self._children.get(device_id, []))
        seen: set[str] = set()
        while pending:
            item = pending.pop(0)
            if item in seen:
                continue
            seen.add(item)
            device = self._devices.get(item)
            if device:
                output.append(device)
                pending.extend(self._children.get(item, []))
        return output

    def ancestors(self, device_id: str) -> list[Device]:
        output: list[Device] = []
        seen: set[str] = set()
        current = self._parent.get(device_id)
        while current and current not in seen:
            seen.add(current)
            device = self._devices.get(current)
            if not device:
                break
            output.append(device)
            current = self._parent.get(current)
        return output

    def is_root_candidate(self, device: Device) -> bool:
        """Core/Distribución o cualquier switch con dependientes aguas abajo."""
        if device.normalized_role in ROOT_ROLES:
            return True
        return bool(self._children.get(device.id)) and device.is_switch

    def relationship(self, child: Device, root: Device) -> Optional[str]:
        """Motivo por el que ``child`` depende de ``root``, o ``None``."""
        if child.id == root.id or _plain(child.faculty) != _plain(root.faculty):
            return None
        if root.id in {item.id for item in self.ancestors(child.id)}:
            if child.subnet and _plain(child.subnet) == _plain(root.subnet):
                return "dependencia jerárquica y misma subred/VLAN"
            return "dependencia jerárquica en la misma facultad/zona"
        if child.subnet and _plain(child.subnet) == _plain(root.subnet):
            return "misma facultad/zona y subred/VLAN"
        if root.id in self._links.get(child.id, set()):
            return "enlace LLDP/CDP directo"
        return None

    def choose_root(self, child: Device, active_roots: Iterable[Device]) -> tuple[Optional[Device], Optional[str]]:
        """Elige la causa raíz activa más cercana que afecta al hijo."""
        options = []
        for root in active_roots:
            reason = self.relationship(child, root)
            if not reason:
                continue
            distance = 0
            for index, ancestor in enumerate(self.ancestors(child.id), start=1):
                if ancestor.id == root.id:
                    distance = index
                    break
            if distance == 0:
                distance = 100
            options.append((distance, -root.rank, _plain(root.hostname), root, reason))
        if not options:
            return None, None
        _, _, _, root, reason = sorted(options, key=lambda item: item[:3])[0]
        return root, reason

    def snapshot(self) -> dict[str, Any]:
        self.refresh()
        return {
            "devices": {key: value.as_event() for key, value in self._devices.items()},
            "parents": {key: value for key, value in self._parent.items() if value},
            "children": {key: list(value) for key, value in self._children.items()},
            "grace_seconds": self.grace_seconds,
        }
