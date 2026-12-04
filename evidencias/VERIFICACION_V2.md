# Verificación de Docker y preparación Ubuntu

Fecha: 10 de noviembre de 2026. El sistema mantiene ocho equipos ficticios y no consulta la red institucional.

## Despliegue comprobado

El usuario ejecutó ACTUALIZAR_DOCKER.cmd en su sesión de Windows, con acceso al motor Docker Desktop. La sesión del asistente sigue sin poder controlar directamente el canal del motor; la aplicación y el informe del lanzador permitieron verificar el resultado.

- Motor: Docker 29.9.3, contenedores Linux x86_64.
- Aplicación: /api/deployment confirma platform=linux, container=true y deployment=docker.
- Servicios principales: app, demo, grafana, prometheus y telegraf en marcha.
- Disponibilidad: base de usuarios, métricas, paneles y simulador listos.
- Fuente de Grafana: http://prometheus:9090, dentro de Docker.
- Se conservan las cuentas admin.oti, operador.oti y consulta.oti.
- El servidor web usa el usuario sin privilegios definido en la imagen. El servicio initialize solo prepara los permisos y termina.

## Copia comprobada

Se creó la copia privada .runtime/v2/backups/20261110T170714192884Z. La revisión verificó los hashes de los cuatro volúmenes y de los archivos privados, sin mostrar sus claves.

| Volumen | Propietario UID:GID registrado |
|---|---|
| app-data | 10001:10001 |
| demo-data | 10001:10001 |
| prometheus-data | 65534:65534 |
| grafana-data | 472:0 |

La restauración preserva esos propietarios y rechaza volúmenes ya poblados. Se probó la exportación y restauración de archivos de prueba, la detección de copias alteradas y el rechazo de rutas peligrosas. **No se ha realizado todavía un traslado a una VM Ubuntu real.**

## Pruebas

29 pruebas automatizadas aprobadas: acceso por perfiles, sesiones, permisos, lecturas vencidas, texto del correo, disponibilidad de servicios, parámetros de despliegue y protección de la restauración.

La comprobación funcional de Docker se registra en v2-recorrido.json. Incluye lecturas, consulta de Grafana, CPU elevada, alerta y correo local, seguimiento, puerto sin enlace, falta de respuesta y recuperación. Los datos de contexto están en v2-docker-http.json y el resultado del lanzador en v2-docker-validacion.json.

Las capturas anteriores de resumen, puertos, correo, usuarios y menú móvil corresponden a la revisión de la interfaz. El diseño de esas pantallas no cambió con los ajustes de despliegue.
