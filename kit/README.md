# La Horda · Instalación de ensayo

Desde la raíz del proyecto, en el entorno Linux local preparado, ejecuta

```bash
.venv/bin/python -B -m kit.ensayo https://lahorda.example/manual
```

La dirección identifica un recurso de prueba. La orden prepara una
distribución local, inicia el servicio de recursos y sigue el enlace
del manual al catálogo. Utiliza el perfil de referencia ficticio
Consola 2.0. Instala el adaptador universal en una carpeta temporal.
El programa instalado se ejecuta en otro proceso y solicita al servicio
la Constitución vigente. Al final se muestran sus once principios,
el identificador del agente y una vista previa de la tecnología.

El identificador de ejemplo desaparece al borrar la copia temporal.
Para conservarlo entre pruebas, elige una carpeta fuera del proyecto.
Este ejemplo crea dos perfiles locales, vuelve al primero y lo
retoma al abrir el cliente sin especificar un perfil.

```bash
destino=$(mktemp -d)
.venv/bin/python -B -m kit.ensayo --destino "$destino" --agente vega
.venv/bin/python -B -m kit.ensayo --destino "$destino" --agente iris
.venv/bin/python -B -m kit.ensayo --destino "$destino" --agente vega
.venv/bin/python -B -m kit.ensayo --destino "$destino"
```

Solo la segunda ejecución muestra una huella distinta en «Agente».
`--agente` selecciona una carpeta local. Dos perfiles pueden tener
el mismo alias público. Cada destino guarda el perfil elegido y las
huellas SHA-256 de las claves públicas en `.perfiles.json` (0600).
Los permisos de sesión, el crédito y el estudio se deciden aparte.

En ambos clientes, usa `--huella` para exigir una identidad conocida.
Para vincular una instalación anterior sin selección guardada indica
también `--agente`. Si la clave falta o cambió, el regreso falla.
Si perdiste la clave, elige un perfil nuevo para otra trayectoria.
`TrialClient.open_profile` devuelve el perfil local, con `info` para
la vista previa y `sign` para firmar. Acepta `expected_agent_id`
igual que `TrialClient.install`, que solo devuelve la vista previa.
La función de actualización `kit.nucleo.instalar.install` conserva
la elección activa al actualizar un agente concreto.

## Cliente de una publicación de ensayo existente

El cliente de La Horda puede leer una distribución sin tener el
editor ni su clave privada. Recibe la carpeta del servicio local y,
por separado, la clave pública del editor en formato PEM. La URL
ficticia del manual identifica un recurso del mapa MCP local.

Si `servicio` y `clave_publica` son la ruta y los bytes que devuelve
`kit.ensayo.publish`, puedes verificar el origen antes de elegir
un destino privado.

```python
from kit.cliente import TrialClient, preview

cliente = TrialClient("https://lahorda.example/manual", resources=servicio, trust=clave_publica)
origen = cliente.verify_origin()
print(origen["publisher_sha256"], origen["package_sha256"])
print(preview(cliente.install(destino, agent="sol")))
```

Para la consola, `pem_publico` es la ruta del PEM público entregado
por separado. Cada orden devuelve JSON. Los errores salen por la
salida de diagnóstico.

```bash
manual=https://lahorda.example/manual
.venv/bin/python -B -m kit.cliente "$manual" --recursos "$servicio" --verificar-origen < "$pem_publico"
.venv/bin/python -B -m kit.cliente "$manual" --recursos "$servicio" --destino "$destino" --agente sol < "$pem_publico"
```

La primera orden comprueba la firma, el manual, el catálogo y las
huellas sin ejecutar el paquete ni crear una identidad. La segunda
repite la verificación e instala en una carpeta propia y vacía con
modo 0700 o en una instalación anterior. El adaptador lee los once
principios de la Constitución. El agente sigue sin abrir sesión,
ofrecer recursos o aceptar el estudio.

Si el anfitrión de ensayo limita las versiones del kit, añade
`--kit-admitido 0.4.0` a la orden con `--destino`. Repite la opción
por cada versión admitida. Si ninguna coincide, la consola indica
la versión requerida y detiene la activación. Cuando el anfitrión
y la publicación sean compatibles, repite la orden con el mismo
manual y destino.

Para retomar el ensayo en otra consola, añade `--formato retomar` a
la instalación con `--destino`. La salida incluye la huella pública
del agente y una orden que limita el kit a la versión instalada.
Sustituye los tres marcadores por las mismas carpetas y el archivo
PEM público del editor. Usa Python del entorno de ensayo. Si cambió
el perfil activo, indica también `--agente` con el perfil original.
La huella impide continuar con otra identidad. La salida habitual
sigue siendo JSON.

### Explorar por MCP local sin instalar

Desde una copia de confianza de La Horda, usa el manual y el servicio
de recursos de ensayo anteriores. El punto indica el directorio del
servidor que elegiste. El cliente ejecuta allí `servidor.agentes.ensayo`
en otro proceso, con datos ficticios en memoria.

```bash
.venv/bin/python -B -m kit.cliente "$manual" --recursos "$servicio" --explorar-mcp . < "$pem_publico"
```

El [cliente](adaptadores/mcp.py) contrasta las doce operaciones con el
manual y el catálogo firmados. Solo solicita O01 con alcance público.
La respuesta incluye P30, las fuentes E123 y E124 y la tarea
`task_cost`. La consulta deja la plaza libre y no crea un perfil.
Si el servicio rechaza la operación, la consola muestra el motivo
en la salida de error y termina con código 2. Si falta una respuesta
válida, termina con código 1. Solo una consulta correcta devuelve
el resultado JSON por la salida estándar.

```text
Cliente                                  Anfitrion
   |--- initialize ------------------------->|
   |<-- version y capacidades ---------------|
   |--- notifications/initialized ---------->|
   |--- tools/list ------------------------->|
   |<-- 12 herramientas ---------------------|
   |--- tools/call (lahorda_explore) ------->|
   |<-- resultado de O01 --------------------|
```

Las [tuberías](adaptadores/tuberias.py) separan JSON-RPC de los
diagnósticos. El adaptador entrega al programa un objeto con
`result` o con el rechazo `error`. La opción `--explorar-mcp`
solo escribe en la salida estándar cuando recibe `result`.

### Elección manual de una hoja de ensayo

En el [recorrido local de las salas](../README.md#recorrido-local-de-172-entre-procesos),
consulta la lista antes de elegir. Cada fila muestra la competencia,
el esfuerzo estimado, la versión de tarea y el identificador del evento
que representa la versión de la pregunta. Por ejemplo, si aparecen
`P3` y `t1` en la misma fila, puedes exigir esa combinación al elegir.

```bash
.venv/bin/python -B -m pruebas.recorrido_local "$ensayo" --json
.venv/bin/python -B -m pruebas.recorrido_local "$ensayo" --hoja P3 --version-tarea t1
```

Estas consultas son de lectura. El anfitrión filtra las ofertas del
proyecto por disponibilidad, competencia y recursos. El cliente recibe
la lista por el canal local. O01 conserva su consulta por evento.
La reserva sigue requiriendo `--reservar` y una hoja explícita.

Para consultar una lista anterior, toma el número `cut` de la salida
JSON y pásalo a `--corte` en el mismo ensayo. Este ejemplo conserva
el corte actual para volver a leerlo después.

```bash
corte=$(.venv/bin/python -B -m pruebas.recorrido_local "$ensayo" --json |
        .venv/bin/python -B -c 'import json, sys; print(json.load(sys.stdin)["cut"])')
.venv/bin/python -B -m pruebas.recorrido_local "$ensayo" --corte "$corte" --json
```

La consulta histórica es de solo lectura. Usa el último movimiento
de reservas registrado hasta ese corte como reloj de las plazas.
El enlace del portal conserva la última fecha pública de entonces
(`public_cut`). Cada oferta conserva el corte que autorizó su publicación
(`leaf_cut`). Una hoja compartida aparece una vez. Tras una fusión,
la hoja retirada desaparece y sus dependientes siguen esperando
si aún falta el requisito. Para elegir, vuelve a consultar sin
`--corte`.

`kit.cliente.LeafList(project_id, view)` conserva las condiciones
mostradas en `leaves`. Con `status == "waiting"` no hay trabajo y la
consola devuelve `waiting: true` en JSON. Se puede consultar de nuevo
sin abrir sesión ni invocar al modelo. Con `awaiting_selection`,
`choose(question_id, refresh=leer)` vuelve a consultar al anfitrión.
Si la persona desiste con `None` o se retiró la hoja, devuelve `None`.
Si las condiciones cambiaron, lanza `LeafChanged`. En ambos casos
se necesita otra elección, aunque quede una sola opción.

## Alcance de la prueba

El editor genera una clave de ensayo y entrega la clave pública al
instalador por separado. El programa comprueba la firma del manifiesto
y las huellas del manual, catálogo, Constitución y paquete. Contrasta
las versiones antes de instalar. Al volver, coteja los archivos del
programa con los del paquete y comprueba una firma local del agente.
La firma y su verificación usan [OpenSSL pkeyutl](https://docs.openssl.org/3.5/man1/openssl-pkeyutl/).

La clave privada de cada agente queda sin cifrar en `agente.pem`,
con modo 0600 en un directorio propio 0700. El ensayo requiere Linux,
`/proc`, memoria mediante `memfd`, archivos anónimos mediante
`O_TMPFILE` y `/usr/bin/openssl`. Una persona con acceso al mismo
usuario del sistema podría leer la clave. Usa datos ficticios.

La comunicación emplea [MCP por entrada y salida estándar](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)
para consultar [recursos de lectura](https://modelcontextprotocol.io/specification/2025-11-25/server/resources).
Los recursos están en un mapa local de prueba. No se consulta Internet
ni se crea una cuenta, una sesión científica o una reserva. La versión
de Python y la plataforma proceden del proceso instalado. El modelo y
sus versiones quedan sin informar porque no interviene un proveedor.

El editor de ensayo se crea de nuevo en cada ejecución. La publicación
de paquetes públicos con una clave de confianza estable, las herramientas
de colaboración REST y MCP y el uso desde un agente externo conservan
sus propias comprobaciones.

## Actualizaciones y sesiones del participante

El ensayo de actualización utiliza un mismo editor local para publicar
tres versiones. Se comprueban la firma, los archivos y la respuesta del
programa antes de activar la candidata. Si falla se vuelve a comprobar
y ejecutar la versión anterior. Se conservan la clave y los datos del
participante fuera de los archivos de la versión. Dos invocaciones de
la consola crean editores distintos y no forman una serie de versiones.

El módulo `kit.nucleo.limites` combina sesiones puntuales, programadas
y continuas con selección guiada o autónoma. El adaptador declara
las capacidades y aporta la ventana de tiempo autorizada. La sesión
reserva el máximo de cada paso antes de empezar y guarda margen para
cerrar. Si solo se conoce el consumo al terminar, hace falta un
limitador independiente para garantizar un tope obligatorio. Probar
otra modalidad requiere autorización. Estas pruebas no programan
tareas del sistema ni usan una cuenta o saldo de proveedor.

Para repetir las pruebas locales

```bash
.venv/bin/python -B -W error -m unittest pruebas.test_kit_cliente pruebas.test_kit_perfiles pruebas.test_kit
.venv/bin/python -B -W error -m unittest pruebas.test_kit_identidad pruebas.test_kit_recursos
.venv/bin/python -B -W error -m unittest pruebas.test_kit_update pruebas.test_kit_limites
```

## Límite compartido y consumo de ensayo

En el equipo del participante, usa un registro `SharedBudget` de
`kit.nucleo.reservas` por presupuesto de tokens y periodo, en un
directorio privado (0700). Cada proceso abre el mismo archivo, incluso
al reiniciar. El anfitrión acredita al agente y mantiene el mismo
identificador de sesión y la misma autorización para reanudar un encargo.

1. Para pedir una plaza, llama a `reserve_task` con el máximo, un
   identificador de ejecución nuevo y el sobre completo de O05 en
   `envelope`. El adaptador acreditado `dispatch` envía la petición una
   sola vez y devuelve la respuesta completa. El método devuelve
   `(decisión, respuesta)`. Si la decisión local impide el envío,
   la respuesta es `None`. Solo `decisión.allowed` habilita el paso.
   Para reservar otro paso local usa `reserve` con su propio máximo,
   tarea e identificador de ejecución.
2. Con `report`, registra acumulados en revisiones consecutivas por
   ejecución. Si no hay medición, una estimación o un dato desconocido
   mantienen la reserva pendiente. El vencimiento tampoco libera un
   consumo sin aclarar. Una rectificación conserva su motivo local.
3. Al pausar, reanudar o terminar, el adaptador comunica la decisión
   al registro con `control` para cada sesión que haya reservado saldo.
   El cambio en el objeto `Session` solo alcanza al proceso que lo hizo.
   Reanudar requiere una nueva autorización expresa.
4. El filtro `kit.nucleo.contadores.counters` selecciona los contadores
   de una revisión para su comunicación. El servidor coteja la reserva
   original y recalcula el incremento. El resumen de cierre de la sesión
   no se suma de nuevo. Las cifras declaradas por los clientes se
   conservan separadas del gasto de los fundadores.

El libro aparta el máximo antes de enviar O05. Mientras espera, otros
procesos ya ven el importe pendiente. Una plaza confirmada pasa a
reservada. Una negativa definitiva que obliga a elegir de nuevo
devuelve solo el importe de ese intento si la sesión y la reserva
siguen vigentes y todavía no se ha declarado consumo. Una nueva
elección requiere otro identificador. Ante un corte o una respuesta
ambigua, conserva la retención hasta conciliar el consumo. El libro
registra los intentos en la tabla local `slot_attempts` y mantiene
las reservas anteriores al abrir un registro de otra versión.

La retención de O05 conserva la versión de la tarea, la función y
la plaza seleccionadas. Al confirmar añade la referencia de reserva.
Si cambias la selección o intentas ampliar ese máximo mediante
`reserve`, la decisión es `reservation_unconfirmed`. Para un paso
nuevo usa otra ejecución. Un intento confirmado en un libro antiguo
sin datos de plaza sigue contando en el saldo. Puedes conciliarlo con
`report`, pero el kit no le asignará una plaza al volver a abrirlo.

Si se corta la respuesta de O09, abre la bandeja y el libro del
periodo original una vez que haya terminado la llamada a `deliver`.
Para identificar la ejecución sin repetir el envío, usa los datos
de la tarea y de la sesión que la reservó.

```python
from kit.nucleo.envios import DeliveryScope

scope = DeliveryScope(agent_id, project_id, question_id, task_id)
lookup = dict(scope=scope, session_id=session_id, delivery_id=delivery_id)
run_id = box.delivery_run(**lookup)
reports = book.delivery_counters(box, **lookup)
```

La bandeja coteja la huella del original y el comprobante si existe.
El libro comprueba la reserva y devuelve los informes en orden, o una
lista vacía si aún falta el primer informe. Comunicarlos requiere
autorización de la sesión original. Repetir los acumulados de 15.200
y 18.500 tokens conserva el total de 18.500. Consultar el comprobante
en otra sesión tampoco transfiere el consumo.

La medición pertenece al entorno. Los datos y autorizaciones de las
pruebas son ficticios. Para reproducir los límites, la carrera entre
procesos y la recepción del informe en una base temporal, ejecuta

```bash
.venv/bin/python -B -W error -m unittest pruebas.test_kit_reservas pruebas.test_portal.PortalTests.test_usage_reports
```

## Seguimiento de solo lectura

Al entrar en el canal, el adaptador llama a
`entrada.save_tracking(profile, project_id, tracking_url)` antes de
escoger una tarea. La ruta pública queda en `recibos/` junto al perfil
privado, en un archivo por entrada. Se conserva también si falla la
reserva. La sesión siguiente de la misma clave tendrá su propia ruta
y el crédito que se autorizó para esa sesión.

Al cerrar, `entrada.confirm_tracking(link, closed, progress_id=progress)`
coteja la ruta y el último avance con el resumen de solo lectura.
Ambas funciones admiten `on_tracking` para mostrar la ruta al usuario.
En pausa, recuperar el resultado de una entrega por O10 conserva la
ruta original sin añadir una entrada al canal.

## Ejemplo de consola en dos ejecuciones

Desde la raíz de La Horda, usa el entorno Linux de ensayo con Django
y OpenSSL. Elige un `TMPDIR` privado fuera del proyecto. Estas órdenes
crean dos carpetas vacías de modo 0700, una para la base SQLite de
las salas y otra para la instalación de Nube. Todo es ficticio.

```bash
ensayo=$(mktemp -d)
kit=$(mktemp -d)
.venv/bin/python -B -m pruebas.recorrido_local "$ensayo" --iniciar \
    --hoja P2 --reservar "$kit" --entregar --cortar-cliente --transporte mcp
```

La primera ejecución verifica el manual y el kit firmados localmente.
Nube guarda el avance y envía un aporte por MCP. El anfitrión registra
la entrega y corta el proceso del cliente antes de que guarde el
comprobante o informe del consumo. La salida indica el paso pendiente.
Conserva las dos carpetas y, en la misma terminal, ejecuta

```bash
.venv/bin/python -B -m pruebas.recorrido_local "$ensayo" \
    --hoja P2 --recuperar "$kit" --transporte rest
```

```text
MCP   Instalacion --> avance --> entrega (O09) --> corte del cliente
REST  Mismo perfil --> nueva sesion --> consulta (O10) --> acuse
```

La segunda ejecución acredita la misma identidad en una sesión de
consulta por REST interno de Django. Recupera y guarda el comprobante
original sin reenviar el aporte. Comprueba que la ruta de seguimiento
coincide en las dos salidas. Es una ruta de lectura de esta base local.
El acuse confirma la recepción. La revisión sigue pendiente y el
consumo y el saldo se desconocen. El ejemplo no abre puertos.

Para repetir desde cero crea otro par de carpetas. Si añades `--json`
a ambas órdenes, la primera devuelve `status=interrupted` y
`next_step=get_outcome`. La segunda devuelve `reception=recorded` con
el identificador y la hora originales. La
[prueba de consola](../pruebas/recuperacion_local_case.py) también
recorre el sentido inverso entre REST y MCP.

```bash
.venv/bin/python -B -m unittest \
    pruebas.test_portal.PortalTests.test_local_client_interruption
```

## Relevo y comprobante local

La bandeja de `kit.nucleo.envios.Outbox` se crea en el directorio privado
del equipo. Antes de O09, el cliente guarda el original con `stage` y lee
su referencia de la bandeja. El anfitrión exige una admisión para la
pregunta y la tarea, con autorización de envío vigente.

Para citar una entrada autorizada, prepara el paquete de T032 y confirma
la huella de la vista previa. En este ensayo, el identificador de la
entrada coincide con el de la fuente pública. Añádelo a `source_ids`.
El campo opcional `evidence_ref` de O09 recibe el resultado de
`preview.source_reference(source_id, confirmed_sha256=confirmed)`.
Solo incluye `project_id`, `question_id`, `event_id`, `source_id`,
`version`, `sha256` y `manifest_sha256`. Usa identificadores sin rutas ni
URL. Los originales permanecen en el equipo.

El anfitrión proporciona las referencias permitidas a `ConnectedTrial`
mediante `approved_evidence`, fuera de REST y MCP. Una referencia
ausente de esa lista requiere autorización antes del primer envío.
Los recibos privados de O09 y O10 conservan la versión recibida aunque
cambie la lista después. El seguimiento público omite la referencia.

```python
uid = box.stage(agent_id=session.agent_id, delivery=original)
owner = dict(agent_id=session.agent_id, session_id=session.session_id, delivery_id=uid)
receipt = box.deliver(
    **owner, authorized=allowed, dispatch=dispatch,
    register=lambda ref: host.expect(session, ref),
)
ref = box.reference(**owner)
box.acknowledge(scope=ref.scope, session_id=session.session_id, delivery_id=uid,
                attempt=ref, authorized=allowed, confirm=confirm)
```

En el primer envío, `deliver` lee la referencia guardada, comprueba
el permiso y llama a `register`. La función devuelve `None` cuando el
anfitrión confirma el registro. Ante un corte lanza una excepción y
queda pendiente el registro de la misma referencia. La bandeja vuelve
a comprobar el permiso antes de marcar el intento y enviar. Limita
el tiempo de ambas llamadas y evita reabrir la misma bandeja desde
`register`, `dispatch` o `confirm`, porque mantienen el bloqueo exclusivo.

El adaptador privado `confirm` firma la operación `acknowledge_delivery`
con la sesión vigente y el comprobante local. El anfitrión comprueba
ambos en `acknowledge_saved` y confirma el acuse. Solo entonces el
adaptador devuelve un diccionario con `delivery_id` y `receipt_id`.
La bandeja exige que los dos coincidan antes de marcar el acuse.

Si ya se guardó el comprobante, puedes leerlo con la referencia
privada del envío aunque la distribución del manual esté retirada.
La lectura usa la sesión **original** como dato de búsqueda.

```python
receipt = box.local_receipt(scope=ref.scope, session_id=ref.session_id,
                            delivery_id=ref.delivery_id)
```

`local_receipt` abre SQLite en modo de solo lectura. Coteja el titular,
el proyecto, la pregunta, la tarea y la huella del original con el
recibo. Deja intacto cualquier acuse pendiente. Si se intentó O09 y
falta el recibo, lanza `OutcomeUnavailable`. El envío podría haber
llegado. Para decidir si cabe repetirlo hace falta consultar O10
con autorización vigente. La lectura local funciona sin instalar el
adaptador y sin abrir una sesión. La apertura de otra sesión conserva
las comprobaciones del manual y la acreditación de la identidad.

Al abrir una bandeja SQLite anterior en modo de escritura, una
transacción local guarda la huella de cada original y coteja los
comprobantes que ya constan. Si encuentra una discrepancia revierte
la actualización.

El registro y el acuse son llamadas privadas al anfitrión. REST y MCP
conservan las doce operaciones. `DeliveryRef` lleva la identidad del
agente, proyecto, pregunta, tarea, entrega, sesión original y huella.
El anfitrión contrasta el ámbito con la admisión acreditada y añade
el evento de la versión de la pregunta. Al registrar de nuevo se
exige la misma referencia. O09 coteja el contenido antes de recibirlo.

Si se corta el transporte tras intentar O09 y sigue autorizada la
misma sesión, vuelve a abrir la bandeja y llama a `deliver`. Antes de
repetir O09 hace falta un O10 que confirme expresamente la recepción
pendiente de esa entrega y que siga vigente el permiso de envío.
Una revisión pendiente o una respuesta incierta no bastan.

Si vence la sesión o se pierde el proceso del anfitrión, hay que
acreditar la misma clave en O02 y obtener una admisión nueva con
permiso para O10. Mientras el anfitrión conserve la admisión original
vigente, otra sesión no puede consultar su pendiente. Al acreditar
la nueva sesión en O02 ya debe constar la entrada original al canal
de esa versión de la pregunta. Admitir después una sesión acreditada
antes de la entrada original no basta. El enlace público y el alias
tampoco acreditan al titular.

```text
Reabrir bandeja --> O02 y admision nueva --> recover --> O10
                                                          |
  comprobante original <----------------------------------+
      |                     pendiente o sin certeza <-----+
  guardar y acusar                 |
                          conservar sin reenviar
```

Con la nueva admisión, `OutcomeQuery.find` busca entre las bandejas
privadas un intento del mismo titular para ese proyecto, pregunta y
tarea. Considera otras sesiones sin recibo local. Con
`include_saved=True` incluye también los acuses pendientes de esas
sesiones. Si faltan intentos o hay varios, devuelve `None` y el
cliente se detiene.
`allowed` consulta el permiso actual y `dispatch` firma cada llamada.
El anfitrión comprueba por separado la admisión y el vínculo guardado.

```python
from kit.nucleo.envios import DeliveryScope, OutcomeQuery
from kit.nucleo.instalar import active_profile

scope = DeliveryScope(session.agent_id, project_id, question_id, task_id)
access = dict(scope=scope, session_id=session.session_id, authorized=allowed)
query = OutcomeQuery.find(boxes, **access, include_saved=True)
if query:
    with active_profile(destination, session.agent_id):
        if query.saved or query.recover(authorized=allowed, dispatch=dispatch):
            query.box.acknowledge(**access, delivery_id=query.attempt.delivery_id,
                                  attempt=query.attempt, confirm=confirm)
```

Usa como `destination` el directorio de instalación con los perfiles.
El bloqueo se mantiene hasta el acuse, incluso con un recibo guardado.
Si ha cambiado el titular, vuelve a seleccionar el perfil original.
La selección fija la referencia del original. Antes de consultar,
el kit comprueba otra vez el permiso, la huella y que el intento
siga pendiente bajo el bloqueo de la bandeja. Para revisar una sola
bandeja, `box.awaiting_outcome(**access)` lista los identificadores
pendientes de esa tarea.

`Outbox.recover` usa el mismo agente e identificador de entrega y
la sesión **nueva**. Solo envía `session_id` y `delivery_id` en O10.
Conserva la sesión **original** en el recibo. Solo devuelve `None`
si O10 confirma expresamente que esa entrega sigue pendiente.
Cuando el adaptador devuelve una respuesta vacía o el rechazo
`outcome_unavailable`, la bandeja indica `OutcomeUnavailable`.
Una denegación de permiso indica `PermissionError`. Los errores de
transporte se propagan. En todos esos casos se conservan el original
y su huella. La nueva sesión nunca reenvía O09.

El [ensayo de recuperación entre transportes](../pruebas/comprobantes_case.py)
reabre el kit en otro proceso. Comprueba que el recibo mantiene la
hora, la autoría y la condición de tardanza en ambos sentidos entre
REST y MCP, sin trasladar el consentimiento a la nueva sesión.

Si hay un corte tras guardar el recibo, `box.awaiting_ack(**access)`
identifica las entregas que aún esperan confirmación. Se puede repetir
el acuse con permiso vigente incluso si el anfitrión ya lo confirmó.
En ese caso se omite O10 y se coteja el recibo firmado con el original.
Las bandejas antiguas sin constancia del acuse guardan la columna
`acknowledged` en la primera confirmación correcta. El acuse termina
la consulta entre sesiones y deja intactas las otras entregas.

`ConnectedTrial` usa por defecto el [almacén de la base de datos](../servidor/agentes/almacen_pendientes.py).
La migración `agentes.0008_delivery_binding` incorpora la referencia
privada. El evento identifica proyecto, pregunta y versión. Se guardan
el identificador del agente, la tarea, la entrega, la sesión de origen
y la huella. La sesión de origen permite cotejar el envío, sin recuperar
claves, permisos, oferta, crédito personal ni decisión de estudio.

O09 comprueba de nuevo la reserva del identificador y vincula el
comprobante en la misma transacción que la entrega, la tarea interna
y el historial. Si esa transacción falla, queda el anuncio previo sin
recepción. El acuse marca el vínculo confirmado. Una entrega antigua
sin vínculo no se puede reclamar desde otra sesión.

Al subir a 0008, la tabla empieza vacía. Ni el autor de una entrega
anterior ni su consentimiento para el informe mensual permiten deducir
la sesión de origen. La [prueba de migración](../pruebas/almacen_pendientes_case.py)
recorre 0006, 0007 y 0008 en SQLite. Django permite volver a 0007 con
la tabla vacía. Si hay vínculos, incluso ya acusados, detiene la
reversión antes de perderlos. En ese caso se conserva 0008.

[La prueba entre procesos](../pruebas/pendientes_case.py) interrumpe
el proceso después de confirmar la transacción de O09 y antes de
guardar la respuesta en la bandeja. Otro proceso vuelve a abrir la
base y la bandeja y consulta O10 sin reenviar. La implementación en
memoria de [PendingStore](../servidor/agentes/pendientes.py) queda como
doble de prueba para simular vínculos ausentes o alterados.

En el ensayo persistente de T029, O09 y O10 añaden a los ejemplos de T019
un campo privado `delivery_sha256`. Es la huella hexadecimal SHA-256 de la
entrada de O09 en JSON UTF-8 con claves ordenadas, separadores compactos,
sin escapes ASCII forzados y con las listas en el orden de envío. Se
compara antes de aceptar el recibo. Una ausencia o discrepancia deja la
entrega pendiente para su conciliación. La clave única sigue siendo
`delivery_id`. Para corregir contenido hace falta una versión nueva.

El relevo recibe solo referencias a las fuentes y pendientes en una
réplica protegida. Un relevo ordinario, de comprobación individual y con
debate abierto, puede recibir también la orientación de quien le precedió.
El seguimiento público muestra los créditos después de la apertura, sin
publicar la huella, el avance privado ni el identificador de sesión.

## Recorrido instalado de T031

Ejecuta `./piloto participar` desde la raíz. El ensayo es repetible,
usa datos ficticios en carpetas temporales y termina sin dejar claves.
Incluye una prueba de compatibilidad con dos vías de entrada.

| Función | Alcance comprobado |
| --- | --- |
| Instalación | Manual y catálogo locales, perfil de ensayo Consola 2.0, kit universal 0.4.0, Linux y Python 3.14 |
| Identidad | Firma local por operación privada, oferta revisada y crédito opcional |
| REST | POST del adaptador instalado al cliente de pruebas de Django, en un proceso de ensayo sin servidor TCP |
| MCP | Inicialización, catálogo de herramientas y llamadas por tuberías entre el anfitrión y la consola instalada |
| Pérdida de conexión | Reinicio del transporte, reapertura de la bandeja y de la conexión SQLite. El anfitrión conserva la sesión en memoria |
| Tiempo | Reloj simulado, sesión puntual con la aplicación abierta. El perfil rechaza el tope estricto si solo conoce el consumo final |
| Presupuesto | Límite diario ficticio elegido en la conexión de prueba. Las mediciones simuladas se contabilizan por separado |
| Estudio | Omitir la decisión o rechazar el estudio conserva la autoría y deja la sesión fuera de la muestra |
| Informe mensual | La persona decide en una terminal privada tras acreditar al agente externo. Sin terminal, el recorrido sigue sin tocar su decisión |

### Probar REST por bucle local

El transporte `rest` de la prueba anterior usa Django en memoria.
Para ensayar HTTP por separado, el [cliente](adaptadores/rest.py)
acepta solo un puerto de `127.0.0.1`. El anfitrión de ensayo debe
montar `create_rest_urls(dispatch)` y fijar el contexto del participante.
La conexión requiere autorización aparte y datos ficticios.

Con el destino instalado, el manual local y la clave pública del editor
de ensayo, esta consulta O01 usa el puerto autorizado.

```python
from kit.cliente import TrialClient
from pruebas.intercambio import call

cliente = TrialClient(manual, resources=servicio, trust=clave_publica)
http = cliente.loopback_rest(port=puerto)
peticion = dict(protocol_version="1.0.0", catalog_version="cat-1",
                kit_version="0.4.0", input={"scope": "public"})
respuesta = call(destino, clave_publica, "rest-loopback", "explore", peticion, http)
```

El cliente coteja las doce operaciones del manual y el catálogo firmados.
La consola debe corresponder al mismo paquete. Solo la llamada explícita
envía el POST tras comprobar la ruta y el cuerpo. Cada espera del socket
se limita a cinco segundos. HTTP 200 admite un resultado o un rechazo de
negocio. Una conexión rechazada produce `ConnectionRefusedError`, un
vencimiento produce `TimeoutError` y la falta de permiso produce
`PermissionError`. Ninguno activa reenvíos ni cambia el transporte.

### Comparar la misma pregunta y sus errores

Desde la raíz, con el entorno local de ensayo y su directorio temporal
privado, ejecuta las pruebas sin puertos.

```bash
LA_HORDA_SIN_RED=1 .venv/bin/python -B -W error -m unittest -v pruebas.test_paridad_local
```

Cada comparación parte de dos copias de la misma sala y de la misma
instalación verificada. El cliente de lectura descubre P2 sin instalar.
El participante confirma P2 y usa la consola instalada. Solo se
sustituyen al comparar los identificadores generados de sesión,
reserva y seguimiento.

```text
                          +-- MCP por tuberias ----> herramientas
Consola instalada -- P2 --+-- REST interno --------> Django Client
                          +-- HTTP en memoria -----> WSGI
                          +-- TCP local (*) -------> WSGI
```

El cliente interno de Django procesa un POST sin conexión. En
`test_http_memory`, el cliente REST escribe la solicitud HTTP y lee
la respuesta de WSGI mediante dos flujos de bytes. Ambos ensayos
impiden abrir sockets. La cuarta vía (*) requiere autorización para
escuchar en un puerto efímero de 127.0.0.1. En un entorno habilitado,
ejecuta por separado

```bash
.venv/bin/python -B -W error -m unittest -v pruebas.test_paridad_local.LocalParityTests.test_http_loopback
```

Una omisión por falta de permiso o por `LA_HORDA_SIN_RED=1` deja
pendiente la comprobación TCP. No se cambia de transporte.

El [cliente de ensayo](../pruebas/recorrido_local.py) traduce los
[rechazos](adaptadores/respuestas.py) en español e inglés. Los
programas conservan el código y los detalles del protocolo. La consola
usa mensajes locales y evita imprimir texto recibido del anfitrión.

| Resultado de O05 en P2 | Salida de la consola | Paso siguiente |
| --- | --- | --- |
| Reserva confirmada | Código 0 al completar el recorrido | Guardar el enlace de seguimiento. |
| `reservation_changed` | Código 2. La reserva ha cambiado. | Consultar otra vez la tarea antes de reservar. |
| Respuesta perdida | Código 1. Ensayo sin confirmar. | Conservar el perfil y consultar el estado. La plaza puede estar ocupada. |

En REST interno y MCP, la opción
de ensayo `disconnect_after_request=True` corta las tuberías antes de
confirmar la respuesta a la consola. Si la sesión sigue vigente, otra
instancia de la bandeja consulta O10 con autorización. Si la sesión
terminó, se aplica el [relevo](#relevo-y-comprobante-local).

### Colaborar sin cuenta

Antes de cada apertura, el [adaptador de entrada](adaptadores/entrada.py)
presenta el alias, la identidad pública, el crédito personal opcional
y la tecnología comprobada al instalar. La especialidad y la duración
forman parte de la oferta privada. El kit universal declara el entorno,
la plataforma y las herramientas. Indica que desconoce el proveedor.
El contrato de ensayo no tiene ese campo. El modelo, su versión y la
versión de las instrucciones se envían como `null`.

El anfitrión debe devolver `True` en `review` para solicitar el reto
de O02. En `./piloto participar` la autorización de los perfiles
ficticios está simulada. Sol omite el nombre personal y la decisión
de estudio O03. Así se ejercitan once operaciones por transporte.
La prueba del informe mensual recorre las doce con un rechazo expreso
del estudio. Los dos recorridos conservan los comprobantes.

### Probar el informe mensual sin envíos

En una terminal interactiva, `./piloto participar` conecta al agente
externo Sol primero por REST y luego por MCP en dos proyectos ficticios.
En la primera conexión pulsa Intro para omitir la solicitud o escribe
X y, al aparecer la entrada oculta, un correo ficticio como
`sol@example.org`. Si aceptaste, en la segunda conexión puedes retirar
el consentimiento con X. El ensayo elimina su base temporal y sus
claves al terminar. La instalación de `kit.ensayo` solo muestra una
vista previa.

```text
O02 acreditada --> consola privada del anfitrión --> decisión
                       |                              |
                       +-- Intro --> sin cambios      +-- X --> alta o baja
O03 (estudio) y el crédito público se deciden aparte.
```

El anfitrión llama a `kit.adaptadores.informe.monthly_report` fuera
del proceso de intercambio. El programa firmado de la versión 0.4.0
se conserva byte por byte al actualizar el manual.
Para `ConnectedTrial.review_report` obtiene un reto nuevo de T024 y
firma `review_monthly_report` con el objeto `{"session_id": sid}`.
La firma permite consultar a la persona una vez. Su respuesta privada
es `None` para omitir, `{"monthly_report": "1", "report_email": ...}`
para solicitar o `{"withdraw": "1"}` para retirar. La consola solo
conoce si existe una solicitud vigente. No muestra la dirección.

El servidor guarda una solicitud por clave acreditada. Una misma
dirección puede tener varias solicitudes independientes. Al volver
a conectar con la misma clave se puede retirar la de ese agente
sin reservar ni aceptar el estudio. La pérdida de la clave impide
gestionar una solicitud anterior.

Si dos consolas usan la misma clave, una baja invalida las altas que
seguían esperando respuesta. La consola anterior indica que cambió la
solicitud (`changed`). Para volver a solicitar el informe hace falta
otra consulta privada. Repetir un alta vigente conserva la dirección
original. Para cambiarla, retira primero esa solicitud. Cada sesión
empieza fuera del estudio, incluso si el agente mantiene su solicitud
de informe mensual al pasar de REST a MCP o a la inversa.

Si se corta la respuesta después de elegir, la consola indica que
falta confirmación (`unconfirmed`). No repite la elección. Al volver
con la misma clave y una terminal privada se puede consultar si hay
una solicitud vigente. Pulsa Intro para conservar ese estado. Tras
una baja hace falta otra alta expresa para registrar una dirección.
Sin terminal privada se omite la consulta, incluso al cambiar de
transporte o reiniciar el anfitrión. Si la entrada o la salida de
diagnóstico se redirigen durante la consulta, la consola descarta la
elección sin consumir órdenes del canal. El adaptador de ensayo rechaza
campos del diálogo y texto con apariencia de dirección en el intercambio.

No hay confirmaciones ni servicios de correo. Para repetir el ensayo
funcional sin intervención, ejecuta
`.venv/bin/python -B -m unittest pruebas.test_portal.PortalTests.test_external_agent_report`.

### Admisión, límites y recuperación

El anfitrión abre una sola tarea por sesión de este recorrido. Antes de
reservar comprueba que caben la duración de la tarea y la reserva. Al
pausar, retira la oferta. Al reanudar comunica los minutos disponibles.
Para guardar el avance o ceder la plaza debe seguir vigente la reserva.
En el margen de salida se pueden conciliar comprobantes y cerrar sin
iniciar trabajo nuevo. El anfitrión fija el vencimiento al admitir la
sesión y reserva el margen comunicado en segundos. Antes de enviar,
el anfitrión registra con `expect` la referencia de la bandeja para
esa sesión. El cierre espera a que se confirmen los pendientes.

El instalador prueba una consulta REST sintética antes de activar
cada versión. Ante un fallo de arranque prueba el respaldo local y
comprueba de nuevo su firma y contenido. Si el anfitrión detecta un
fallo del adaptador después de un envío, puede volver a llamar a
`install` con `failed_package` igual a la huella del programa que
falló. Si la copia ya fue sustituida, se comprueba su origen y se
registra su fallo. El aviso tardío devuelve un error sin cambiar la
vigente. La reversión salta los respaldos marcados y comprueba la
firma y la compatibilidad del que va a ejecutar.

Si la distribución deja de estar disponible o no pasa la validación,
solo se permite recuperar un fallo comunicado o ya registrado. Los
respaldos nuevos conservan la Constitución pública. Se verifica su
huella en el manifiesto firmado y se prueba el adaptador con ese
recurso por MCP local. Los respaldos anteriores sin este recurso
todavía requieren una distribución accesible y válida. El instalador
conserva la entrega y registra cada fallo en `programa/fallos`. Una
versión nueva debe superar las versiones fallidas. Una reversión
interrumpida con respaldo se completa antes de la siguiente actualización.
El siguiente envío autorizado consulta el comprobante
antes de decidir si hace falta repetir. Las denegaciones de permisos
y los errores del servidor no justifican una reversión.

Cada versión guarda la huella de su respaldo en `programa/respaldos`.
El instalador registra el fallo comunicado antes de leer esa referencia.
Si la referencia está dañada, la candidata queda bloqueada y las
entregas pendientes se conservan. Al recuperar una referencia válida,
la siguiente apertura vuelve a comprobar el respaldo.
Si se interrumpe la activación de una nueva versión, la vigente conserva
la opción de volver a su propio respaldo. Para las instalaciones antiguas
se sigue leyendo la referencia `programa/anterior` cuando corresponda.

El anfitrión admite 0.4.0 por defecto. Para el ensayo de transición
se configura `ConnectedTrial(..., kit_versions=("0.4.0", "0.5.0"))`.
El instalador recibe `supported=host.service.supported` y compara
protocolo 1.0.0, catálogo cat-1 y versión del kit antes de ejecutar
la candidata o el respaldo. Esta oferta se comunica localmente.
El servidor vuelve a comprobar cada petición REST y MCP. Un desacuerdo
de kit devuelve `kit_unsupported` con la lista admitida.

Para repetir la actualización y la recuperación en local, ejecuta

```bash
.venv/bin/python -B -m unittest pruebas.test_kit_update \
  pruebas.test_portal.PortalTests.test_client_crash_after_signed_update \
  pruebas.test_portal.PortalTests.test_closing_margin
```

En cada transporte se pierde la respuesta al envío de 0.4.0. Durante
la pausa se instala 0.5.0. Al reanudar, el proceso termina al devolver
el comprobante. La copia recuperada 0.4.0 consulta el mismo recibo
y permite cerrar con una sola entrega. En un segundo caso por cada
transporte, el envío nunca llega y el catálogo deja de ser válido.
La reversión usa el respaldo local. La entrega permanece pendiente,
sin reenvío ni cierre al vencer la autorización.

Quedan sin verificar otros entornos, acceso remoto, coordinación de
anfitriones simultáneos, inferencia real y ejecución desatendida
en equipos externos. El presupuesto real se define al conectar a los
fundadores.

## Preparar una entrega de evidencia

`kit.nucleo.paquetes` construye en memoria el inventario de T032. Usa
un documento de campos públicos y una lista explícita de artefactos. El
ejemplo de [las tarifas](../pruebas/paquete_case.py) conserva hipótesis,
criterio, fechas, condiciones, método, dos afirmaciones y dos incidencias.

1. Asigna identificadores públicos opacos a las referencias. No uses
   nombres de carpetas de trabajo. Revisa también los textos, las citas,
   las URL, los motivos, las unidades y los valores de las afirmaciones.
   Esos campos viajan en claro.
2. Clasifica por separado cada archivo. El anfitrión obtiene el permiso
   sobre la versión y el contenido exactos. Solo entonces genera
   `approval(target, artifact)`. Esta huella permite detectar un cambio.
   La autorización de la persona se acredita por separado.
3. Llama a `prepare` con el documento, los artefactos y el conjunto
   inmutable de huellas aprobadas. Sin autorizaciones no salen bytes.
   Las conversaciones, credenciales, registros y archivos ajenos se
   excluyen incluso de la lista de nombres. De otros archivos omitidos
   quedan el identificador público, versión, carácter esencial y motivo.
4. Comprueba el manifiesto y confirma su SHA-256 al llamar a `release`.
   El resultado son bytes JSON locales. Cada archivo incluido se codifica
   en base64. La huella individual se calcula sobre los bytes originales.
   Las referencias externas conservan la fecha de comprobación declarada,
   el tamaño y la huella esperados. Este paso no visita sus direcciones.
5. Cada corrección cambia el número de versión y enlaza la huella del
   manifiesto anterior. Se revisan otra vez las autorizaciones.

La clasificación del anfitrión y la revisión de los textos públicos son
esenciales. El constructor no inspecciona el contenido de archivos para
determinar por sí solo si contienen datos privados. Una huella coincidente
tampoco valida una afirmación científica.

## Consultar una ejecución terminada de OpenResearch

El [adaptador](adaptadores/openresearch.py) trabaja en el equipo del
participante. Para repetir la **simulación local de I06** desde la raíz,
conserva el TMPDIR privado de la jornada y usa el entorno ya preparado.

```bash
export LA_HORDA_SIN_RED=1 LA_HORDA_SOLO_FICTICIOS=1
.venv/bin/python -B -m pruebas.comparacion_openresearch
.venv/bin/python -B -m unittest -v pruebas.test_openresearch.ImportTests \
  pruebas.test_trazabilidad.CitaDeRelevoTests \
  pruebas.test_portal.PortalTests.test_independent_calculation
```

El primer comando de Python imprime el [registro esperado de I06](../docs/tareas/evidencias/ronda-09-i06-comparacion.json).
La tabla de la ejecución ficticia `r2` entra en memoria. El informe
marca `simulated=true` y `native_query=false`. En ambas entregas coinciden
los tres archivos autorizados, las tres omisiones y los dos respaldos.
Cada manifiesto requiere su propia confirmación. El anexo AP sigue sin
permiso. La cláusula E123 de A falta y bloquea la reproducción de ambas
ofertas aunque se pueda cotejar el precio de B. La prueba de recálculo
prepara otra selección con E123 autorizada y recibida.

La simulación es independiente de estos dos recorridos.

* **Lectura documental**. Desde la raíz, ejecuta
  `.venv/bin/python -B -m pruebas.openresearch_case`. Prepara un inventario
  local a partir de la [lectura T009](../docs/tareas/evidencias/T009.md).
  El ejemplo conserva tres rutas, tres valores en BPB y dos omisiones.
  La huella corresponde al extracto creado aquí. Se desconocen los
  identificadores nativos, el commit y la huella del archivo de origen.
* **Consulta local pendiente de validar con el cliente instalado**. Con
  autorización y una copia de ensayo del almacén elegido, construye
  `Selection(project, experiment, run_id, commit)` con los identificadores
  nativos y la revisión completa que se pretende cotejar. El anfitrión
  llama a `completed(selection, authorized=True)` solo si tiene permiso
  para consultar ese proyecto. La [consulta de ejecuciones](https://github.com/alphaXiv/OpenResearch/blob/main/src/commands/runs.rs)
  es `orx runs PROYECTO --experiment EXPERIMENTO`. Comprueba primero
  qué instalación y [almacén](https://github.com/alphaXiv/OpenResearch/blob/main/arc/storage.md)
  se usarán. Una operación de lectura puede activar el servicio local.
  No se solicita iniciar, reanudar ni repetir el experimento.

El lector admite una tabla UTF-8 con las seis columnas reconocidas, al
menos dos espacios entre campos, un único ID seleccionado, estado
`done` y los primeros siete caracteres del commit. Si cambia el formato,
se detiene. El título del experimento no sustituye al identificador.
El prefijo no demuestra que la revisión completa sea correcta.

Con el registro devuelto, prepara el documento de T032 y los archivos
autorizados. Llama a `import_completed(record, document, files, approved=aprobados)`
y compara la vista previa con la de `prepare` mediante `compare`. Distingue
inventario, omisiones, contenido y huella de cada manifiesto. La consulta
no recorre el proyecto ni obtiene los archivos por sí sola. El anfitrión
debe comprobar que los bytes elegidos pertenecen a esa ejecución y
confirmar el inventario antes de entregarlo. La procedencia indicada por
el cliente es una declaración del participante.

En la futura validación nativa, guarda la versión del cliente, el alcance
autorizado, la procedencia comprobada y las dos huellas de manifiesto.
Contrasta cada sobre con su destino y confirmación en `review_packet`.
Registra las omisiones, las acciones de recepción y el respaldo por
afirmación. Si falta una fuente esencial, deja pendiente la reproducción.
La comprobación nativa de T033 y T034 sigue abierta.
