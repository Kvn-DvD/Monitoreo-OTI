"""Puente con Evolution API para vincular WhatsApp desde la interfaz web.

El contenedor de WhatsApp nunca se publica a la red: el backend habla con él
por la red interna de Docker y entrega al navegador solo el QR y el estado.
"""
from __future__ import annotations

import json
import os
import re
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

PHONE = re.compile(r'^\+[1-9][0-9]{6,14}$')
INSTANCE_NAME = re.compile(r'^[A-Za-z0-9._-]{1,60}$')

# Estados normalizados que consume el frontend.
CONNECTED = 'CONNECTED'
SCAN_QR = 'SCAN_QR'
DISCONNECTED = 'DISCONNECTED'

_STATES = {
    'open': CONNECTED,
    'connected': CONNECTED,
    'online': CONNECTED,
    'connecting': SCAN_QR,
    'qr': SCAN_QR,
    'pairing': SCAN_QR,
    'close': DISCONNECTED,
    'closed': DISCONNECTED,
    'disconnected': DISCONNECTED,
    'refused': DISCONNECTED,
}


class WhatsAppError(RuntimeError):
    """Fallo controlado del proveedor de WhatsApp."""

    def __init__(self, message, status: int | None = None):
        super().__init__(message)
        self.status = status


def normalize_phone(value) -> str | None:
    """Convierte ownerJid/number de Evolution en E.164 (+51999267308)."""
    if value is None:
        return None
    text = str(value).split('@', 1)[0].strip()
    digits = re.sub(r'\D', '', text)
    if digits.startswith('00'):
        digits = digits[2:]
    if not 7 <= len(digits) <= 15:
        return None
    candidate = '+' + digits
    return candidate if PHONE.fullmatch(candidate) else None


def _qr_image(payload) -> str | None:
    """Extrae el QR en data URL de las distintas formas que devuelve Evolution."""
    if not isinstance(payload, dict):
        return None
    candidates = [payload.get('base64'), payload.get('qrcode')]
    qrcode = payload.get('qrcode')
    if isinstance(qrcode, dict):
        candidates += [qrcode.get('base64'), qrcode.get('qrcode')]
    for value in candidates:
        if isinstance(value, dict):
            value = value.get('base64')
        if not isinstance(value, str) or not value.strip():
            continue
        value = value.strip()
        if value.startswith('data:image'):
            return value
        if value.startswith('iVBOR') or len(value) > 200:
            return 'data:image/png;base64,' + value
    return None


class EvolutionClient:
    """Cliente mínimo de Evolution API v2 para una única instancia."""

    def __init__(self, base_url: str, api_key: str, instance: str, timeout: float = 12):
        self.base_url = (base_url or '').rstrip('/')
        self.api_key = api_key or ''
        self.instance = instance or ''
        self.timeout = timeout

    @classmethod
    def from_env(cls):
        return cls(
            os.getenv('OTI_WHATSAPP_API_URL', ''),
            os.getenv('OTI_WHATSAPP_API_TOKEN', ''),
            os.getenv('OTI_WHATSAPP_INSTANCE', ''),
        )

    @property
    def configured(self) -> bool:
        provider = os.getenv('OTI_WHATSAPP_PROVIDER', '').strip().lower()
        return provider == 'evolution' and bool(self.base_url and self.api_key and self.instance)

    def _call(self, method: str, path: str, payload=None, timeout: float | None = None):
        if not self.configured:
            raise WhatsAppError('Configura OTI_WHATSAPP_PROVIDER=evolution y las variables OTI_WHATSAPP_* del servidor.')
        url = self.base_url + path
        data = json.dumps(payload).encode() if payload is not None else None
        request = Request(url, data=data, method=method, headers={
            'apikey': self.api_key,
            'Content-Type': 'application/json',
            'Accept': 'application/json',
        })
        try:
            with urlopen(request, timeout=timeout or self.timeout) as response:
                raw = response.read(2_000_000)
                status = response.status
        except HTTPError as error:
            body = ''
            try:
                body = error.read(1000).decode('utf-8', errors='replace')
            except Exception:
                pass
            raise WhatsAppError(f'HTTP {error.code} en {method} {path}: {body[:700]}'.strip(), status=error.code) from error
        except (URLError, OSError) as error:
            raise WhatsAppError(f'No se pudo contactar {self.base_url} ({method} {path}): {error}') from error
        if not 200 <= status < 300:
            raise WhatsAppError(f'Evolution API respondió HTTP {status} en {method} {path}.', status=status)
        if not raw:
            return {}
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return {}

    def _instances(self):
        data = self._call('GET', '/instance/fetchInstances')
        if isinstance(data, list):
            return [item for item in data if isinstance(item, dict)]
        if isinstance(data, dict):
            return [data]
        return []

    def _instance(self):
        for item in self._instances():
            if item.get('name') == self.instance:
                return item
        return None

    @staticmethod
    def _state(item) -> str:
        raw = str((item or {}).get('connectionStatus') or (item or {}).get('state') or '').strip().lower()
        return _STATES.get(raw, DISCONNECTED)

    def _state_from_connection(self) -> str:
        try:
            data = self._call('GET', f'/instance/connectionState/{quote(self.instance)}')
        except WhatsAppError:
            return DISCONNECTED
        raw = ''
        if isinstance(data, dict):
            inner = data.get('instance')
            if isinstance(inner, dict):
                raw = str(inner.get('state') or '')
            raw = raw or str(data.get('state') or '')
        return _STATES.get(raw.strip().lower(), DISCONNECTED)

    def _qr(self):
        try:
            data = self._call('GET', f'/instance/connect/{quote(self.instance)}')
        except WhatsAppError:
            return None
        return _qr_image(data)

    def status(self, include_qr: bool = False):
        """Estado de la sesión. No llama a /connect salvo que se pida el QR.

        El QR se entrega al crear la instancia (link). Pedirlo en cada polling
        puede abrir conexiones Baileys duplicadas y provocar 'conflict replaced'.
        """
        if not self.configured:
            return {
                'provider': 'evolution', 'configured': False, 'instance': self.instance,
                'state': DISCONNECTED, 'phone': None, 'qr': None,
                'detail': 'El proveedor WhatsApp no está configurado en el servidor.',
            }
        item = self._instance()
        state = self._state(item)
        if item is None:
            state = self._state_from_connection()
        phone = None
        if item:
            phone = normalize_phone(item.get('ownerJid')) or normalize_phone(item.get('number'))
        qr = None
        if include_qr and state == SCAN_QR:
            qr = self._qr()
        return {
            'provider': 'evolution', 'configured': True, 'instance': self.instance,
            'state': state, 'phone': phone, 'qr': qr,
            'detail': None,
        }

    def send_text(self, phone: str, text: str):
        """Envía texto usando la misma URL, instancia y API Key del QR."""
        if not self.configured:
            raise WhatsAppError('Configura OTI_WHATSAPP_PROVIDER=evolution y las variables OTI_WHATSAPP_* del servidor.')
        number = re.sub(r'\D', '', str(phone or ''))
        if not 7 <= len(number) <= 15:
            raise WhatsAppError(f'Número de WhatsApp inválido para Evolution API: {phone!r}')
        # Evolution API v2 espera solo dígitos, sin '+' ni '@c.us'.
        return self._call(
            'POST',
            f'/message/sendText/{quote(self.instance)}',
            {'number': number, 'text': text},
            timeout=25,
        )

    def _delete(self):
        """Cierra y elimina la instancia anterior. Los 400/404 se ignoran."""
        for path in (f'/instance/logout/{quote(self.instance)}', f'/instance/delete/{quote(self.instance)}'):
            try:
                self._call('DELETE', path)
            except WhatsAppError:
                continue

    def link(self):
        """Obtiene un QR para vincular WhatsApp.
        
        Si la instancia ya existe, cierra la sesión actual (logout) y genera un QR nuevo.
        Solo crea la instancia si no existe.
        """
        if not self.configured:
            raise WhatsAppError('Configura OTI_WHATSAPP_PROVIDER=evolution y las variables OTI_WHATSAPP_* del servidor.')
        if not INSTANCE_NAME.fullmatch(self.instance):
            raise WhatsAppError('El nombre de la instancia de WhatsApp no es válido.')
        
        # 1. Verificar si la instancia ya existe
        existing = self._instance()
        
        if existing:
            # La instancia existe: cerrar sesión actual si está conectada
            current_state = self._state(existing)
            if current_state in (CONNECTED, SCAN_QR):
                try:
                    self._call('DELETE', f'/instance/logout/{quote(self.instance)}')
                    # Esperar a que se cierre la sesión
                    time.sleep(1.0)
                except WhatsAppError:
                    # Ignorar errores de logout (p.ej., ya estaba desconectada)
                    pass
            
            # 2. Obtener QR de la instancia existente
            qr = self._qr()
            state = self._state_from_connection()
            if not qr and state == SCAN_QR:
                # Forzar regeneración del QR si no vino en la primera llamada
                qr = self._qr()
            
            return {
                'provider': 'evolution', 'configured': True, 'instance': self.instance,
                'state': state if state != DISCONNECTED else SCAN_QR,
                'phone': None, 'qr': qr,
                'detail': None if qr else 'El servicio no devolvió un código QR. Intenta vincular de nuevo.',
            }
        
        # 3. La instancia NO existe: crearla y obtener QR
        created = None
        last_error = None
        for attempt in range(3):
            try:
                created = self._call('POST', '/instance/create', {
                    'instanceName': self.instance,
                    'integration': 'WHATSAPP-BAILEYS',
                    'qrcode': True,
                }, timeout=30)
                break
            except WhatsAppError as error:
                last_error = error
                if attempt < 2:
                    time.sleep(1.5)
        if created is None:
            raise last_error or WhatsAppError('No se pudo crear la sesión de WhatsApp.')
        
        qr = _qr_image(created) or self._qr()
        state = SCAN_QR
        if not qr:
            state = self._state_from_connection()
        return {
            'provider': 'evolution', 'configured': True, 'instance': self.instance,
            'state': state if state != DISCONNECTED else SCAN_QR,
            'phone': None, 'qr': qr,
            'detail': None if qr else 'El servicio no devolvió un código QR. Intenta vincular de nuevo.',
        }

    def unlink(self):
        self._delete()
        return {
            'provider': 'evolution', 'configured': self.configured, 'instance': self.instance,
            'state': DISCONNECTED, 'phone': None, 'qr': None, 'detail': None,
        }
