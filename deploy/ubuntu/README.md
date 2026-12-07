# Despliegue de OTI Monitoreo en Ubuntu

El sistema conserva la aplicación, Telegraf, Prometheus y Grafana en contenedores Linux. El inventario comienza vacío y admite equipos reales; habilita redes, credenciales, MIB/OID y certificados solo después de la autorización de la OTI. El despliegue se define en el compose.yaml de la raíz; el archivo de esta carpeta incluye esa misma definición.

## 1. Dejar actualizada la laptop

Con Docker Desktop en marcha, ejecutar `python scripts/docker_ops.py actualizar`. El proceso construye las imágenes, pausa los servicios, copia sus cuatro volúmenes de datos y los inicia con la nueva versión. No borra los volúmenes. El resultado de la comprobación se guarda en evidencias/v2-docker-validacion.json.

El progreso se escribe en la terminal y, si algo falla, en las últimas líneas del error. Cada ejecución reemplaza el registro del intento anterior y conserva el código de resultado del actualizador.

Para crear otra copia sin actualizar, usar `python scripts/docker_ops.py respaldo`. Al terminar se reanudan los servicios que estaban funcionando.

Las copias quedan en **.runtime/v2/backups/FECHA_UTC/**. Cada carpeta completa contiene manifest.json, cuatro archivos de datos y una subcarpeta private con los archivos de acceso necesarios. Se guardan usuarios, preferencias, alertas, paneles, métricas y buzón.

**La copia contiene inventario, credenciales cifradas y claves privadas. No publicarla ni mezclarla con el ZIP compartible de fuentes.** La restauración debe conservar `oti.sqlite3`, `equipment.key` y `notification.key` del mismo conjunto; sin esas claves las credenciales guardadas no se pueden recuperar. Los hashes permiten comprobar que los archivos llegaron completos; no sustituyen el traslado por un medio privado autorizado.

Los volúmenes `evolution-db-data` y `evolution-instances` (sesión de WhatsApp) no forman parte de la copia de `docker_ops.py`: tras restaurar en otra VM hay que volver a vincular el número desde **Notificaciones → WhatsApp → Vincular WhatsApp**.

## 2. Preparar la VM

La OTI debe disponer de Ubuntu con Docker Engine, Compose y Python 3.12, y asignar una carpeta al proyecto. La restauración conserva datos de Linux y requiere la misma arquitectura de procesador que la copia de origen.

Copiar y descomprimir las fuentes actualizadas en esa carpeta. Trasladar aparte la carpeta completa de la copia privada. No copiar programas de Windows ni carpetas node_modules.

## 3. Restaurar en un destino nuevo

Desde la raíz del proyecto, reemplazando la ruta del ejemplo por la de la copia recibida:

    python3 scripts/docker_ops.py restaurar --copy /ruta/privada/FECHA_UTC

**No ejecutar preparar antes de esta restauración inicial**, para evitar generar otras claves en el destino. La restauración verifica los hashes y rechaza rutas peligrosas, arquitecturas distintas, claves de destino diferentes y volúmenes que ya contengan datos. No sobrescribe una instalación existente.

Después de restaurar:

    python3 scripts/docker_ops.py preparar
    python3 scripts/docker_ops.py iniciar

La comprobación debe indicar siete servicios en marcha y aplicación lista (app, demo, telegraf, prometheus, grafana, evolution-db y evolution-api). También aparece un servicio initialize terminado correctamente; solo prepara los permisos y la semilla inicial. El servidor web se ejecuta como usuario sin privilegios.

Los archivos de datos conservan sus propietarios de Linux. La preparación inicial puede leer las claves privadas y deja una semilla temporal para el servidor; esa semilla se elimina al iniciar. Las claves originales del administrador permanecen en el directorio privado del proyecto.

## 4. Revisar el sistema

El acceso inicial permanece en **http://127.0.0.1:8080/** dentro de la VM. La OTI puede usar un túnel SSH para revisarlo desde otra estación. Los otros servicios no publican puertos al exterior.

Iniciar sesión con las cuentas conservadas, revisar las gráficas y ejecutar una incidencia de prueba. Las contraseñas cambiadas en la aplicación se conservan en la base de usuarios; el archivo de contraseñas iniciales puede no reflejar esos cambios.

## Vincular WhatsApp (Evolution API)

La vinculación se hace **desde la interfaz web**, sin abrir puertos ni túneles:

1. Entra como administrador y abre **Notificaciones**.
2. En la sección **WhatsApp**, pulsa **Vincular WhatsApp** (o **Cambiar número** si ya hay uno).
3. Acepta el aviso de reemplazo: se cierra la sesión anterior y se elimina el número registrado.
4. Escanea el código QR con WhatsApp → **Dispositivos vinculados** → **Vincular un dispositivo**. La ventana se cierra sola al conectar.
5. El número detectado se guarda como el único destino de alertas y de la prueba **Probar WhatsApp**. Para retirarlo, usa **Desvincular**.

El servicio `evolution-api` sigue escuchando solo en `127.0.0.1:8081` para diagnóstico. La app usa la URL interna `http://evolution-api:8080` y nunca expone el contenedor a la red.

La sesión del QR se conserva en los volúmenes `evolution-instances` y `evolution-db-data`: reiniciar o reconstruir los contenedores no obliga a escanear de nuevo. Solo se pierde si se eliminan esos volúmenes.

El backend solicita el QR únicamente al vincular y consulta el estado sin abrir conexiones Baileys duplicadas. Si Evolution responde `Connection Closed` o `conflict replaced`, usa **Desvincular** y vuelve a vincular; verifica también que el número no esté vinculado por otra sesión de Evolution con las mismas credenciales.

## Dirección institucional y conservación de métricas

Los parámetros están en .runtime/v2/docker.env. La preparación conserva los valores existentes. Ejemplos para el administrador, una vez que la OTI disponga del nombre y del acceso HTTPS:

    python3 scripts/docker_ops.py preparar --origin https://monitor.ejemplo.test --retention 30d
    python3 scripts/docker_ops.py actualizar

El nombre del ejemplo debe sustituirse por el autorizado. El administrador de la VM debe configurar el certificado HTTPS y el proxy antes de usar ese origen. El modo HTTPS activa las cookies seguras. El enlace de escucha sigue siendo local salvo que se cambie expresamente con --bind y --port; no se abre la VM a otras redes automáticamente.

La retención predeterminada es 7d. Debe ajustarse a la capacidad asignada por la OTI. Los registros de los servicios se rotan para limitar su crecimiento.

## Parada y nueva copia

    python3 scripts/docker_ops.py respaldo
    docker compose --env-file .runtime/v2/docker.env down

No añadir opciones para borrar volúmenes. Si una restauración se interrumpe y deja volúmenes parcialmente llenos, detenerse y conservar la copia; el programa no los limpia ni sobrescribe automáticamente.

## Referencias del procedimiento

- Variables de Compose: https://docs.docker.com/compose/how-tos/environment-variables/variable-interpolation/
- Volúmenes y copias: https://docs.docker.com/engine/storage/volumes/
- Filtros de archivos tar: https://docs.python.org/3.12/library/tarfile.html#extraction-filters
