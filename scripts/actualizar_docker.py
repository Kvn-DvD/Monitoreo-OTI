"""Muestra el progreso del actualizador y conserva su salida para diagnosticar fallos."""
from datetime import datetime, timezone
from pathlib import Path
import os
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
LOG = ROOT / '.runtime/v2/actualizacion-docker.log'


def run_logged(command, log_path, cwd):
    # Solo se registra la salida pública del proceso. docker_ops mantiene las
    # consultas con claves y las exportaciones binarias fuera de esa salida.
    log_path = Path(log_path)
    log_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with log_path.open('w', encoding='utf-8', buffering=1) as log:
        if os.name != 'nt':
            log_path.chmod(0o600)

        def emit(message):
            log.write(message)
            log.flush()
            sys.stdout.write(message)
            sys.stdout.flush()

        emit('Actualización Docker OTI | ' + datetime.now(timezone.utc).isoformat() + '\n')
        environment = dict(os.environ)
        environment.update(PYTHONUTF8='1', PYTHONIOENCODING='utf-8',
                           PYTHONUNBUFFERED='1', COMPOSE_ANSI='never',
                           BUILDKIT_PROGRESS='plain')
        try:
            with subprocess.Popen(command, cwd=cwd, env=environment,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                  text=True, encoding='utf-8', errors='replace') as process:
                for line in process.stdout:
                    emit(line)
                code = process.wait()
        except OSError as error:
            emit('No se pudo iniciar el actualizador: ' + str(error) + '\n')
            code = 1
        emit('\nResultado del actualizador: código ' + str(code) + '\n')
        return code


def main():
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(errors='replace')
    try:
        return run_logged([sys.executable, '-u', str(ROOT / 'scripts/docker_ops.py'),
                           'actualizar'], LOG, ROOT)
    except OSError as error:
        print('No se pudo guardar el registro de actualización: ' + str(error), file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
