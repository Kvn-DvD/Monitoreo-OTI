# Correo y estado de la telemetría

Actualización del 16 de noviembre de 2026. Versión 2.1 de desarrollo.

## Notificaciones desde Configuración

El administrador dispone del apartado **Notificaciones por correo**. Puede activar o pausar los avisos, agregar hasta treinta destinatarios, activar o retirar direcciones, elegir qué avisos se envían y solicitar un correo de prueba.

- **Buzón local de pruebas**: es el modo inicial. El receptor SMTP del simulador captura los mensajes y permite leerlos en Demostración. Aunque se escriba una dirección real, este modo no entrega mensajes fuera del entorno.
- **Correos reales**: usa el servidor SMTP que autorice la OTI. Se indican nombre del servidor, puerto, STARTTLS o TLS, remitente y autenticación si corresponde. Al elegirlo y guardar, las alertas de demostración también pueden enviarse a los destinatarios activos. Los mensajes mantienen la identificación DEMO.

Los destinatarios son independientes de las cuentas de acceso al portal. Registrar un usuario no lo suscribe automáticamente al correo.

Antes de probar, guardar los cambios y elegir uno de los destinatarios activos. La prueba se puede realizar aunque los avisos automáticos estén pausados. El historial distingue pendiente, aceptado, parcial, omitido y fallido. La aceptación SMTP no acredita por sí sola la llegada al buzón final.

Los avisos disponibles son CPU, temperatura, equipo sin respuesta o lecturas vencidas, y problemas de recolección. La recuperación se puede activar por separado. El escenario Puerto sin enlace conserva su visualización; no se añadió una regla de correo para todos los puertos.

## Recorrido y conservación de datos

Grafana evalúa las reglas y envía una notificación autenticada a la aplicación. La aplicación consulta los destinatarios y las preferencias guardadas, registra una entrega en SQLite y la envía por el receptor local o por el servicio SMTP elegido. No es necesario reiniciar Grafana al cambiar destinatarios.

La cola persiste ante un reinicio. Los fallos transitorios de conexión se reintentan hasta tres veces; los errores de autenticación y destinatarios se registran sin reintentos automáticos. Un cambio de configuración omite las entregas pendientes anteriores para evitar enviarlas a un destino distinto. Se conservan hasta quinientos registros finalizados recientes, además de los pendientes.

La contraseña SMTP se cifra antes de guardarse. Su clave se encuentra en **notification.key**, dentro del volumen privado app-data. Se debe conservar junto con la base de datos en los respaldos. El procedimiento Docker existente respalda ese volumen completo y mantiene sus propietarios al restaurar. No incluir la clave ni los volúmenes privados en el ZIP compartible de fuentes.

La conexión externa exige cifrado y verificación del certificado. El receptor local no transmite a servidores externos y permanece dentro de la red de los contenedores. Los datos SMTP solo se editan con el perfil Administrador; ni la contraseña ni el token de recepción se devuelven al navegador.

## Activación en Docker y Ubuntu

Ejecutar **ACTUALIZAR_DOCKER.cmd** en Windows. El lanzador construye las imágenes, crea una copia privada y actualiza los servicios conservando los volúmenes. La aplicación añade sus tablas nuevas sin reemplazar usuarios ni preferencias existentes. Tras actualizar, entrar al portal y abrir Configuración.

El lanzador muestra el progreso y guarda la salida de cada intento en **.runtime/v2/actualizacion-docker.log**. Si falla, consultar sus últimas líneas para identificar la causa. Ese registro permanece fuera del ZIP compartible. Un mensaje del asistente de IA no acredita el resultado de la actualización; la comprobación Docker debe terminar correctamente.

No se necesita instalar un servidor de correo directamente en Ubuntu: la aplicación puede utilizar un SMTP existente desde el contenedor. Para envío institucional se necesitan los datos del servicio autorizado y conectividad desde la VM. El modo inicial permanece local hasta que el administrador guarde la configuración real.

## Estado real de SNMP y streaming

El flujo activo sigue siendo simulador HTTP → Telegraf → Prometheus → Grafana. La versión 2.1 no incorpora conexiones a equipos universitarios.

- `config/telegraf/perfiles/snmpv3.conf.example` es una plantilla desactivada. Requiere identificar equipo, OID, algoritmos y credenciales, y normalizar las métricas.
- `config/telegraf/perfiles/gnmi.conf.example` es una plantilla desactivada de suscripciones gNMI sobre gRPC con TLS. No está cargada por el Telegraf activo y no hay una suscripción real comprobada.
- gRPC es la base de comunicación. gNMI es una interfaz de gestión que utiliza gRPC. Algunos equipos Cisco pueden usar otra modalidad, MDT sobre gRPC, que requiere su propio perfil y comprobación. Esa entrada no se agregó como parte de la actualización de correo.

Tener Telegraf instalado o una plantilla disponible no acredita compatibilidad ni ingesta real. Faltan verificar modelos, versiones, rutas YANG/OpenConfig, certificados, permisos y adaptación a las métricas del panel.

Fuentes oficiales: https://docs.influxdata.com/telegraf/v1/input-plugins/gnmi/ y https://docs.influxdata.com/telegraf/v1/input-plugins/cisco_telemetry_mdt/.
