# Incorporación de AP: pendiente de validación

La demostración no consulta controladores ni AP reales.

1. Obtener marca, modelo y versión del controlador Cisco o de otra plataforma (por ejemplo Omada).
2. Revisar si permite exportar o consultar nombre del AP, modelo, serie, MAC, estado y ubicación.
3. Consultar la documentación oficial de esa versión para identificar SNMP o API disponibles. No adivinar direcciones ni funciones de la API.
4. Usar una cuenta de lectura autorizada. Comprobar una lectura de un AP y su identificador estable.
5. Conciliar el listado con el inventario y verificar en campo las ubicaciones que sigan sin resolverse.
6. Incorporar un adaptador concreto y sus pruebas solo después de confirmar el formato recibido.

Un SSID no identifica un AP. Varios SSID pueden pertenecer al mismo equipo; un mismo SSID puede anunciarse en varios AP. No sumar automáticamente los registros del Excel inalámbrico a los 67 AP Cisco.

Para equipos independientes, comprobar individualmente su acceso de gestión y capacidades. No asumir que todos los AP de otra marca son independientes.
