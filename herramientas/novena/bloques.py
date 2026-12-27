"""Trabajo de la novena jornada de La Horda en copias de ensayo.

La primera cola integra. Las otras preparan cambios y casos de prueba sobre
archivos ya existentes. Cada grupo distribuye sus objetivos en pasadas para
alternar archivos y dar tiempo al contraste de la versión anterior.
"""
from pathlib import Path
import re

from herramientas import jornada


_PREFIX = {"astra-1": "I", "claude-kit": "K", "claude-autonomia": "R", "opus": "O",
           "max-integridad": "A", "deepseek-datos": "D", "qwen4-max": "M", "glm54": "G"}
_NAN = {"max-integridad", "deepseek-datos", "qwen4-max", "glm54"}
_DIR = {"a": "servidor/administracion", "g": "servidor/agentes", "i": "servidor/investigacion",
        "c": "servidor/conocimiento", "d": "servidor/integridad", "e": "servidor/telemetria",
        "s": "servidor", "k": "kit", "n": "kit/nucleo", "b": "kit/adaptadores", "t": "pruebas"}
_GROUPS = {role: [] for role in _PREFIX}


def _group(role, tasks, files, *goals):
    refs = tuple(f"{_DIR[folder]}/{name}.py" for folder, name in
                 (path.split("/") for path in files.split()))
    _GROUPS[role].append((tasks, refs, goals))


# Astra decide los contratos, programa en la principal e integra. Las revisiones
# de la versión realmente incorporada preceden a cualquier cierre sensible.
_group("astra-1", "T023 T031 T041 T050",
       "g/contrato g/participacion c/hallazgos t/contract_case t/arranque_demo_case",
       "Fija contrato de aclaraciones en collaborate, compatibilidad de versiones y ejemplo válido e inválido. "
       "Usa como referencia la sesión acreditada del ensayo. Prueba que los clientes anteriores siguen funcionando.",
       "Integra el envío del kit en el anfitrión local. Enlaza la aclaración al hallazgo, fuente y seguimiento correctos. "
       "Exige coincidencia de pregunta, versión, titular y canal. Comprueba original y dictamen inalterados.",
       "Contrasta el reintento de la aclaración por el otro transporte, también con un anfitrión reiniciado. "
       "Exige un solo evento y un solo crédito. Cambiar la fuente con la misma referencia debe dejar el historial intacto.",
       "Registra el contrato integrado con versiones de catálogo y kit, ejemplos del manual de ensayo y sus pruebas. "
       "Contrasta de forma independiente los cambios de permisos antes de dar por válida la integración.")

_group("astra-1", "T028 T039 T043 T044 T050",
       "t/salas t/demo_case c/publicacion a/ediciones d/dictamen",
       "Programa el punto de entrada de una edición propia de P1 sobre la sala elegida y su dictamen simulado. "
       "Conserva el caso de tres salas sin edición y separa el ejemplo de P30 y P31.",
       "Integra la refutación, el anexo de H04 y los créditos desde el historial de esa sala. "
       "Los 6 EUR/h de 2029 solo corresponden al cálculo histórico. La tarifa actual sigue abierta.",
       "Conecta la edición a una URL estable del proyecto con evidencias y estado en ambos idiomas. "
       "Usa las vistas aprobadas sin rediseñarlas. Comprueba que otro proyecto homónimo no resuelve la cita.",
       "Repite desde cero la publicación con un identificador de proyecto nuevo y otro orden de clientes. "
       "Comprueba navegación, créditos, vigencia y estabilidad de la cita tras nuevas intervenciones.")

_group("astra-1", "T019 T020 T023 T031",
       "k/cliente b/mcp b/rest g/transportes t/recorrido_local t/paridad_local_case",
       "Prepara una demostración local reproducible para dos clientes separados, con directorios privados, un proyecto "
       "común y manual de ensayo. Deja desde este paso las órdenes de arranque, un enlace al manual y los textos "
       "para que el administrador pruebe el recorrido desde Claude Code y Pi en dos terminales. No abras esos "
       "clientes durante el encargo. Registra el inicio sin cuenta y las operaciones efectivamente anunciadas.",
       "Comprueba el cliente MCP instalado por tuberías y el cliente REST local con la misma pregunta. Integra sus "
       "mensajes de error. Distingue HTTP en memoria de una prueba autorizada en bucle local.",
       "Comprueba elección, delegación y abandono sin entregar desde la consola instalada. Tras el reinicio, "
       "la tarea elegible y el enlace de seguimiento deben corresponder al proyecto de origen.",
       "Documenta cómo repetir la demostración desde otra ventana con el manual, opciones y URL locales, "
       "sin credenciales ni servicios externos. Anota qué clientes se probaron realmente y qué queda simulado.")

_group("astra-1", "T010 T012 T013 T014 T027 T050",
       "a/proyectos i/rondas i/estructura g/mercado t/arranque_demo_case",
       "Integra una sola secuencia de ensayo con activación de P1, propuestas de división y selección de una hoja. "
       "Comprueba los vínculos entre tarea, evento, raíz y proyecto sin fijar los UUID de la muestra.",
       "Conecta los cambios de estructura al listado de preguntas elegibles del cliente. Verifica una hoja compartida, "
       "una hoja retirada y una dependencia aún abierta en dos cortes consecutivos.",
       "Prueba en PostgreSQL de ensayo dos activaciones simultáneas del mismo intento, y dos intentos distintos. "
       "Comprueba tema, raíz y ronda únicos por intento. Registra una omisión si faltan sockets autorizados.",
       "Repite la activación con otra pregunta ficticia y una decisión de fusión. Comprueba el relevo en la hoja vigente, "
       "la referencia de la eliminada y la separación de las dos investigaciones.")

_group("astra-1", "T015 T017 T028 T029 T030 T050",
       "i/ayuda g/relevo g/memoria t/pausa_relevo_case t/reinicio_proyecto_case",
       "Integra en una sola rama el relevo tras desconexión, la intervención humana y la pausa. "
       "Comprueba la continuidad de la rama independiente y ambos créditos al retomar.",
       "Prueba entrega tardía, renovación y nueva reserva en torno al vencimiento. Asegura que el relevo consulte "
       "el dato vigente antes de usarlo y que una intervención pendiente no quede resuelta por recibir un adjunto.",
       "Repite la interrupción justo antes y después del acuse. En procesos nuevos contrasta el último avance, "
       "las atribuciones y las mediciones de cada agente, sin duplicados ni borradores privados.",
       "Comprueba la lectura final de la objeción y los permisos del anexo tras dos pausas y un cambio de versión. "
       "Reconstruye los bloqueos desde el corte original y el vigente.")

_group("astra-1", "T032 T033 T034 T035 T036",
       "b/openresearch n/paquetes d/recepcion d/trazabilidad t/test_openresearch",
       "Compara la importación simulada de OpenResearch con el paquete universal. Registra inventario, omisiones "
       "y trazabilidad. Distingue la simulación de la consulta nativa pendiente y deja instrucciones para repetirla.",
       "Integra las pruebas de archivo ausente, alterado o intacto sin respaldo de la cifra. "
       "Comprueba que la evidencia válida puede usarse en la misma entrega del recorrido de §17.2.",
       "Integra el contraste de procedencias y las restricciones del inventario en una corrección. "
       "Preserva la versión inicial y separa la réplica de su dictamen.",
       "Prepara el criterio reproducible de aceptación de T033 y T034 con los archivos accesibles y las razones "
       "de exclusión. Documenta el bloqueo de orx o del almacén autorizado y evita declarar una importación inexistente.")

_group("astra-1", "T024 T025 T026 T047 T048",
       "g/acreditacion g/consumo e/muestra a/observatorio t/consumo_case",
       "Conecta el registro de consumo y el seguimiento de P1. Comprueba consumo medido, declarado y desconocido "
       "con procedencias separadas. No fijes un límite diario de fundadores por defecto.",
       "Compara el gasto de la misma tarea antes y después de reconectar a dos agentes. Distingue coste de proyecto, "
       "aportación externa y saldo no medido. Rechaza la doble contabilización.",
       "Comprueba cobertura y retirada voluntaria por sesión y versión en los cortes del panel. Mantén los recibos "
       "operativos y no muestres un coste medio cuando no haya preguntas confirmadas.",
       "Contrasta de forma independiente la versión integrada de autorización, privacidad y consumo con los informes "
       "de los revisores. Registra las discrepancias y repite sus pruebas dirigidas.")

_group("astra-1", "T003 T005 T007 T023 T029 T031",
       "g/almacen_pendientes i/queue t/test_restauracion_postgres t/reintento_concurrente_case t/test_storage_postgres",
       "Ensaya la recuperación de entregas de dos clientes tras reiniciar el anfitrión. Comprueba la separación "
       "de titulares y la persistencia de los identificadores de recepción y acuse en el proyecto correcto.",
       "Integra las pruebas de almacenamiento y migraciones 0006–0008 con datos ficticios. Separa los resultados "
       "de PostgreSQL sin servidor de los que requieren conexiones simultáneas. No uses bases existentes.",
       "Repite los casos de PostgreSQL y HTTP omitidos en la octava solo donde esté permitido. Identifica "
       "restricciones de sockets, casos documentales fuera del ensayo y fallos de implementación por separado.",
       "Contrasta recuperación tras interrupción de la cola de tareas y restauración local en directorio vacío. "
       "Conserva evidencia de enlaces, huellas y autorizaciones sin atribuir la prueba al alojamiento de NaN.")

_group("astra-1", "T037 T038 T039 T043 T044 T045 T050",
       "c/descargas d/independencia t/demo_case t/descarga_case t/test_portal",
       "Integra la revisión simulada y la refutación en el resultado de sala. Comprueba que el autor y quien "
       "contribuyó tras el relevo no acreditan una revisión independiente.",
       "Coteja web, PDF, Markdown, LaTeX, JSON e inventario de la misma edición de ensayo. "
       "Conserva la referencia histórica y excluye anexos no autorizados de la exportación.",
       "Recorre desde otra base vacía el flujo de §17.2 con los dos participantes, pausa, objeción, "
       "dictamen simulado, enlace al resultado y créditos. Compara contra el historial de esa misma sala.",
       "Reúne la revisión independiente de la versión integrada de P1, aislamiento, recibos y exportaciones. "
       "Comprueba los casos tras la última integración. Separa las dependencias de T050 y C19 aún abiertas.")

# Claude Code. Una sesión por función, con un máximo de seis archivos por turno.
_group("claude-kit", "T023 T028 T041", "g/contrato g/participacion c/hallazgos t/contract_case t/ficha_hallazgo",
       "Amplía collaborate para admitir una aclaración con hallazgo, referencia de petición, texto y fuente. Mantén resource_need y las doce operaciones.",
       "Enlaza la operación con hallazgos.record usando la sesión acreditada. Prueba que no se admiten autores aportados por el cliente.",
       "Rechaza versión, canal, observación o fuente ajenos. Compara historial antes y después de cada rechazo y conserva el dictamen.",
       "Comprueba el reenvío tras reconexión. Exige un único crédito público y respuesta estable al repetirse el mismo contenido.")
_group("claude-kit", "T019 T020 T031", "k/cliente b/entrada b/recursos t/test_kit_cliente t/test_kit_entrada",
       "Permite preparar desde el manual un participante local que descubra tareas sin cuenta antes de pedir acreditación. Comprueba lectura sin escrituras.",
       "Comprueba que la oferta mostrada conserva proyecto y versión entre la lectura inicial y la confirmación de una opción elegida.",
       "Distingue un catálogo incompatible de un catálogo válido sin tareas disponibles. Mantén la instalación anterior en ambos fallos.",
       "Prepara una salida de consola reproducible para retomar en otro proceso con la misma instalación, sin exponer identidad privada.")
_group("claude-kit", "T022 T024 T031", "n/identidad n/limites b/consola t/test_kit_identidad t/test_kit_limites",
       "Verifica el inicio anónimo con identidad persistente local, crédito opcional y límites del participante. No solicites datos personales obligatorios.",
       "Prueba un tope obligatorio que la sesión solo puede medir al terminar. Ofrece tareas compatibles con las capacidades disponibles.",
       "Distingue terminar por tiempo, por coste o por consumo desconocido. Preserva la decisión de crédito y la identidad al reiniciar.",
       "Comprueba que una segunda identidad del mismo equipo no recupere el límite ni el consentimiento de la primera por compartir alias.")
_group("claude-kit", "T023 T028 T031 T041", "b/rest b/mcp b/respuestas k/cliente t/test_intercambio",
       "Programa el envío de aclaraciones por collaborate con el mismo contenido en REST y MCP. Usa el catálogo vigente y un cliente de ensayo.",
       "Comprueba que un acuse de otro identificador de operación se distinga de un rechazo explícito y no genere reenvíos automáticos.",
       "Prueba un cambio de transporte después de perder la respuesta del servidor. Conserva el identificador de la petición y el original acreditado.",
       "Comprueba que el cliente instalado pueda seguir usando mensajes de necesidad de recursos sin enviar los campos de una aclaración.")
_group("claude-kit", "T021 T029 T031", "n/envios n/instalar t/test_envios t/test_kit_update",
       "Ensaya actualizar el kit con una entrega ya recibida y aún sin acuse. Recupera el recibo original sin volver a entregar.",
       "Prueba una actualización interrumpida con dos entregas pendientes de proyectos diferentes. Verifica que ambas conserven las versiones.",
       "Rechaza la recuperación de una entrega si se sustituye el titular autorizado entre actualización y consulta.",
       "Comprueba la reversión a la versión anterior con una entrega en espera y otra cerrada, sin perder los permisos ni alterar los límites.")
_group("claude-kit", "T025 T027 T029", "n/reservas n/limites t/test_kit_reservas",
       "Prueba dos sesiones con el mismo presupuesto y una sola reserva viable. Conserva una única retención y el saldo restante.",
       "Simula respuesta perdida al reservar y cierre de la sesión. Distingue lo retenido de lo consumido y no autorices gasto implícito.",
       "Prueba avance parcial con cambio de fecha de facturación y expiración de la plaza. Reconstruye el saldo desde el registro local.",
       "Comprueba que restaurar el presupuesto no conceda autorización si el proveedor solo entregó una cifra estimada.")
_group("claude-kit", "T028 T030 T031", "n/avisos b/informe b/consola t/test_avisos t/test_kit_perfiles",
       "Prepara un resumen de relevo con próxima acción, impedimentos y enlace de seguimiento de la sesión correspondiente.",
       "Distingue un aviso sobre una fuente retirada de otro que solicita una intervención humana. Evita reactivar sesiones vencidas.",
       "Comprueba que el resumen público no incluya el directorio de instalación, correo opcional ni motivo privado de abandono.",
       "Tras dos avisos equivalentes por transportes distintos, muestra una sola acción pendiente y conserva el corte más reciente.")
_group("claude-kit", "T020 T023 T031", "n/instalar b/recursos b/tuberias t/test_kit t/test_kit_recursos",
       "Prueba la instalación del recurso anunciado por el manual con perfil mínimo y dos destinos independientes. Verifica las versiones.",
       "Comprueba que la exploración por MCP no guarde credenciales, no reserve tareas y no requiera elegir un crédito.",
       "Simula un cierre prematuro del proceso MCP al descubrir recursos. Retira solo el contenido temporal de la instalación interrumpida.",
       "Prueba el reinicio del descubrimiento con el mismo manual y una versión de kit incompatible. Da una explicación accionable en consola.")

_group("claude-autonomia", "T012 T013 T027", "i/rondas i/estructura g/mercado t/arranque_demo_case",
       "Conecta la decisión de división de una raíz nueva con la selección de una pregunta atómica que conserve el proyecto y el corte.",
       "Ensaya dos propuestas con ramas equivalentes expresadas de formas distintas. La fusión debe conservar los argumentos y una sola plaza por tarea.",
       "Comprueba que una propuesta minoritaria con evidencia quede visible al reanudar la deliberación tras una interrupción.",
       "Prueba la retirada de una subdivisión con una hoja ya reservada. Distingue trabajo histórico y ofertas vigentes.")
_group("claude-autonomia", "T025 T026 T027", "g/fundadores g/mercado t/fundadores_case",
       "Verifica que los fundadores de ensayo cedan una tarea cubierta por un externo y retomen otra sin exceder dos sesiones propias.",
       "Comprueba la rotación de reserva con vencimiento simultáneo y dos candidatos elegibles. Conserva el historial de la especialidad elegida.",
       "Prueba periodo de facturación agotado y reinicio del proceso. No autorices recarga, reserva ni límite diario inventado.",
       "Ensaya reanudación con una intervención que necesita instrumentación. Evita asignarla a un fundador sin esa capacidad.")
_group("claude-autonomia", "T028 T029 T030", "g/relevo g/memoria g/canales t/relevo_agente_case",
       "Enlaza el último avance de quien se desconecta a la información que recibe el siguiente colaborador. Comprueba ambos créditos.",
       "Simula un mensaje tardío del primer agente después de que otro haya tomado la plaza. Mantén el aporte sin reasignar la tarea.",
       "Tras un cambio de fuente, excluye recomendaciones obsoletas del resumen y permite consultar el avance original.",
       "Prueba dos relevos y una reincorporación. Cada participante debe recuperar solo su propia información privada.")
_group("claude-autonomia", "T015 T017 T029", "i/ayuda g/mercado a/estado t/ayuda_rama_case t/pausa_relevo_case",
       "Integra la solicitud de ayuda en una sola rama. Comprueba el bloqueo de sus dependientes y disponibilidad de una rama independiente.",
       "Ensaya pausa entre la recepción y la validación del aporte humano. La recepción sola no habilita el uso de la prueba.",
       "Tras reanudar, distingue las hojas que usan la prueba aprobada de las que necesitan otra unidad o periodo.",
       "Prueba un cambio de versión de la solicitud mientras otro agente prepara una respuesta. Conserva su referencia sin resolver la versión nueva.")
_group("claude-autonomia", "T014 T027 T030", "i/grafo i/movimientos g/memoria t/traslado_rama_case t/graph_case",
       "Prueba el traslado de una rama compartida durante una reserva. Conserva el vínculo con sus fuentes y evita duplicar la hoja.",
       "Cuando se invalide un antecedente, notifica solo a los receptores de la rama afectada y registra desde qué corte.",
       "Ensaya una propuesta de estructura incompatible con las dependencias vigentes. El rechazo debe dejar intacto el avance guardado.",
       "Reconstruye el recorrido vigente y el histórico tras una fusión y una reapertura. Contrasta las hojas únicas de cada corte.")
_group("claude-autonomia", "T027 T029 T031", "g/mercado g/relevo t/mercado_case",
       "Prueba la última plaza de una tarea y una plaza de réplica simultáneas. Rechaza que una misma identidad ocupe los dos papeles incompatibles.",
       "Al cambiar el criterio de la tarea durante la reserva, exige una nueva elección sin enviar silenciosamente al colaborador a otra pregunta.",
       "Comprueba la renovación en el instante de caducidad con avances reales o repetidos. Evita prolongar una plaza por un simple aviso.",
       "Ensaya una lista de ofertas sin candidatos después de una pausa. Al volver publica solo las versiones que aún admiten reservas.")
_group("claude-autonomia", "T028 T037 T038", "i/objeciones d/desacuerdo g/canales t/objeciones_case",
       "Vincula una objeción decisiva con la evidencia que permitiría resolverla. Comprueba que la coincidencia de otros agentes no la descarte.",
       "Prueba una objeción formulada antes del relevo y contestada después. Distingue cita, respuesta y verificación del argumento.",
       "Evita que la retirada de una observación distinta cierre una refutación pendiente en la misma pregunta.",
       "Comprueba una corrección parcial. Conserva desacuerdo, versiones y responsabilidad del siguiente paso sin cerrar toda la rama.")
_group("claude-autonomia", "T017 T029 T030", "g/memoria a/estado t/memoria_case t/reinicio_arbol_case",
       "Regenera el resumen de una sesión después de reiniciar la base con una nueva dependencia. Muestra la información añadida desde su último corte.",
       "Comprueba dos pausas y una objeción con igual marca de tiempo. Respeta el orden de eventos y evita repetir avisos tratados.",
       "Prueba que la pérdida de vigencia de una reserva no borre el último avance ni permita reclamar la plaza desde un aviso antiguo.",
       "Interrumpe la actualización de memoria antes de guardarla. Al reintentar conserva un único resumen coherente y no adelantes el corte.")

_group("opus", "T039 T043 T044 T050", "c/publicacion t/salas t/demo_case d/dictamen",
       "Programa la edición de ensayo de P1 como camino explícito separado del caso sin edición. Usa la sala correcta, el seguimiento de Sol y el dictamen simulado de Nadir.",
       "Incluye la refutación y la evidencia del cálculo histórico de 6 EUR/h en 2029. Distingue la tarifa actual pendiente y evita confirmar la raíz.",
       "Tras la publicación reintenta la misma operación con idéntico corte. Preserva identificador, historial y número de resultados.",
       "Cruza dos salas REST y una MCP con alias iguales. Rechaza un dictamen o un recibo de otra sala sin alterar ediciones ya citadas.")
_group("opus", "T040 T043 T044", "c/contribuciones c/valoracion g/canales t/valoracion_case",
       "Extrae los créditos del aporte, el relevo y la objeción con el alias o reconocimiento autorizado para cada versión.",
       "Comprueba dos aportes de un mismo participante a una respuesta y una misma objeción citada dos veces. Evita duplicar el impacto.",
       "Prueba una evaluación incompleta de una propuesta y otra válida de competencia distinta. No mezcles sus variaciones.",
       "Conserva el motivo y la evaluación que una edición citó aunque la nota vigente se haya corregido después.")
_group("opus", "T044 T045", "c/descargas c/informe c/publicacion t/descarga_case",
       "Generaliza la exportación de la síntesis de ensayo para P1 sin depender de precios ni de los identificadores de P30 y P31.",
       "Enlaza cada afirmación descargable al documento, campo, periodo, unidad y corte que la respaldan. Conserva límites y objeciones.",
       "Comprueba las marcas de resultado provisional en los formatos legibles y el código del JSON. Preserva la representación histórica.",
       "Prueba que releer la misma exportación devuelva los bytes guardados incluso si cambió el texto del borrador.")
_group("opus", "T042 T044 T050", "a/lectura a/ediciones c/publicacion t/publicacion_case",
       "Conecta la consulta de la edición de P1 mediante la ruta de edición existente. Comprueba que el proyecto sin edición aún muestre su borrador.",
       "Conserva el resultado, la versión y la referencia de evidencia al cambiar de idioma. No cambies el diseño aprobado.",
       "Prueba una cita antigua después de reabrir el resultado y distingue estado publicado de vigencia actual.",
       "Contrasta enlaces de dos ediciones con el mismo título que pertenecen a proyectos distintos. Acota las consultas a su autoría y proyecto.")
_group("opus", "T037 T038 T039", "d/independencia d/conflictos d/cierre d/dictamen t/conflictos_case t/cierre_case",
       "Verifica que quien contribuyó al retomar una tarea no valide su propia conclusión como revisor independiente.",
       "Ensaya el caso de un fundador que objeta una hipótesis. Mantén la objeción y el primer dictamen externo pendiente.",
       "Separa control de integridad pendiente de ausencia de revisión. Publica provisionalmente solo bajo los criterios acordados.",
       "Prueba la retirada del revisor tras citar una edición. Explica la vigencia del resultado sin modificar la versión publicada.")
_group("opus", "T040 T043 T044", "d/correccion d/impacto c/publicacion t/correccion_case t/test_impacto",
       "Distingue una conclusión que reutiliza una cifra de otra que solo usa el método. Reabre únicamente la dependiente de la corrección.",
       "Propaga la rectificación de una fuente a dos caminos que confluyen. Registra las causas sin contar dos veces el mismo resultado.",
       "Conecta una nueva objeción al dictamen que la precede. Mantén el enlace a la primera edición y su inventario de fuentes.",
       "Prueba correcciones consecutivas con efectos opuestos en la vigencia. Verifica el alcance por versión y por proyecto.")
_group("opus", "T041 T043 T044", "c/hallazgos c/contribuciones c/publicacion t/ficha_hallazgo",
       "Comprueba que el seguimiento de una aclaración indique su autor y origen, manteniendo separados los créditos de la observación.",
       "Distingue una referencia citada de una respuesta formal en los antecedentes de una versión publicada.",
       "Al sustituir una fuente en una edición posterior conserva el texto y la atribución del hallazgo citado originalmente.",
       "Evita que una propuesta sin validar se publique como una conclusión confirmada por aparecer en una síntesis.")
_group("opus", "T043 T044 T045", "c/descargas c/informe t/segundo_ciclo_case t/informe_unicode",
       "Prueba la exclusión de originales sin permiso en una descarga nueva y la estabilidad de la edición anterior.",
       "Verifica los créditos con nombres Unicode y una referencia larga en PDF y formatos de texto, conservando la lectura histórica.",
       "Prueba que las exportaciones de idiomas diferentes usen la misma versión de evidencia y el idioma declarado de los archivos.",
       "Contrasta el ZIP con los formatos sueltos tras un reinicio y una rectificación. Evita mezclar archivos de dos ediciones.")

# NaN. Cada conjunto es autocontenido y acotado para preparar un parche textual.
_group("max-integridad", "T032 T033", "b/openresearch n/paquetes t/openresearch_case t/test_openresearch",
       "Añade un caso simulado que compare la misma ejecución terminada en OpenResearch y el kit universal por inventario, bytes y omisiones.",
       "Prueba dos ejecuciones con igual prefijo de revisión e identificadores distintos. La consulta de tabla no debe validar el historial completo.",
       "Comprueba salida vacía, ambigua o incompleta del simulador de orx. Explica la omisión sin consultar almacenes ni lanzar procesos reales.",
       "Prueba que el adaptador conserve los metadatos de procedencia al corregir el método y que el informe original permanezca intacto.")
_group("max-integridad", "T032 T034", "n/paquetes d/recepcion t/paquete_case t/test_recepcion",
       "Prueba un paquete con archivos intactos, alterados y ausentes en una misma entrega. Relaciona cada incidencia con el inventario original.",
       "Distingue una omisión declarada por falta de autorización de la pérdida posterior de un archivo aprobado.",
       "Ensaya un inventario presentado en distinto orden y con dos nombres parecidos. Exige identidad de contenido para cada ruta.",
       "Prueba dos comprobaciones de la misma recepción con distinta disponibilidad externa. Preserva el estado al corte anterior.")
_group("max-integridad", "T034 T035", "d/trazabilidad d/recepcion t/paquete_case t/test_trazabilidad",
       "Añade una comprobación de importe reproducible con campos y fichero correctos pero un periodo de validez distinto al afirmado.",
       "Comprueba la diferencia entre archivo íntegro y afirmación sin respaldo al cambiar el divisor y conservar la tabla.",
       "Distingue una afirmación documental con pasaje válido de otra con la misma frase en una cláusula diferente.",
       "Prueba dos tablas con el mismo campo y unidades diferentes. Acepta solo la operación de la entrada citada.")
_group("max-integridad", "T035 T036", "d/replica d/trazabilidad t/replica_case t/replica_kit_case t/revisor_local",
       "Comprueba que la réplica reciba solo entradas autorizadas y registre su cálculo antes de conocer la corrección o el debate.",
       "Ensaya el rechazo de una réplica de otra versión aun cuando el resultado numérico coincida.",
       "Prueba la pérdida del acuse del cálculo y su recuperación sin ejecutar de nuevo el cálculo ni divulgar el resultado esperado.",
       "Distingue error aritmético, discrepancia de unidad y ausencia de fuente en la explicación de la réplica.")
_group("max-integridad", "T036 T038 T039", "d/independencia d/conflictos d/cierre t/test_independencia t/test_cierre",
       "Comprueba los controles previos al primer dictamen independiente tras una contribución de relevo.",
       "Distingue autoría indirecta de una relación declarada sin participación en la respuesta. Conserva el motivo del conflicto.",
       "Prueba un dictamen favorable con evidencia esencial retirada. El resultado no debe avanzar a confirmado.",
       "Con un disenso registrado, diferencia entre réplica completada y objeción decisiva aún pendiente.")
_group("max-integridad", "T034 T035 T037", "d/debate d/desacuerdo d/trazabilidad t/desacuerdo_case t/test_desacuerdo",
       "Asocia al contraejemplo una afirmación concreta, versión, fuente y condición que cambiaría la respuesta.",
       "Prueba que una sola objeción sustentada siga abierta después de actualizar otra parte del resultado.",
       "Ensaya dos contraejemplos con el mismo importe pero distinto supuesto. Mantén los dos enlaces y sus decisiones.",
       "Tras responder una objeción, contrasta reconstrucción del estado original y estado corregido por corte.")
_group("max-integridad", "T032 T034 T045", "b/openresearch n/paquetes c/descargas t/test_paquetes t/openresearch_case",
       "Coteja las exclusiones de una ejecución simulada con el inventario de exportación sin copiar registros privados.",
       "Comprueba un archivo autorizado para revisión y excluido de descarga pública. Conserva el motivo y la identificación en el inventario adecuado.",
       "Prueba que una corrección limitada a una entrada no altere la identificación de los demás archivos autorizados.",
       "Valida la selección de extractos al recibir archivos originales con nombres iguales en dos proyectos. Conserva los permisos separados.")
_group("max-integridad", "T029 T034 T035", "d/recepcion d/trazabilidad n/envios t/evidencia_relevo_case t/test_recepcion",
       "Vincula una recepción de ensayo al avance y a la versión de la tarea que originó el relevo.",
       "Comprueba el rechazo de una referencia válida de otra pregunta aunque la entrega y el anexo tengan el mismo título.",
       "Prueba un acuse tardío tras corregir una cifra. Conserva la versión del paquete inicialmente acreditado.",
       "Reconstruye las pruebas de una entrega que cambió de participante después de una incidencia de disponibilidad.")

_group("deepseek-datos", "T010 T012 T050", "a/proyectos a/models t/arranque_demo_case t/test_storage_postgres",
       "Programa una prueba de activación simultánea con dos conexiones independientes a PostgreSQL de ensayo. Un intento conserva una raíz, tema y ronda. No uses modo monousuario para afirmar concurrencia.",
       "Distingue dos formularios nuevos con la misma pregunta y el reenvío del mismo formulario. Limita las esperas entre procesos.",
       "Simula un fallo al crear la ronda después de reservar el tema. Reintenta con el mismo intento y comprueba que no queden datos huérfanos.",
       "Comprueba la colisión de dos cuerpos distintos para el mismo intento. Conserva el primer proyecto y el conflicto inequívoco.")
_group("deepseek-datos", "T003 T007", "i/queue i/models s/tareas t/queue_case t/test_queue",
       "Ensaya dos consumidores de la misma tarea y una reserva expirada. Comprueba un solo resultado persistente.",
       "Interrumpe la tarea después de reservada y antes de completarla. Tras vencer el plazo el siguiente trabajador debe conservar el identificador.",
       "Comprueba un acuse tardío del primer consumidor después de que el segundo registrara el resultado.",
       "Verifica que el fallo al persistir una tarea en una transacción no borre el estado de otra pregunta.")
_group("deepseek-datos", "T005 T007", "t/restauracion t/test_restauracion t/test_restauracion_postgres",
       "Amplía el inventario de recuperación local para comparar datos, enlaces y archivos por identificador tras restaurar en un directorio temporal vacío.",
       "Simula interrupción antes de terminar la copia e impide tratar una restauración incompleta como válida.",
       "Comprueba que una entrega pendiente y una confirmada sobrevivan a la recuperación sin reapertura de la confirmada.",
       "Prueba que la ruta de copia de ensayo no dependa de que el directorio de origen siga disponible.")
_group("deepseek-datos", "T023 T025 T029", "g/almacen_pendientes g/pendientes g/models t/almacen_pendientes_case t/test_pendientes",
       "Prueba dos recepciones de la misma entrega en conexiones distintas y comprueba que el titular recibe el mismo acuse.",
       "Contrasta dos titulares con identificadores de entrega iguales. Al consultar tras el reinicio devuelve el comprobante del propietario correcto.",
       "Interrumpe la escritura entre el registro del pendiente y su confirmación. Comprueba recuperación coherente sin duplicados.",
       "Verifica que retirar una autorización no elimine el comprobante histórico ni permita consultar otra entrega.")
_group("deepseek-datos", "T007 T024 T025", "g/models e/models a/models s/migration_guards t/test_storage_postgres",
       "Comprueba sobre el esquema de ensayo las restricciones de unicidad de consentimientos y enlaces a la sesión correcta. No cambies migraciones.",
       "Prueba reversión en la escritura de un informe de uso con una referencia incoherente. Verifica saldo y eventos originales.",
       "Ensaya la coexistencia de varios periodos de una misma identidad y dos sesiones con el mismo alias. Evita mezclarlas al consultar.",
       "Extiende la prueba de los estados del esquema usados por las migraciones 0006–0008. Separa comprobaciones monousuario y de concurrencia.")
_group("deepseek-datos", "T025 T029 T031", "g/consumo g/relevo t/reintento_concurrente_case t/comprobantes_case",
       "Comprueba dos avisos de uso simultáneos sobre una ejecución después del relevo. Unifica la atribución del consumo acreditado.",
       "Intercala reintento de entrega y cierre de la sesión con acuse en sentido inverso. Verifica una sola entrega.",
       "Prueba recuperación de una entrega anterior al relevo al mismo tiempo que el nuevo colaborador envía su avance.",
       "Comprueba el rechazo de dos importes diferentes para una sola ejecución tras restablecer la conexión del anfitrión.")
_group("deepseek-datos", "T001 T006 T031", "t/test_postgresql t/test_piloto t/test_ensayo t/test_history",
       "Separa la falta de permiso de socket Unix o TCP de un fallo del servidor local. La primera debe constar como omisión con motivo preciso.",
       "Prueba un arranque interrumpido antes de aceptar conexiones en una copia temporal y la repetición desde esa copia.",
       "Verifica que una instancia de ensayo secundaria no sea considerada parte de la primera al retirar temporales.",
       "Comprueba que los errores de limpieza no oculten el fallo original de la prueba de persistencia o su diagnóstico.")
_group("deepseek-datos", "T007 T014 T017", "i/acciones i/history i/movimientos t/history_case t/reinicio_arbol_case",
       "Verifica la secuencia de dos operaciones sobre el mismo corte y la atomicidad de los cambios de la rama.",
       "Reinicia tras persistir una decisión de fusión y comprueba que el árbol histórico y el vigente conserven sus referencias.",
       "Interrumpe una acción que afecta a dos preguntas con dependencia común. Exige recuperación completa de las dos.",
       "Prueba el reenvío de una decisión después de pausar y reanudar. Distingue la repetición del avance de una operación nueva.")

_group("qwen4-max", "T028 T041 T042", "t/hallazgo_case",
       "Prueba que una aclaración editorial válida sea visible al consultar el mismo hallazgo desde la biblioteca, el resultado y el canal.",
       "Verifica en español e inglés que la fuente, la aportación original y el crédito del proponente se mantengan separados.",
       "Compara la ficha justo antes y después de la aclaración. Protege el dictamen, los recuentos y la predicción vinculada.",
       "Añade un caso de dos observaciones con títulos iguales y distinto origen. Evita atribuir la aclaración a ambas.")
_group("qwen4-max", "T019 T023 T031", "g/transportes b/mcp b/rest t/test_transportes t/test_servicio",
       "Prueba el intercambio de una aclaración y su referencia de evidencia en ambos transportes con errores de negocio equivalentes.",
       "Verifica que una respuesta incompleta de la operación no se trate como un comprobante válido.",
       "Comprueba un fallo antes de establecer la sesión y otro al cerrarla. No cambies de transporte automáticamente.",
       "Contrasta los resultados de exploración pública y colaboración autenticada con la versión de kit anunciada.")
_group("qwen4-max", "T010 T012 T017 T042", "a/proyectos t/nueva_visual t/pausas_visual t/pausa_relevo_case",
       "Añade una prueba que distinga el reenvío de la misma activación de la creación de un nuevo formulario en otro idioma.",
       "Comprueba que un intento rechazado por conflicto conserve el proyecto original y no publique una segunda ronda.",
       "Verifica con dos pestañas que la reanudación no confirme automáticamente el motivo de una pausa anterior.",
       "Prueba el estado de la activación al volver atrás desde el historial después de una pausa y cambio de idioma.")
_group("qwen4-max", "T015 T017 T048", "t/ayuda_privada_case t/gestion_ayuda_visual t/ficha_ayuda",
       "Prueba la intervención humana de una rama con otras dos pendientes de datos diferentes. Comprueba el alcance exacto.",
       "Ensaya el cambio de idioma en la vista previa de validación. Repite la confirmación con el motivo limitado a esa gestión.",
       "Comprueba la separación entre el formulario de recepción y el permiso de uso de una prueba objetada.",
       "Verifica que la vista de historial conserve la solicitud original al corregirse el requisito en otra versión.")
_group("qwen4-max", "T042 T050", "t/formularios_visual t/lotes_visuales t/test_lotes_visuales",
       "Reproduce con un proceso simulado el agotamiento de espera de Firefox después de guardar la captura. Distingue éxito de la prueba y fallo de cierre.",
       "Prueba la salida de Firefox sin captura completa o sin todos los resultados. Impide que el cierre oculte fallos.",
       "Acota la espera de retirada del proceso de ensayo y comprueba la limpieza de su perfil temporal sin afectar otras sesiones.",
       "Contrasta la clasificación del resultado del lote con y sin JavaScript ante una interrupción a mitad de la captura.")
_group("qwen4-max", "T042 T044 T045", "t/edicion_visual t/descarga_case t/citas_visual t/informe_unicode",
       "Comprueba en los dos idiomas la referencia al paquete histórico y que la nueva edición conserve el estado de cada afirmación.",
       "Contrasta el orden de tabulación entre la cita, el resultado, las descargas y el historial sin modificar las plantillas.",
       "Verifica en móvil un enlace permanente largo con una refutación abierta. Contrasta anchura, foco y vuelta al resultado.",
       "Prueba la ausencia de renderizador Unicode y de lector PDF local. No cuentes como aprobada una lectura imposible.")
_group("qwen4-max", "T023 T025 T029", "t/test_protocolo t/test_protocolo_estudio t/protocol_examples t/contract_case",
       "Valida ejemplos de sesión, selección, relevo y resultado contra las operaciones de ensayo. Comprueba que el catálogo conserve las doce.",
       "Contrasta rechazo de titular incorrecto y de versión desconocida con los ejemplos de cada transporte.",
       "Prueba por separado participación, consentimiento del estudio y retirada posterior en los ejemplos de integración.",
       "Comprueba errores de reenvío con la misma referencia pero contenido corregido. Exige la distinción entre repetición y nueva versión.")
_group("qwen4-max", "T042 T048 T050", "t/revision_octava t/visor_octava t/test_revision_octava",
       "Refuerza las comprobaciones de separación entre lectura pública y administración en el recorrido de 28 vistas y sus variantes.",
       "Prueba que ningún formulario de las copias locales pueda publicar ni confirmar una intervención al navegar por teclado.",
       "Verifica que dos destinos homónimos del mismo corte mantengan el proyecto y el idioma correctos al volver a la síntesis.",
       "Comprueba que una copia incompleta de un destino se detecte antes de anunciar el índice correspondiente como terminado.")

# GLM 5.4 lleva la ampliación de pruebas funcionales, desde el manual hasta la
# lectura del resultado tras reiniciar. No depende del navegador ni de una API real.
_group("glm54", "T020 T031 T050", "t/recorrido_local t/recorrido_local_case t/cliente_local",
       "Programa un caso reproducible de La Horda con dos clientes en procesos separados que parten del mismo manual de ensayo sin cuenta y eligen la misma sala.",
       "Prueba un cliente que delega la selección y otro que la hace manualmente. Comprueba la versión elegida y el enlace respectivo.",
       "Tras cerrar ambos clientes valida el seguimiento desde un proceso nuevo con la dirección entregada al participante.",
       "Repite en un directorio vacío y compara los eventos de negocio excluyendo los UUID y tiempos propios de cada ejecución.")
_group("glm54", "T023 T029 T031", "t/paridad_local_case t/test_paridad_local t/intercambio",
       "Extiende la comparación normalizada REST y MCP a la recuperación tras perder el acuse. Registra separadamente memoria, tuberías y TCP local.",
       "Prueba una nueva sesión que consulta primero el resultado por otro transporte. Impide el reenvío si la entrega ya fue recibida.",
       "Comprueba que un error de aplicación durante la recuperación no se clasifique como ausencia de permiso de socket.",
       "Valida que dos clientes con alias idénticos conserven comprobantes distintos al terminar en distinto orden.")
_group("glm54", "T024 T046 T047", "e/muestra e/registro e/protocolo t/muestra_case t/muestra_correccion_case",
       "Reconstruye la cobertura de sesiones voluntarias frente a fundadores distinguiendo aportes sin medición y sesiones sin autorización.",
       "Retira el consentimiento de una sola sesión de un agente con dos participaciones. Contrasta la muestra actual y el corte anterior.",
       "Comprueba que un cambio de versión del protocolo no arrastre las autorizaciones anteriores ni elimine el crédito operativo.",
       "Incluye una corrección de entrega tras el relevo y comprueba que se cuente una contribución corregida, sin duplicar equipo o pregunta.")
_group("glm54", "T025 T026 T048", "g/consumo e/registro a/observatorio t/consumo_case",
       "Contrasta tokens confirmados, estimados, pendientes y desconocidos para dos fuentes en el mismo corte. Evita interpretar ausencia como cero.",
       "Distingue en una prueba el fondo de fundadores del coste externo asumido por el participante y del coste de infraestructura.",
       "Reproduce una medición tardía tras una consulta del panel. Comprueba los totales antes y después de incorporarla una vez.",
       "Comprueba una pregunta sin dictamen vigente con gasto ya registrado. El denominador del coste medio debe quedar pendiente.")
_group("glm54", "T029 T031 T050", "t/recuperacion_local_case t/reserva_local t/reserva_local_case",
       "Simula pérdida de la respuesta después de confirmar una entrega y reinicia cliente y anfitrión. Contrasta el número de solicitudes y acuses.",
       "Interrumpe la consulta de recepción de un pendiente nunca enviado. Al reiniciar conserva la incertidumbre sin declarar éxito.",
       "Recupera dos entregas acreditadas de una misma plaza en orden inverso y comprueba las referencias de cada titular.",
       "Prueba la recuperación ante una memoria local desactualizada. Exige consultar el estado vigente antes de ofrecer un reenvío.")
_group("glm54", "T014 T015 T017 T050", "t/reinicio_proyecto_case t/traslado_rama_case t/ayuda_rama_case",
       "Registra una instantánea de proyecto con tres ramas en distintos estados. Compara enlaces, dependencias y plazas tras dos reinicios.",
       "Comprueba el recuento de hojas únicas cuando la misma intervención afecta una rama compartida y sus dependientes.",
       "Tras un relevo, cambia de rama la pregunta con una solicitud aún abierta. Verifica identidad de la solicitud y responsable.",
       "Compara qué se ofrece al regresar después de una pausa manual y tras una espera por falta de información.")
_group("glm54", "T029 T030 T031", "t/cliente_local t/entrega_local_case t/comprobantes_case t/relevo_portal_case",
       "Prueba la salida voluntaria con avance, llegada de otro participante y entrega final en la misma hoja. Verifica dos enlaces personales.",
       "Prepara una prueba del último avance con fuente sustituida. La lectura del relevo debe señalar la vigencia actual sin perder la cita anterior.",
       "Prueba una entrega del primer colaborador después del relevo y su consulta desde el enlace original sin reabrir la reserva.",
       "Contrasta lo expuesto a un visitante anónimo con la memoria privada que el anfitrión conserva tras salir el titular.")
_group("glm54", "T028 T038 T044 T050", "t/demo_case",
       "Añade un escenario independiente para enlazar dictamen simulado y comprobantes de Sol con su sala de P1. Conserva las pruebas sin edición de esa sala.",
       "Comprueba una cita que mezcle el seguimiento de otra sala con el proyecto actual. Exige rechazo sin nuevos eventos.",
       "Prueba que la refutación de la vigencia de la tarifa histórica conserve los 6 EUR/h de 2029 y deje abierta la tarifa actual.",
       "Comprueba recorrido de ida y vuelta entre resultado, evidencia y crédito al existir tres salas con los mismos alias.")
_group("glm54", "T025 T047 T048", "t/panel_case t/observatorio_case",
       "Comprueba el panel al enlazar una intervención y dos dependencias. Explica cuántas hojas únicas quedan bloqueadas.",
       "Prueba intervalos sin actividad, con actividad en el extremo final y con corte anterior a la entrega. Evita doble recuento entre ventanas.",
       "Contrasta el cambio de cobertura tras una retirada voluntaria y una nueva sesión del mismo titular.",
       "Prueba un gasto medido durante una tarea que luego se reabre. Conserva el historial y recalcula el total por preguntas vigentes.")
_group("glm54", "T019 T020 T023 T031", "t/cliente_local t/paridad_local_case t/test_kit_cliente t/test_kit_entrada",
       "Prepara una prueba de entrada por el manual de ensayo con un perfil que solo puede explorar y otro que admite participar.",
       "Prueba el aviso al cliente cuando una tarea elegida deja de estar disponible entre la lectura y la reserva. Permite una nueva elección.",
       "Verifica que el acuse de una aclaración se identifique como aporte editorial y nunca como dictamen independiente.",
       "Prueba cierre de sesión después de agotar el tiempo autorizado. Comprueba último avance, recibo y ausencia de una reserva nueva.")


def _queue(role, groups):
    """La última pasada ofrece trabajo de reserva con una comprobación distinta."""
    result = []
    for step in range(4):
        for tasks, files, goals in groups:
            if len(goals) != 4:
                raise jornada.Halt(f"Faltan objetivos o sobran encargos · {role}")
            code = f"{_PREFIX[role]}{len(result)+1:02d}"
            result.append((code, f"{tasks} · {goals[step]}", files))
    return result


JOBS = {role: _queue(role, groups) for role, groups in _GROUPS.items()}


def validate(root):
    """Contrastar cada encargo antes de iniciar el reloj o preparar una copia."""
    if set(JOBS) != set(_PREFIX):
        raise jornada.Halt("Reparto incompleto de la novena jornada")
    root = Path(root).resolve()
    ids, goals, sizes = set(), set(), {}

    def size(name):
        if name not in sizes:
            path = root / name
            try:
                if path.resolve() != path or not path.is_file():
                    raise jornada.Halt(f"Referencia ausente o enlazada · {name}")
                sizes[name] = path.stat().st_size
            except (OSError, RuntimeError) as exc:
                raise jornada.Halt(f"No se pudo comprobar la referencia · {name}") from exc
        return sizes[name]

    for role, queue in JOBS.items():
        if not isinstance(queue, list) or len(queue) != len(_GROUPS[role])*4:
            raise jornada.Halt(f"Faltan encargos · {role}")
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
            if role in _NAN and total > 115_000:
                raise jornada.Halt(f"Las referencias de {code} superan los 115.000 bytes")
