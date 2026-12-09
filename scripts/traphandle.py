#!/usr/bin/env python3
"""Script handler para snmptrapd.
Recibe el trap por stdin y lo reenvía al backend vía HTTP POST.
Uso en traps.conf: traphandle default /usr/bin/python3 /scripts/traphandle.py"""
from __future__ import annotations
import sys
import os
import json
import logging
from urllib import request, error

# Configurar logging a stderr (snmptrapd captura stdout/stderr)
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [traphandle] %(levelname)s: %(message)s',
    stream=sys.stderr
)
logger = logging.getLogger(__name__)

# Configuración desde variables de entorno
BACKEND_URL = os.getenv('OTI_BACKEND_URL', 'http://app:8080')
TRAP_ENDPOINT = f"{BACKEND_URL}/api/traps/ingest"
TRAP_TOKEN = os.getenv('OTI_TRAP_TOKEN', '')
TIMEOUT = int(os.getenv('OTI_TRAP_TIMEOUT', '10'))


def main():
    # Leer todo el stdin (el trap completo)
    stdin_text = sys.stdin.read()
    if not stdin_text.strip():
        logger.warning("Entrada vacía, ignorando")
        sys.exit(0)

    logger.info("Trap recibido (%d bytes)", len(stdin_text))

    # Preparar request
    headers = {
        'Content-Type': 'text/plain',
        'Authorization': f'Bearer {TRAP_TOKEN}' if TRAP_TOKEN else '',
    }

    req = request.Request(
        TRAP_ENDPOINT,
        data=stdin_text.encode('utf-8'),
        headers=headers,
        method='POST'
    )

    try:
        with request.urlopen(req, timeout=TIMEOUT) as response:
            body = response.read().decode('utf-8', errors='replace')
            if response.status == 200:
                logger.info("Trap reenviado OK: %s", body[:200])
                sys.exit(0)
            else:
                logger.error("Error HTTP %d: %s", response.status, body[:500])
                sys.exit(1)
    except error.HTTPError as e:
        body = e.read().decode('utf-8', errors='replace')
        logger.error("HTTP Error %d: %s", e.code, body[:500])
        sys.exit(1)
    except error.URLError as e:
        logger.error("Error de conexión al backend: %s", e)
        sys.exit(1)
    except Exception as e:
        logger.exception("Error inesperado: %s", e)
        sys.exit(1)


if __name__ == '__main__':
    main()