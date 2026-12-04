# OTI · Monitoreo UNSM

**Versión 2.1 de desarrollo.** Una sola aplicación con menú lateral, inicio de sesión, permisos, inventario persistente y gráficas de Grafana integradas.

**Abrir:** http://127.0.0.1:8080/

## Inicio en este equipo

Haz doble clic en **INICIAR.cmd**. Si el motor de Docker está disponible, iniciará la versión con contenedores. Si no puede acceder al motor, abrirá el modo local de Windows.

- **INICIAR_LOCAL.cmd** inicia directamente el modo local. Mantén su ventana abierta.
- **INICIAR_DOCKER.cmd** prepara los accesos y ejecuta la construcción e inicio en Docker.
- **ACTUALIZAR_DOCKER.cmd** actualiza la instalación Docker guardando antes una copia de sus datos.
- **RESPALDAR_DOCKER.cmd** crea una copia privada de los cuatro volúmenes y las claves.
- **VERIFICAR_DOCKER.cmd** comprueba los servicios y guarda el resultado.
- **DETENER.cmd** detiene el prototipo sin borrar los datos.
- **ABRIR_APLICACION.url** abre la entrada única cuando los servicios están iniciados.

Los accesos iniciales están en **.runtime/v2/accesos-locales.txt**. Hay tres cuentas: admin.oti, operador.oti y consulta.oti, cada una con su propia contraseña. Ese archivo es privado y no se incluye en las fuentes para compartir. Si cambias una contraseña en la aplicación, la copia inicial del archivo deja de servir para esa cuenta.

## Monitoreo de equipos reales

El inventario ya no se precarga con switches o AP ficticios. Registra equipos desde **Switches** o **Puntos Wi-Fi**: las credenciales se cifran en SQLite y Telegraf genera la configuración de recolección. El sondeo de conectividad se ejecuta cada 30 segundos por defecto; se puede ajustar con `OTI_PROBE_INTERVAL_SECONDS` (15–300). Los AP asociados a un controlador Cisco se actualizan por RESTCONF. El botón **Probar conexión** verifica el protocolo elegido antes de guardar.

Para SNMP, configura los OID de CPU y temperatura según la MIB, modelo y firmware exactos; estos valores no son universales. Si un fabricante no publica esos OID o no se configuran, esos gráficos y alertas no tendrán lectura. La integración con Cisco WLC depende de la ruta YANG disponible en el IOS XE del controlador.

Para correo saliente configura SMTP en **Notificaciones**. WhatsApp requiere copiar `.env.example` a `.env`, completar las variables del proveedor seleccionado y guardar en la aplicación el destino en formato E.164. Evolution API, Twilio y Meta Cloud API tienen requisitos de cuenta y plantilla propios. El modo local predeterminado solo captura correos en el buzón de desarrollo.

**Límite de validación:** las pruebas automatizadas y las respuestas RESTCONF simuladas no sustituyen una prueba de integración con los equipos, MIB, firmware, certificados, rutas ACL y credenciales autorizadas de la OTI. No lo declares listo para producción antes de validar esos elementos, el respaldo de claves y el envío real de alertas.

Consulta [la guía de la versión 2](docs/VERSION_2.md) para el recorrido de la interfaz y [la guía de despliegue Ubuntu](deploy/ubuntu/README.md) para respaldos y restauración.

## Componentes

| Componente | Función | Versión usada |
|---|---|---|
| React / TypeScript | Interfaz propia | 19.3.1 / 7.0.2 |
| Python / FastAPI | Usuarios, sesiones y aplicación | 3.12 / 0.162.2 |
| Telegraf | Recolección de lecturas | 1.40.3 |
| Prometheus | Base de métricas | 3.16.0 |
| Grafana | Gráficas y reglas de alerta | 13.3.0 |

Las distribuciones oficiales y sus verificaciones están registradas en [docs/componentes.json](docs/componentes.json). Las bibliotecas conservan sus licencias originales; Grafana se utiliza como servicio sin modificar su núcleo.

## Traslado a una VM Ubuntu

Consulta [la guía de traslado y restauración](deploy/ubuntu/README.md). La copia de fuentes y la copia privada de datos se trasladan por separado. La restauración conserva los volúmenes Linux y rechaza destinos que ya contengan datos.

## Preparación desde las fuentes

### Docker / futura VM Ubuntu

Se necesita Docker con Compose y Python 3.12 para generar los accesos iniciales:

    python scripts/docker_ops.py preparar
    python scripts/docker_ops.py iniciar

La imagen construye la interfaz y el servidor. Solo se publica el puerto 127.0.0.1:8080. Los demás servicios no publican puertos fuera de la red de contenedores. No se habilita acceso anónimo a los gráficos.

Para detener sin eliminar los volúmenes:

    docker compose --env-file .runtime/v2/docker.env down

El modo Docker y el modo Windows guardan los datos en lugares separados. Sus historiales, usuarios modificados y preferencias no se sincronizan automáticamente. Elige un modo para la presentación. Los datos Windows están en data/v2/; Docker usa los volúmenes del proyecto oti-monitoreo-v2.

### Windows sin contenedores

Preparar Python 3.12 y Node 24. Los servicios oficiales se descargan con scripts/descargar_componentes.py. Para dependencias y compilación:

    python -m pip install --target .runtime/v2/python-packages -r backend/requirements.txt
    cd frontend
    npm ci --ignore-scripts
    npm run build
    cd ..
    python scripts/v2.py preparar
    python scripts/v2.py serve --open

El supervisor añade la carpeta de bibliotecas al iniciar la aplicación. Los lanzadores de este equipo utilizan la ruta de Python guardada en .runtime/python-path.txt.

## Comprobaciones

- Compilación de TypeScript e interfaz.
- Pruebas de sesiones, perfiles, contraseñas, protección de peticiones e integración de Grafana en backend/tests/.
- Recorrido real con scripts/verificar_v2.py: CPU elevada, alerta Grafana, correo SMTP local, seguimiento, puerto sin enlace, pérdida de comunicación y recuperación.
- La evidencia del recorrido se guarda sin contraseñas en evidencias/v2-recorrido.json.

Para ejecutar las pruebas, instala backend/requirements-test.txt y añade .runtime/v2/python-packages a PYTHONPATH.

## Organización

- frontend/: aplicación React.
- backend/: servidor, sesiones y permisos.
- grafana/v2/: gráficas integradas.
- config/v2/: recolección, almacenamiento y aprovisionamiento.
- inventory/: referencias documentales y ocho equipos ficticios.
- scripts/v2.py: preparación, inicio y parada.
- .runtime/v2/: bibliotecas y claves locales, excluidas de las fuentes.
- data/v2/ y logs/v2/: datos y registros locales, excluidos de las fuentes.

Los informes Word y los inventarios fuente no se modifican con este cambio. Se conservó una copia de las fuentes anteriores en work/v2-backup/ del directorio de trabajo superior.
