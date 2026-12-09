"""
Motor de construcción de topología de red (LLDP / CDP).
Consulta Prometheus y cruza con el inventario de EquipmentStore.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Optional
import httpx
import os
import logging

logger = logging.getLogger(__name__)


@dataclass
class TopologyNode:
    """Nodo en la topología de red."""
    id: str
    hostname: str
    ip: str
    tipo: Literal["switch", "ap", "controller", "external"]
    marca: str
    facultad_zona: str
    estado: Literal["up", "down", "unknown"]
    unmanaged: bool = False
    x: Optional[float] = None
    y: Optional[float] = None


@dataclass
class TopologyLink:
    """Enlace entre dos nodos en la topología."""
    source: str
    target: str
    local_port: str
    remote_port: str
    protocol: Literal["LLDP", "CDP"]
    estado: Literal["up", "down"]


@dataclass
class TopologyData:
    """Datos completos de la topología."""
    nodes: list[TopologyNode] = field(default_factory=list)
    links: list[TopologyLink] = field(default_factory=list)
    stats: dict = field(default_factory=dict)


class TopologyEngine:
    """Motor para construir la topología de red a partir de Prometheus e inventario."""
    
    def __init__(self, equipment_store, prometheus_urls: list[str]):
        self.equipment_store = equipment_store
        self.prometheus_urls = prometheus_urls
    
    async def _prom_query(self, query: str, timeout: float = 10.0) -> list:
        """Ejecuta una consulta en Prometheus con fallback entre URLs."""
        for url in self.prometheus_urls:
            try:
                async with httpx.AsyncClient(timeout=timeout) as client:
                    response = await client.get(
                        f"{url}/api/v1/query",
                        params={"query": query}
                    )
                    response.raise_for_status()
                    data = response.json()
                    if data.get("status") == "success":
                        return data["data"]["result"]
            except Exception as e:
                logger.warning(f"Error consultando {url}: {e}")
                continue
        return []
    
    async def _prom_query_range(self, query: str, start: str, end: str, step: str) -> list:
        """Ejecuta una consulta range en Prometheus."""
        for url in self.prometheus_urls:
            try:
                async with httpx.AsyncClient(timeout=15.0) as client:
                    response = await client.get(
                        f"{url}/api/v1/query_range",
                        params={"query": query, "start": start, "end": end, "step": step}
                    )
                    response.raise_for_status()
                    data = response.json()
                    if data.get("status") == "success":
                        return data["data"]["result"]
            except Exception as e:
                logger.warning(f"Error en query_range {url}: {e}")
                continue
        return []

    async def build_topology(self, facultad_zona: Optional[str] = None) -> TopologyData:
        """
        Construye la topología completa consultando Prometheus y cruzando con inventario.
        """
        # 1. Obtener todos los equipos del inventario
        inventory = self.equipment_store.list_equipment()
        
        # Filtrar por facultad/zona si se especifica
        if facultad_zona:
            inventory = [e for e in inventory if e.get("faculty") == facultad_zona]
        
        # 2. Obtener vecinos LLDP de Prometheus
        lldp_neighbors = await self._get_lldp_neighbors()
        
        # 3. Obtener vecinos CDP de Prometheus
        cdp_neighbors = await self._get_cdp_neighbors()
        
        # 4. Obtener estado de interfaces
        interface_status = await self._get_interface_status()
        
        # 5. Obtener uptime para determinar estado de nodos
        uptime_data = await self._get_uptime()
        
        # 6. Construir nodos
        nodes = self._build_nodes(inventory, uptime_data)
        
        # 7. Construir enlaces deduplicados
        links = self._build_links(
            inventory, lldp_neighbors, cdp_neighbors, interface_status, nodes
        )
        
        # 8. Calcular estadísticas
        unmanaged_count = sum(1 for n in nodes if n.unmanaged)
        stats = {
            "total_nodes": len(nodes),
            "total_links": len(links),
            "unmanaged_neighbors": unmanaged_count,
            "by_type": {},
            "by_faculty": {}
        }
        
        for node in nodes:
            stats["by_type"][node.tipo] = stats["by_type"].get(node.tipo, 0) + 1
            stats["by_faculty"][node.facultad_zona] = stats["by_faculty"].get(node.facultad_zona, 0) + 1
        
        return TopologyData(nodes=nodes, links=links, stats=stats)
    
    async def _get_lldp_neighbors(self) -> list:
        """Obtiene vecinos LLDP de Prometheus."""
        # Consulta para obtener todos los datos de vecinos LLDP
        results = await self._prom_query('oti_lldp_neighbor')
        neighbors = []
        
        for result in results:
            metric = result.get("metric", {})
            neighbors.append({
                "device_id": metric.get("device_id"),
                "lldp_rem_chassis_id": metric.get("lldp_rem_chassis_id"),
                "lldp_rem_port_id": metric.get("lldp_rem_port_id"),
                "lldp_rem_port_desc": metric.get("lldp_rem_port_desc"),
                "lldp_rem_sys_name": metric.get("lldp_rem_sys_name"),
                "lldp_rem_sys_desc": metric.get("lldp_rem_sys_desc"),
                "lldp_rem_index": metric.get("lldp_rem_index"),
            })
        
        # Obtener management addresses
        mgmt_results = await self._prom_query('oti_lldp_mgmt_addr')
        mgmt_addrs = {}
        for result in mgmt_results:
            metric = result.get("metric", {})
            key = (metric.get("device_id"), metric.get("lldp_rem_index"))
            mgmt_addrs[key] = metric.get("lldp_rem_mgmt_addr")
        
        # Agregar IPs de gestión a los vecinos
        for n in neighbors:
            key = (n.get("device_id"), n.get("lldp_rem_index"))
            if key in mgmt_addrs:
                n["mgmt_addr"] = mgmt_addrs[key]
        
        return neighbors
    
    async def _get_cdp_neighbors(self) -> list:
        """Obtiene vecinos CDP de Prometheus."""
        results = await self._prom_query('oti_cdp_neighbor')
        neighbors = []
        
        for result in results:
            metric = result.get("metric", {})
            neighbors.append({
                "device_id": metric.get("device_id"),
                "cdp_cache_device_id": metric.get("cdp_cache_device_id"),
                "cdp_cache_device_port": metric.get("cdp_cache_device_port"),
                "cdp_cache_platform": metric.get("cdp_cache_platform"),
                "cdp_cache_address": metric.get("cdp_cache_address"),
                "cdp_cache_interface": metric.get("cdp_cache_interface"),
                "cdp_cache_capabilities": metric.get("cdp_cache_capabilities"),
            })
        
        return neighbors
    
    async def _get_interface_status(self) -> dict:
        """Obtiene el estado operativo de las interfaces."""
        results = await self._prom_query('oti_interface_oper_status')
        status = {}
        
        for result in results:
            metric = result.get("metric", {})
            device_id = metric.get("device_id")
            if_index = metric.get("interface_index")
            oper_status = metric.get("oper_status")
            
            if device_id and if_index:
                key = (device_id, if_index)
                status[key] = oper_status == "1"  # 1 = up
        
        return status
    
    async def _get_uptime(self) -> dict:
        """Obtiene uptime de los equipos."""
        results = await self._prom_query('oti_device_uptime_centiseconds')
        uptime = {}
        
        for result in results:
            metric = result.get("metric", {})
            device_id = metric.get("device_id")
            value = result.get("value", [0, "0"])[1]
            uptime[device_id] = float(value) > 0
        
        return uptime
    
    def _build_nodes(self, inventory: list[dict], uptime_data: dict) -> list[TopologyNode]:
        """Construye la lista de nodos a partir del inventario."""
        nodes = []
        node_map = {}  # Para búsqueda rápida por IP o hostname
        
        for item in inventory:
            device_id = item.get("id")
            is_up = uptime_data.get(device_id, False)
            
            # Determinar tipo para la topología
            tipo_map = {
                "Switch": "switch",
                "Access Point": "ap",
            }
            tipo = tipo_map.get(item.get("equipment_type"), "external")
            
            node = TopologyNode(
                id=device_id,
                hostname=item.get("name", ""),
                ip=item.get("management_ip", ""),
                tipo=tipo,
                marca=item.get("vendor", ""),
                facultad_zona=item.get("faculty", ""),
                estado="up" if is_up else "down",
                unmanaged=False
            )
            nodes.append(node)
            
            # Indexar para búsqueda
            if item.get("management_ip"):
                node_map[item["management_ip"]] = node
            if item.get("name"):
                node_map[item["name"].lower()] = node
        
        # Guardar mapa para uso posterior
        self._node_map = node_map
        
        return nodes
    
    def _build_links(self, inventory: list[dict], lldp_neighbors: list, 
                     cdp_neighbors: list, interface_status: dict, nodes: list[TopologyNode]) -> list[TopologyLink]:
        """Construye enlaces deduplicados desde LLDP y CDP."""
        links = []
        seen_links = set()  # Para deduplicación bidireccional
        
        # Crear mapa de nodos por IP y hostname para búsqueda de vecinos
        node_by_ip = {n.ip: n for n in nodes if n.ip}
        node_by_hostname = {n.hostname.lower(): n for n in nodes}
        
        # Procesar vecinos LLDP
        for nbr in lldp_neighbors:
            local_device_id = nbr.get("device_id")
            local_node = next((n for n in nodes if n.id == local_device_id), None)
            if not local_node:
                continue
            
            # Buscar nodo remoto por IP de gestión
            remote_ip = nbr.get("mgmt_addr")
            remote_node = node_by_ip.get(remote_ip) if remote_ip else None
            
            # Si no está por IP, buscar por hostname
            if not remote_node:
                remote_name = nbr.get("lldp_rem_sys_name", "").lower()
                remote_node = node_by_hostname.get(remote_name)
            
            # Si sigue sin encontrarse, crear nodo externo
            if not remote_node:
                remote_node = TopologyNode(
                    id=f"ext_{nbr.get('lldp_rem_chassis_id', 'unknown')}",
                    hostname=nbr.get("lldp_rem_sys_name", "Vecino LLDP"),
                    ip=nbr.get("mgmt_addr", ""),
                    tipo="external",
                    marca="",
                    facultad_zona=local_node.facultad_zona,
                    estado="unknown",
                    unmanaged=True
                )
                # Agregar a la lista de nodos si no existe
                if remote_node.id not in [n.id for n in nodes]:
                    nodes.append(remote_node)
                    node_by_ip[remote_node.ip] = remote_node
                    node_by_hostname[remote_node.hostname.lower()] = remote_node
            
            # Determinar puerto local
            local_port = nbr.get("lldp_rem_port_desc") or nbr.get("lldp_rem_port_id") or "puerto_desconocido"
            remote_port = nbr.get("lldp_rem_port_desc") or nbr.get("lldp_rem_port_id") or "puerto_desconocido"
            
            # Crear clave única para deduplicación (ordenado alfabéticamente)
            link_key = tuple(sorted([local_node.id, remote_node.id]))
            if link_key in seen_links:
                continue
            seen_links.add(link_key)
            
            # Estado del enlace: cruzado con estado de interfaz
            local_iface = nbr.get("lldp_rem_port_id")
            link_up = True
            if local_device_id and local_iface:
                link_up = interface_status.get((local_device_id, local_iface), True)
            
            links.append(TopologyLink(
                source=local_node.id,
                target=remote_node.id,
                local_port=local_port,
                remote_port=remote_port,
                protocol="LLDP",
                estado="up" if link_up else "down"
            ))
        
        # Procesar vecinos CDP (similar pero para Cisco)
        for nbr in cdp_neighbors:
            local_device_id = nbr.get("device_id")
            local_node = next((n for n in nodes if n.id == local_device_id), None)
            if not local_node:
                continue
            
            remote_ip = nbr.get("cdp_cache_address")
            remote_node = node_by_ip.get(remote_ip) if remote_ip else None
            
            if not remote_node:
                remote_name = nbr.get("cdp_cache_device_id", "").lower()
                remote_node = node_by_hostname.get(remote_name)
            
            if not remote_node:
                remote_node = TopologyNode(
                    id=f"ext_cdp_{nbr.get('cdp_cache_device_id', 'unknown')}",
                    hostname=nbr.get("cdp_cache_device_id", "Vecino CDP"),
                    ip=remote_ip or "",
                    tipo="external",
                    marca="Cisco",
                    facultad_zona=local_node.facultad_zona,
                    estado="unknown",
                    unmanaged=True
                )
                if remote_node.id not in [n.id for n in nodes]:
                    nodes.append(remote_node)
                    node_by_ip[remote_node.ip] = remote_node
                    node_by_hostname[remote_node.hostname.lower()] = remote_node
            
            local_port = nbr.get("cdp_cache_interface") or "puerto_desconocido"
            remote_port = nbr.get("cdp_cache_device_port") or "puerto_desconocido"
            
            link_key = tuple(sorted([local_node.id, remote_node.id]))
            if link_key in seen_links:
                continue
            seen_links.add(link_key)
            
            # Verificar estado de interfaz local
            local_iface = nbr.get("cdp_cache_interface")
            link_up = True
            if local_device_id and local_iface:
                link_up = interface_status.get((local_device_id, local_iface), True)
            
            links.append(TopologyLink(
                source=local_node.id,
                target=remote_node.id,
                local_port=local_port,
                remote_port=remote_port,
                protocol="CDP",
                estado="up" if link_up else "down"
            ))
        
        return links


async def build_topology(equipment_store, prometheus_urls: list[str], facultad_zona: Optional[str] = None) -> TopologyData:
    """Función de conveniencia para construir la topología."""
    engine = TopologyEngine(equipment_store, prometheus_urls)
    return await engine.build_topology(facultad_zona)