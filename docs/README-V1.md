# OTI · Monitoreo de Ciudad Universitaria

Versión local de desarrollo para presentar y revisar con la OTI/UNSM.

**DEMONSTRACIÓN.** Las métricas de esta versión son simuladas. No representan el estado de la universidad. No se consultan equipos reales, no se usan credenciales institucionales y no se envían correos externos.

## Qué estamos construyendo

Un sistema que integra **Telegraf → Prometheus → Grafana**. La pantalla principal y los detalles se preparan en Grafana. Prometheus conserva las métricas y Telegraf las recoge y organiza.

En esta primera versión un generador local sustituye a los equipos para comprobar el recorrido completo. Los perfiles SNMPv3 y gNMI quedarán como ejemplos desactivados, pendientes de validar el modelo, firmware y permisos de cada equipo.

## Desarrollo

1. Descargar y verificar los programas oficiales.
2. Ejecutar el generador de datos de demostración, Telegraf y Prometheus.
3. Construir las pantallas de Grafana.
4. Comprobar la navegación, los datos y los escenarios de alertas.
5. Preparar instrucciones de uso y traslado a Ubuntu.

El proyecto incluye configuraciones legibles, paneles editables y un registro de las decisiones. No se modifican los informes en esta etapa.

## Abrir en este equipo

Los componentes ya están preparados en esta carpeta.

1. Ejecuta **INICIAR.cmd**. Puedes minimizar su ventana mientras utilizas el prototipo.
2. Abre el **panel de monitoreo** en http://127.0.0.1:3000/d/oti-campus/ciudad-universitaria?kiosk.
3. Para cambiar escenarios y revisar correos, abre http://127.0.0.1:8765/.
4. Usa **DETENER.cmd** o Ctrl+C en la ventana de inicio para finalizar. El historial se conserva.

También puedes abrir los accesos `ABRIR_MONITOREO.url` y `ABRIR_DEMOSTRACION.url`. Si los servicios ya están en marcha, no hace falta iniciarlos otra vez. En Grafana, Escape permite salir del modo de presentación si necesitas ver los controles completos.

La pantalla de escenarios está hecha con HTML, CSS y JavaScript; su servidor de pruebas utiliza Python. Los paneles de monitoreo funcionan en Grafana y consultan Prometheus. No se necesita instalar paquetes adicionales de Python.

## Qué puedes presentar

- Seis vistas: resumen, switches, puntos Wi-Fi, detalle, alertas y arquitectura.
- CPU, temperatura, puertos y tráfico de equipos ficticios.
- Escenarios de CPU alta, temperatura alta, equipo sin respuesta y puerto sin enlace.
- Recepción de correos de prueba en un buzón local, con recuperación de alertas.
- Inventario documental recibido separado de los equipos simulados.

La preparación de SNMPv3 y Streaming Telemetry para equipos reales sigue pendiente de pruebas y acceso autorizado. No se han verificado conexiones reales ni se presume compatibilidad por marca. La revisión visual completa en el navegador quedó pendiente: el control automático del navegador se detuvo al no poder verificar con seguridad su URL. Las comprobaciones realizadas por API se registran en `evidencias/verificacion-local.json`.

## Archivos principales

| Carpeta | Contenido |
|---|---|
| `config/` | Configuraciones de Telegraf, Prometheus y Grafana |
| `grafana/dashboards/` | Las seis vistas editables en formato JSON |
| `demo/` | Equipos ficticios, escenarios y buzón local |
| `inventory/` | Referencias documentales saneadas, sin IP internas ni credenciales |
| `scripts/` | Descarga, inicio, generación de paneles y comprobaciones |
| `docs/` | Arquitectura, presentación y registro del desarrollo |
| `deploy/ubuntu/` | Configuración de demostración para una futura prueba en Ubuntu |
| `.runtime/`, `data/`, `logs/` | Programas descargados, datos locales y registros; no se incluyen en el paquete de fuentes |

## Preparar otra PC Windows

Requiere Python 3.12 o posterior. Desde esta carpeta:

```powershell
python scripts/descargar_componentes.py
python scripts/construir_paneles.py
python scripts/local.py serve --open
```

Para comprobar la integración con los servicios en marcha:

```powershell
python scripts/validar.py
python scripts/validar.py --escenarios
```

La segunda comprobación modifica únicamente los escenarios de demostración y recibe mensajes en el buzón local. Después restaura el estado normal. La cuenta técnica generada se guarda en `.runtime/admin.json`; no se debe compartir ese archivo. Para editar paneles desde Grafana se utiliza esa cuenta; las definiciones guardadas en `grafana/dashboards/` son la base reproducible del proyecto.

## Ubuntu y presentación

- [Guía breve para presentar el prototipo](docs/GUIA_PRESENTACION.md).
- [Arquitectura y límites de la versión](docs/ARQUITECTURA.md).
- [Preparación de la demostración en Ubuntu](deploy/ubuntu/README.md).

La configuración de Ubuntu todavía no se ha ejecutado. El acceso institucional, el correo real y la integración con dispositivos se prepararán después de la validación con la OTI.

## Código abierto utilizado

- [Telegraf](https://github.com/influxdata/telegraf), licencia MIT.
- [Prometheus](https://github.com/prometheus/prometheus), licencia Apache-2.0.
- [Grafana OSS](https://github.com/grafana/grafana), licencia AGPL-3.0.

Se utilizan sus distribuciones oficiales sin modificar su código. Las configuraciones y los paneles del proyecto se desarrollan para este prototipo. Los detalles de versiones y verificación se guardan en `docs/componentes.json`.
