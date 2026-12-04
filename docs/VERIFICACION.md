# Verificación de la versión local

Comprobación funcional: 09/11/2026 23:28:44 (UTC-05).

Solo integración local con métricas simuladas; sin conexión ni pruebas en dispositivos reales.

| Comprobación | Resultado |
|---|---|
| Simulador responde en modo demo | Correcto |
| Grafana y su configuración interna responden | Correcto |
| Ocho equipos demo llegan a Prometheus a través de Telegraf | Correcto |
| Prometheus alcanza al colector | Correcto |
| No hay métricas marcadas como reales | Correcto |
| Seis dashboards provisionados | Correcto |
| Dashboard disponible: oti-campus | Correcto |
| Dashboard disponible: oti-switches | Correcto |
| Dashboard disponible: oti-aps | Correcto |
| Dashboard disponible: oti-equipo | Correcto |
| Dashboard disponible: oti-alertas | Correcto |
| Dashboard disponible: oti-arquitectura | Correcto |
| Consultas PromQL de todos los paneles válidas | Correcto |
| Seis reglas de alerta cargadas | Correcto |
| Grafana consulta a Prometheus | Correcto |
| CPU simulada atraviesa Telegraf y Prometheus | Correcto |
| Grafana entrega un correo en el SMTP local | Correcto |
| Recuperación a valores normales | Correcto |
| Temperatura elevada produce correo local con mensaje claro | Correcto |
| Puerto habilitado sin enlace se distingue de puerto activo | Correcto |
| Equipo inaccesible no fabrica temperatura cero | Correcto |

También se comprobó sintaxis de Python y JavaScript, respuesta HTTP de los archivos de la interfaz, carga de la navegación en Grafana y tipos gauge/counter en las métricas.

**Pendiente:** revisión visual en el navegador, aprobación de la OTI, conexión a dispositivos reales, correo institucional y prueba del despliegue Ubuntu. El control del navegador se detuvo al no poder verificar su URL. No se presentan estas comprobaciones como pruebas en la red universitaria.
