"""La Horda · Décima jornada · Doce horas para el flujo persistente de ./piloto.

Cada grupo tiene tres objetivos iniciales y uno de reserva. Se intercalan
los archivos de cada pasada para que Astra pueda revisar la base anterior.
Los siete talleres editan archivos Python existentes. Solo Astra integra
en la copia principal y configura los puntos de entrada del producto.
"""
from pathlib import Path
import re

from herramientas import jornada
from herramientas.ampliacion10 import paquetes
from herramientas.decima import clientes
from herramientas.taller8 import MAX_SOURCE


_PREFIX = {"astra-1": "I", "claude-kit": "K", "claude-autonomia": "R", "opus": "O",
           "max-integridad": "A", "deepseek-datos": "D", "qwen4-max": "M", "kimi": "G"}
_DIR = {"a": "servidor/administracion", "g": "servidor/agentes", "i": "servidor/investigacion",
        "e": "servidor/telemetria", "s": "servidor", "k": "kit",
        "n": "kit/nucleo", "b": "kit/adaptadores", "t": "pruebas"}
_GROUPS = {role: [] for role in _PREFIX}

# El taller puede recibir un grupo distinto si el anterior sigue bloqueado.
# Compartir la forma del mensaje en los encargos que dependen del contrato.
_O07 = ("Usa O07 collaborate con kind=round_proposal. Además del destino habitual lleva "
        "request_id, reservation_id y proposal de criterios.validate_proposal (general_objective, specific_objectives, assumptions, sources y branches opcionales). El acuse "
        "devuelve request_id y sequence del depósito, sin el texto de otros agentes. ")


def _group(role, tasks, files, *goals):
    refs = tuple(f"{_DIR[folder]}/{name}.py" for folder, name in
                 (path.split("/") for path in files.split()))
    _GROUPS[role].append((tasks, refs, goals))


# I01–I12 conectan el producto en tres pasadas. I13–I16 son reserva.
# La integración de aportes heredados debe respetar el estado efectivo de la principal.
_group("astra-1", "T010 T012 T019 T023 T026",
       "a/proyectos s/tareas g/contrato i/rondas t/portal_case t/test_piloto",
       "Inicia la revisión por lotes de las 41 entregas heredadas. Durante la jornada prioriza por valor y dependencias, "
       "registra la decisión por identificador y contrasta cada base antes de integrar. Fija los contratos "
       "de activación, encargo fundador, propuesta y reanudación. " + _O07 +
       "El objetivo es una ruta de producto desde ./piloto con un proyecto arbitrario que sobreviva a reinicios.",
       "Conecta la activación ordinaria y el proceso supervisado de ./piloto. Sobre un proyecto local habilitado "
       "deriva la primera necesidad de planificación a partir de round.start. Si falta autorización o fondo, "
       "devuelve el motivo sin consumir saldo. Mantén el reenvío de la misma alta y las rondas de versiones anteriores.",
       "Integra la reanudación de la ronda en el proceso de tareas al reiniciar Django y PostgreSQL. Conserva "
       "los avisos de salud. Reconstruye el estado por versión desde eventos, evita iniciar una segunda ronda y "
       "comprueba que solo progresa el proyecto habilitado para operación local.",
       "Repite con dos altas del mismo tema y una caída al confirmar la activación. Corrige el aislamiento en la "
       "ruta de producto. Conserva la ruta de lectura de cada proyecto y documenta las órdenes de recuperación.")

_group("astra-1", "T019 T020 T022 T023 T024 T025 T026 T031",
       "g/acreditacion g/fundadores g/participacion k/cliente b/entrada t/participacion_case",
       "Programa el acceso local del kit desde ./piloto al proyecto existente por identificador y evento vigente. "
       "Separa la conexión de perfiles y presupuesto de la autorización de un turno. Acepta identidades persistentes "
       "y una entrada privada de propuestas. Sin cuentas, credenciales de proveedor, gasto ni cuota diaria prefijada.",
       "Integra dos perfiles fundadores distintos por el kit. " + _O07 +
       "Vincula selección, permiso, plaza, retención y acuse. Comprueba con textos variables de prueba que el "
       "segundo agente desconoce el primer contenido y que se preservan los originales antes de revelar.",
       "Verifica desde dos procesos locales el mismo proyecto PostgreSQL por REST y MCP. Recupera el acuse perdido "
       "con la identidad original y mide por separado autorización, retención y liquidación. Registra con precisión "
       "qué transporte quedó comprobado si falta un socket. Haz revisar identidad y presupuesto ya integrados.",
       "Comprueba el regreso del fundador con una instalación actualizada tras agotar la sesión. Revalida permisos, "
       "coteja el recibo y comprueba que el mismo agente puede consultar su avance sin abrir otro turno de gasto.")

_group("astra-1", "T012 T013 T014 T017 T027 T028",
       "i/rondas i/estructura i/grafo g/mercado t/hojas_case t/structure_case",
       "Conecta una decisión de formulación autorizada al debate vigente desde la ruta de producto. Recibe la "
       "selección razonada, el disenso y las ramas del operador o agente habilitado. Usa reveal, discuss y decide "
       "con datos variables. Conserva la reconsideración si faltan criterios y separa el cierre científico.",
       "Integra el paso de propuesta libre a división, ronda de cada hija y evaluación de atomicidad. Asigna "
       "identificadores en el servidor. Conecta la decisión a las convocatorias de hojas disponibles con estimaciones "
       "explícitas. Comprueba desde el kit que una rama sin decisión, en pausa o bloqueada no se ofrece.",
       "Conecta una identidad externa local sin cuenta y sin estudio a una hoja de la investigación recién creada. "
       "Completa selección, reserva, avance y liberación desde el kit. Contrasta el canal del portal y el árbol "
       "con la misma versión de la pregunta. Preserva las 28 vistas aprobadas sin editar sus plantillas.",
       "Prueba desde la ruta integrada una reforma de hoja con reserva abierta y su posterior división. Verifica "
       "qué recibe el titular al volver, las referencias históricas y la retirada de la oferta de la versión anterior.")

_group("astra-1", "T001 T003 T025 T029 T030 T047 T048",
       "a/observatorio g/consumo g/relevo i/queue t/reinicio_proyecto_case t/consumo_tarea_case",
       "Entrega una consulta operativa de solo lectura de ./piloto por proyecto y corte. Usa la base persistente "
       "para explicar fase, responsables públicos, motivo de espera, actividad, tokens conocidos y próxima acción. "
       "Separa las trazas operativas del estudio voluntario. Funciona desde la primera ronda, aun sin entregas.",
       "Integra el relevo entre dos instalaciones en una hoja del árbol generado. Interrumpe después de guardar el "
       "avance y después de aceptar una entrega. Recupera el comprobante original tras reanudar en otro proceso. "
       "Contrasta telemetría, agenda de reservas y sesión sin duplicar entrega, consumo ni participación.",
       "Prueba el flujo completo con pregunta y propuestas variables desde ./piloto en PostgreSQL local aislado. "
       "Reinicia entre etapas y contrasta agenda, árbol, ofertas, seguimiento y telemetría. Deja instrucciones "
       "operables en la documentación del producto. Registra el alcance y lo pendiente de las 41 entregas heredadas.",
       "Contrasta la recuperación con PostgreSQL concurrente tras pausa y reinicio. Comprueba los saldos antes y "
       "después, reintentos y datos faltantes. Recoge revisión independiente de las versiones sensibles finales "
       "y separa las omisiones por entorno de las deficiencias que aún impiden operar desde ./piloto.")


# Claude Code · cliente. El descubrimiento de encargos privados antecede al de hojas públicas.
_group("claude-kit", "T019 T020 T023 T027 T031",
       "k/cliente b/consola t/test_kit_cliente",
       "Incorpora al cliente instalado la lectura de un encargo de planificación autorizado para proyecto y "
       "versión concretos antes de que existan hojas. Recibe el lector del anfitrión. Distingue sin encargo, "
       "faltan permisos y encargo disponible. Mantén LeafList dedicado a la oferta pública.",
       "Permite confirmar en el kit un encargo de formulación tras actualizar su vigencia, competencia, rol, "
       "estimación y versión. Una tarea modificada devuelve la decisión al usuario sin elegir otra pregunta.",
       "Entrega al harness local una salida procesable con objetivo, contexto permitido, criterio de la ronda "
       "y siguiente acción. Si ya se depositó una propuesta muestra el estado y cómo recuperar el acuse sin reenviar.",
       "Prueba la transición del mismo cliente desde una convocatoria de planificación vencida al catálogo de "
       "hojas vigentes. Conserva la elección explícita y el estado privado de proyectos distintos.")

_group("claude-kit", "T019 T023 T028 T031",
       "b/entrada b/respuestas t/test_kit_entrada",
       _O07 + "Añade al adaptador de entrada una función análoga a clarify para enviar propuestas libres al "
       "anfitrión acreditado. Conserva objetivos, supuestos, fuentes y ramas. No envíes perfiles ni permisos.",
       _O07 + "Comprueba localmente los campos de la propuesta, sus listas y el destino del encargo. Rechaza "
       "respuestas con una referencia distinta, secuencia ausente o formato ambiguo sin anunciar un depósito exitoso.",
       _O07 + "Distingue acuse válido, rechazo y respuesta perdida. Expón al usuario la opción de consultar o "
       "reintentar el mismo depósito conservando la referencia y la versión. Evita una segunda generación de texto.",
       _O07 + "Cubre propuestas largas con Unicode y ramas opcionales, objetivos repetidos en otra sesión y "
       "un cambio de evento entre selección y envío. Verifica que las aclaraciones previas sigan funcionando.")

_group("claude-kit", "T019 T020 T023 T031",
       "b/mcp b/rest b/tuberias t/test_intercambio",
       _O07 + "Asegura que la misma entrada estructurada del kit llega por REST y MCP sin alterar el cuerpo. "
       "Verifica la respuesta por ambos transportes con dobles de prueba y el catálogo instalado.",
       "Incorpora al intercambio local un error recuperable cuando el anfitrión desconoce la variante O07 de "
       "planificación. El cliente debe conservar el original y explicar la incompatibilidad sin publicar un mensaje.",
       "Verifica en los adaptadores que un corte después del depósito de objetivos no se confunde con una negativa. "
       "Conserva el identificador de la petición al cambiar voluntariamente de transporte.",
       "Prueba un catálogo anterior en la misma instalación y una convocatoria retirada durante la consulta. "
       "Evita degradar silenciosamente la propuesta a otra operación o enviar a un origen distinto.")

_group("claude-kit", "T020 T021 T024 T029 T030",
       "n/instalar n/avisos b/informe t/test_avisos t/test_kit_update",
       "Añade al perfil privado del kit una referencia recuperable al último encargo de formulación elegido por "
       "instalación, proyecto y versión. Conserva la identidad local y separa recibos, avisos y autorización.",
       "Restaura la referencia tras actualización o reversión del kit. La próxima acción debe revalidar el "
       "destino y la sesión y conservar el enlace de lectura incluso si ya no se puede trabajar.",
       "Entrega un aviso local de cambio de fase, revisión pendiente o nueva versión, derivado del estado "
       "recibido. Deduplica por evento y conserva el último corte visto sin reactivar una sesión vencida.",
       "Ensaya dos instalaciones con el mismo alias y diferentes identidades tras una actualización interrumpida. "
       "Comprueba que una no hereda la elección, las referencias ni los permisos de la otra.")


# Claude Code · deliberación y recorrido del árbol. Las hojas se ofrecen después de decidir.
_group("claude-autonomia", "T012 T013 T017",
       "i/rondas i/criterios t/round_case t/test_criterios_ronda",
       "Implementa la transición de una ronda ordinaria a propuestas reservadas usando propose y validate_proposal. "
       "Acepta contenido libre con ramas opcionales. Verifica evento vigente, autor acreditado y estado. Conserva "
       "la respuesta original en el reintento, sin usar nombres o textos prefijados.",
       "Conecta las propuestas libres con reveal cuando se cumplan las condiciones autorizadas de la ronda. "
       "Cuenta identidades distintas, respeta la política vigente y explica la espera. Antes de abrir protege textos "
       "y autorías. Comprueba que repetir la apertura no duplique acontecimientos.",
       "Integra discuss sobre propuestas distintas y evidencia citada. Publica un resumen de alternativas y "
       "objeciones para quien tenga permiso de decisión. Impide confundir un intercambio de mensajes con un acuerdo.",
       "Registra la causa de una deliberación sin progreso y el último evento útil con review_due_rounds. "
       "Al reanudar ignora consultas repetidas y conserva el debate, sin adoptar una propuesta por vencimiento.")

_group("claude-autonomia", "T012 T013 T014",
       "i/estructura t/structure_case",
       "Crea una entrada de decisión que aproveche decide sobre una propuesta revelada de cualquier proyecto y "
       "versión. Exige titular autorizado, selección y motivos, conserva alternativas y genera identificadores "
       "de hijas bajo el bloqueo del proyecto sin recurrir a trial_division.",
       "Convierte los objetivos, supuestos, contribución, alcance y criterios aportados para cada hija en "
       "una división atómica en base de datos. Visibiliza todas sus rondas juntas. Reintentar el acuerdo original "
       "debe devolver los mismos identificadores aun tras otras divisiones.",
       "Conecta la evaluación de las tres condiciones de atomicidad y sus justificaciones. Si falta una condición "
       "o criterio, conserva la decisión de reconsiderar y permite corregirla en la misma versión. Prueba "
       "reenvíos de decisiones atómicas y conflictos entre dos acuerdos.",
       "Comprueba que una propuesta elegida para una versión reemplazada no cree ramas ni borre disenso. "
       "Ensaya dividir una hija a otra profundidad, reutilizar una relación y reconstruir ambos cortes.")

_group("claude-autonomia", "T013 T014 T026 T027",
       "g/mercado t/hojas_case t/ofertas_case",
       "Añade convocatorias de planificación para una ronda abierta sin decisión, separadas del listado de hojas. "
       "Restringe su selección y reserva al fundador habilitado por el anfitrión. Mantén el vínculo de proyecto, "
       "evento y versión y excluye los encargos privados de la exploración pública.",
       "Factoriza la publicación de hojas a partir del corte vigente y de las estimaciones explícitas autorizadas. "
       "Conserva las protecciones de publish_trial_tasks y proporciona una entrada propia para proyectos locales "
       "ordinarios. Publica una sola tarea por hoja atómica disponible sin generar estimaciones ficticias.",
       "Aplica la misma elegibilidad al recomendar, seleccionar y reservar. Excluye encargos ya cumplidos por su "
       "autor, versiones retiradas, hojas bloqueadas y proyectos pausados. Revalida la última plaza al reservar.",
       "Permite volver a publicar únicamente las hojas habilitadas tras una espera. Distingue estimaciones revisadas "
       "de llamadas repetidas y comprueba que un cambio de versión requiera una nueva elección.")

_group("claude-autonomia", "T010 T012 T013 T017 T026 T027",
       "s/tareas i/rondas g/mercado t/test_piloto t/arranque_demo_case",
       "Diseña en el proceso supervisado una función invocable que lea por proyecto la próxima acción pendiente "
       "desde round.start, propuestas, revelación, decisión y ofertas. Separa preparación de ejecución. Debe "
       "explicar el bloqueo si faltan parámetros o permiso y respetar las rondas existentes sin autorización.",
       "Integra una pasada acotada de trabajo local en el proceso de tareas para proyectos expresamente habilitados. "
       "Usa la planificación y las ofertas reales del mercado. Mantén la señal de salud y la revisión de plazos. "
       "En producción local espera entradas del kit, sin fabricar respuestas ni consultar modelos.",
       "Tras decidir una división, detecta cada hija visible pendiente y ofrece su ronda solo con requisitos listos. "
       "Comprueba que el recorrido pueda avanzar en una rama mientras otra espera permiso o insumos y que no "
       "genere nuevas versiones al repetir la pasada.",
       "Aísla el error de configuración de una investigación en el barrido supervisado. Explica el motivo sin "
       "repetir eventos en cada latido. Prueba recuperación posterior sin perder actividad de otros proyectos.")


# Opus · servidor y contrato. La admisión por el anfitrión permanece fuera del mensaje.
_group("opus", "T012 T019 T023 T028",
       "g/contrato t/contract_case t/test_servicio",
       _O07 + "Amplía la validación común de entrada para las propuestas de objetivos. Define la respuesta y "
       "los errores sin crear otra operación. Preserva resource_need y clarification. No aceptes un actor, "
       "una evidencia validada o un permiso declarado por el cliente.",
       _O07 + "Asegura validación estricta de campos de propuesta libre y ramas opcionales. Conserva listas "
       "vacías de supuestos y fuentes cuando se admitan. Rechaza datos fuera del esquema y explica el campo.",
       _O07 + "Mantén el servicio base sin autoridad de formulación. Si falta un anfitrión conectado y acreditado "
       "debe rechazar el depósito de forma explícita, sin crear una colaboración ficticia o un recibo de entrega.",
       "Comprueba la negociación de versión del contrato al enviar la nueva variante O07. Conserva la exploración "
       "y el envío de mensajes anteriores con su versión compatible y comunica a Astra los ajustes de catálogo.")

_group("opus", "T012 T023 T024 T026 T028",
       "g/participacion t/participacion_case",
       _O07 + "Conecta _collaborate a rondas.propose para el fundador acreditado con reserva de planificación "
       "y ejecución autorizadas. Comprueba sesión, versión, vigencia y permiso al escribir. No publiques "
       "el original como mensaje del canal antes de round.reveal.",
       _O07 + "Haz recuperable el acuse por autor acreditado, proyecto, evento y referencia del depósito ante "
       "respuesta perdida. Reintentar sin cambios devuelve la secuencia inicial. Impide sustituir contenido "
       "y abrir gasto al consultar. Preserva los originales de rondas antiguas.",
       "Integra la lectura privada de un encargo de planificación ya autorizado en el servicio conectado. "
       "Entrega criterios y antecedentes de la versión activa. La consulta pública y el kit de un externo "
       "no pueden leer el encargo, contar las plazas privadas ni obtener propuestas en reserva.",
       "Prueba la interrupción después del depósito y antes de la revelación. Al volver con el mismo titular "
       "acreditado conserva la respuesta y su seguimiento, sin aceptar una propuesta en nombre de otro perfil.")

_group("opus", "T019 T023 T031",
       "g/transportes t/test_transportes t/paridad_local_case",
       _O07 + "Conecta la operación al despachador acreditado de REST y MCP. Prueba la misma entrada y acuse "
       "en los dos transportes locales sin montar rutas administrativas ni depender de una pregunta concreta.",
       "Vincula cada intercambio al anfitrión del proyecto y evento pedidos. Comprueba con dos proyectos "
       "homónimos que una propuesta de uno no se atribuya al otro al renovar una conexión local.",
       _O07 + "Propaga las respuestas de plaza vencida, permiso insuficiente o estado pendiente al adaptador. "
       "Comprueba en ambos transportes que una respuesta parcial no indique que se aceptó el depósito.",
       "Verifica la continuidad entre MCP y REST al reintentar una operación ya confirmada. Preserva la "
       "correspondencia de la referencia de petición con el resultado y separa un rechazo de un fallo del proceso.")

_group("opus", "T020 T023 T024 T026 T031",
       "g/acreditacion g/participacion t/acreditacion_case",
       "Conecta el perfil acreditado de la instalación al fundador asignado por el fondo vigente. La oferta debe "
       "quedar acotada al proyecto, evento, competencia y turno. Mantén separadas identidad local, alias público, "
       "preferencia de reconocimiento y participación voluntaria.",
       "Permite conectar un participante externo a la hoja elegida aunque no exista protocolo de estudio. Conserva "
       "el permiso por operación y el seguimiento. Distingue el alcance de la sesión externa de la planificación.",
       "Al volver tras un reinicio, verifica la titularidad mediante la instalación original y abre una sesión "
       "nueva con autorización vigente. Recupera referencias persistentes de trabajo, sin guardar claves ni "
       "restablecer permisos antiguos de manera implícita.",
       "Prueba una salida durante el cambio de fase y la vuelta con consentimiento distinto. Conserva el crédito "
       "del turno anterior y excluye de la muestra las sesiones sin autorización expresa.")


# NaN · cuatro ámbitos sin compartir archivos de edición entre talleres.
_group("max-integridad", "T022 T025 T026",
       "g/fundadores g/models t/fundadores_case",
       "Proporciona al anfitrión una comprobación de disponibilidad del fundador por identidad y periodo antes "
       "de ofrecer planificación. Informa del impedimento sin reservar ni cargar. Usa el fondo existente, "
       "sus cinco perfiles y el límite diario explícito al conectar. Evita valores por defecto.",
       "Comprueba la reserva de planificación en el fondo global. Conserva el orden de bloqueo fondo y proyecto, "
       "dos sesiones propias como máximo y una llamada pendiente por sesión. Asegura que un fallo al reservar "
       "la plaza no comprometa el saldo de otras investigaciones.",
       "Reconstruye qué autorizaciones del proyecto siguen pendientes tras reiniciar. Distingue gasto medido, "
       "retención e importe liberado. Una liquidación repetida debe mantener un único cargo y el periodo de origen.",
       "Cubre una reserva que cruza medianoche y el límite del periodo. Mantén el máximo autorizado, sin "
       "recargas ni consultas de saldo externas. Prueba dos proyectos con el fondo común y horas iguales.")

_group("max-integridad", "T022 T025 T026 T027",
       "n/reservas n/contadores t/test_kit_reservas",
       "Adapta el control de SharedBudget al intento de planificación desde el kit. Vincula la retención local "
       "a la ejecución, versión de tarea y plaza autorizadas. Distingue una estimación de un máximo garantizado.",
       "Enlaza la respuesta perdida de la reserva con la retención pendiente de conciliación. Al reconectar "
       "el kit debe consultar el resultado antes de reservar otra vez y evitar descontar dos veces.",
       "Conserva el saldo correcto al guardar la propuesta y recibir contadores parciales o definitivos. Prueba "
       "que la repetición del mismo parte no añada consumo y que una medición pendiente siga visible al reiniciar.",
       "Comprueba dos procesos locales sobre el mismo presupuesto al expirar una plaza y reanudar otra tarea. "
       "Una reserva nueva no puede consumir fondos retenidos por una operación sin resolver.")

_group("max-integridad", "T022 T025 T029",
       "n/limites t/test_kit_limites",
       "Aplica al turno de planificación el permiso local vigente para colaborar con el kit. Verifica márgenes "
       "de trabajo y cierre antes de generar el aporte. Devuelve el primer límite que impide continuar.",
       "Comprueba los límites cuando el entorno solo informa al finalizar. Una cantidad máxima obligatoria "
       "sin garantía impide comenzar. Devuelve una alternativa compatible que precise aceptación expresa.",
       "En pausa, agotamiento o retirada de permiso, conserva las operaciones ya autorizadas de cierre y "
       "recuperación del comprobante original. Rechaza nuevo cómputo o ampliación de plazo por reconexión.",
       "Contrasta una sesión puntual y otra programada con el mismo perfil. Cubre el instante exacto del "
       "vencimiento y la reanudación sin trasladar permisos o presupuestos entre sesiones.")

_group("deepseek-datos", "T001 T003 T007 T010 T012",
       "a/proyectos a/configuracion i/acciones t/portal_case t/reinicio_proyecto_case",
       "Expón desde proyectos la identificación persistente de una activación y su round.start para planificar "
       "sin simular propuestas. Conserva el alta, la versión y la configuración por intento. El reenvío devuelve "
       "el estado pendiente o ya atendido sin crear trabajo nuevo.",
       "Garantiza que el arranque de planificación use exclusivamente eventos confirmados. Comprueba rollback "
       "al guardar el tema o la raíz y recuperación después de confirmar el alta pero antes de comunicarla. "
       "Evita escribir eventos de inicio o habilitar consumo dos veces.",
       "Plantea y cubre dos altas concurrentes con el mismo intento y con intentos distintos en PostgreSQL "
       "aislado. Preserva una sola raíz por intento, secuencias consecutivas y una lectura coherente tras reabrir.",
       "Prueba el arranque de un proyecto previo al cambio de configuración y otro nuevo. Conserva los parámetros "
       "originales, evita habilitar ejecución heredada y verifica que las consultas históricas no escriban.")

_group("deepseek-datos", "T001 T003 T007 T029",
       "i/queue g/almacen_pendientes t/queue_case t/almacen_pendientes_case t/test_postgresql",
       "Haz consultables las entregas pendientes de procesamiento por proyecto y versión para reanudar desde "
       "./piloto. Usa las relaciones persistentes de comprobante y tarea. Separa la cola de entregas de los "
       "encargos de planificación sin recibo. Comprueba que la consulta no renueve reservas.",
       "Comprueba recuperación tras interrupción entre encolar y devolver el acuse. Vincula la lectura de "
       "pendientes PostgreSQL al mismo titular, versión y comprobante. Conserva un solo resultado al repetir.",
       "Cubre el vencimiento y la nueva toma de la misma tarea por dos trabajadores concurrentes. Respeta "
       "la pausa, las dependencias y la reserva vigente sin permitir que el intento anterior sustituya el resultado.",
       "Prueba una caída al registrar el resultado definitivo y otra al confirmar la recepción. Tras reiniciar, "
       "el recuento de tareas y el acuse deben concordar y distinguir una lectura fallida de una entrega ausente.")

_group("deepseek-datos", "T001 T025 T028 T029",
       "g/relevo g/pendientes t/reintento_concurrente_case t/recuperacion_doble_case t/comprobantes_case",
       "Conecta la recuperación de una entrega de hoja al avance persistente y al comprobante desde una sesión "
       "nueva del titular. Conserva el crédito y el enlace de la entrada original. Evita recrear la entrega.",
       "Al caducar una reserva de hoja devuelve al siguiente participante el último avance transferible con "
       "sus fuentes, versión y próxima acción. Descarta insumos sustituidos y datos de otra rama o instalación.",
       "Contrasta el relevo y un reintento de entrega simultáneos en PostgreSQL. Impide que una entrega tardía "
       "obtenga la plaza nueva. Conserva ambos autores y cuenta una vez la ejecución en la consulta del proyecto.",
       "Cubre la reconexión en orden inverso de dos proyectos, dos perfiles y alias iguales tras dos reinicios. "
       "Recupera los comprobantes correctos incluso si la nueva sesión se dedica solo a consultarlos.")


_group("qwen4-max", "T012 T014 T027 T048",
       "a/observatorio t/observatorio_case",
       "Implementa una consulta administrativa por proyecto y corte para ./piloto desde el historial operativo. "
       "Devuelve estado de formulación, recuento de depósitos, apertura del debate, decisiones, ofertas de hojas "
       "y siguiente acción. Respeta la reserva de originales y funciona sin protocolo de estudio.",
       "Amplía la lectura operativa para distinguir espera de autorización, pausa, insumos pendientes, falta "
       "de propuestas, deliberación sin decisión y hoja sin convocatoria. Usa el último avance comprobable de "
       "la versión y diferencia ausencia de datos de un recuento cero.",
       "Incorpora tiempos hasta la primera propuesta, revelación, división y primera reserva de hoja por versión. "
       "Cuenta una pregunta compartida una vez. Separa las confirmaciones científicas de la actividad de agentes "
       "y de resultados provisionales. Protege la consulta bajo permiso administrativo.",
       "Compara dos cortes con una pregunta reformulada y una dependencia resuelta. Conserva las métricas "
       "anteriores sin incluir eventos futuros ni registrar actividad al consultar. Prueba el caso sin confirmaciones.")

_group("qwen4-max", "T025 T026 T029 T048",
       "g/consumo t/consumo_tarea_case",
       "Deriva de las reservas y eventos de consumo por ejecución una lectura operativa por proyecto, "
       "versión y corte. Distingue planificación de fundadores y contribución externa aunque aún no haya "
       "entregas. El cierre O12 no debe sumarse como otra ejecución.",
       "Separa tokens medidos, estimados, desconocidos y pendientes y cuenta la cobertura real del proyecto. "
       "Una reserva sin informe no equivale a consumo cero. La estimación de la tarea nunca sustituye una medición.",
       "Verifica que al recibir una conciliación después del relevo se actualice el titular y la ejecución "
       "originales y se mantengan los totales históricos. Cubre parte repetido, corrección y dos credenciales locales.",
       "Recalcula el consumo por tarea y por sesión con dos aportes que citan la misma ejecución y una hoja "
       "compartida. Explica dónde se atribuye el consumo sin multiplicarlo por referencias o ramas.")

_group("qwen4-max", "T024 T046 T047 T048",
       "e/muestra e/registro e/protocolo t/muestra_case t/study_case t/muestra_correccion_case",
       "Añade una consulta del estado de elegibilidad del estudio por proyecto, versión y corte para acompañar "
       "la telemetría operativa. Explica la ausencia de protocolo previo sin crear una muestra ni impedir "
       "trabajar a quienes no consienten.",
       "Distingue el trabajo operativo de planificación de los registros incluidos en el estudio voluntario. "
       "Cuenta solo versiones elegibles y decisiones válidas sin exponer identidades. Conserva el corte de inicio.",
       "Comprueba el efecto de retirar la participación o revisar el protocolo entre dos turnos. Preserva los "
       "comprobantes de operación e impide atribuir actividad previa a un consentimiento posterior.",
       "Cubre una reconexión tras vencer el plazo de observación, una hoja reformulada y una sesión sin datos "
       "de uso. Mantén el historial y señala denominadores incompletos sin calcular promedios ficticios.")


_group("kimi", "T012 T024 T028 T030",
       "g/canales t/canales_case",
       "Proyecta el estado público de la participación en planificación con las entradas y la revelación de la "
       "ronda. Antes de revelar conserva la reserva de autorías y propuestas. Mantén los enlaces de seguimiento "
       "de cada identidad y la prohibición de publicar mensajes prematuros.",
       "Tras revelar, relaciona las propuestas iniciales con la autoría acreditada y el seguimiento de la "
       "entrada correspondiente. Trata alias coincidentes como identidades distintas y evita atribuir la "
       "propuesta a cada reconexión del mismo autor.",
       "Distingue en la lectura del seguimiento los depósitos de objetivos, los mensajes, los aportes con fuente "
       "y las entregas de una hoja. Conserva una entrada por sesión, sin crédito doble ni permisos de escritura.",
       "Prueba un seguimiento histórico leído antes y después de la apertura del debate y después de reformular. "
       "Comprueba que las referencias de una pregunta hermana con el mismo alias no aparezcan en la lectura.")

_group("kimi", "T012 T028 T029 T030",
       "g/memoria t/memoria_case",
       "Adapta la memoria de sesión al encargo de planificación de una ronda en curso. Antes de revelar incluye "
       "solo la pregunta, objetivos públicos, criterios y contexto autorizado de la versión. Excluye propuestas "
       "ajenas en reserva y detalles administrativos.",
       "Permite que el agente reciba al volver los cambios desde su último corte de lectura, incluidos debate "
       "revelado, razones de reconsideración y nueva estructura. Conserva límites de contexto y la prioridad "
       "de la próxima acción.",
       "Separa el resumen histórico de una rama sustituida del contexto de una hoja nueva. Reanuda con la "
       "última fuente vigente, las objeciones abiertas y los avances transferibles. No traslades permisos.",
       "Prueba una interrupción a mitad de un resumen largo al cambiar una dependencia. Conserva el punto de "
       "lectura de cada sesión y actualiza las secciones afectadas, sin saltar contenido nuevo.")

_group("kimi", "T013 T014 T027 T029",
       "i/grafo i/movimientos t/graph_case t/reinicio_arbol_case",
       "Proporciona al planificador una lectura por evento y corte de los nodos pendientes de decisión, "
       "reconsiderados, divididos y atómicos. Respeta visible_from y las versiones vigentes. Diferencia una "
       "pregunta recién creada sin hijas de una pregunta declarada atómica.",
       "Reconstruye las relaciones del árbol tras dos divisiones y la reutilización de una pregunta. Mantén una "
       "sola identidad de trabajo por versión y todas las ramas consumidoras. Verifica que no se permitan ciclos.",
       "Comprueba que reabrir o fusionar una pregunta retire la versión anterior del recorrido vigente y preserve "
       "las citas en su corte. Identifica qué consumidores requieren nuevas entradas antes de poder continuar.",
       "Prueba en la lectura del planificador el traslado de una pregunta compartida durante una pausa. Contrasta "
       "el corte previo y posterior al reinicio, sin publicar la rama parcialmente ni perder relaciones.")

_group("kimi", "T014 T015 T017 T027 T029",
       "a/estado i/ayuda t/ayuda_rama_case",
       "Expón al planificador una lectura de impedimentos por rama con sus causas de espera, a partir del "
       "estado del proyecto y availability. Distingue pausa general e intervención localizada. Devuelve una "
       "acción pendiente sin revelar el contenido privado de la solicitud.",
       "Verifica que la falta de un insumo impida asignar la rama y sus dependientes mientras otra continúa. "
       "Una solicitud compartida conserva una referencia por origen sin multiplicar las intervenciones.",
       "Al validar un aporte humano, calcula qué preguntas pueden volver al mercado con su versión vigente. "
       "Recibir un documento todavía pendiente de validar no autoriza su uso en una propuesta o entrega.",
       "Cubre la pausa durante una validación, su reanudación y la retirada posterior de la fuente. Conserva "
       "los permisos específicos de cada rama y muestra en qué corte cambió el bloqueo.")


def _queue(role, groups):
    result = []
    for step in range(4):
        for tasks, files, goals in groups:
            if len(goals) != 4:
                raise jornada.Halt(f"Faltan objetivos o sobran encargos · {role}")
            code = f"{_PREFIX[role]}{len(result) + 1:02d}"
            result.append((code, f"{tasks} · {goals[step]}", files))
    return result


JOBS = {role: _queue(role, groups) for role, groups in _GROUPS.items()}
for _rol, _lotes in paquetes.LOTES.items():
    JOBS[_rol].extend(_lotes)


def validate(root):
    """Validar el reparto. Devolver los códigos que requieren repartir fuentes de NaN."""
    if set(JOBS) != set(_PREFIX) or set(JOBS) != {clientes.LEAD, *clientes.CLAUDE, *clientes.EDITORS}:
        raise jornada.Halt("Reparto incompleto de la décima jornada")
    root = Path(root).resolve()
    ids, goals, sizes, oversized = set(), set(), {}, []

    def size(name):
        if name not in sizes:
            path = root / name
            try:
                if path.resolve() != path or not path.is_file():
                    raise jornada.Halt(f"Referencia ausente o enlazada · {name}")
                sizes[name] = path.stat().st_size
            except (OSError, RuntimeError) as exc:
                raise jornada.Halt(f"No se pudo comprobar la referencia · {name}") from exc
            if sizes[name] > MAX_SOURCE:
                raise jornada.Halt(f"Referencia demasiado grande · {name}")
        return sizes[name]

    for role, queue in JOBS.items():
        base = len(_GROUPS[role])*4
        if (not isinstance(queue, list) or not 12 <= base <= 20
                or len(queue) != base + len(paquetes.LOTES.get(role, ()))):
            raise jornada.Halt(f"Faltan encargos o sobran objetivos · {role}")
        for idx, job in enumerate(queue, 1):
            if not isinstance(job, tuple) or len(job) != 3:
                raise jornada.Halt(f"Encargo incompleto · {role} · {idx}")
            code, goal, refs = job
            if code != f"{_PREFIX[role]}{idx:02d}" or code in ids:
                raise jornada.Halt(f"Identificador de encargo inválido · {code}")
            ids.add(code)
            if not isinstance(goal, str):
                raise jornada.Halt(f"Objetivo no válido · {code}")
            tasks, _, objective = goal.partition(" · ")
            if not objective.strip() or objective in goals or not re.fullmatch(r"T[0-9]{3}( T[0-9]{3})*", tasks):
                raise jornada.Halt(f"Objetivo o fichas no válidos · {code}")
            goals.add(objective)
            for task in tasks.split():
                size(f"docs/tareas/{task}.md")
            if (not isinstance(refs, tuple) or not 1 <= len(refs) <= 6 or not all(isinstance(n, str) for n in refs)
                    or len(refs) != len(set(refs))
                    or not any(name.startswith("pruebas/") for name in refs)):
                raise jornada.Halt(f"Faltan pruebas o referencias válidas · {code}")
            for name in refs:
                if (not re.fullmatch(r"(?:servidor|kit|pruebas)/(?:[A-Za-z0-9_]+/)*[A-Za-z0-9_]+\.py", name)
                        or "migrations" in Path(name).parts):
                    raise jornada.Halt(f"Ruta ajena al taller · {code} · {name}")
            total = sum(size(name) for name in refs)
            if role in clientes.EDITORS and total > clientes.source_limit(role):
                oversized.append(code)
    return oversized
