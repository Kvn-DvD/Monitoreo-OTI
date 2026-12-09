#!/usr/bin/env python3
"""
Script CLI para importación masiva de inventario desde fuentes externas.
Compatible con: CSV, NetBox, Nornir.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from pathlib import Path
from typing import Optional

try:
    import requests
    REQUESTS_AVAILABLE = True
except ImportError:
    REQUESTS_AVAILABLE = False

try:
    import yaml
    YAML_AVAILABLE = True
except ImportError:
    YAML_AVAILABLE = False


def parse_csv(file_path: Path) -> list[dict]:
    """Parsea un archivo CSV y retorna lista de diccionarios."""
    with open(file_path, 'r', encoding='utf-8') as f:
        reader = csv.DictReader(f)
        return [row for row in reader]


def parse_netbox(url: str, token: str) -> list[dict]:
    """
    Obtiene dispositivos de NetBox y los mapea al formato OTI.
    Requiere: primary_ip4, device_role, device_type.manufacturer, site.
    """
    if not REQUESTS_AVAILABLE:
        raise RuntimeError("requests no está instalado. pip install requests")
    
    headers = {"Authorization": f"Token {token}", "Accept": "application/json"}
    devices = []
    page = 1
    
    while True:
        resp = requests.get(f"{url}/api/dcim/devices/", headers=headers, params={"limit": 100, "page": page}, timeout=30)
        resp.raise_for_status()
        data = resp.json()
        
        for device in data.get("results", []):
            # Solo dispositivos con IP primaria
            primary_ip = device.get("primary_ip4")
            if not primary_ip:
                continue
            
            ip_address = primary_ip.get("address", "").split("/")[0]
            
            # Mapear rol
            role_map = {
                "core": "Core",
                "distribution": "Distribución",
                "access": "Acceso",
                "ap": "AP",
            }
            role_name = device.get("device_role", {}).get("slug", "").lower()
            role = role_map.get(role_name, "Acceso")
            
            # Mapear fabricante
            manufacturer = device.get("device_type", {}).get("manufacturer", {}).get("slug", "").lower()
            vendor = manufacturer.title() if manufacturer else "Genérico"
            
            # Mapear modelo
            model = device.get("device_type", {}).get("model", "")
            
            # Mapear sitio (facultad/zona)
            site = device.get("site", {}).get("name", "Sin asignar")
            
            # Determinar tipo de equipo
            device_type = "Access Point" if role == "AP" else "Switch"
            
            # Determinar protocolo por defecto según fabricante
            protocol_map = {
                "cisco": "SNMPv2c",
                "aruba": "SNMPv2c",
                "huawei": "SNMPv2c",
                "juniper": "SNMPv2c",
                "mikrotik": "SNMPv2c",
                "tp-link": "SNMPv2c",
            }
            protocol = protocol_map.get(vendor.lower(), "SNMPv2c")
            
            devices.append({
                "hostname": device.get("name", ""),
                "tipo": device_type,
                "marca": vendor,
                "modelo": model,
                "vendor_profile": "generic",  # Se puede mejorar con mapeo específico
                "facultad_zona": site,
                "ip_gestion": ip_address,
                "subred_vlan": "VLAN 40",
                "protocolo": protocol,
                "puerto": "161" if protocol.startswith("SNMP") else "57400",
                "comunidad_snmp": "public",
                "usuario": "",
                "password": "",
                "rol": role,
            })
        
        if not data.get("next"):
            break
        page += 1
    
    return devices


def parse_nornir(file_path: Path) -> list[dict]:
    """Parsea inventario YAML de Nornir."""
    if not YAML_AVAILABLE:
        raise RuntimeError("PyYAML no está instalado. pip install pyyaml")
    
    with open(file_path, 'r', encoding='utf-8') as f:
        data = yaml.safe_load(f)
    
    devices = []
    for hostname, host_data in data.items():
        # Nornir standard inventory structure
        platform = host_data.get("platform", "").lower()
        vendor = platform.title() if platform else "Genérico"
        
        # Mapear plataforma a vendor_profile
        vendor_profile_map = {
            "ios": "cisco-ios-xe",
            "nxos": "cisco-nxos",
            "eos": "generic-rfc",
            "junos": "juniper-junos",
            "routeros": "mikrotik-routeros",
        }
        vendor_profile = vendor_profile_map.get(platform, "generic-rfc")
        
        # IP de gestión
        management_ip = host_data.get("hostname") or host_data.get("host", "")
        
        # Puerto
        port = host_data.get("port", 22)
        
        # Credenciales
        username = host_data.get("username", "")
        password = host_data.get("password", "")
        
        # Determinar tipo (asumimos Switch por defecto)
        device_type = "Switch"
        role = host_data.get("data", {}).get("role", "Acceso")
        
        devices.append({
            "hostname": hostname,
            "tipo": device_type,
            "marca": vendor,
            "modelo": host_data.get("data", {}).get("model", ""),
            "vendor_profile": vendor_profile,
            "facultad_zona": host_data.get("data", {}).get("site", "Sin asignar"),
            "ip_gestion": management_ip,
            "subred_vlan": host_data.get("data", {}).get("vlan", "VLAN 40"),
            "protocolo": "SNMPv2c",
            "puerto": "161",
            "comunidad_snmp": "public",
            "usuario": username,
            "password": password,
            "rol": role,
        })
    
    return devices


def validate_items(items: list[dict]) -> tuple[list[dict], list[dict]]:
    """
    Valida items y retorna (válidos, errores).
    """
    valid = []
    errors = []
    
    for idx, item in enumerate(items):
        row_num = idx + 1
        try:
            # Validaciones básicas
            if not item.get("hostname"):
                raise ValueError("Falta hostname")
            if item.get("tipo") not in ("Switch", "Access Point"):
                raise ValueError(f"Tipo inválido: {item.get('tipo')}")
            if not item.get("ip_gestion"):
                raise ValueError("Falta IP de gestión")
            
            # Validar IP
            from ipaddress import ip_address
            ip_address(item["ip_gestion"])
            
            valid.append(item)
        except Exception as e:
            errors.append({
                "row": row_num,
                "hostname": item.get("hostname", ""),
                "error": str(e)
            })
    
    return valid, errors


def send_to_api(base_url: str, token: str, items: list[dict], dry_run: bool = False) -> dict:
    """Envía items al endpoint /api/equipment/bulk de OTI."""
    if not REQUESTS_AVAILABLE:
        raise RuntimeError("requests no está instalado. pip install requests")
    
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json"
    }
    
    url = f"{base_url.rstrip('/')}/api/equipment/bulk"
    if dry_run:
        url += "?dry_run=true"
    
    resp = requests.post(url, headers=headers, json={"items": items}, timeout=60)
    
    if resp.status_code == 401:
        raise RuntimeError("Token inválido o expirado")
    elif resp.status_code == 403:
        raise RuntimeError("Permisos insuficientes para importación masiva")
    elif resp.status_code != 200:
        raise RuntimeError(f"Error API: {resp.status_code} - {resp.text}")
    
    return resp.json()


def main():
    parser = argparse.ArgumentParser(description="Importación masiva de inventario a OTI Monitoreo")
    parser.add_argument("--source", choices=["csv", "netbox", "nornir"], required=True, help="Fuente de datos")
    parser.add_argument("--file", type=Path, help="Archivo CSV o YAML (para csv/nornir)")
    parser.add_argument("--url", help="URL de NetBox (para source=netbox)")
    parser.add_argument("--token", help="Token de API (NetBox o OTI)")
    parser.add_argument("--oti-url", default="http://localhost:8080", help="URL base de OTI Monitoreo")
    parser.add_argument("--oti-token", help="Token de API de OTI (requerido para envío a API)")
    parser.add_argument("--dry-run", action="store_true", help="Solo validar, no importar")
    parser.add_argument("--output", type=Path, help="Archivo JSON para guardar resultado")
    
    args = parser.parse_args()
    
    # Parsear según fuente
    items = []
    if args.source == "csv":
        if not args.file or not args.file.exists():
            parser.error("--file requerido para source=csv")
        items = parse_csv(args.file)
    elif args.source == "netbox":
        if not args.url or not args.token:
            parser.error("--url y --token requeridos para source=netbox")
        items = parse_netbox(args.url, args.token)
    elif args.source == "nornir":
        if not args.file or not args.file.exists():
            parser.error("--file requerido para source=nornir")
        items = parse_nornir(args.file)
    
    print(f"Leídos {len(items)} items de {args.source}")
    
    # Validar
    valid, errors = validate_items(items)
    print(f"Válidos: {len(valid)}, Errores: {len(errors)}")
    
    if errors:
        print("\nErrores de validación:")
        for err in errors:
            print(f"  Fila {err['row']}: {err['hostname']} - {err['error']}")
    
    if not valid:
        print("No hay items válidos para importar.")
        sys.exit(1)
    
    # Modo dry-run: solo mostrar qué se importaría
    if args.dry_run:
        print("\n--- DRY RUN ---")
        print(f"Se importarían {len(valid)} equipos:")
        for item in valid:
            print(f"  {item['hostname']} ({item['tipo']}) - {item['ip_gestion']} - {item['facultad_zona']}")
        if args.output:
            with open(args.output, 'w') as f:
                json.dump({"valid": valid, "errors": errors}, f, indent=2)
        return
    
    # Enviar a OTI API
    if not args.oti_token:
        parser.error("--oti-token requerido para importar (no dry-run)")
    
    print(f"\nEnviando {len(valid)} equipos a {args.oti_url}...")
    try:
        result = send_to_api(args.oti_url, args.oti_token, valid, dry_run=False)
        print(f"\nResultado: {result['created']} creados, {result['updated']} actualizados, {result['failed']} fallidos")
        if result['errors']:
            print("Errores:")
            for err in result['errors']:
                print(f"  Fila {err['row']}: {err['hostname']} - {err['error']}")
        
        if args.output:
            with open(args.output, 'w') as f:
                json.dump(result, f, indent=2)
    except Exception as e:
        print(f"Error: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()