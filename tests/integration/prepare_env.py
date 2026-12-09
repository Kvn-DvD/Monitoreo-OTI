import json
import os
import secrets
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RUNTIME = ROOT / '.runtime' / 'v2'

PASSWORD = os.getenv('OTI_E2E_PASSWORD') or 'Ci-integracion-2026!'
GRAFANA_PASSWORD = os.getenv('OTI_GRAFANA_PASSWORD') or secrets.token_urlsafe(32)
FEED_TOKEN = os.getenv('OTI_FEED_TOKEN') or secrets.token_urlsafe(40)


def main():
    RUNTIME.mkdir(parents=True, exist_ok=True)
    bootstrap = {
        'users': [
            {'username': 'admin.oti', 'name': 'Administrador OTI', 'role': 'admin', 'password': PASSWORD},
            {'username': 'operador.oti', 'name': 'Operador OTI', 'role': 'operator', 'password': PASSWORD},
            {'username': 'consulta.oti', 'name': 'Consulta OTI', 'role': 'viewer', 'password': PASSWORD},
        ],
        'internal_token': FEED_TOKEN,
        'grafana_password': GRAFANA_PASSWORD,
    }
    (RUNTIME / 'bootstrap.json').write_text(json.dumps(bootstrap, indent=2), encoding='utf-8')

    values = {
        'OTI_FEED_TOKEN': FEED_TOKEN,
        'OTI_GRAFANA_PASSWORD': GRAFANA_PASSWORD,
        'OTI_BIND_ADDRESS': '127.0.0.1',
        'OTI_HTTP_PORT': '8080',
        'OTI_PUBLIC_ORIGIN': 'http://127.0.0.1:8080',
        'OTI_COOKIE_SECURE': 'false',
        'OTI_RETENTION': '1d',
        'OTI_TIMEZONE': 'America/Lima',
        'OTI_WHATSAPP_PROVIDER': '',
        'OTI_WHATSAPP_API_URL': '',
        'OTI_WHATSAPP_INSTANCE': '',
        'OTI_TWILIO_WHATSAPP_FROM': '',
        'OTI_META_PHONE_NUMBER_ID': '',
        'OTI_META_TEMPLATE_NAME': '',
        'OTI_META_TEMPLATE_LANGUAGE': 'es',
        'OTI_META_GRAPH_VERSION': 'v22.0',
    }
    (RUNTIME / 'docker.env').write_text(
        '\n'.join(f'{key}={value}' for key, value in values.items()) + '\n', encoding='utf-8'
    )
    print('Entorno de integración preparado en .runtime/v2 (no se imprimen secretos).')


if __name__ == '__main__':
    main()
