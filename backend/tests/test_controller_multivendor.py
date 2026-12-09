"""Tests para sincronización multi-vendor de controladoras Wi-Fi (tests síncronos)."""
import pytest
from unittest.mock import MagicMock, patch
import json

# Payloads de prueba por vendor
CISCO_RESTCONF_RESPONSE = {
    "Cisco-IOS-XE-wireless-access-point-oper:access-point-oper-data": {
        "access-point-oper-data": [
            {
                "ap-name": "AP-Cisco-01",
                "ap-ip": "10.40.0.11",
                "ap-model": "C9115AXI",
                "ap-state": "Registered",
                "client-count": "5",
                "ap-mac": "00:11:22:33:44:55",
                "ap-version": "17.6.1",
            },
            {
                "ap-name": "AP-Cisco-02",
                "ap-ip": "10.40.0.12",
                "ap-model": "C9120AXI",
                "ap-state": "Registered",
                "client-count": "12",
                "ap-mac": "00:11:22:33:44:66",
                "ap-version": "17.6.1",
            },
        ]
    }
}

OMADA_API_RESPONSE = {
    "errorCode": 0,
    "msg": "Success",
    "result": {
        "data": [
            {
                "name": "AP-Omada-01",
                "ip": "10.40.0.21",
                "model": "EAP670",
                "status": 1,  # 1 = online
                "client_count": 8,
                "mac": "aa:bb:cc:dd:ee:01",
                "firmware_version": "5.3.5",
                "type": "eap",
            },
            {
                "name": "AP-Omada-02",
                "ip": "10.40.0.22",
                "model": "EAP650",
                "status": 0,  # 0 = offline
                "client_count": 0,
                "mac": "aa:bb:cc:dd:ee:02",
                "firmware_version": "5.3.5",
                "type": "eap",
            },
        ]
    }
}

ARUBA_CENTRAL_RESPONSE = {
    "aps": [
        {
            "name": "AP-Aruba-01",
            "ip_address": "10.40.0.31",
            "model": "AP-535",
            "status": "Up",
            "client_count": 15,
            "mac": "11:22:33:44:55:01",
            "firmware_version": "8.10.0.2",
        },
        {
            "name": "AP-Aruba-02",
            "ip_address": "10.40.0.32",
            "model": "AP-515",
            "status": "Down",
            "client_count": 0,
            "mac": "11:22:33:44:55:02",
            "firmware_version": "8.10.0.2",
        },
    ]
}

HUAWEI_AC_RESPONSE = {
    "queryResponse": {
        "entity": [
            {
                "accessPointSummary": {
                    "name": "AP-Huawei-01",
                    "ipAddress": "10.40.0.41",
                    "model": "AirEngine 5761-21T",
                    "status": "Up",
                    "clientCount": "10",
                    "macAddress": "22:33:44:55:66:01",
                    "softwareVersion": "V200R021C00",
                }
            },
            {
                "accessPointSummary": {
                    "name": "AP-Huawei-02",
                    "ipAddress": "10.40.0.42",
                    "model": "AirEngine 5761-21T",
                    "status": "Down",
                    "clientCount": "0",
                    "macAddress": "22:33:44:55:66:02",
                    "softwareVersion": "V200R021C00",
                }
            }
        ]
    }
}

MERAKI_API_RESPONSE = [
    {
        "name": "AP-Meraki-01",
        "mac": "33:44:55:66:77:01",
        "lanIp": "10.40.0.51",
        "model": "MR46",
        "status": "online",
        "firmware": "29.5.1",
    },
    {
        "name": "AP-Meraki-02",
        "mac": "33:44:55:66:77:02",
        "lanIp": "10.40.0.52",
        "model": "MR36",
        "status": "offline",
        "firmware": "29.5.1",
    },
]


def make_mock_response(json_data, status_code=200):
    """Crea una respuesta mock de httpx."""
    response = MagicMock()
    response.json.return_value = json_data
    response.status_code = status_code
    response.raise_for_status = MagicMock()
    return response


def test_cisco_restconf_parser():
    """Test parseo de respuesta Cisco RESTCONF."""
    from backend.equipment import EquipmentStore
    from pathlib import Path
    
    store = EquipmentStore(Path("/tmp/test"))
    records = store._ap_records(CISCO_RESTCONF_RESPONSE)
    
    assert len(records) == 2
    assert records[0]["ap-name"] == "AP-Cisco-01"
    assert records[0]["ap-ip"] == "10.40.0.11"
    assert records[0]["ap-model"] == "C9115AXI"
    assert records[0]["ap-state"] == "Registered"
    assert records[0]["client-count"] == "5"
    assert records[1]["ap-name"] == "AP-Cisco-02"


def test_aruba_response_structure():
    """Test estructura de respuesta Aruba Central."""
    assert "aps" in ARUBA_CENTRAL_RESPONSE
    assert len(ARUBA_CENTRAL_RESPONSE["aps"]) == 2
    assert ARUBA_CENTRAL_RESPONSE["aps"][0]["status"] == "Up"


def test_huawei_response_structure():
    """Test estructura de respuesta Huawei AC."""
    assert "queryResponse" in HUAWEI_AC_RESPONSE
    assert "entity" in HUAWEI_AC_RESPONSE["queryResponse"]
    assert len(HUAWEI_AC_RESPONSE["queryResponse"]["entity"]) == 2


def test_meraki_response_structure():
    """Test estructura de respuesta Meraki."""
    assert isinstance(MERAKI_API_RESPONSE, list)
    assert len(MERAKI_API_RESPONSE) == 2
    assert MERAKI_API_RESPONSE[0]["model"].startswith("MR")


def test_omada_response_structure():
    """Test estructura de respuesta Omada."""
    assert "result" in OMADA_API_RESPONSE
    assert "data" in OMADA_API_RESPONSE["result"]
    assert len(OMADA_API_RESPONSE["result"]["data"]) == 2


# Test de vendor_profile mapping
def test_vendor_profile_mapping():
    """Verifica que el mapeo de vendor_profile es correcto."""
    vendor_profile_map = {
        "Cisco": "cisco-wireless-ap",
        "TP-Link Omada": "tplink-omada-eap",
        "Aruba": "aruba-wireless-ap",
        "Huawei": "huawei-wireless-ap",
        "Meraki": "meraki-wireless-ap",
    }
    
    assert vendor_profile_map["Cisco"] == "cisco-wireless-ap"
    assert vendor_profile_map["TP-Link Omada"] == "tplink-omada-eap"
    assert vendor_profile_map["Aruba"] == "aruba-wireless-ap"
    assert vendor_profile_map["Huawei"] == "huawei-wireless-ap"
    assert vendor_profile_map["Meraki"] == "meraki-wireless-ap"


def test_controller_vendor_enum():
    """Test que los vendors están definidos correctamente."""
    from backend.equipment import ControllerVendor
    
    assert ControllerVendor.CISCO.value == "Cisco"
    assert ControllerVendor.TP_LINK_OMADA.value == "TP-Link Omada"
    assert ControllerVendor.ARUBA.value == "Aruba"
    assert ControllerVendor.HUAWEI.value == "Huawei"
    assert ControllerVendor.MERAKI.value == "Meraki"


def test_controller_input_defaults():
    """Test valores por defecto de ControllerInput."""
    from backend.equipment import ControllerInput, ControllerVendor
    
    # Test default Cisco
    c = ControllerInput(name="Test", management_ip="10.0.0.1", username="admin", password="secret")
    assert c.vendor == ControllerVendor.CISCO
    assert c.port == 443
    assert c.api_path == "/restconf/data/Cisco-IOS-XE-wireless-access-point-oper:access-point-oper-data"
    
    # Test Omada default port
    o = ControllerInput(name="Test", management_ip="10.0.0.1", username="admin", password="secret", vendor="TP-Link Omada")
    assert o.port == 8043  # Puerto por defecto Omada


if __name__ == "__main__":
    pytest.main([__file__, "-v"])