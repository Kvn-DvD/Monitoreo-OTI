# OTI Monitoreo · Versión 2

Una entrada para acceso, equipos, gráficas, alertas y buzón: **http://127.0.0.1:8080/**.

## Pantallas

- Inicio de sesión con cuenta y contraseña.
- Resumen de equipos, CPU, temperatura y puertos.
- Switches y AP persistidos, con IP de gestión, VLAN, protocolo y acciones rápidas.
- Registro y edición de equipos, prueba de conexión y sincronización manual de AP desde controladores Cisco.
- Detalle de equipo y puertos disponibles según las métricas recolectadas.
- Centro de alertas con registro de seguimiento.
- Configuración de correo SMTP y WhatsApp en paralelo; el modo local conserva el buzón de desarrollo.
- Usuarios, preferencias y registro de actividad.

Las gráficas son de Grafana, integradas dentro de la aplicación sin duplicar la navegación. La interfaz propia usa React y TypeScript. El servidor usa Python y FastAPI; SQLite guarda usuarios, sesiones y preferencias. **Prometheus sigue siendo la base de métricas**.

## Perfiles

| Perfil | Acceso |
|---|---|
| Administrador | Consulta, demostración, seguimiento, usuarios, preferencias y actividad. |
| Operador | Consulta, demostración, buzón y seguimiento de alertas. |
| Consulta | Lectura de equipos, gráficas y alertas. |

Los permisos se verifican en el servidor. Las contraseñas se guardan con Argon2. Las sesiones usan cookies HttpOnly. Cambiar el perfil, restablecer la contraseña o desactivar una persona cierra sus sesiones. La contraseña propia se cambia al seleccionar el nombre en la parte inferior del menú lateral.

## Recorrido para la presentación

1. Entrar con la cuenta asignada y registrar un equipo de laboratorio autorizado.
2. Completar la IP de gestión, protocolo y credenciales; probar conexión antes de guardar.
3. Para equipos SNMP, configurar los OID de CPU y temperatura obtenidos de la MIB correcta.
4. Verificar que la lectura aparezca en Resumen y que la etiqueta de última comprobación sea reciente.
5. Para Cisco WLC, registrar el controlador y ejecutar **Sincronizar APs**.
6. Configurar SMTP y/o el proveedor WhatsApp antes de habilitar destinatarios reales.

Telegraf recoge métricas cada 10 segundos; las comprobaciones de conectividad se ejecutan cada 30 segundos por defecto. Prometheus guarda las métricas. El umbral inicial de CPU crítica es 80 % y debe aprobarse con la OTI. Los valores SNMP y las rutas RESTCONF dependen del fabricante, modelo, MIB e IOS XE.

El modo de correo local no entrega mensajes a servidores externos. «Sin respuesta» indica que el protocolo configurado no respondió; no afirma una causa eléctrica. Una lectura ausente o vencida no se convierte en cero.

## Alcance y siguiente etapa

El inventario operativo comienza vacío; los documentos históricos de inventario no se importan como dispositivos consultables. Un SSID no identifica de manera única un AP.

Antes de producción, la OTI debe validar modelos, MIB, OID, firmware, certificados, ACL, rutas de red y escalabilidad del sondeo. No se presume compatibilidad general con OpenConfig ni con una ruta RESTCONF concreta.

Para la VM Ubuntu se necesitarán redes autorizadas, HTTPS, credenciales, SMTP/WhatsApp aprobados, copias de seguridad y reglas de acceso. Las pruebas automatizadas no sustituyen la aceptación contra hardware real.

## Docker y traslado

La instalación se comprobó en contenedores Linux. `python scripts/docker_ops.py actualizar` guarda antes una copia de los datos y `python scripts/docker_ops.py respaldo` permite crear nuevas copias. La dirección pública y la conservación de métricas se configuran fuera del código de la interfaz.

El procedimiento para trasladar las fuentes y restaurar los cuatro volúmenes está en [la guía Ubuntu](../deploy/ubuntu/README.md). La copia privada contiene claves y se debe transportar por separado del ZIP de fuentes.


## Actualización 2.1 de inventario y notificaciones

El inventario guarda las credenciales cifradas en SQLite y genera configuración Telegraf administrada. Configuración incorpora destinatarios, prueba e historial de correo y WhatsApp. El modo inicial es el buzón local. El administrador puede configurar SMTP con verificación TLS y un proveedor WhatsApp mediante variables de entorno. Conserva en una copia privada las claves `equipment.key` y `notification.key` junto con la base `oti.sqlite3`.

La guía de uso y las notas de telemetría están en [Correo y telemetría](CORREO_Y_TELEMETRIA.md). La interfaz de producción debe compilarse con Node 24 antes del despliegue.
