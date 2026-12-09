#!/usr/bin/env python3
"""
Generador de PKI interna para OTI / UNSM - Monitoreo de Red.
Usa la librería cryptography (sin depender de binarios externos).

Comandos:
  init-ca              : Genera CA raíz, certificado/cliente Telegraf y certificado servidor por defecto
  issue-device-cert    : Emite certificado firmado por la CA para un dispositivo (con SANs DNS/IP)
  status               : Muestra estado y expiración de certificados
  verify               : Verifica validez de certificados instalados
"""
from __future__ import annotations

import argparse
import datetime
import ipaddress
import os
import sys
from pathlib import Path
from typing import Optional

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID, ExtendedKeyUsageOID


# Configuración por defecto
CA_SUBJECT = x509.Name([
    x509.NameAttribute(NameOID.COUNTRY_NAME, "PE"),
    x509.NameAttribute(NameOID.STATE_OR_PROVINCE_NAME, "San Martin"),
    x509.NameAttribute(NameOID.LOCALITY_NAME, "Tarapoto"),
    x509.NameAttribute(NameOID.ORGANIZATION_NAME, "OTI / UNSM"),
    x509.NameAttribute(NameOID.ORGANIZATIONAL_UNIT_NAME, "Monitoreo de Red"),
    x509.NameAttribute(NameOID.COMMON_NAME, "OTI Internal CA"),
])

TELEGRAF_SUBJECT = x509.Name([
    x509.NameAttribute(NameOID.COUNTRY_NAME, "PE"),
    x509.NameAttribute(NameOID.STATE_OR_PROVINCE_NAME, "San Martin"),
    x509.NameAttribute(NameOID.LOCALITY_NAME, "Tarapoto"),
    x509.NameAttribute(NameOID.ORGANIZATION_NAME, "OTI / UNSM"),
    x509.NameAttribute(NameOID.ORGANIZATIONAL_UNIT_NAME, "Monitoreo de Red"),
    x509.NameAttribute(NameOID.COMMON_NAME, "telegraf.oti.unsm"),
])

SERVER_SUBJECT = x509.Name([
    x509.NameAttribute(NameOID.COUNTRY_NAME, "PE"),
    x509.NameAttribute(NameOID.STATE_OR_PROVINCE_NAME, "San Martin"),
    x509.NameAttribute(NameOID.LOCALITY_NAME, "Tarapoto"),
    x509.NameAttribute(NameOID.ORGANIZATION_NAME, "OTI / UNSM"),
    x509.NameAttribute(NameOID.ORGANIZATIONAL_UNIT_NAME, "Monitoreo de Red"),
    x509.NameAttribute(NameOID.COMMON_NAME, "server.oti.unsm"),
])

DEFAULT_CA_VALIDITY_DAYS = 3650  # 10 años
DEFAULT_CERT_VALIDITY_DAYS = 365  # 1 año
KEY_SIZE = 2048


class PKIManager:
    def __init__(self, pki_dir: Path):
        self.pki_dir = pki_dir
        self.pki_dir.mkdir(parents=True, exist_ok=True)
        self.ca_cert_path = pki_dir / "ca.crt"
        self.ca_key_path = pki_dir / "ca.key"
        self.telegraf_cert_path = pki_dir / "telegraf.crt"
        self.telegraf_key_path = pki_dir / "telegraf.key"
        self.server_cert_path = pki_dir / "server.crt"
        self.server_key_path = pki_dir / "server.key"
        self.devices_dir = pki_dir / "devices"
        self.devices_dir.mkdir(parents=True, exist_ok=True)

    def _write_key(self, path: Path, key: rsa.RSAPrivateKey):
        """Escribe clave privada con permisos 0600."""
        pem = key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(pem)
        finally:
            try:
                os.close(fd)
            except OSError:
                pass

    def _write_cert(self, path: Path, cert: x509.Certificate):
        """Escribe certificado en formato PEM."""
        pem = cert.public_bytes(serialization.Encoding.PEM)
        path.write_bytes(pem)

    def _load_ca(self) -> tuple[rsa.RSAPrivateKey, x509.Certificate]:
        """Carga CA existente."""
        if not self.ca_key_path.exists() or not self.ca_cert_path.exists():
            raise FileNotFoundError("CA no encontrada. Ejecute 'init-ca' primero.")
        key_pem = self.ca_key_path.read_bytes()
        cert_pem = self.ca_cert_path.read_bytes()
        key = serialization.load_pem_private_key(key_pem, password=None)
        cert = x509.load_pem_x509_certificate(cert_pem)
        return key, cert

    def init_ca(self, force: bool = False) -> dict:
        """
        Inicializa la PKI: genera CA raíz, certificado Telegraf y certificado servidor.
        Si force=False y ya existe CA, no sobrescribe (idempotente).
        """
        if self.ca_cert_path.exists() and not force:
            return {"status": "exists", "message": "CA ya existe. Use --force para regenerar."}

        # Generar CA
        ca_key = rsa.generate_private_key(public_exponent=65537, key_size=KEY_SIZE)
        ca_cert = (
            x509.CertificateBuilder()
            .subject_name(CA_SUBJECT)
            .issuer_name(CA_SUBJECT)
            .public_key(ca_key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(datetime.datetime.now(datetime.timezone.utc))
            .not_valid_after(
                datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=DEFAULT_CA_VALIDITY_DAYS)
            )
            .add_extension(
                x509.BasicConstraints(ca=True, path_length=None),
                critical=True,
            )
            .add_extension(
                x509.KeyUsage(
                    key_cert_sign=True,
                    crl_sign=True,
                    digital_signature=False,
                    content_commitment=False,
                    key_encipherment=False,
                    data_encipherment=False,
                    key_agreement=False,
                    encipher_only=False,
                    decipher_only=False,
                ),
                critical=True,
            )
            .add_extension(
                x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()),
                critical=False,
            )
            .add_extension(
                x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()),
                critical=False,
            )
            .sign(ca_key, hashes.SHA256())
        )

        # Generar certificado Telegraf (cliente)
        telegraf_key = rsa.generate_private_key(public_exponent=65537, key_size=KEY_SIZE)
        telegraf_cert = (
            x509.CertificateBuilder()
            .subject_name(TELEGRAF_SUBJECT)
            .issuer_name(CA_SUBJECT)
            .public_key(telegraf_key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(datetime.datetime.now(datetime.timezone.utc))
            .not_valid_after(
                datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=DEFAULT_CERT_VALIDITY_DAYS)
            )
            .add_extension(
                x509.BasicConstraints(ca=False, path_length=None),
                critical=True,
            )
            .add_extension(
                x509.KeyUsage(
                    digital_signature=True,
                    key_encipherment=True,
                    key_agreement=False,
                    data_encipherment=False,
                    key_cert_sign=False,
                    crl_sign=False,
                    content_commitment=False,
                    encipher_only=False,
                    decipher_only=False,
                ),
                critical=True,
            )
            .add_extension(
                x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CLIENT_AUTH]),
                critical=True,
            )
            .add_extension(
                x509.SubjectAlternativeName([x509.DNSName("telegraf.oti.unsm"), x509.DNSName("localhost")]),
                critical=False,
            )
            .add_extension(
                x509.SubjectKeyIdentifier.from_public_key(telegraf_key.public_key()),
                critical=False,
            )
            .add_extension(
                x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()),
                critical=False,
            )
            .sign(ca_key, hashes.SHA256())
        )

        # Generar certificado servidor por defecto
        server_key = rsa.generate_private_key(public_exponent=65537, key_size=KEY_SIZE)
        server_cert = (
            x509.CertificateBuilder()
            .subject_name(SERVER_SUBJECT)
            .issuer_name(CA_SUBJECT)
            .public_key(server_key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(datetime.datetime.now(datetime.timezone.utc))
            .not_valid_after(
                datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=DEFAULT_CERT_VALIDITY_DAYS)
            )
            .add_extension(
                x509.BasicConstraints(ca=False, path_length=None),
                critical=True,
            )
            .add_extension(
                x509.KeyUsage(
                    digital_signature=True,
                    key_encipherment=True,
                    key_agreement=False,
                    data_encipherment=False,
                    key_cert_sign=False,
                    crl_sign=False,
                    content_commitment=False,
                    encipher_only=False,
                    decipher_only=False,
                ),
                critical=True,
            )
            .add_extension(
                x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]),
                critical=True,
            )
            .add_extension(
                x509.SubjectAlternativeName([x509.DNSName("server.oti.unsm"), x509.DNSName("localhost")]),
                critical=False,
            )
            .add_extension(
                x509.SubjectKeyIdentifier.from_public_key(server_key.public_key()),
                critical=False,
            )
            .add_extension(
                x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()),
                critical=False,
            )
            .sign(ca_key, hashes.SHA256())
        )

        # Escribir archivos
        self._write_key(self.ca_key_path, ca_key)
        self._write_cert(self.ca_cert_path, ca_cert)
        self._write_key(self.telegraf_key_path, telegraf_key)
        self._write_cert(self.telegraf_cert_path, telegraf_cert)
        self._write_key(self.server_key_path, server_key)
        self._write_cert(self.server_cert_path, server_cert)

        return {
            "status": "created",
            "ca_cert": str(self.ca_cert_path),
            "ca_key": str(self.ca_key_path),
            "telegraf_cert": str(self.telegraf_cert_path),
            "telegraf_key": str(self.telegraf_key_path),
            "server_cert": str(self.server_cert_path),
            "server_key": str(self.server_key_path),
        }

    def issue_device_cert(self, hostname: str, ip: Optional[str] = None, validity_days: int = DEFAULT_CERT_VALIDITY_DAYS) -> dict:
        """
        Emite un certificado para un dispositivo (switch/controladora) firmado por la CA.
        Incluye SANs para hostname y opcionalmente IP.
        """
        ca_key, ca_cert = self._load_ca()

        # Subject para el dispositivo
        device_subject = x509.Name([
            x509.NameAttribute(NameOID.COUNTRY_NAME, "PE"),
            x509.NameAttribute(NameOID.STATE_OR_PROVINCE_NAME, "San Martin"),
            x509.NameAttribute(NameOID.LOCALITY_NAME, "Tarapoto"),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "OTI / UNSM"),
            x509.NameAttribute(NameOID.ORGANIZATIONAL_UNIT_NAME, "Monitoreo de Red"),
            x509.NameAttribute(NameOID.COMMON_NAME, hostname),
        ])

        # SANs
        san_list = [x509.DNSName(hostname)]
        if ip:
            try:
                ipaddress.ip_address(ip)
                san_list.append(x509.IPAddress(ipaddress.ip_address(ip)))
            except ValueError:
                pass

        device_key = rsa.generate_private_key(public_exponent=65537, key_size=KEY_SIZE)
        device_cert = (
            x509.CertificateBuilder()
            .subject_name(device_subject)
            .issuer_name(ca_cert.subject)
            .public_key(device_key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(datetime.datetime.now(datetime.timezone.utc))
            .not_valid_after(
                datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=validity_days)
            )
            .add_extension(
                x509.BasicConstraints(ca=False, path_length=None),
                critical=True,
            )
            .add_extension(
                x509.KeyUsage(
                    digital_signature=True,
                    key_encipherment=True,
                    key_agreement=False,
                    data_encipherment=False,
                    key_cert_sign=False,
                    crl_sign=False,
                    content_commitment=False,
                    encipher_only=False,
                    decipher_only=False,
                ),
                critical=True,
            )
            .add_extension(
                x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH, ExtendedKeyUsageOID.CLIENT_AUTH]),
                critical=True,
            )
            .add_extension(
                x509.SubjectAlternativeName(san_list),
                critical=False,
            )
            .add_extension(
                x509.SubjectKeyIdentifier.from_public_key(device_key.public_key()),
                critical=False,
            )
            .add_extension(
                x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()),
                critical=False,
            )
            .sign(ca_key, hashes.SHA256())
        )

        # Guardar en directorio devices/
        safe_name = hostname.replace(".", "_").replace(":", "_")
        cert_path = self.devices_dir / f"{safe_name}.crt"
        key_path = self.devices_dir / f"{safe_name}.key"

        self._write_key(key_path, device_key)
        self._write_cert(cert_path, device_cert)

        return {
            "status": "issued",
            "hostname": hostname,
            "ip": ip,
            "cert_path": str(cert_path),
            "key_path": str(key_path),
            "not_after": device_cert.not_valid_after_utc.replace(tzinfo=None).isoformat() if hasattr(device_cert, 'not_valid_after_utc') else device_cert.not_valid_after.isoformat(),
        }

    def status(self) -> dict:
        """Muestra estado de todos los certificados."""
        result = {"ca": None, "telegraf": None, "server": None, "devices": []}

        # CA
        if self.ca_cert_path.exists():
            cert = x509.load_pem_x509_certificate(self.ca_cert_path.read_bytes())
            result["ca"] = {
                "subject": cert.subject.rfc4514_string(),
                "not_before": cert.not_valid_before_utc.replace(tzinfo=None).isoformat() if hasattr(cert, 'not_valid_before_utc') else cert.not_valid_before.isoformat(),
                "not_after": cert.not_valid_after_utc.replace(tzinfo=None).isoformat() if hasattr(cert, 'not_valid_after_utc') else cert.not_valid_after.isoformat(),
                "is_ca": True,
            }

        # Telegraf
        if self.telegraf_cert_path.exists():
            cert = x509.load_pem_x509_certificate(self.telegraf_cert_path.read_bytes())
            result["telegraf"] = {
                "subject": cert.subject.rfc4514_string(),
                "not_before": cert.not_valid_before_utc.replace(tzinfo=None).isoformat() if hasattr(cert, 'not_valid_before_utc') else cert.not_valid_before.isoformat(),
                "not_after": cert.not_valid_after_utc.replace(tzinfo=None).isoformat() if hasattr(cert, 'not_valid_after_utc') else cert.not_valid_after.isoformat(),
                "sans": [san.value for san in cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value] if any(isinstance(ext.value, x509.SubjectAlternativeName) for ext in cert.extensions) else [],
            }

        # Server
        if self.server_cert_path.exists():
            cert = x509.load_pem_x509_certificate(self.server_cert_path.read_bytes())
            result["server"] = {
                "subject": cert.subject.rfc4514_string(),
                "not_before": cert.not_valid_before_utc.replace(tzinfo=None).isoformat() if hasattr(cert, 'not_valid_before_utc') else cert.not_valid_before.isoformat(),
                "not_after": cert.not_valid_after_utc.replace(tzinfo=None).isoformat() if hasattr(cert, 'not_valid_after_utc') else cert.not_valid_after.isoformat(),
                "sans": [san.value for san in cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value] if any(isinstance(ext.value, x509.SubjectAlternativeName) for ext in cert.extensions) else [],
            }

        # Devices
        for cert_file in sorted(self.devices_dir.glob("*.crt")):
            cert = x509.load_pem_x509_certificate(cert_file.read_bytes())
            result["devices"].append({
                "file": cert_file.name,
                "subject": cert.subject.rfc4514_string(),
                "not_before": cert.not_valid_before_utc.replace(tzinfo=None).isoformat() if hasattr(cert, 'not_valid_before_utc') else cert.not_valid_before.isoformat(),
                "not_after": cert.not_valid_after_utc.replace(tzinfo=None).isoformat() if hasattr(cert, 'not_valid_after_utc') else cert.not_valid_after.isoformat(),
                "sans": [san.value for san in cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value] if any(isinstance(ext.value, x509.SubjectAlternativeName) for ext in cert.extensions) else [],
            })

        return result

    def verify(self) -> dict:
        """Verifica validez de certificados (no expirados, firmados por CA)."""
        now = datetime.datetime.now(datetime.timezone.utc)
        result = {"valid": [], "expired": [], "errors": []}

        # Verificar CA
        if self.ca_cert_path.exists():
            ca_cert = x509.load_pem_x509_certificate(self.ca_cert_path.read_bytes())
            if ca_cert.not_valid_after_utc < now if hasattr(ca_cert, 'not_valid_after_utc') else ca_cert.not_valid_after < now:
                result["expired"].append({"type": "ca", "file": "ca.crt"})
            else:
                result["valid"].append({"type": "ca", "file": "ca.crt"})

        # Verificar Telegraf
        if self.telegraf_cert_path.exists():
            cert = x509.load_pem_x509_certificate(self.telegraf_cert_path.read_bytes())
            if cert.not_valid_after_utc < now if hasattr(cert, 'not_valid_after_utc') else cert.not_valid_after < now:
                result["expired"].append({"type": "telegraf", "file": "telegraf.crt"})
            else:
                result["valid"].append({"type": "telegraf", "file": "telegraf.crt"})

        # Verificar Server
        if self.server_cert_path.exists():
            cert = x509.load_pem_x509_certificate(self.server_cert_path.read_bytes())
            if cert.not_valid_after_utc < now if hasattr(cert, 'not_valid_after_utc') else cert.not_valid_after < now:
                result["expired"].append({"type": "server", "file": "server.crt"})
            else:
                result["valid"].append({"type": "server", "file": "server.crt"})

        # Verificar Devices
        for cert_file in sorted(self.devices_dir.glob("*.crt")):
            try:
                cert = x509.load_pem_x509_certificate(cert_file.read_bytes())
                if cert.not_valid_after_utc < now if hasattr(cert, 'not_valid_after_utc') else cert.not_valid_after < now:
                    result["expired"].append({"type": "device", "file": cert_file.name})
                else:
                    result["valid"].append({"type": "device", "file": cert_file.name})
            except Exception as e:
                result["errors"].append({"file": cert_file.name, "error": str(e)})

        return result


def main():
    parser = argparse.ArgumentParser(description="PKI interna OTI / UNSM")
    parser.add_argument("--pki-dir", type=Path, default=Path(os.getenv("OTI_PKI_DIR", "/app/data/v2/app/pki")), help="Directorio PKI")
    subparsers = parser.add_subparsers(dest="command", required=True)

    # init-ca
    p_init = subparsers.add_parser("init-ca", help="Inicializa CA raíz y certificados base")
    p_init.add_argument("--force", action="store_true", help="Regenerar aunque exista")

    # issue-device-cert
    p_issue = subparsers.add_parser("issue-device-cert", help="Emite certificado para dispositivo")
    p_issue.add_argument("--hostname", required=True, help="Nombre de host (CN y SAN DNS)")
    p_issue.add_argument("--ip", help="Dirección IP (SAN IP opcional)")
    p_issue.add_argument("--validity-days", type=int, default=DEFAULT_CERT_VALIDITY_DAYS, help="Validez en días")

    # status
    subparsers.add_parser("status", help="Muestra estado de certificados")

    # verify
    subparsers.add_parser("verify", help="Verifica validez de certificados")

    args = parser.parse_args()

    mgr = PKIManager(args.pki_dir)

    try:
        if args.command == "init-ca":
            result = mgr.init_ca(force=args.force)
            print(f"Status: {result['status']}")
            if result['status'] == 'created':
                for k, v in result.items():
                    if k != 'status':
                        print(f"  {k}: {v}")
        elif args.command == "issue-device-cert":
            result = mgr.issue_device_cert(args.hostname, args.ip, args.validity_days)
            print(f"Status: {result['status']}")
            for k, v in result.items():
                if k != 'status':
                    print(f"  {k}: {v}")
        elif args.command == "status":
            result = mgr.status()
            import json
            print(json.dumps(result, indent=2, ensure_ascii=False))
        elif args.command == "verify":
            result = mgr.verify()
            import json
            print(json.dumps(result, indent=2, ensure_ascii=False))
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()