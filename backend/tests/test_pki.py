"""Tests para PKI interna (Acción A10)."""
import json
import os
import tempfile
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import serialization

from scripts.pki import PKIManager


class TestPKIManager:
    """Tests para el gestor de PKI interna."""

    def test_init_ca_creates_all_files(self, tmp_path):
        """Verifica que init-ca crea CA, certificado Telegraf y certificado servidor."""
        pki_dir = tmp_path / "pki"
        mgr = PKIManager(pki_dir)
        result = mgr.init_ca()

        assert result["status"] == "created"
        assert pki_dir.exists()
        assert (pki_dir / "ca.crt").exists()
        assert (pki_dir / "ca.key").exists()
        assert (pki_dir / "telegraf.crt").exists()
        assert (pki_dir / "telegraf.key").exists()
        assert (pki_dir / "server.crt").exists()
        assert (pki_dir / "server.key").exists()

        # Verificar que las claves tienen permisos 0600 (en Unix, omitir en Windows)
        import platform
        if platform.system() != "Windows":
            for key_file in ["ca.key", "telegraf.key", "server.key"]:
                key_path = pki_dir / key_file
                if hasattr(key_path, 'stat'):
                    mode = key_path.stat().st_mode & 0o777
                    assert mode == 0o600, f"{key_file} debe tener permisos 0600"

    def test_init_ca_is_idempotent(self, tmp_path):
        """Verifica que init-ca no sobrescribe CA existente por defecto."""
        pki_dir = tmp_path / "pki"
        mgr = PKIManager(pki_dir)
        
        # Primera creación
        result1 = mgr.init_ca()
        assert result1["status"] == "created"
        
        # Segunda creación sin force
        result2 = mgr.init_ca()
        assert result2["status"] == "exists"
        assert "ya existe" in result2["message"].lower()

    def test_init_ca_force_regenerates(self, tmp_path):
        """Verifica que --force regenera la CA."""
        pki_dir = tmp_path / "pki"
        mgr = PKIManager(pki_dir)
        
        mgr.init_ca()
        ca_cert_1 = (pki_dir / "ca.crt").read_bytes()
        
        result = mgr.init_ca(force=True)
        assert result["status"] == "created"
        
        ca_cert_2 = (pki_dir / "ca.crt").read_bytes()
        assert ca_cert_1 != ca_cert_2, "La CA debe regenerarse con --force"

    def test_ca_certificate_properties(self, tmp_path):
        """Verifica propiedades del certificado CA."""
        pki_dir = tmp_path / "pki"
        mgr = PKIManager(pki_dir)
        mgr.init_ca()
        
        ca_cert = x509.load_pem_x509_certificate((pki_dir / "ca.crt").read_bytes())
        
        # Verificar que es CA
        basic_constraints = ca_cert.extensions.get_extension_for_class(x509.BasicConstraints).value
        assert basic_constraints.ca is True
        
        # Verificar Key Usage
        key_usage = ca_cert.extensions.get_extension_for_class(x509.KeyUsage).value
        assert key_usage.key_cert_sign is True
        assert key_usage.crl_sign is True
        
        # Verificar Subject
        assert "OTI / UNSM" in ca_cert.subject.rfc4514_string()
        assert "Monitoreo de Red" in ca_cert.subject.rfc4514_string()

    def test_telegraf_certificate_properties(self, tmp_path):
        """Verifica propiedades del certificado Telegraf (cliente)."""
        pki_dir = tmp_path / "pki"
        mgr = PKIManager(pki_dir)
        mgr.init_ca()
        
        telegraf_cert = x509.load_pem_x509_certificate((pki_dir / "telegraf.crt").read_bytes())
        
        # Verificar que NO es CA
        basic_constraints = telegraf_cert.extensions.get_extension_for_class(x509.BasicConstraints).value
        assert basic_constraints.ca is False
        
        # Verificar Extended Key Usage para Client Auth
        eku = telegraf_cert.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
        from cryptography.x509.oid import ExtendedKeyUsageOID
        assert ExtendedKeyUsageOID.CLIENT_AUTH in eku
        
        # Verificar SANs
        san = telegraf_cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        san_values = [san.value for san in san]
        assert "telegraf.oti.unsm" in san_values
        assert "localhost" in san_values

    def test_server_certificate_properties(self, tmp_path):
        """Verifica propiedades del certificado servidor por defecto."""
        pki_dir = tmp_path / "pki"
        mgr = PKIManager(pki_dir)
        mgr.init_ca()
        
        server_cert = x509.load_pem_x509_certificate((pki_dir / "server.crt").read_bytes())
        
        # Verificar Extended Key Usage para Server Auth
        eku = server_cert.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
        from cryptography.x509.oid import ExtendedKeyUsageOID
        assert ExtendedKeyUsageOID.SERVER_AUTH in eku

    def test_issue_device_cert_with_sans(self, tmp_path):
        """Verifica emisión de certificado de dispositivo con SANs DNS e IP."""
        pki_dir = tmp_path / "pki"
        mgr = PKIManager(pki_dir)
        mgr.init_ca()
        
        result = mgr.issue_device_cert("switch-core-01.oti.unsm", "10.40.0.5")
        
        assert result["status"] == "issued"
        assert result["hostname"] == "switch-core-01.oti.unsm"
        assert result["ip"] == "10.40.0.5"
        
        # Verificar certificado generado
        cert_path = Path(result["cert_path"])
        key_path = Path(result["key_path"])
        assert cert_path.exists()
        assert key_path.exists()
        
        cert = x509.load_pem_x509_certificate(cert_path.read_bytes())
        
        # Verificar SANs
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        san_values = [str(san.value) for san in san]
        assert "switch-core-01.oti.unsm" in san_values
        assert "10.40.0.5" in san_values
        
        # Verificar Extended Key Usage (Server + Client Auth)
        eku = cert.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
        from cryptography.x509.oid import ExtendedKeyUsageOID
        assert ExtendedKeyUsageOID.SERVER_AUTH in eku
        assert ExtendedKeyUsageOID.CLIENT_AUTH in eku

    def test_issue_device_cert_without_ip(self, tmp_path):
        """Verifica emisión de certificado solo con hostname."""
        pki_dir = tmp_path / "pki"
        mgr = PKIManager(pki_dir)
        mgr.init_ca()
        
        result = mgr.issue_device_cert("ap-edificio-01.oti.unsm")
        
        cert = x509.load_pem_x509_certificate(Path(result["cert_path"]).read_bytes())
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        san_values = [san.value for san in san]
        assert "ap-edificio-01.oti.unsm" in san_values
        # No debe tener IP en SANs
        for v in san_values:
            assert "." not in v or v == "ap-edificio-01.oti.unsm"  # Solo DNS names

    def test_status_shows_all_certs(self, tmp_path):
        """Verifica que status muestra información de todos los certificados."""
        pki_dir = tmp_path / "pki"
        mgr = PKIManager(pki_dir)
        mgr.init_ca()
        mgr.issue_device_cert("test-device.oti.unsm", "10.40.0.10")
        
        status = mgr.status()
        
        assert status["ca"] is not None
        assert status["telegraf"] is not None
        assert status["server"] is not None
        assert len(status["devices"]) == 1
        # El orden de los atributos en el subject puede variar, verificar que contiene los componentes esperados
        subject = status["devices"][0]["subject"]
        assert "CN=test-device.oti.unsm" in subject
        assert "O=OTI / UNSM" in subject
        assert "OU=Monitoreo de Red" in subject
        assert "L=Tarapoto" in subject
        assert "ST=San Martin" in subject
        assert "C=PE" in subject

    def test_verify_valid_certs(self, tmp_path):
        """Verifica que verify marca certificados válidos."""
        pki_dir = tmp_path / "pki"
        mgr = PKIManager(pki_dir)
        mgr.init_ca()
        
        verify_result = mgr.verify()
        
        assert len(verify_result["valid"]) >= 3  # ca, telegraf, server
        assert len(verify_result["expired"]) == 0
        assert len(verify_result["errors"]) == 0

    def test_equipment_conf_includes_tls_config_when_skip_verify_false(self, tmp_path):
        """Verifica que regenerate_telegraf incluye tls_ca/tls_cert/tls_key cuando gnmi_tls_skip_verify=False."""
        from backend.equipment import EquipmentStore, EquipmentInput
        
        data_dir = tmp_path / "data"
        data_dir.mkdir(parents=True)
        
        # Crear PKI
        pki_dir = data_dir / "pki"
        mgr = PKIManager(pki_dir)
        mgr.init_ca()
        
        # Copiar claves de cifrado necesarias
        import shutil
        from cryptography.fernet import Fernet
        keyfile = data_dir / "equipment.key"
        fd = os.open(keyfile, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(Fernet.generate_key())
        
        store = EquipmentStore(data_dir)
        store._ensure_initialized()
        
        # Crear equipo gNMI con tls_skip_verify=False
        body = EquipmentInput(
            name="SW-gNMI-TLS",
            equipment_type="Switch",
            role="Core",
            vendor="Cisco",
            model="C9300",
            faculty="FISI",
            management_ip="10.40.0.10",
            subnet_or_vlan="VLAN 40",
            monitoring_port=57400,
            protocol="gNMI",
            username="telemetry",
            password="gnmi-password",
            gnmi_tls_skip_verify=False,  # IMPORTANTE: False por defecto
            gnmi_sample_interval=10,
            gnmi_paths=[
                "openconfig:/system/state",
                "openconfig:/components/component/cpu/utilization/state",
            ],
        )
        store.save_equipment(body, regenerate=True)
        
        # Leer configuración generada
        config = (data_dir / "telegraf.d" / "equipment.conf").read_text(encoding="utf-8")
        
        # Verificar que incluye configuración TLS
        assert 'tls_ca = "/var/lib/oti-app-data/pki/ca.crt"' in config
        assert 'tls_cert = "/var/lib/oti-app-data/pki/telegraf.crt"' in config
        assert 'tls_key = "/var/lib/oti-app-data/pki/telegraf.key"' in config
        assert 'insecure_skip_verify = false' in config

    def test_equipment_conf_omits_tls_config_when_skip_verify_true(self, tmp_path):
        """Verifica que regenerate_telegraf OMITE tls_ca/tls_cert/tls_key cuando gnmi_tls_skip_verify=True."""
        from backend.equipment import EquipmentStore, EquipmentInput
        
        data_dir = tmp_path / "data"
        data_dir.mkdir(parents=True)
        
        # Crear PKI
        pki_dir = data_dir / "pki"
        mgr = PKIManager(pki_dir)
        mgr.init_ca()
        
        # Copiar claves de cifrado necesarias
        import shutil
        from cryptography.fernet import Fernet
        keyfile = data_dir / "equipment.key"
        fd = os.open(keyfile, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(Fernet.generate_key())
        
        store = EquipmentStore(data_dir)
        store._ensure_initialized()
        
        # Crear equipo gNMI con tls_skip_verify=True
        body = EquipmentInput(
            name="SW-gNMI-SkipVerify",
            equipment_type="Switch",
            role="Core",
            vendor="Cisco",
            model="C9300",
            faculty="FISI",
            management_ip="10.40.0.11",
            subnet_or_vlan="VLAN 40",
            monitoring_port=57400,
            protocol="gNMI",
            username="telemetry",
            password="gnmi-password",
            gnmi_tls_skip_verify=True,  # True para laboratorio con cert autofirmado
            gnmi_sample_interval=10,
            gnmi_paths=[
                "openconfig:/system/state",
            ],
        )
        store.save_equipment(body, regenerate=True)
        
        # Leer configuración generada
        config = (data_dir / "telegraf.d" / "equipment.conf").read_text(encoding="utf-8")
        
        # Verificar que NO incluye configuración TLS (usa insecure_skip_verify)
        assert 'tls_ca' not in config
        assert 'tls_cert' not in config
        assert 'tls_key' not in config
        assert 'insecure_skip_verify = true' in config


if __name__ == "__main__":
    pytest.main([__file__, "-v"])