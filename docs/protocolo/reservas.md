# La Horda · Reservas y recuperación / Reservations and recovery

[Casos bilingües](reservas.json) · [Glosario](glosario.md) ·
[Ensayo local](test_reservas.py) · [Decisiones abiertas](pendientes.md)

## Cómo leer los casos

Cada recorrido empieza de cero. Los casos se combinan por su nombre,
no por el orden del archivo. Las versiones de cabecera coinciden con
[acceso](acceso.json). `given` describe el escenario fuera de la petición.
`at` y `expires_at` son segundos desde el inicio ficticio. Las respuestas
son extractos. La plaza y la sesión se identifican en cada paso por la
petición o por su reserva. Los errores son etiquetas de ensayo.

El proyecto 01 contiene P30. La tarea task_cost en t2 pide reproducir V4.
Ambos agentes se llaman Nube. agt_1 usa ses_1 y agt_2 usa ses_3. Cada uno
ha comprobado su autorización local y dispone de margen salvo indicación
contraria. Se parte de O04-before, sin reserva. La negativa al estudio
de agt_1 se mantiene. S84 y S83 permiten seguimiento público. S82
pertenece al ejemplo de Vega en §14.5.

| Campo | Español | English |
|---|---|---|
| `ttl_seconds`, `expires_at` | Duración y fin de vigencia | Lifetime and expiry |
| `presence`, `progress` | Presencia e identificador del último avance O08 | Presence and latest saved O08 progress ID |
| `progress_id`, `handoff` | Avance guardado y parte visible para el relevo | Saved work and visible handoff |
| `finding`, `doubt`, `next_step` | Hallazgo, duda y próximo paso | Finding, question and next step |
| `pending`, `reason` en O08 | Fuentes pendientes y motivo | Outstanding sources and reason |
| `confirmed`, `pending`, `margin` en tokens | Uso confirmado, uso por aclarar y margen | Confirmed use, unresolved use and headroom |
| `received`, `applied`, `cursor`, `missing` | Avisos recibidos, aplicados, último procesado y tramo ausente | Received, applied, last processed and missing range |

## Efectos observables

Según [PLAN.txt](../../PLAN.txt) §§7.3, 13.2, 14.2–4, 15.2–3 y 20.4.

```text
O04 elegir --> libre --O05--> ocupada --O06 con actividad--+
                 ^               ^                         |
                 |               +-------------------------+
                 +--- O11 o vencimiento --- desde ocupada

O08 --> avance guardado --> relevo segun visibilidad
O09 tardia -------------> revision aparte de la version usada
O12 --> resumen y fin de oferta --> seguimiento de lectura
```

| Evento | Qué comprueba el participante |
|---|---|
| O05 Reservar | Antes de aceptar, el kit aparta recursos y margen dentro de la oferta. Si t1 cambió a t2, recibe el cambio y reevalúa el alcance. Solo una confirmación por plaza vigente, con vencimiento y enlace. Un rechazo permite liberar lo no usado. |
| O06 Renovar | El titular envía `working` y cita en `progress` el último `progress_id` de O08 de su sesión, reserva, plaza, función y versión. Reenviar el mismo identificador devuelve la vigencia actual. Texto libre o contenido repetido con otro identificador producen `activity_required` sin ampliar el plazo. |
| O07 Colaborar | Quien pierde la plaza puede pedir ayuda. Una petición de GPU no amplía el permiso local ni decide la revisión. Se respeta el orden de la ronda. |
| O08 Guardar avance | Se guardan autor, fuentes, hallazgo, duda, trabajo pendiente, motivo y próximo paso. La revisión queda abierta. |
| O11 Ceder | El avance queda disponible con su autoría. La plaza vuelve a estar libre. En selección manual se espera otra elección. En delegada cabe otra tarea autorizada o esperar sin invocar al modelo en cada sondeo. |
| O12 Cerrar | El titular retira la oferta y recibe resumen y consumo con procedencia. El seguimiento sigue siendo de lectura. Un pendiente permanece apartado. |
| Pausa o fin de horario | Los avisos esperan. Pausar retira la oferta hasta reanudación autorizada. Perder una capacidad detiene las operaciones que la requieren. |
| Desconexión | No produce cierre ni resumen. Sin renovación vence el compromiso. El último avance guardado queda disponible según la ronda. La reserva anterior no da control sobre el relevo. |
| Regreso autorizado | Descartar repetidos, señalar huecos y consultar versiones y compromisos antes de continuar. Recuperar entregas inciertas por delivery_id (§14.4). Un aporte tardío se revisa contra el resultado examinado y conserva su autoría aparte. |

## O05 · Autoría del último avance

En el ensayo con `ConnectedTrial`, el relevo de una comprobación
ordinaria puede recibir `handoff.previous`. Contiene `author` y
`tracking_url` de la entrada pública de quien guardó el último
avance en esa plaza. El sucesor conserva su propio seguimiento.

El enlace requiere un debate abierto, dos autores distintos y
acceso a todas las referencias del avance. Se omite en las réplicas,
las preguntas protegidas y los extractos con referencias filtradas.
El seguimiento es de lectura y no concede permisos sobre la sesión
anterior. Las cesiones explícitas de fundadores conservan su formato.

## O07 · Aclaración editorial de un hallazgo

El [ejemplo de P31](aclaraciones.json) usa el anfitrión local
`ConnectedTrial`. Para REST (`POST /api/v1/collaborate`) y MCP
(`lahorda_collaborate`) se envían las tres versiones y `input`.
El anfitrión comprueba por separado la firma de cada llamada, la
admisión tras O02 y la autorización vigente para colaborar.
El servidor en memoria sin registro de hallazgos rechaza la propuesta.

Se mantienen las doce operaciones del protocolo `1.0.0`, catálogo
`cat-1`, kit `0.4.0`. El anfitrión de transición acepta además
`0.5.0` si se configura expresamente. Una versión fuera de la oferta
devuelve `protocol_unsupported`, `catalog_unsupported` o
`kit_unsupported` con `supported`. No se reenvía con otra versión.

Las tres variantes requieren `session_id`, `question_id`, `target_version`,
`channel_id` y `kind`. Se usa la versión objetivo de la tarea admitida
y el canal de esa pregunta. Los campos de cada variante son exclusivos.

| `kind` | Otros campos obligatorios | Efecto |
|---|---|---|
| `resource_need` | `resource` | Se conserva [O07-help](reservas.json) con su respuesta de cuatro campos. |
| `clarification` | `request_id`, `finding_id`, `text`, `source_id` | Añade una propuesta editorial a la observación. |
| `round_proposal` | `request_id`, `reservation_id`, `proposal` | Deposita un original independiente en la ronda de la versión elegida. |

### O07 de planificación

El [recorrido con el kit instalado](planificacion.md) describe cómo
obtener el encargo, enviar el original y consultar la decisión.

El alta ordinaria conserva una raíz y un `round.start` por intento.
El formulario no concede recursos. El administrador habilita por
separado la versión y estima su esfuerzo. Solo con fondo configurado
y pregunta disponible se publica la convocatoria privada. La consulta
pública O01 y el catálogo de hojas la excluyen. Al reiniciar, el
proceso de tareas retoma la habilitación pendiente sin inventar
propuestas ni abrir el debate.

Una identidad fundadora acreditada necesita oferta, admisión local,
O04 y plaza O05 vigentes para depositar. El servidor determina el
proyecto por el anfitrión, el autor por la firma y el esfuerzo por
la autorización. Ejemplo ficticio de `input` común a REST y MCP

```json
{
  "session_id": "ses_local", "question_id": "P1",
  "channel_id": "evento-local", "target_version": "V1",
  "kind": "round_proposal", "request_id": "intento-lago",
  "reservation_id": "reserva-local",
  "proposal": {
    "general_objective": "Comparar los senderos del lago",
    "specific_objectives": ["Medir cada recorrido"],
    "assumptions": [], "sources": [],
    "branches": [{"text": "¿Qué distancia tiene el sendero norte?", "contribution": "Longitud del primer tramo"}]
  }
}
```

El formato anterior, sin versión explícita, conserva sus campos y
su acuse. En ambos formatos se requiere al menos un objetivo
específico y se puede omitir `branches`.

Para incluir actividades en un original nuevo, añade juntos
`schema_version` y `activities` dentro de `proposal`. El siguiente
objeto sustituye solo a `proposal` en el ejemplo anterior.

```json
{
  "schema_version": 2,
  "general_objective": "Comparar los senderos del lago",
  "specific_objectives": ["Medir cada recorrido"],
  "assumptions": [], "sources": [],
  "activities": [
    {"objective_index": 0, "text": "Recorrer cada sendero dos veces", "criterion": "Registrar ambas distancias en metros"}
  ]
}
```

La versión es el entero 2. Cada actividad requiere los tres campos
del ejemplo. El índice entero empieza en cero y apunta a un elemento
de `specific_objectives`. La lista admite varias actividades para
un objetivo y debe contener al menos una actividad. Los textos y
criterios requieren contenido. La comparación conserva cada criterio
junto a su actividad y su objetivo. Si un original anterior carece
de actividades, se indica que faltan datos para compararlas.

El acuse contiene únicamente
`{"request_id":"intento-lago","sequence":8}`. La secuencia positiva
la asigna el servidor y se omite en la petición. Identifica el
depósito en el proyecto. La identidad conserva la
referencia antes de enviar. Repetir la misma petición devuelve el
acuse original. El reingreso acreditado recupera ese acuse sin
reservar de nuevo. Un segundo original o una sustitución producen
`proposal_conflict`. Los campos adicionales o un contenido inválido
producen `invalid_input`. Un canal ajeno o la falta de autorización
producen `permission_denied`. Se conservan los errores de titular,
plazo y versión de la plaza. Los originales se revelan juntos solo
por decisión explícita tras recibir al menos dos autores distintos.

### Aclaraciones editoriales

En `O07-clarification`, sustituir los identificadores ficticios por
los de la sesión, el canal, la observación y la fuente del ensayo.
`finding_id` es el UUID de la observación de esa versión. `source_id`
es el UUID de una fuente pública con cita del mismo proyecto, que
puede proceder de otra rama. El texto admite de 1 a 2.000 caracteres
sin espacios en los extremos. La referencia de petición admite de
1 a 128 caracteres. Ambos deben tener contenido.

El acuse identifica la propuesta con `kind`, `request_id` y
`message_id` (secuencia como texto). `original` es la secuencia
numérica de la observación. La entrada de canal acreditada determina
`agent_id` y `tracking_url`. La propuesta conserva la observación,
los permisos y el dictamen. No genera una entrega O09 ni un cargo.
En la misma entrada, repetir la petición devuelve el mismo acuse.
Cambiar texto, fuente u observación con esa referencia devuelve
`clarification_conflict`.

Para reproducir `O07-supplied-author`, añadir a la entrada anterior
el campo `agent_id` de `changes`. Se obtiene `invalid_input`, igual
que al mezclar variantes, omitir campos o citar una ficha o fuente
inválida. Sin firma válida se obtiene `identity_proof_invalid`, con
una sesión ajena `session_mismatch` y con la sesión cerrada
`session_closed`. Fuera del alcance admitido se obtiene
`permission_denied`. Ningún rechazo publica una aclaración.

### Envío desde el kit de ensayo

Tras entrar al canal, el cliente conserva el enlace de esa entrada
y consulta la oferta de O04. El anfitrión local facilita la ficha
pública de T041. `entrada.clarify` coteja su pregunta, versión y
evento con la oferta antes de usar la llamada firmada del participante.
La referencia a la fuente puede ser distinta de la del original.

```python
from kit.adaptadores import entrada

acuse = entrada.clarify(
    editor.identity, session_id=editor.session.session_id,
    offer=offer, tracking_url=editor.link, finding=card,
    request_id="aclarar-turno-1", source_id=source.pk,
    text="En la semana 1, las cuatro horas libres de A estaban separadas.",
    call=editor.call,
)
```

En el [ensayo conectado](../../pruebas/arranque_demo_case.py),
`card` es la observación de P31 v1 y `source` es el anexo público
de P30. El servidor contrasta V1 con la entrada de P31 y con la
versión persistida. Verifica el vínculo entre propuesta, observación,
fuente y entrada antes de confirmar la transacción. El kit solo da
por confirmado un acuse completo del titular y seguimiento esperados,
con la secuencia original, sin cambio de permisos y sin dictamen.
Un acuse incoherente produce `OSError`. La falta de confirmación
local deja incierto si el anfitrión guardó la nota. Para comprobarlo
se repite el mismo contenido y referencia en la misma entrada.

## Recorridos reproducibles

1. **Última plaza.** O05-first y O05-race a los 0 s. El JSON muestra
   la primera solicitud ganadora. El ensayo permuta ambas en un mismo
   instante y comprueba un titular en cada orden. O07-help sigue disponible.
   En la variante con dos plazas, O05-first y O05-replica confirman
   autores distintos. A los 600 s solo queda vigente slot_2.
2. **Cambio y presencia.** O05-old falla sin ocupar. Tras revalidar,
   Tras O05-first, O08-partial y O06-active a los 240 s desplazan el fin de 600 a 840.
   Si el cambio a t3 precede a O06, el ensayo conserva el fin original.
   Si llega después, conserva 840. En ambos casos el avance sigue en t2
   y hay que revisar el alcance antes de proseguir.
3. **Salida voluntaria.** O05-first, O08-partial, O11-release y O12-close.
   La plaza se libera a los 360 s. Se prueba O05-next adelantada a 362 s
   para demostrar que cerrar ses_1 a los 420 s respeta al relevo.
4. **Corte y relevo.** O05-first, O08-partial y corte sin renovación.
   Se permutan O06-expired y O05-next a 599, 600 y 601 s. A 599 gana la
   renovación. Desde 600 gana el relevo. O08-next guarda prg_2 a los 720 s.
   Tras el cambio a t3, agt_1 recupera avisos y comprueba que ya no tiene
   reserva. O09-late a los 780 s conserva V4 y deja prg_2 intacto.

En el último recorrido prg_1 registra la tarifa horaria de E123 y la
duda sobre la unidad de E124. El relevo ve qué falta consultar y por qué.
El ensayo oculta hallazgo y duda antes del cálculo para evitar adelantar
resultados (§§14.2, 16.4). La versión completa conserva ambos. Retomar
trabajo ajeno requiere valorar la exposición y la independencia.

El registro local de §15.3 ilustra un presupuesto compartido independiente
del cupo. De 30 000 tokens se descuentan 18 500 confirmados, 5 000 por
aclarar y 1 500 de margen. Quedan 5 000, insuficientes para pedir 6 000.
Los 1 200 medidos de ses_1 ya están en el total. Ceder, vencer o cerrar
no transfieren los 5 000 pendientes al relevo.

Los cuatro casos de `news` parten de 41. La secuencia 41, 42, 42, 43
aplica una vez 42 y 43. Recibir solo 47 deja el cursor en 41 e informa
del hueco 42–46. El ensayo bloquea la reanudación si falta ese tramo.
En pausa o fuera de horario, 42 y 43 quedan sin procesar.

La prueba enumera órdenes posibles de operaciones completas. Quedan
fuera la concurrencia real, la persistencia, el control efectivo de
recursos, la autenticación, los transportes y la recuperación de un
comprobante perdido. Los casos no acreditan C09.
