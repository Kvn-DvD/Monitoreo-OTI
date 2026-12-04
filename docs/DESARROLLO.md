# Registro del desarrollo local

Trabajo iniciado el 09/11/2026 (hora de Colombia/Perú). Las verificaciones automáticas registran su instante exacto en UTC.

1. Se revisó el entorno disponible: Windows con VS Code; Docker no disponible.
2. Se consultaron los repositorios y descargas oficiales de Telegraf, Prometheus y Grafana OSS. Se descargaron sus distribuciones portables para Windows y se comprobaron sus SHA256 antes de extraer. Versiones, orígenes y verificaciones: `componentes.json`.
3. Se creó este proyecto junto a los informes y se abrió la carpeta en VS Code. No se modificó el código de los tres productos ni los informes académicos.
4. Se desarrolló un generador de ocho equipos ficticios. La lectura inicial por archivo compartido presentó un problema de sustitución de archivos en Windows; se reemplazó por una lectura HTTP local a través de Telegraf.
5. Se configuró Prometheus para consultar Telegraf y conservar el historial local durante siete días.
6. Se construyeron seis dashboards propios en Grafana, con identificación de demostración, navegación, recursos, puertos y separación entre AP y switches.
7. Se prepararon reglas de CPU, temperatura, comunicación, datos vencidos y salud del colector. Se implementó un receptor SMTP local y una interfaz de escenarios y buzón.
8. Se ejecutaron comprobaciones de servicios, consultas y aprovisionamiento mediante sus API. Las pruebas funcionales se guardan en `evidencias/verificacion-local.json`; una prueba fallida se corrigió antes de repetirla.
9. Se prepararon ejemplos desactivados para SNMPv3 y gNMI, junto con un procedimiento de identificación de controladores y AP.
10. Se preparó una configuración Compose para Ubuntu, todavía sin ejecutar en esa plataforma.

## Revisión visual pendiente

La automatización del navegador se detuvo al no poder verificar con seguridad la dirección actual de la página. No se continuó con acciones de navegador ni se obtuvieron capturas del prototipo. Es necesario abrir los enlaces locales y revisar la presentación con el usuario antes de considerarla visualmente validada.

## Diferencia entre desarrollo y producción

La integración de software funciona localmente con datos simulados. Todavía no se han probado SNMPv3, gNMI, acceso a controladores, ubicaciones reales, correo institucional ni despliegue en Ubuntu. Esas tareas requieren comprobación específica, acceso autorizado y validación de la OTI.
