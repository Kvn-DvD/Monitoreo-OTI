"""Parámetros portables; las claves se conservan en el archivo privado local."""
from pathlib import Path
from urllib.parse import urlsplit
import ipaddress,re

DEFAULTS={
    'OTI_BIND_ADDRESS':'127.0.0.1','OTI_HTTP_PORT':'8080',
    'OTI_PUBLIC_ORIGIN':'http://127.0.0.1:8080','OTI_COOKIE_SECURE':'false',
    'OTI_RETENTION':'7d','OTI_TIMEZONE':'America/Lima',
    'OTI_TELEGRAF_SHARDS':'1','OTI_PROMETHEUS_CONFIG':'prometheus-docker.yml',
    'OTI_WHATSAPP_PROVIDER':'','OTI_WHATSAPP_API_URL':'','OTI_WHATSAPP_INSTANCE':'',
    'OTI_TWILIO_WHATSAPP_FROM':'','OTI_META_PHONE_NUMBER_ID':'',
    'OTI_META_TEMPLATE_NAME':'','OTI_META_TEMPLATE_LANGUAGE':'es','OTI_META_GRAPH_VERSION':'v22.0',
}
SECRET_KEYS=('OTI_FEED_TOKEN','OTI_TRAP_TOKEN','OTI_GRAFANA_PASSWORD','OTI_WHATSAPP_API_TOKEN',
             'OTI_TWILIO_ACCOUNT_SID','OTI_TWILIO_AUTH_TOKEN','OTI_META_ACCESS_TOKEN')
def read_env(path):
    result={}
    if Path(path).exists():
        for line in Path(path).read_text(encoding='utf-8').splitlines():
            if not line.strip() or line.lstrip().startswith('#') or '=' not in line:continue
            key,value=line.split('=',1)
            if key.strip() in (*DEFAULTS,*SECRET_KEYS):result[key.strip()]=value.strip()
    return result
def validate(values):
    ipaddress.ip_address(values['OTI_BIND_ADDRESS'])
    if not values['OTI_HTTP_PORT'].isdigit() or not 1<=int(values['OTI_HTTP_PORT'])<=65535:raise ValueError('El puerto debe estar entre 1 y 65535.')
    origin=urlsplit(values['OTI_PUBLIC_ORIGIN'])
    if origin.scheme not in ('http','https') or not origin.hostname or origin.username or origin.password or origin.path not in ('','/') or origin.query or origin.fragment:raise ValueError('La dirección pública debe ser un origen HTTP o HTTPS, sin usuario, ruta ni parámetros.')
    if not re.fullmatch(r'[a-zA-Z0-9.:-]+',origin.hostname):raise ValueError('Nombre de servidor inválido.')
    try:origin.port
    except ValueError:raise ValueError('Puerto de la dirección pública inválido.')
    if values['OTI_COOKIE_SECURE'] not in ('true','false'):raise ValueError('OTI_COOKIE_SECURE debe ser true o false.')
    if (origin.scheme=='https')!=(values['OTI_COOKIE_SECURE']=='true'):raise ValueError('Usa cookie segura con HTTPS y cookie local con HTTP.')
    if not re.fullmatch(r'[1-9][0-9]*(h|d|w|y)',values['OTI_RETENTION']):raise ValueError('Retención inválida; por ejemplo 7d o 30d.')
    if values.get('OTI_TELEGRAF_SHARDS','1') not in ('1','2'):raise ValueError('OTI_TELEGRAF_SHARDS debe ser 1 o 2.')
    if values.get('OTI_PROMETHEUS_CONFIG','prometheus-docker.yml') not in ('prometheus-docker.yml','prometheus-ha.yml'):raise ValueError('OTI_PROMETHEUS_CONFIG debe ser prometheus-docker.yml o prometheus-ha.yml.')
    if not re.fullmatch(r'[A-Za-z_]+(/[A-Za-z_+-]+)*',values['OTI_TIMEZONE']):raise ValueError('Zona horaria inválida.')
    return values
def write_env(path,values):
    validate(values)
    Path(path).write_text('\n'.join(f'{key}={values[key]}' for key in (*SECRET_KEYS,*DEFAULTS) if key in values)+'\n',encoding='utf-8')
    if __import__('os').name!='nt':Path(path).chmod(0o600)
