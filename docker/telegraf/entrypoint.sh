#!/bin/sh
# Arranca Telegraf y lo reinicia cuando cambia telegraf.secrets.env.
#
# Telegraf lee las variables de entorno (community SNMP) solo al arrancar.
# La aplicación escribe el archivo de secretos cuando se registra o edita un
# equipo. Este vigilante detecta el cambio y reinicia Telegraf para que cargue
# las credenciales nuevas sin un reinicio manual por consola.
set -eu

SECRETS="${OTI_TELEGRAF_SECRETS:-/var/lib/oti-app-data/telegraf.secrets.env}"
CONFIG_DIR="${OTI_TELEGRAF_CONFIG_DIR:-/var/lib/oti-app-data/telegraf.d}"
MAIN_CONFIG="${OTI_TELEGRAF_MAIN_CONFIG:-/etc/telegraf/telegraf.conf}"
POLL="${OTI_TELEGRAF_POLL_INTERVAL:-5}"

child=''

start() {
    set -a
    if [ -f "$SECRETS" ]; then
        # shellcheck disable=SC1090
        . "$SECRETS"
    fi
    set +a
    telegraf --config "$MAIN_CONFIG" --config-directory "$CONFIG_DIR" \
        --watch-config poll --watch-interval 10s &
    child=$!
}

stop() {
    if [ -n "$child" ]; then
        kill -TERM "$child" 2>/dev/null || true
        wait "$child" 2>/dev/null || true
        child=''
    fi
}

fingerprint() {
    if [ -f "$SECRETS" ]; then
        sha256sum "$SECRETS" 2>/dev/null | cut -d' ' -f1
    else
        echo 'sin-archivo'
    fi
}

reload() {
    echo 'oti-telegraf: telegraf.secrets.env cambió; reiniciando Telegraf' >&2
    stop
    start
}

trap 'stop; exit 0' TERM INT
trap 'reload' HUP

start
last=$(fingerprint)

while :; do
    sleep "$POLL"
    if ! kill -0 "$child" 2>/dev/null; then
        wait "$child" 2>/dev/null || true
        child=''
        start
        last=$(fingerprint)
        continue
    fi
    current=$(fingerprint)
    if [ "$current" != "$last" ]; then
        last="$current"
        reload
    fi
done
