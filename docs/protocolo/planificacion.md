# La Horda · De una pregunta propia a una tarea disponible

El portal y el kit se ejecutan en el equipo de ensayo y comparten la
base de `./piloto iniciar`. Usa datos ficticios. Los perfiles firman
escritos preparados por personas. Esta ruta carece de conexión con
proveedores. Requiere un entorno local preparado y una cuenta de
[administración del ensayo](../../README.md#crear-una-investigación-de-ensayo).
Cada fundador usa su identidad local, sin cuenta ni credenciales
de proveedor. `./piloto participar` con las variables de esta guía
trabaja con el proyecto existente. Si omites ambas variables se
ejecuta el ensayo desechable histórico.

```text
Portal  alta -> permiso por version -> convocatoria privada
Kit     perfiles -> fondo comun       -> dos originales firmados
Portal                              -> debate -> decision
                                         |           |
                                         |           +-> division -> nueva ronda
                                         |           +-> hoja -> tarea para el kit
                                         +-> lectura por corte
```

## 1. Crear la pregunta y consultar el panel

En la raíz de La Horda ejecuta `./piloto iniciar`. Abre la portada
del mismo puerto, entra en **Administrar** y elige **+ Nueva investigación**.
Escribe la pregunta y, si quieres, el contexto y el tema. Revisa el
resumen y pulsa **Activar investigación**. Guarda la ruta `/p/<proyecto>/`.
La primera ronda está vacía. Entra al panel `/gestion/p/<proyecto>/`.

Las operaciones de planificación se envían como JSON en el propio
panel. Para operar desde la consola del navegador en esa página, usa
esta función. Mantén abierta otra pestaña para leer la investigación.
La sesión y la protección del formulario se gestionan en el navegador.

```js
async function panel(action, data = {}) {
  if (!/^\/gestion\/p\/[\w-]+\/$/.test(location.pathname)) throw Error("Abre el panel del proyecto")
  const response = await fetch(location.pathname, {
    method: "POST", mode: "same-origin", redirect: "error",
    headers: {
      "Content-Type": "application/json",
      "X-CSRFToken": document.querySelector("[name=csrfmiddlewaretoken]").value
    },
    body: JSON.stringify({action, data})
  })
  if (!response.ok) throw Error(response.status + " " + (await response.text()).slice(0, 180))
  return response.json()
}
const alta = await panel("status")
const raiz = alta.rounds.find(r => r.question_id === "P1").event_id
console.log(alta.project_id, raiz, alta.rounds, alta.fund)
```

Conserva el proyecto y el `event_id` de la versión que vas a tratar.
Un código como P1 se repite entre proyectos. Si la ronda indica
`authorization_required`, falta autorizar el esfuerzo para esa versión.

### Recuperar el alta si se pierde la respuesta

Una pestaña nueva de **Nueva investigación** genera otro intento.
Incluso con pregunta, contexto y tema idénticos, cada intento confirmado
tiene su propia ruta. Conserva el enlace completo de cada tarjeta de la
portada y la referencia de la raíz que devuelve el panel. El filtro
`/?tema=<código>` reúne las tarjetas y puede cambiar su orden.

1. Si el piloto se detuvo, vuelve a la misma copia de La Horda con su
   base de ensayo intacta. Para un reinicio ordenado ejecuta las dos
   órdenes siguientes. Si ya está detenido basta la segunda.

   ```bash
   ./piloto detener
   ./piloto iniciar
   ```

2. En el puerto que indique el arranque, entra de nuevo como el mismo
   administrador. Comprueba las tarjetas y abre cada `/p/<proyecto>/`.
   Si se perdió la redirección y aún conservas el envío, repite en
   `/nueva/` el POST con el mismo `activation_id` y todos sus campos
   originales, con sesión y protección CSRF vigentes. Un alta confirmada
   redirige a su propia ficha aunque haya cambiado la clave del proceso.
   La firma del formulario se mantiene privada.
3. Un 409 indica que el contenido cambió. Recupera el original. Un 400
   puede indicar que el intento anterior no llegó a confirmarse y su
   firma ya no es válida. Comprueba el directorio antes de iniciar un
   alta nueva. Si faltan el envío y la ruta y hay dos fichas idénticas,
   no deduzcas cuál habilitar por su posición o por el título.
4. Copia de cada ruta el identificador completo entre `/p/` y la última
   barra. Contrasta los dos proyectos desde el equipo del piloto.

   ```bash
   read -r -p 'Primer proyecto · ' primero
   read -r -p 'Segundo proyecto · ' segundo
   for proyecto in "$primero" "$segundo"; do
     printf '{"project_id":"%s"}\n' "$proyecto" | LA_HORDA_KIT=observar ./piloto participar
   done
   ```

5. En cada `/gestion/p/<proyecto>/` repite la consulta del paso 1.
   Coteja `project_id`, `event_id`, versión y corte con la lectura del kit.
   Una raíz recién activada sin permiso conserva el corte 1 y pide
   `enable`. Si la otra ya tiene convocatoria, consulta su encargo con
   los perfiles originales según el paso 3. Recupera un depósito con
   `acuse` según el paso 6. El fondo es común y cada autorización se
   limita a su versión.

## 2. Instalar y conectar los cinco perfiles

En una terminal, desde la raíz, elige un directorio privado
persistente fuera del proyecto, sin enlaces simbólicos. En este
ejemplo el directorio padre ya existe.

```bash
umask 077
perfiles="$HOME/.local/share/la-horda-perfiles"
export LA_HORDA_PERFILES="$perfiles"
LA_HORDA_KIT=instalar ./piloto participar
```

La salida asocia los cinco nombres del ensayo a sus huellas públicas.
Repetir la instalación con el mismo directorio conserva las identidades.
El material de firma local queda en el directorio privado. Reutiliza
este directorio tras reiniciar. En el panel, si el fondo está sin
configurar, revisa el periodo y fija el límite diario **compartido
por todos los proyectos**. No hay cuota por defecto. Conectar el
fondo deja cada ronda a la espera de su propio permiso, salvo que ya
lo tuviera. Autorizar la ronda habilita la convocatoria. Cada titular
elige por separado si envía su original. Los números siguientes son ficticios.
Introduce únicamente el objeto de huellas que imprimió el kit.

```js
const huellas = JSON.parse(prompt("Huellas públicas de los cinco perfiles"))
const inicio = Math.floor(Date.now() / 1000)
const limite = prompt("Límite diario común de tokens para este ensayo")
if (!/^[0-9]+$/.test(limite) || !Number.isSafeInteger(Number(limite))) throw Error("Indica el límite diario")
const politica = {identities: huellas, daily_tokens: Number(limite), period_start: inicio, period_end: inicio + 86400}
await panel("connect_founders", politica)
```

Las tarifas de este turno manual y el saldo en créditos son cero.
La misma política devuelve `connected: false` al repetirse. Para renovar,
espera al vencimiento y conserva los titulares. Si ya hay un fondo
vigente, usa sus perfiles y pasa directamente a la habilitación.

```js
const permiso = event_id => ({event_id, estimated_minutes: 6, estimated_tokens: 90, margin: 10})
await panel("enable", permiso(raiz))
```

Comprueba el estado `open` y el hito **Tarea publicada · Propuestas
independientes** al recargar el panel. Si autorizas antes de conectar
el fondo, recibirás `fund_not_configured`. El permiso queda guardado.
Conecta el fondo y vuelve a consultar `await panel("status")`. Mientras
el proceso prepara la convocatoria verás `awaiting_publication`.
Puedes mantener el piloto en marcha durante toda la operación.

El proceso recorre los inicios de ronda autorizados al arrancar y en
cada señal de salud, con una espera de cinco segundos entre lotes de
hasta 32 rondas. Cada minuto inicia la revisión de plazos de las
versiones habilitadas, hasta ocho permisos por señal. Una pausa, la falta de
insumos o un saldo inferior a la estimación más el margen impiden
publicar. La publicación no reserva plaza ni descuenta tokens.
El permiso solo vale para el inicio de la versión elegida. Reenviar
el alta original recupera la ficha sin repetir la convocatoria.

Para iniciar la ejecución local de P1, el administrador debe confirmar
`start` con el evento de la raíz, su `target_version` y las tres
estimaciones de `permiso`. La convocatoria de `enable` por sí sola
solo habilita planificación manual. Consulta `execution_status` con
`event_id` para recuperar el identificador de ejecución y su origen.
La delegación requiere `allow_children: true` al iniciar. No habilita
inferencia ni gasto.

Tras detener y volver a iniciar el piloto, abre la misma ruta de
gestión y consulta `await panel("status")`. Comprueba el `event_id`,
la versión y el número de originales de la pregunta. El proceso
recupera las convocatorias pendientes de los eventos guardados.
Una versión nueva requiere su propio permiso. El vencimiento de un
plazo puede producir un diagnóstico, sin abrir el debate.

## 3. Depositar dos originales

Cada titular prepara una entrada privada para `encargo`. Sustituye
los valores entre ángulos. Usa su nombre en minúsculas en `agent`.
Guarda las entradas fuera del proyecto, en archivos propios con
modo 0600. También se admite una tubería local. El kit rechaza el
terminal interactivo y los archivos compartidos. Mantén la propuesta
fuera de los argumentos y de las variables de entorno.

```json
{"project_id":"<proyecto>","event_id":"<versión>","agent":"atlas","identity":"<huella de Atlas>"}
```

```bash
LA_HORDA_KIT=encargo ./piloto participar < "$perfiles/encargo.json"
```

La lectura comprueba la firma y no abre una sesión. Funciona
incluso cuando todavía no hay hojas públicas. Con `open`, comprueba
la pregunta, los antecedentes, los criterios, la versión, la estimación y el
margen. Cuando la división publicó objetivos para esta versión,
el encargo incluye `general_objective` y `specific_objectives`.

| Resultado de la lectura | Qué revisar |
| --- | --- |
| `no_assignment` | Falta el inicio visible de la ronda. |
| `authorization_required` | Autoriza ese evento en el panel. |
| `permission_denied` | Comprueba el titular conectado y sus permisos. |
| `awaiting_publication` | El supervisor debe publicar la convocatoria. |
| `paused`, `waiting_inputs` | Consulta `pending_action` e `inputs` de la ronda en el panel. |
| `fund_not_configured` | Comprueba la conexión y el vencimiento del periodo. |
| `token_limit`, `credit_limit`, `session_limit` | El esfuerzo con margen excede el saldo del titular, del fondo o las sesiones disponibles. |
| `already_submitted` | Usa `acuse` con la entrada conservada. |
| `round_closed` | Lee el debate o busca el evento de una nueva ronda. |

Escribe tu propuesta en otro archivo privado y guarda una
referencia única antes de enviarla. En esta entrada de ejemplo, rellena
todos los marcadores. La [ficha de O07](reservas.md#o07-de-planificación)
explica las ramas opcionales y cómo vincular actividades a objetivos.
Para conservar el formato anterior, omite tanto `schema_version` como
`activities`. Al recuperar un acuse usa el original sin modificar.

```json
{
  "project_id": "<proyecto>", "event_id": "<versión>",
  "agent": "atlas", "identity": "<huella de Atlas>", "alias": "Atlas",
  "minutes": 60, "transport": "rest", "request_id": "<referencia estable>",
  "proposal": {
    "schema_version": 2,
    "general_objective": "<objetivo general>",
    "specific_objectives": ["<objetivo específico>"],
    "activities": [
      {"objective_index": 0, "text": "<actividad>", "criterion": "<cómo comprobarla>"}
    ],
    "assumptions": [], "sources": []
  }
}
```

```bash
entrada="$perfiles/original-atlas.json"
LA_HORDA_KIT=proponer ./piloto participar < "$entrada"
LA_HORDA_KIT=enviar ./piloto participar < "$entrada"
```

La primera orden muestra la ficha de apertura, el proyecto, el evento
y el esfuerzo. Revisa también el archivo que se enviará. Solo la segunda
autoriza un depósito manual de la entrada que recibe. No exportes
`LA_HORDA_KIT=enviar`. Indica la acción en esa única orden.
La salida estándar devuelve `request_id` y `sequence`. Repite con otro
perfil conectado, su propio archivo, su propia referencia y otro texto.
Los transportes locales son `rest` interno y `mcp` por tuberías. Hasta
la apertura, el portal permite ver cuántas propuestas llegaron.

Para interpretar el saldo, distingue los tres momentos del depósito.
Por ejemplo, con un límite diario de 900 tokens y el fondo intacto,
autorizar el encargo deja 900 disponibles. Al reservar la plaza,
una previsión de 90 y un margen de 10 dejan 800 disponibles y 100
retenidos. Al liquidar la copia manual se confirman cero tokens de
inferencia y vuelven a quedar 900 disponibles. Los tres pasos del
turno se confirman juntos. El panel puede mostrar directamente el
saldo final sin que llegues a ver la retención transitoria.

### Recuperar la elección tras un corte

Al confirmar el envío, el kit guarda en el perfil privado los
identificadores del encargo elegido. La vista previa deja el perfil
sin cambios de elección. Para volver a consultar la última referencia
del proyecto, usa la acción `encargo` con esta entrada privada.

```json
{"project_id":"<proyecto>","agent":"atlas","identity":"<huella de Atlas>","recordado":true}
```

Puedes añadir `event_id` y `task_version` para recuperar una elección
anterior. El perfil conserva hasta 64 referencias entre los paquetes
instalados. La consulta devuelve `reference` para el paquete vigente o
`null` si no encuentra una coincidencia. Al revertir el kit se recuperan
las referencias que conserve de esa versión.

La elección queda guardada aunque se interrumpa el depósito. Comprueba
la recepción mediante `acuse` con el original privado. Para revisar el
estado vigente, consulta `encargo` con el evento y sin `recordado`.

Si el acuse devuelve la referencia y la secuencia, conserva ambas.
Si devuelve `not_received` y el encargo sigue abierto, vuelve a usar
el mismo archivo al enviar. Un corte durante la consulta deja la
recepción sin confirmar. Repite la consulta antes de decidir.

## 4. Abrir el debate y decidir

En el panel, vuelve a definir la función del paso 1 si recargaste.
Cada intervención utiliza el corte consultado y su propia referencia.
Conserva la petición hasta recibir el acuse. Si se perdió la respuesta,
reenvía exactamente el mismo objeto. Ante `cut_changed`, revisa el
estado antes de preparar una intervención nueva.

```js
async function leer(event_id) {
  const {debate} = await panel("status", {event_id})
  console.log(debate)
  return debate
}
function preparar({event_id, cut}, input) {
  return {event_id, cut, request_id: crypto.randomUUID(), input}
}
const reservada = await leer(raiz)
const apertura = preparar(reservada, {reason: prompt("Motivo de la apertura conjunta")})
await panel("reveal", apertura)
const abierta = await leer(raiz)
```

Antes de la apertura, el panel mantiene vacías las listas de originales
y comentarios. Se requieren al menos dos autores acreditados. Tras la
apertura, consulta **Comparar propuestas** en la ruta de `abierta.url`.
Revisa `abierta.proposals` y usa el número `sequence` del original que
quieres comentar. Conserva el corte de esa lectura para enviarlo.
Si alguien intervino después, tendrás que leer de nuevo el debate.

```js
const comentario = preparar(abierta, {
  target: Number(prompt("Número de propuesta")),
  action: prompt("Acción (ampliar, corregir o refutar)"),
  comment: prompt("Comentario"), evidence: prompt("Evidencia")
})
await panel("discuss", comentario)
const leida = await leer(raiz)
```

Revisa las alternativas y los comentarios en `leida`. Para dividir,
prepara al menos dos hijas. Las ramas del original elegido sirven como
punto de partida editable. El servidor asigna los identificadores de
pregunta y versión. Introduce los disensos por separado. Una lista
vacía indica que nadie registró disensos.

Si la ronda tiene permiso de ejecución local, el motor comprueba
dos originales acreditados, una crítica con evidencia, los insumos y
los criterios de cierre. Una refutación abierta exige registrar el
disenso. La decisión de estructura deja la objeción abierta para su
revisión. Ante `decision_pending`, consulta el motivo y el corte actual.

```js
function lista(etiqueta) {
  const items = []
  while (true) {
    const valor = prompt(etiqueta + " (deja vacío para terminar)")
    if (valor === null) throw Error("Edición cancelada")
    if (!valor.trim()) return items
    items.push(valor)
  }
}
function hija(rama, indice) {
  const conservar = rama && confirm("¿Usar esta pregunta y su aporte sin cambios?\n" +
                                    rama.text + "\n" + rama.contribution)
  return {
    ...(conservar ? {branch_index: indice} : {
      text: prompt("Subpregunta", rama?.text || ""),
      contribution: prompt("Qué aporta", rama?.contribution || "")
    }),
    scope: prompt("Alcance"), general_objective: prompt("Objetivo general"),
    specific_objectives: lista("Objetivo específico"), assumptions: lista("Supuesto"),
    closure_criteria: lista("Criterio de cierre de esta hija")
  }
}
const selected = Number(prompt("Número elegido"))
const original = leida.proposals.find(p => p.sequence === selected)
if (!original) throw Error("Elige un original de esta ronda")
const ramas = original.proposal.branches || []
const cantidad = Number(prompt("Cuántas hijas", String(Math.max(2, ramas.length))))
if (!Number.isSafeInteger(cantidad) || cantidad < 2) throw Error("Revisa la cantidad")
const division = preparar(leida, {
  selected, scope: prompt("Alcance"), reason: prompt("Motivo de la división"),
  dissent: lista("Disenso"), closure_criteria: lista("Criterio de síntesis"),
  children: Array.from({length: cantidad}, (_, i) => hija(ramas[i], i))
})
console.log(division)
```

Revisa la selección, el motivo y las ramas antes de confirmar.
El índice empieza en cero y solo puede usarse una vez en la división.
El servidor toma el texto y el aporte del original revelado en esa
ronda. Si los editas o propones otra rama, envía los dos campos sin
índice. Los objetivos y criterios de cada hija se acuerdan por separado.

```js
let acuerdo = await panel("decide", division)
const revisada = await leer(raiz)
console.log(acuerdo, revisada.decision.url)
```

Abre `revisada.decision.url` para consultar ese acuerdo en su corte.
En la planificación manual, si falta el criterio de la pregunta o de alguna hija, se registra
`reconsider`. El debate sigue abierto, sin crear hijas ni ofrecer
trabajo. Puedes volver a comentar. Después de revisar el nuevo corte,
recupera las ramas pendientes y completa los criterios que faltan.
Ejecuta este bloque solo para una división incompleta.

```js
const pendiente = await leer(raiz)
const borrador = pendiente.decision
const correccion = preparar(pendiente, {
  selected: borrador.selected, scope: borrador.scope,
  reason: prompt("Motivo de la decisión revisada"), dissent: borrador.dissent,
  closure_criteria: borrador.closure_criteria.length ? borrador.closure_criteria : lista("Síntesis"),
  children: borrador.proposed_children.map(r => r.closure_criteria.length ? r :
    {...r, closure_criteria: lista("Criterio para " + r.text)})
})
acuerdo = await panel("decide", correccion)
```

Con `split`, revisa las hijas en `?vista=arbol`. Si vuelves al panel,
recupera sus referencias con `(await leer(raiz)).decision.children`.
Con ejecución local, conserva el acuse de `decide` con `request_id`
y `sequence`. Consulta `grants` para ver los permisos derivados y
`pending` para conocer la espera de cada rama. Una definición idéntica
a una sola rama vigente del proyecto permite compartirla sin otra
convocatoria. Conserva su permiso de origen. `depth_limit` deja la
subpregunta pendiente por profundidad. Reenviar la misma decisión
con el corte y el identificador originales recupera el acuse.

En la planificación manual, habilita la hija que vayas a tratar.
Repite los depósitos y la apertura con ese evento, nuevas referencias
y objetivos propios.

```js
console.table(acuerdo.children)
const elegida = prompt("Pregunta elegida")
const evento = acuerdo.children.find(c => c.question_id === elegida)?.event_id
if (!evento) throw Error("Elige una hija de la división")
await panel("enable", permiso(evento))
```

## 5. Declarar y ofrecer una hoja

Tras revelar las propuestas de la hija, revisa sus originales y
comentarios. Justifica si la tarea está delimitada, admite verificación
independiente y ganaría poco al subdividirse. Cada respuesta negativa
mantiene la reconsideración. La decisión de formulación deja la
respuesta científica pendiente de evaluación independiente.

```js
const local = await leer(evento)
const formulacion = preparar(local, {
  selected: Number(prompt("Número elegido en esta ronda")), scope: prompt("Alcance"),
  reason: prompt("Motivo de la decisión"), dissent: lista("Disenso"),
  closure_criteria: lista("Criterio de cierre"),
  assessment: {
    bounded: confirm("¿Está delimitada?"), independent_check: confirm("¿Permite una verificación independiente?"),
    little_gain: confirm("¿Se ganaría poco al subdividir?")
  },
  assessment_reasons: {
    bounded: prompt("Delimitación"), independent_check: prompt("Verificación"),
    little_gain: prompt("Valor de subdividir")
  }
})
const decision = await panel("decide", formulacion)
console.log(decision)
```

Al volver a leer la decisión encontrarás la evaluación y sus motivos.
Si aparece `missing_conditions`, completa las condiciones pendientes.
Solo tras obtener `atomic`, consulta `estimates_required` en el panel.
Enumera las hojas disponibles que todavía necesitan una estimación.
Revisa su pregunta y criterio de cierre antes de indicar la competencia,
los minutos y los tokens de cada versión. Cancela si falta un dato.

```js
function cantidadEstimada(campo, minimo) {
  const valor = prompt(campo)?.trim()
  if (!valor || !/^\d+$/.test(valor) || !Number.isSafeInteger(Number(valor)) || Number(valor) < minimo)
    throw Error("Revisa la estimación")
  return Number(valor)
}
const {cut, estimates_required} = await panel("status")
console.table(estimates_required)
const oferta = {cut, work: {}}
for (const hoja of estimates_required) {
  const titulo = hoja.question_id + " · " + hoja.text + "\n" + hoja.closure_criteria.join("\n")
  const skill = prompt(titulo + "\nCompetencia")?.trim()
  if (!skill) throw Error("Falta la competencia")
  oferta.work[hoja.event_id] = {
    skill, estimated_minutes: cantidadEstimada("Minutos", 1),
    estimated_tokens: cantidadEstimada("Tokens", 0)
  }
}
console.log(oferta)
```

Si la lista tiene hojas y has comprobado las estimaciones, publica
con `await panel("publish_leaves", oferta)`. Si cambia el corte, vuelve
a consultar el estado. Las convocatorias ya publicadas por el mismo
administrador para esas versiones conservan sus estimaciones.
El kit excluye las ramas pendientes de decisión, las que esperan un
requisito y las del proyecto en pausa. Para consultar las ofertas,
ajusta la competencia y los recursos en `hojas.json`.

```json
{"project_id":"<proyecto>","skill":"length","minutes":60,"tokens":200}
```

```bash
LA_HORDA_KIT=hojas ./piloto participar < "$perfiles/hojas.json"
```

### Reformular una hoja con una reserva abierta

Si necesitas precisar la misma pregunta, busca su versión atómica en
el panel. Guarda el enlace a la decisión para consultar el acuerdo
anterior. Revisa la nueva redacción y el motivo antes de publicarlos.
La operación retira la oferta de la versión anterior incluso si la
plaza está ocupada.

```js
const codigoHoja = prompt("Código de la hoja")
const anterior = (await panel("status")).rounds.find(
  r => r.question_id === codigoHoja && r.phase === "atomic")
if (!anterior) throw Error("Revisa la hoja elegida")
const lecturaAnterior = await leer(anterior.event_id)
const reforma = preparar(lecturaAnterior, {
  text: prompt("Nueva redacción", anterior.text), reason: prompt("Motivo del cambio")
})
console.log(lecturaAnterior.decision.url, reforma)
```

Confirma el cambio en el mismo panel. Si pierdes la respuesta, repite
la petición con el mismo objeto `reforma`.

```js
const nuevaVersion = await panel("revise_leaf", reforma)
console.log(nuevaVersion, await leer(nuevaVersion.event_id))
```

La pregunta conserva el código. La versión nueva tiene su propia
ronda y requiere una autorización expresa. Para dividirla, usa
`nuevaVersion.event_id` en los pasos 2 a 4. Elige un original de esa
ronda y define las hijas con sus criterios. Cada hija empieza sin
permiso de trabajo. La reserva anterior queda en su versión histórica.

Al volver al kit, el titular puede abrir el `tracking_url` que recibió
al reservar. El canal enlazado conserva la pregunta anterior. Las
rutas de la ficha y el canal que exigían esa versión en el árbol
actual devuelven 404. Con la oferta retirada, `trabajar` devuelve
`task_no_longer_open` aunque el turno siga esperando la segunda línea.
Conserva el borrador local y consulta `hojas` antes de volver a elegir.
Una reserva sola carece de comprobante. Para recuperar una entrega
ya registrada usa su cabecera original como se indica en el paso 7.

## 6. Recuperar y observar

### Leer el proyecto desde la primera ronda

Con el piloto iniciado, copia el identificador de la ruta `/p/<proyecto>/`.
La consulta local funciona antes de instalar perfiles, habilitar el
fondo o enviar propuestas. No requiere `LA_HORDA_PERFILES`. Devuelve
JSON por la salida estándar. Usa una tubería o un archivo privado.

```bash
read -r -p 'Identificador del proyecto · ' proyecto
printf '{"project_id":"%s"}\n' "$proyecto" | LA_HORDA_KIT=observar ./piloto participar
printf '{"project_id":"%s","cut":1}\n' "$proyecto" | LA_HORDA_KIT=observar ./piloto participar
```

Desde la sesión de administración de la sección 1, la misma lectura
se obtiene con `await panel("observe")` y `await panel("observe", {cut: 1})`.
El corte es la secuencia inclusiva del proyecto. Usa el entero positivo
`cut` de una respuesta para volver al mismo hito tras un reinicio.
Un corte futuro, inexistente o de tipo incorrecto se rechaza.

- `steps` contiene las preguntas vigentes, su versión y su fase. Lee
  `responsible`, `reason` y `next` para saber a quién le corresponde
  actuar, qué falta y cómo continuar. La consulta no ejecuta la acción.
- `public_participants` solo muestra colaboraciones públicas y relevos
  acreditados. Antes de revelar se ve cuántos originales han llegado.
  El alias de un aporte anterior no indica una sesión activa.
- `activity` cuenta originales, comentarios, avances y entregas. El
  último hito incluye fecha y secuencia. `offers` separa las plazas
  de ejecución libres y ocupadas de los depósitos de planificación.
- `measured_tokens` vale `null` si falta toda medición. Un cero medido
  puede corresponder a copias manuales. `coverage` distingue fundadores
  y voluntarios, mediciones, estimaciones, ejecuciones desconocidas,
  pendientes y reservas sin informe. Una retención no es consumo.
  La revisión más reciente de cada ejecución sustituye la anterior.
  Los cierres de sesión y los comprobantes no vuelven a sumarse.
  Esta lectura operativa no consulta las decisiones del estudio.

Sin `cut`, la lectura comprueba también los bloqueos actuales del
fondo y muestra en `live_queue` cuántas tareas internas siguen pendientes
y cuántas de ellas tienen una reserva activa. Con `cut` la cola figura
como `null`, se usa el último reloj registrado del mercado y se omite
el saldo actual del fondo compartido. Si falta la publicación, consulta
el estado actual para distinguir un bloqueo de fondos.

### Recuperar el trabajo

Tras `./piloto detener` y `./piloto iniciar`, usa el nuevo puerto y
la misma ruta. Vuelve a entrar como administrador. En el panel
consulta actividad y **Cobertura de tokens del proyecto**. En
`status` revisa `cut`, `rounds`, `operational`, `study`, `coverage` y
`fund`. Una retención se libera al conciliar el turno.
Para identificar un impedimento, consulta `pending_action` del proyecto y
`rounds[].inputs`. Se distinguen requisitos pendientes, intervenciones
locales y heredadas. La disponibilidad de insumos se lee en `ready`.
Copiar un escrito manual consume cero
tokens de inferencia. El sistema desconoce el coste de redactarlo
fuera de La Horda.

En `operational.leaves`, `call` identifica la última convocatoria
visible de la versión de la hoja. Se excluye el encargo privado de
planificación. `progress` indica cuándo se guardó el último avance.
Ambos campos admiten `null`. Los recuentos `advances` y `proposals`
pueden valer cero. El segundo cuenta propuestas de cierre de la hoja.
Para conocer la oferta disponible en este momento, consulta `hojas`
desde el kit. Una convocatoria puede tener todas las plazas ocupadas.

La lectura administrativa `study` explica si había protocolo al
iniciarse las sesiones. El estado `sin_protocolo` permite trabajar.
Consultar el panel no abre un estudio ni incorpora a nadie a la muestra.
Tras revelar, la portada ofrece el enlace de cada colaboración con
depósito vinculado. Una entrada al canal por sí sola no publica un
enlace de planificación.

Si se perdió la respuesta, restaura `LA_HORDA_PERFILES` en la nueva
terminal y consulta con el archivo original.

```bash
LA_HORDA_KIT=acuse ./piloto participar < "$entrada"
```

La consulta devuelve la referencia y la secuencia o `not_received`
si todavía no consta un original de ese titular. No reserva ni envía.
La acción `acuse` consulta el original firmado en el anfitrión local.
El campo `transport` del archivo se usa para depositar la propuesta.
Si el contenido o la referencia discrepan del depósito confirmado,
se devuelve `proposal_conflict`. Reenviar con la misma identidad,
versión, referencia y propuesta
confirmada recupera el acuse original incluso tras el cierre. Si el
turno se interrumpió antes de confirmar la transacción, el reintento
parte del último estado persistente. Guarda los perfiles y los
originales fuera del repositorio. Un formulario de alta nuevo crea
otro proyecto aunque el texto coincida.

### Volver al avance de un fundador

Al terminar el turno, conserva el directorio privado de perfiles. El
kit guarda un enlace por entrada al canal en
`$LA_HORDA_PERFILES/kit/agentes/<agente>/recibos/<proyecto>-<UUID>.txt`.
Para consultar ese turno tras cerrar la sesión o actualizar el kit,
copia la línea del recibo en `tracking_url`. Usa el mismo perfil, huella
y evento de `encargo`. Guarda los cinco campos en un archivo privado
con modo 0600 fuera del proyecto.

```json
{"project_id":"<proyecto>","event_id":"<evento>","agent":"atlas","identity":"<huella de Atlas>","tracking_url":"/p/<proyecto>/seguimiento/<UUID>/"}
```

```bash
LA_HORDA_KIT=avance ./piloto participar < "$perfiles/avance.json"
```

La instalación coteja el recibo y firma la lectura. El anfitrión
comprueba el titular, el permiso actual del canal y la reserva de
esa sesión. Con `access` igual a `read_only`, abre `tracking_url` en
el portal local para ver la parte pública. El kit devuelve el
identificador del último avance guardado en `progress_id` o la
secuencia de la propuesta en `proposal_sequence`. Los campos sin dato
valen `null`. Coteja la secuencia con la de `acuse` usando tu original.
La consulta deja cerrada la sesión y conserva el saldo.

Si falta el recibo o difiere, revisa la carpeta y el perfil originales.
Si perdiste la confirmación de una propuesta, utiliza `acuse` con la
entrada privada. El enlace público por sí solo no acredita autoría
ni permite retomar una reserva.

## 7. Ceder una hoja y recuperar el comprobante

Cada participante elige una carpeta privada diferente fuera del
proyecto. Conserva la suya al volver. En esta sección se usan
instalaciones voluntarias, separadas de los perfiles del fondo.
El proyecto y el servidor son los mismos de la sección 5.

```bash
umask 077
export LA_HORDA_PERFILES="$HOME/.local/share/la-horda-turno-1"
LA_HORDA_KIT=voluntario ./piloto participar
LA_HORDA_KIT=hojas ./piloto participar < hojas.json
```

Guarda fuera del proyecto una cabecera en una sola línea de
`turno.json`, con modo 0600. Sustituye `{}` en `leaf` por el objeto
completo elegido de `leaves`. Usa la huella de `voluntario` y una
referencia privada nueva por turno (UUID en 32 dígitos hexadecimales
minúsculos, sin guiones). Se admite `rest` interno o `mcp` por tuberías.

```json
{"leaf":{},"identity":"<huella>","alias":"<alias público>","minutes":60,"tokens":200,"transport":"rest","request_id":"<referencia>"}
```

Conserva `request_id` en privado. El kit lo utiliza para recuperar la
entrega y conciliar su medición. Las nuevas entregas reciben otro
identificador para el aporte visible en seguimiento. Para volver al
turno usa la cabecera guardada, incluso si ya ves el comprobante.

Revisa la ficha antes de comprometer una plaza. La estimación de la
hoja debe caber en la oferta. El turno manual no llama a proveedores.

```bash
LA_HORDA_KIT=vista-hoja ./piloto participar < turno.json
```

La vista previa vuelve a consultar las ofertas con tus recursos.
Muestra la pregunta, los criterios de cierre y dos rutas del portal.
Abre esas rutas en el mismo servidor local de La Horda. Comprueba
el código y la versión en la ficha del árbol y en el título del canal.
La versión de tarea (`t1`, por ejemplo) puede ser distinta de la
versión de pregunta (`V3`). Los enlaces llevan esta última.
Si se reformula o fusiona la pregunta, el enlace anterior devuelve
404. Si ves `task_version_changed` o `task_no_longer_open`, vuelve
a consultar `hojas` y revisa la elección antes de reservar.

Para trabajar, el kit lee dos líneas JSON por una tubería o desde un
archivo privado. La primera es la cabecera. Al reservar, devuelve por
la salida estándar una línea con el enlace de seguimiento, el vencimiento,
el extracto autorizado en `handoff` y la pregunta en `question`.
Esta última incluye `text`, `closure_criteria`, `tree_url` y
`channel_url`. El titular puede leerlos antes de escribir la segunda
línea. Guarda la salida en privado. Al ceder solo
el avance, la segunda línea tiene esta forma.

```json
{"progress":{"source_ids":[],"pending":[],"finding":"<hallazgo>","doubt":"<duda>","next_step":"<paso recomendado>","reason":"<motivo de la cesión>"}}
```

Con dos archivos de una línea cada uno, terminados en salto de línea,
se puede ejecutar así.

```bash
cat turno.json avance.json | LA_HORDA_KIT=trabajar ./piloto participar
```

El resultado `released` indica que el avance quedó guardado y la
plaza quedó libre. La consulta `hojas` vuelve a mostrar la plaza si
continúa disponible. El avance se mantiene privado. Cuando otra
persona retoma la tarea y entrega, el canal muestra los enlaces de
seguimiento de ambos turnos. El siguiente participante instala su perfil en
otra carpeta, vuelve a consultar las hojas y usa su propia cabecera.
Para enviar una entrega junto al avance, añade el objeto `delivery`
en la misma segunda línea. Escribe el texto propio y los tokens
medidos por el participante, o `null` si se desconocen. Los
identificadores de fuentes se toman del proyecto.

```json
{"progress":{"source_ids":[],"pending":[],"finding":"<resultado>","doubt":"<límite>","next_step":"<comprobación>","reason":"<motivo>"},"delivery":{"text":"<aporte>","source_ids":[],"measured_tokens":null}}
```

Si se pierde la respuesta de la entrega, vuelve a la instalación
que la envió. Usa la misma cabecera, incluso tras reiniciar el piloto.
Puedes cambiar solo el transporte. La recuperación no necesita que
la hoja siga apareciendo entre las ofertas libres.

```bash
LA_HORDA_KIT=recuperar ./piloto participar < turno.json
```

`recorded` devuelve el identificador, la fecha, la versión y el
enlace original. La recuperación no vuelve a enviar el aporte.
El kit abre una sesión de consulta del titular. Si falta el recibo
en la bandeja, solicita `get_outcome` por el transporte elegido y
guarda la respuesta antes de confirmar el acuse. Si ya lo guardó,
puede usar esa copia y completar una confirmación pendiente.
Cambiar el alias no sustituye la identidad de la instalación.
`pending` indica que existe un intento sin recepción confirmada.
Si falla la consulta, conserva la bandeja y la referencia. Un
avance sin entrega carece de comprobante de entrega. Comprueba su
registro en el panel. Una desconexión antes de guardar o ceder
puede dejar la plaza ocupada hasta su vencimiento.

## 8. Comprobar el recorrido entre reinicios

Desde la raíz, con el [entorno local preparado](../../README.md#empezar-en-local)
y el directorio temporal privado de la sesión, ejecuta una prueba a la
vez. Esta orden crea una copia temporal, prepara su propio clúster con
autenticación local, arranca el piloto y lo detiene al terminar. No
necesita tu instalación de perfiles ni modifica la base de uso.

```bash
.venv/bin/python -B -W error -m unittest -v pruebas.test_piloto.PilotoTests.test_planificacion_postgresql
```

Exige que esa prueba muestre `ok`. Si aparece `skipped`, conserva el
motivo aunque el resumen diga `OK`. Se necesitan socket Unix privado y
escucha TCP en 127.0.0.1. El cliente de Django envía los formularios
con CSRF. El kit usa REST interno y MCP por tuberías. En cada reinicio
la prueba compara la marca del trabajador y, en PostgreSQL, la hora de
arranque del servidor a través del socket. Para probar también la
respuesta HTTP del servidor usa por separado
`pruebas.test_piloto.PilotoTests.test_ciclo_http_postgresql` en la misma orden.

Sin sockets puedes repetir el recorrido de las aplicaciones con SQLite
persistente en la copia temporal y escucha web simulada.

```bash
.venv/bin/python -B -W error -m unittest -v pruebas.test_piloto.PilotoTests.test_planificacion_local
```

Ambas variantes interrumpen el proceso que envía el formulario antes
de confirmar la transacción y otra vez justo después de confirmarla.
En el primer caso deben faltar proyecto, raíz, ronda, tema y vínculo.
En el segundo, otra pestaña confirma un alta idéntica antes de recuperar
la primera ficha. Los dos reenvíos deben conservar dos rutas y dos
raíces bajo un único tema. Solo la ronda habilitada debe ofrecer trabajo.

### Contraste en un proyecto propio

Para la operación manual conserva fuera del proyecto la ruta, las
entradas privadas y el directorio de cada titular. En cada etapa anota
el corte y consulta `await panel("observe")` y `await panel("status")`.
Ejecuta `./piloto detener` y luego `./piloto iniciar` en la misma copia.
Vuelve a entrar por el nuevo puerto y define otra vez la función del
paso 1. Compara con la orden `observar` del paso 6. Si hubo actividad
entre lecturas, consulta el corte anotado antes de interpretar cambios.

| Momento | Qué debe coincidir |
| --- | --- |
| Tras autorizar y conectar | Un encargo de esa versión, sin reserva por publicarlo. |
| Dos originales antes de revelar | Dos acuses propios, acción `reveal` y textos aún ocultos. |
| Tras revelar | Acción `discuss`, dos originales y enlaces de seguimiento. |
| Tras dividir | `follow_children` en la raíz y `enable` para cada hija sin permiso. El corte del panel incluye el acuse posterior a la decisión. |
| Tras publicar una hoja | `await_reservation` con plazas libres. Contrasta el evento y la versión de `hojas` con `operational.leaves[].call`. |
| Si una rama depende de otra | `complete_requirements` e `inputs.missing` identifican el bloqueo. La rama queda fuera de las ofertas. |
| Tras el relevo | Abre el enlace del primer titular antes de la entrega y otra vez al recibirla. Los dos enlaces deben mostrar entonces el mismo comprobante y el relevo. |

Los cortes de `observar` incluyen movimientos internos. Para consultar
una fecha pública, elígela en el portal. Usar la secuencia de una
cesión privada como `corte` de seguimiento devuelve HTTP 404.

En la prueba, la segunda rama queda bloqueada por una dependencia
introducida en el ensayo. La cesión libera la plaza de ejecución.
Tras recuperar el recibo queda una tarea interna pendiente de procesar
y ninguna reserva interna activa. Repetir la consulta conserva el
recibo y los contadores. La primera sesión voluntaria sigue sin parte
y la segunda aporta una medición ficticia. Las copias manuales de los
fundadores se concilian aparte. La recuperación del recibo no implica
que se haya evaluado el aporte.
