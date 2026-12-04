# Arquitectura de la versión de desarrollo

## Lo que funciona localmente

Generador de métricas ficticias → lectura HTTP local → Telegraf → punto `/metrics` → Prometheus → paneles y reglas de Grafana → buzón SMTP local.

El generador no sustituye a Prometheus ni a Telegraf: ambos son los programas oficiales y procesan realmente las métricas. Los equipos de origen son simulados. El panel de escenarios es una pequeña interfaz propia en HTML, CSS y JavaScript, con servidor Python sin paquetes adicionales.

| Componente | Dirección local | Función |
|---|---|---|
| Grafana OSS | http://127.0.0.1:3000 | Seis paneles y reglas de alerta |
| Prometheus | http://127.0.0.1:9090 | Historial de siete días para el desarrollo y consultas |
| Telegraf | http://127.0.0.1:9273/metrics | Lectura del archivo y publicación de métricas |
| Demostración | http://127.0.0.1:8765 | Escenarios, ocho equipos ficticios y buzón local |
| SMTP de pruebas | 127.0.0.1:1025 | Recepción local; no retransmite correo |

Todos los servicios de Windows escuchan en 127.0.0.1. No se instalan como servicios del sistema, no se abren puertos del firewall y no se contacta a equipos de la universidad. Grafana permite lectura local de los paneles; la cuenta técnica de administración se genera al preparar el entorno y se guarda únicamente en `.runtime/admin.json`, excluida del repositorio.

## Datos y su interpretación

Los identificadores `core-demo-*`, `sw-demo-*` y `ap-demo-*` son ficticios. Sus ubicaciones y modelos ilustran el diseño. La carpeta `inventory/` contiene por separado referencias documentales saneadas del inventario recibido; no son métricas ni equipos conectados.

Cada muestra lleva `device_id`, `device`, `faculty`, `vendor`, `role` y `mode="demo"`. Los cambios de CPU, temperatura y tráfico se guardan como valores, no como etiquetas. No se usan SSID, clientes individuales, contraseñas, IP internas ni números de serie reales como etiquetas de demostración.

Telegraf consulta las lecturas HTTP locales cada cinco segundos y publica cada cinco segundos. Prometheus consulta cada cinco segundos. Las métricas que Telegraf deja de actualizar caducan tras veinte segundos; la última lectura correcta de cada equipo tiene además una métrica independiente. Grafana muestra las interrupciones como ausencia de datos y no rellena las curvas con cero.

`up` de Prometheus indica que pudo consultar al colector. Se diferencia de `oti_device_reachable`, que representa la comunicación simulada de cada equipo. Una pérdida de comunicación no prueba un corte de energía. Para identificar causas se necesitarán datos adicionales y validación de la OTI.

## Alertas de demostración

CPU > 80 %, temperatura > 70 °C, pérdida de comunicación y datos vencidos se mantienen durante treinta segundos antes de alertar. También hay reglas para colector inaccesible y fuente sin métricas. Los umbrales son ejemplos; deben validarse por modelo y criterio operativo. El puerto sin enlace solo modifica la visualización: alertarlo exige que se haya identificado como puerto que debe permanecer conectado.

Los correos se entregan en el SMTP local, con direcciones ficticias del dominio reservado `example.test`. No existe entrega a destinatarios institucionales. La interfaz del buzón conserva hasta cincuenta mensajes en `data/demo/inbox.json` y muestra su contenido como texto.

## Incorporación posterior de datos reales

Los ejemplos `config/telegraf/perfiles/*.example` están desactivados. SNMPv3 y gNMI requieren autorizaciones y configuración específicas. No basta con cambiar la dirección del generador: hay que comprobar OID/ruta, escala, estados, identificador, etiquetas y disponibilidad de cada lectura, y adaptar al esquema de métricas del panel.

La compatibilidad gNMI/OpenConfig depende del equipo, firmware, modo, modelos y rutas. Para los dos Core se debe confirmar el PID completo y si funcionan con NX-OS o ACI. Los Catalyst y equipos sin modelo necesitan su comprobación específica. Los AP se incorporarán mediante el controlador o acceso individual que resulte documentado.

El despliegue real requerirá acceso restringido por red y usuarios, TLS donde corresponda, credenciales protegidas, correo autorizado, retención y respaldo definidos y continuidad de energía de la VM. El diseño en una sola VM concentra servicios: si esta deja de funcionar no podrá enviar sus propias alertas.

## Fuentes oficiales consultadas

- https://github.com/influxdata/telegraf
- https://github.com/prometheus/prometheus
- https://github.com/grafana/grafana
- https://docs.influxdata.com/telegraf/v1/input-plugins/http/
- https://docs.influxdata.com/telegraf/v1/output-plugins/prometheus_client/
- https://docs.influxdata.com/telegraf/v1/input-plugins/snmp/
- https://docs.influxdata.com/telegraf/v1/input-plugins/gnmi/
- https://prometheus.io/docs/concepts/jobs_instances/
- https://grafana.com/docs/grafana/latest/administration/provisioning/
- https://grafana.com/docs/grafana/latest/alerting/set-up/provision-alerting-resources/file-provisioning/
