# Guía breve para presentar el prototipo

1. Ejecutar `INICIAR.cmd`. Si ya está funcionando, abrir `ABRIR_MONITOREO.url`.
2. Explicar que se presenta una versión de desarrollo con ocho equipos ficticios; todavía no está conectada a la red UNSM.
3. Mostrar el resumen de Grafana: disponibilidad, CPU, temperatura y puertos.
4. Abrir Switches y después el detalle de un equipo. Explicar qué significa puerto activo y por qué un puerto libre no es necesariamente una falla.
5. Abrir Puntos Wi-Fi. Diferenciar AP físico, SSID y ubicación por verificar.
6. Abrir la demostración en http://127.0.0.1:8765 y seleccionar Temperatura alta.
7. Volver al resumen. Esperar a que el valor cambie y mostrar Alertas. La regla espera una condición sostenida antes de notificar.
8. Revisar el buzón local. El correo ha sido generado por Grafana y recibido en este equipo; no se ha enviado a un correo institucional.
9. Seleccionar Todo en orden y observar la recuperación. El historial conserva la variación.
10. Mostrar Arquitectura y explicar la futura conexión a switches y controladores mediante las lecturas autorizadas.

## Preguntas para validar con la OTI

- ¿Los nombres, colores y mensajes se entienden?
- ¿Qué debe verse primero: facultad, equipo o incidencia?
- ¿Qué puertos deben generar una alerta si pierden enlace?
- ¿Qué umbrales y tiempos de espera son adecuados por equipo?
- ¿Quiénes recibirán correos y en qué horario?
- ¿Qué ubicaciones y modelos debemos completar antes del despliegue real?

No se afirma que los números de la demostración sean resultados de la universidad. Las fechas de pruebas reales posteriores deben conservar su fecha efectiva al elaborar los informes.
