"""La Horda · Ampliación de DeepSeek Datos para la décima jornada.

Las pasadas alternan conjuntos de archivos independientes. Cada meta
puede trabajarse sin recibir los cambios propuestos en las anteriores.
"""

_DIR = {'i': 'servidor/investigacion', 'g': 'servidor/agentes', 'a': 'servidor/administracion',
        'b': 'servidor/integridad', 'c': 'servidor/conocimiento', 'k': 'kit/nucleo', 't': 'pruebas'}
_GROUPS = []


def _group(tasks, files, *goals):
    refs = tuple(f"{_DIR[folder]}/{name}.py"
                 for folder, name in (path.split("/") for path in files.split()))
    _GROUPS.append((tasks, refs, goals))


_group("T001 T012 T026 T029", "g/planificacion g/turno_local a/ronda_local t/planificacion_case",
       "En planificacion.resume_pending prueba un lote de tamaño uno entre dos proyectos con "
       "planning.enable. Mantén uno bloqueado por falta de insumos y verifica que el cursor alcance el "
       "siguiente. Al recomenzar desde cero debe publicarse una sola oferta por ronda habilitada. Corrige "
       "cualquier omisión reproducible.",
       "Interrumpe deposit entre _store_proposal y el guardado de planning.receipt en el flujo real de "
       "planificacion_case. Tras revertir la transacción, el reintento del mismo original debe dejar una "
       "propuesta, un acuse y la misma reserva vinculada. Comprueba el recuento antes y después.",
       "Prueba la repetición de enable con la misma estimación y después con minutos, tokens o margen "
       "distintos. Tras reabrir la conexión exige un solo permiso y una sola publicación y que assignment "
       "conserve la estimación aceptada. Corrige escrituras parciales ante conflicto.",
       "Verifica la reanudación de un barrido cuando una de las rondas se cierra entre la consulta de "
       "candidatas y prepare. El resto del lote debe avanzar. Contrasta que los originales y acuses "
       "existentes sigan vinculados a su versión y que la cerrada no se publique.",
       "Usa dos propuestas del mismo perfil en la raíz y en una hija con el mismo request_id. Comprueba con "
       "receipt y el kit la recuperación por versión y reserva, el rechazo del original cruzado y la "
       "estabilidad de las secuencias tras reiniciar. Conserva los datos privados.",
)

_group("T001 T007 T014", "i/history i/models t/history_case t/test_history",
       "Prueba record_version dentro de una transacción que falla después de escribir V2. Reabre la "
       "conexión, verifica V1 intacta y registra de nuevo V2 con el mismo evento. En ambos motores conserva "
       "fecha, regla, motivo y ejecución del reintento aceptado.",
       "Extiende exercise con dos preguntas de distintos proyectos y ediciones intercaladas. Repite una "
       "versión anterior por event_id variando por separado proyecto, pregunta, autor, regla y run_id. "
       "Asegura que cada conflicto preserve el historial y los reintentos exactos originales.",
       "Comprueba que movement_records devuelva una proyección estable al repetir un corte tras nuevas "
       "ediciones. Usa pasos públicos desordenados y repetidos y contrasta su secuencia con el historial de "
       "cada proyecto, incluida una fusión posterior. Corrige duplicados o filtrado inconsistente.",
       "En history_case cubre la proyección de round.comment, tree.decision, trial.result y help con datos "
       "opcionales ausentes. Verifica que cada columna específica corresponda al tipo correcto, que el "
       "corte excluya eventos posteriores y que SQLite y PostgreSQL conserven los valores.",
       "Prueba en record_version dos escrituras que compiten por el mismo número de versión con distintos "
       "event_id en conexiones aisladas de PostgreSQL. Usa sincronización acotada y comprueba un único "
       "original, la recuperación por su identificador y la continuidad de la versión siguiente.",
)

_group("T003 T019 T029", "k/envios t/test_envios",
       "En Outbox intercala tres entregas de una sesión, una preparada, otra transmitida sin respuesta y "
       "otra con recibo sin acuse. Reabre el archivo tras cada transición y contrasta pending, "
       "awaiting_outcome, awaiting_ack y local_receipt. Corrige cualquier mezcla de fases o pérdida de "
       "registros.",
       "Prueba una actualización de una bandeja antigua con varios originales y un comprobante incoherente "
       "al final. La reversión debe preservar las columnas y el contenido de todas las filas. Tras corregir "
       "solo el dato ficticio comprueba la migración repetible y la lectura de las demás.",
       "Interrumpe Outbox.deliver justo después del retorno válido del transporte y antes de confirmar "
       "_save. Desde otra instancia exige que la primera operación sea get_outcome y que se conserve el "
       "original aunque falle esa consulta. Verifica que una recuperación válida evite una segunda "
       "transmisión.",
       "Ejercita dos procesos que intentan acknowledge sobre el mismo comprobante. Sin esperas indefinidas, "
       "comprueba que el estado local converja a un único acuse, que las consultas sean solo de lectura y "
       "que el segundo proceso no altere otras entregas en espera.",
       "Prueba OutcomeQuery.find con varias bandejas y dos intentos que cumplen el mismo alcance, uno con "
       "recibo y otro sin él. Verifica la selección explícita con include_saved y el tratamiento de la "
       "ambigüedad al invertir el orden. Una consulta ambigua debe mantener todos los originales.",
)

_group("T001 T002 T007", "c/evidence c/models t/evidence_case t/test_evidence",
       "Provoca una reversión exterior tras save_evidence y antes de confirmar la edición. Reabre la base, "
       "distingue bytes reutilizables de evidencias registradas y demuestra que el reintento exacto vincula "
       "una sola fila al evento sin duplicar archivos.",
       "Conserva dos artefactos de eventos distintos con bytes idénticos. Tras reiniciar los lectores, "
       "comprueba que comparten almacenamiento físico y retienen referencias independientes. Una nueva "
       "versión de uno debe preservar los bytes del otro y de ambos originales.",
       "Simula un fallo de escritura o sincronización dentro de _publish antes de enlazar el archivo. Tras "
       "la excepción exige ausencia de fila confirmada y lectura intacta de la versión previa. Reintenta la "
       "misma versión con el publicador real y verifica tamaño y contenido.",
       "En evidence_case prueba la pérdida de un archivo físico compartido por varias filas ya confirmadas. "
       "Verifica que read_evidence y los reintentos detecten la falta sin recrear silenciosamente el "
       "original. Restaura los bytes ficticios y comprueba ambas versiones.",
       "Prueba una evidencia vacía y otra con datos binarios de varias páginas, incluidos bytes nulos. "
       "Tras cerrar la conexión verifica longitud y bytes completos. Una diferencia en el último byte "
       "debe detectarse sin alterar los registros de las demás evidencias.",
)

_group("T001 T002 T003", "t/relevo t/test_relevo",
       "Amplía verify_readings para detectar que un lector haya cambiado de proyecto o pregunta pese a "
       "conservar el identificador de tarea. Cubre los cuatro registros de web y tareas en test_relevo, "
       "mantén compatible la simulación y conserva despliegue_verificado en falso.",
       "En rehearse comprueba una segunda lectura fría de ambos procesos después de completar la tarea. "
       "Exige coincidencia de comprobante, contenido, resultado, número de resultados y tokens frente al "
       "registro original. Mantén la verificación previa al procesamiento.",
       "En el recorrido de relevo añade una lectura independiente de la segunda versión de la fuente "
       "después de reiniciar web y tareas. Prueba que sus bytes y evento difieren y que inspeccionar la "
       "entrega aún conduce a la primera versión. No cambies el formato público del informe.",
       "Interrumpe una operación de lectura de la evidencia en un proceso nuevo tras crear la entrega. "
       "Restablece la lectura y contrasta que el trabajador pueda continuar con el comprobante y la tarea "
       "originales. Mantén el fallo confinado al ensayo local y evita esperas por tiempo.",
       "Verifica con step el reenvío desde web mientras el trabajador solo ha inspeccionado la tarea. Usa "
       "una segunda lectura del trabajador antes de finalizar. El comprobante, el total de tokens y el "
       "resultado pendiente deben permanecer idénticos sin crear una nueva tarea.",
)

_group("T001 T007 T011", "a/fuentes a/models t/source_case",
       "En source_case interrumpe receive_source al guardar SourceAuthor tras crear PublicSource. Verifica "
       "la reversión de ambas filas y el alta exacta tras reabrir la conexión. Repetir la recepción debe "
       "conservar el mismo aporte y la autoría inicial.",
       "Prueba el reenvío de una fuente publicada con título, emisor y contexto multilínea. Comprueba "
       "equivalencia de saltos CRLF y LF, conflicto al cambiar un metadato y conservación del texto "
       "original en el historial. Usa _check_retry sin modificar la presentación.",
       "En record_follow_up comprueba dos revisiones editoriales preparadas sobre el mismo contexto y "
       "enviadas en orden inverso. Solo la que conserve la revisión vigente puede avanzar. Contrasta el "
       "historial y el contexto recalculado tras cerrar la conexión.",
       "Cubre en complete_source el corte tras confirmar una aclaración documental y antes de contestar al "
       "autor. Al repetir con la misma clave conserva una respuesta y un único avance de la solicitud. "
       "Cambiar el enlace de esa respuesta debe dejar intacto el historial original.",
       "Verifica que source_tracking con una proyección recién reconstruida y con lectura individual "
       "coincida tras intercalar dos fuentes del mismo evento. Incluye un aviso editorial y una respuesta "
       "posterior en fuentes diferentes. Repite la consulta sin escribir ni duplicar avisos.",
)

_group("T001 T011 T015 T027", "i/asignacion_aportes t/asignacion_aportes_case",
       "Prueba assign con dos candidatos válidos en orden inverso y con el mismo instante. Tras reabrir la "
       "conexión debe mantenerse un único titular con la fecha original. Contrasta selections y "
       "occupied_reviews antes de vencer y en el instante exacto del vencimiento.",
       "Interrumpe la selección al anexar validation.selection después de registrar una fuente. Verifica "
       "que la respuesta confirmada siga en pending_tasks, que no aparezca una plaza vacía ficticia y que "
       "un segundo intento pueda adjudicarla una sola vez.",
       "Prueba el cruce de una aclaración y una adjudicación sobre la versión anterior. Intercala las "
       "operaciones con los auxiliares de asignacion_aportes_case. Vuelve a consultar los cortes de ambas "
       "versiones y comprueba que ninguna plaza vieja cubra la respuesta corregida.",
       "En record_calculation simula un corte y el reintento con la misma reserva. Comprueba que "
       "calculation_for y checked_calculation recuperen un solo valor, unidad y versión. Una segunda cifra "
       "incompatible debe rechazarse sin reescribir el cálculo.",
       "Cubre una serie de asignaciones fallidas con el mismo conjunto de motivos de exclusión en orden "
       "distinto. Evita duplicar eventos idénticos y conserva el diagnóstico anterior al admitir después un "
       "candidato apto. Contrasta selecciones históricas y pendientes actuales.",
)

_group("T007 T011 T015", "i/validacion_aportes t/validacion_aportes_case",
       "Prueba clarified_answers con dos aclaraciones sucesivas de una cotización, cada una sobre su "
       "respuesta vigente. Verifica que reconstruir las tres versiones en orden inverso conserve sus "
       "importes y unidades y que ninguna operación modifique los diccionarios de entrada.",
       "En validacion_aportes_case comprueba el reintento de una aclaración numérica con notación "
       "equivalente y una variación real del valor tras reconectar. Usa same_clarification y contrasta la "
       "grafía persistida, la respuesta vigente y el número de revisiones.",
       "Cubre la reconstrucción de review_stage y next_stage desde prefijos del historial de opiniones con "
       "desacuerdo, respuesta y nuevo contraste. Verifica que repetir la lectura de un corte antiguo "
       "mantenga la discrepancia original aunque existan dictámenes posteriores.",
       "En checked_contrast prueba dos entregas privadas con citas semejantes pero cifras distintas. "
       "Conserva la unidad y comprueba que permutar extractos de la misma entrega preserve la lectura. "
       "Una cita que solo se encuentre en la otra entrega debe rechazarse.",
       "Prueba con una solicitud de campos condicionados que los reintentos de la aclaración respeten la "
       "unidad vigente aunque las claves lleguen en distinto orden. Contrasta la validación inicial con la "
       "reconstrucción desde datos guardados y descarta campos inaplicables de la unidad previa.",
)

_group("T001 T007 T018", "a/moderacion t/moderation_case",
       "En moderation_case reconstruye channel_restricted para cada corte de un expediente con medida, "
       "apelación, modificación y levantamiento. Repite las lecturas tras reconectar y verifica que ninguna "
       "decisión posterior cambie el estado de los cortes anteriores.",
       "Cubre dos revisiones de la misma medida con expected_sequence idéntica. La primera fija la nueva "
       "fecha y la segunda debe detectar el cambio sin escribir otro evento. Comprueba el vínculo de la "
       "modificación con la medida original y la continuidad del historial.",
       "Prueba la persistencia de dos expedientes sobre la misma persona en preguntas distintas. Intercala "
       "apelaciones y decisiones y verifica tras reabrir la conexión que la revocación en una no altere el "
       "alcance de la otra ni los cortes históricos.",
       "Interrumpe la transacción que registra la decisión de una apelación. Relee el expediente y verifica "
       "que siga apelado y conserve la medida. Repite la decisión y comprueba un único desenlace encadenado "
       "a la apelación correcta.",
       "Cubre la relectura de una medida modificada varias veces antes de su apelación. Verifica que "
       "_appeal y decide mantengan la referencia a la medida original y que un reenvío tardío de la primera "
       "revisión no cambie el último estado.",
)

_group("T007 T028 T037", "i/objeciones t/objeciones_case",
       "En objeciones_case registra una respuesta, rectifícala enlazando previous y reenvía la primera "
       "solicitud exacta tras reconectar. Comprueba que _record devuelva la primera secuencia y que "
       "apply_answers conserve como vigente la rectificación sin duplicar el historial.",
       "Prueba dos respuestas simultáneas preparadas con la misma secuencia previa, mediante un orden de "
       "guardado controlado. El segundo cambio debe detectar que la objeción avanzó. Verifica que aún pueda "
       "registrarse sobre la nueva base y que el corte anterior siga reproducible.",
       "En apply_answers intercala una fila incompleta, una corrección que apunta a ella y otra basada en "
       "la última respuesta válida. Reconstruye los tres cortes y comprueba que la cadena defectuosa no "
       "desplace la respuesta válida ni afecte una segunda objeción.",
       "Comprueba la idempotencia de record_synthesis al recibir las propuestas integradas en distinto "
       "orden de claves. Al cambiar de verdad un elemento, el mismo request_id debe entrar en conflicto. "
       "Conserva disensos, referencias y secuencia del original.",
       "Prueba la evolución de annotate_round tras una síntesis con evidencia, un fundamento nuevo y una "
       "revisión posterior. El corte inicial debe conservar su fundamento y el actual debe distinguir lo "
       "aún pendiente. Comprueba que releer los tres cortes no escriba eventos.",
)

_group("T007 T028 T037", "b/desacuerdo t/test_desacuerdo t/desacuerdo_case",
       "En test_desacuerdo contrasta proyectar(eventos, hasta=n) con la proyección de los eventos visibles "
       "por from_channel a distintos cortes. Intercala mensajes ordinarios con saltos de secuencia y "
       "conserva el momento de cambio de bloqueo y la lista de evidencias.",
       "Prueba dos hipótesis que comparten texto de argumento y fuente pero difieren en versión o supuesto. "
       "Intercala revisiones y posturas. Verifica que los exámenes y pruebas requeridas se mantengan "
       "independientes al reconstruir el historial desde una copia serializada.",
       "Comprueba que editar en memoria una cita, un historial o una lista de pruebas devuelta por "
       "proyectar no altere los eventos de entrada ni la reconstrucción del corte siguiente. Verifica la "
       "separación entre dos resultados calculados sobre los mismos eventos.",
       "Cubre tres observaciones sucesivas del mismo argumento con fuentes parcialmente repetidas y un "
       "examen intermedio. Conserva autoría y secuencia de cada cita y registra como decisivo únicamente el "
       "cambio que aporte prueba nueva. Repite la consulta histórica antes del último cambio.",
       "Comprueba en desacuerdo_case el recorrido de una prueba pendiente resuelta por una fuente "
       "posterior. Reabre la conexión después de publicarla y compara el canal de cada corte con la "
       "proyección de desacuerdo, conservando el examen inconcluso original y los motivos aún abiertos.",
)

_group("T001 T007 T036", "b/replica t/replica_case",
       "Interrumpe la transacción de calculate al guardar el primer cálculo. Comprueba que receipt siga "
       "vacío y contrast permanezca bloqueado. Repite con la misma reserva activa y verifica una sola "
       "secuencia de cálculo, sin publicar las cifras antes del contraste.",
       "En replica_case alterna dos reservas vigentes de la misma versión y sus comprobantes. Reabre la "
       "conexión y comprueba que cada receipt lleve el cálculo y los insumos de su propio inicio. Intentar "
       "contrastar con una muestra cruzada no debe registrar una revelación.",
       "Tras el primer contrast incorpora una nueva intervención al debate. Vuelve a consultar el contraste "
       "con la misma reserva y verifica que use el corte de la revelación original para canal y debate, sin "
       "crear eventos ni incorporar el comentario nuevo.",
       "Prueba las fronteras temporales de start, calculate, receipt y contrast usando el reloj ficticio y "
       "una reserva vigente. Un instante previo al de la fase registrada debe fallar sin modificar el "
       "expediente. Repetir en el mismo instante debe recuperar la misma secuencia.",
       "Fuerza una reversión al registrar replication.reveal con el cálculo ya confirmado. Tras reconectar, "
       "el comprobante debe seguir disponible y el contraste repetido debe crear una única revelación "
       "vinculada al cálculo original. Mantén intactos los demás revisores.",
)

_group("T001 T007 T039", "b/dictamen b/cierre t/cierre_case t/test_cierre",
       "En cierre_case cubre dos revisiones de una propuesta de cierre que parten de la misma secuencia "
       "previous. Comprueba que solo avance la primera y que repetirla literalmente sea idempotente. "
       "Contrasta state al corte anterior y actual tras reabrir la conexión.",
       "Prueba un corte al guardar closure.verdict después de una propuesta admisible. Reabre y comprueba "
       "la vigencia de la propuesta y la ausencia de firma parcial. Repite el dictamen, verifica su "
       "secuencia y rechaza un cambio de fundamento sin reescribir el original.",
       "Comprueba que un aporte posterior que cambie _context entre la lectura de la base y verdict impida "
       "cerrar usando la base antigua. Verifica que el dictamen fallido deje intactas la síntesis y su "
       "lectura histórica. Mantén explícitas las causas de la revisión pendiente.",
       "Prueba la repetición de withdraw con el mismo motivo y con otro motivo después de confirmar otra "
       "propuesta. Debe conservarse la retirada del recálculo inicial, la edición citada y el estado de la "
       "nueva propuesta. Contrasta los tres cortes con state.",
       "Verifica que recomponer state sobre un corte antiguo tras una corrección posterior no arrastre el "
       "contexto nuevo. Compara propuesta, evidencia, disensos y secuencia de firma en consultas "
       "intercaladas con el estado actual. Usa el recorrido de cierre_case y evita escrituras en la "
       "consulta.",
)

_group("T001 T007 T040", "b/correccion t/correccion_case",
       "En correccion_case interrumpe relist después de publicar la primera tarea y antes de completar la "
       "segunda. Reabre la conexión, exige reversión de ambas y reintenta la decisión. Verifica que P30 y "
       "P31 se publiquen juntas una sola vez.",
       "Prueba dos avisos sucesivos sobre una edición, uno ya examinado y otro pendiente. Comprueba con "
       "read en cortes alternados que el dictamen anterior no se aplique al segundo aviso y que la edición "
       "original sea idéntica en todas las lecturas.",
       "En review conserva el instante del primer examen al repetir la operación exacta con reloj "
       "posterior. Un cambio de fundamento para el mismo aviso debe dejar el examen intacto. Reabre la "
       "conexión y compara historial, actor y resultados por parte.",
       "Cubre en comparison_event dos rutas de uso que llegan al mismo evento y una variante que mezcla "
       "versiones o proyectos. En el caso incoherente verifica que relist se detenga sin publicar tareas "
       "parciales y que se conserve la lectura de la edición.",
       "En question reenvía tras reconectar la primera cotización ya examinada y conservada, mientras una "
       "segunda sigue pendiente de revisión. Comprueba que se recupera el aviso original sin desplazar la "
       "revisión pendiente. Cambiar el motivo del reintento debe dejar ambos avisos intactos.",
)

_group("T002 T007 T034", "b/recepcion t/test_recepcion",
       "Prueba en checked_inputs dos referencias externas con el mismo contenido esperado pero distinta "
       "historia de disponibilidad. Intercala las observaciones, repítelas en orden inverso y verifica que "
       "cada archivo conserve su último intento y su última coincidencia propios.",
       "Cubre en _history dos observaciones del mismo instante expresado con las precisiones admitidas. Las "
       "idénticas deben ser idempotentes y las contradictorias deben impedir un informe ambiguo. Contrasta "
       "el caso de dos tiempos separados por un microsegundo.",
       "Combina en una recepción una referencia externa sin lectura reciente, un archivo local recuperable "
       "y una omisión voluntaria. Repite checked_inputs al recuperar solo el archivo local. Verifica que el "
       "conjunto de bytes válidos y las acciones pendientes cambien únicamente para ese elemento.",
       "Prueba que una versión corregida del manifiesto no reutilice automáticamente el historial de "
       "observaciones de su predecesora aunque una referencia y sus bytes sean idénticos. Verifica la nueva "
       "inspección con observaciones propias y la estabilidad de la lectura histórica.",
       "En test_recepcion contrasta una referencia externa de cero bytes, una inaccesible y una disponible "
       "con datos incompatibles. Comprueba en inspecciones consecutivas que solo los bytes verificados "
       "lleguen al consumidor, conservando las fechas y solicitudes pendientes de cada fila.",
)

_group("T002 T019 T032", "k/paquetes t/test_paquetes",
       "En test_paquetes verifica la estabilidad de prepare y release al reconstruir el mismo lote con "
       "artefactos en orden inverso, incluyendo archivos con bytes iguales, referencias externas y "
       "omisiones. Contrasta manifiesto, identificadores y contenido del sobre sin depender del orden de "
       "entrada.",
       "Conserva una Preview confirmada y modifica después el documento y los artefactos que le dieron "
       "origen. Comprueba que release y source_reference sigan devolviendo la versión confirmada y que la "
       "nueva preparación refleje los cambios sin mutar la anterior.",
       "Prueba en release una vista reconstruida con archivos omitidos, repetidos o reasignados a otra "
       "entrada de igual tamaño. Rechaza cada inconsistencia antes de emitir el paquete y verifica el "
       "reintento con la copia original intacta.",
       "Prepara un paquete con una entrada ausente corregida en una segunda edición. Contrasta que las "
       "demás entradas conserven referencias y versiones, que cambie la información del manifiesto y que la "
       "primera edición siga siendo reproducible con sus omisiones originales.",
       "Prueba en prepare colisiones de identificador entre un artefacto disponible y uno omitido de "
       "distinta versión en ambos órdenes. El rechazo debe mantener intactos el documento y los objetos "
       "originales y permitir producir luego un paquete válido con una sola versión.",
)

_group("T001 T029 T031", "t/dos_clientes t/test_dos_clientes",
       "En test_dos_clientes comprueba que la consulta de seguimiento del primer participante funciona "
       "antes de llegar el segundo. Repite desde ambas terminales al finalizar y contrasta entrega, "
       "pregunta y acceso. Las consultas deben dejar intactos el proyecto y los perfiles de los dos "
       "clientes.",
       "Prueba un intento de participación cuando el directorio de la sala está ocupado por otra operación, "
       "mediante el bloqueo real de dos_clientes.run. Comprueba el rechazo acotado sin crear archivos ni "
       "alterar la base y que al liberar el bloqueo se pueda participar una vez.",
       "En el intervalo entre la salida de Claude y la entrada de Pi repite ver por ambos transportes en "
       "procesos separados. Contrasta las ofertas del mismo proyecto y el inventario anterior al segundo "
       "ingreso. La exploración debe preservar la referencia necesaria para el relevo.",
       "Prueba la consulta simultánea de dos seguimientos ya confirmados desde clientes distintos con alias "
       "iguales. Contrasta los contadores por ruta y sus registros SQLite antes y después. Comprueba que "
       "volver a consultar en orden inverso no registre consumo ni vínculos nuevos.",
       "Cubre dos intentos concurrentes de iniciar el primer turno desde la terminal preparada. Usa un "
       "límite de tiempo y admite los rechazos por bloqueo o turno previo. Tras salir ambos procesos "
       "comprueba una sola participación y que el relevo posterior recupere su seguimiento.",
)

_group("T001 T014 T027", "t/mercado_case",
       "En mercado_case extiende check_trial_sweep con una reversión del lote antes de confirmar la última "
       "oferta. Repite el barrido desde el mismo corte y comprueba que se publiquen todas las hojas "
       "elegibles una sola vez sin arrastrar ofertas de ramas bloqueadas.",
       "En check_leaf_revision compara el listado en tres cortes al intercalar una reserva con la "
       "publicación de una versión corregida. Reabre la conexión y verifica que el estado histórico de la "
       "primera publicación coincida con el original aunque la vigente haya dejado de ofrecerla.",
       "En check_pause_sweep añade un segundo ciclo pausa y reanudación sin cambiar las estimaciones. "
       "Contrasta por identificador qué ofertas continúan vigentes, cuáles siguen retiradas y cuántas veces "
       "se publicaron. Comprueba que consultar las fechas previas no renueve reservas.",
       "En check_new_dependency conserva el corte anterior a una dependencia nueva y vuelve a consultarlo "
       "después de renovar una reserva independiente. Comprueba que solo cambien las convocatorias "
       "dependientes y que la reserva vigente de la rama ajena conserve responsable y plazo.",
       "En check_renewal_deadline contrasta un reintento de renovación tras cerrar la conexión justo antes "
       "y en el límite del plazo concedido. Usa el reloj de ensayo y verifica que ningún reenvío prolongue "
       "dos veces la plaza ni produzca dos renovaciones del mismo avance.",
)

_group("T001 T017 T029", "t/pausa_relevo_case",
       "En pausa_relevo_case comprueba dos consultas del titular sobre el mismo acuse durante la pausa y "
       "otra tras reabrir la conexión. Conserva el estado de la entrega y distingue los eventos legítimos "
       "de entrada de cualquier oferta, trabajo o renovación nueva.",
       "En check_pending_response intercala un reinicio del lector entre la recepción de la respuesta "
       "privada y la reanudación. Contrasta el identificador de la respuesta y las ramas bloqueadas antes y "
       "después. El reinicio no debe convertir una respuesta sin revisar en un permiso de uso.",
       "En pausa_relevo_case comprueba la reproducción histórica de los dos ciclos de pausa de exercise. "
       "Tras reconectar vuelve a consultar los cortes en orden inverso y compara las referencias de "
       "reanudación, las ofertas de trial_leaves y el número de participantes de cada intervención.",
       "En check_deadline agrega un fallo transaccional controlado durante la renovación de una plaza con "
       "avance guardado. Recupera la sesión de prueba y compara el avance, el vencimiento y el número de "
       "renovaciones antes de repetir con éxito. No uses esperas reales.",
       "En exercise interrumpe la transacción de verify de H04 justo después de la revisión. Reabre la "
       "conexión y comprueba que P3 siga bloqueada y la entrega aún exista. Repite la aceptación y "
       "verifica un único help.review sin modificar las reservas de P2.",
)

_group("T001 T003 T029", "t/pendientes_case t/test_pendientes",
       "En pendientes_case alterna consultas de los tres intentos originales por REST y MCP, abriendo una "
       "nueva conexión entre ellas. Contrasta awaiting tras cada resultado. Un intento que sigue pendiente "
       "debe conservarse aunque otro consiga su recibo y su acuse.",
       "Comprueba en recover que una consulta del titular con un fallo transitorio de lectura no deje un "
       "acuse parcial. Vuelve a consultar desde otro transporte con la conexión restablecida y verifica el "
       "comprobante, los vínculos originales y la ausencia de reenvíos.",
       "Contrasta las transiciones del almacén en memoria de test_pendientes con las comprobaciones "
       "persistentes de pendientes_case para dos identificadores distintos de la misma sesión. Acusar uno "
       "debe conservar exactamente el estado del otro tras repetir el registro.",
       "Interrumpe en recover la transacción que guarda el acuse después de que el cliente ya tenga el "
       "comprobante. Reabre la conexión y reintenta solo el acuse. Comprueba que se conserve el original "
       "local y que el servidor cambie una sola fila.",
       "En check_active_bindings comprueba la conservación del inventario completo ante un intento de "
       "reversión rechazado con vínculos de diferente estado. Tras reconectar contrasta identificador, "
       "recibo opcional y marca de acuse de todos los intentos y su consulta individual.",
)

_group("T001 T003 T029 T031", "t/recuperacion_local_case t/entrega_local_case",
       "En recuperacion_local_case interrumpe dos veces seguidas la recepción del acuse ya guardado por el "
       "anfitrión. Usa procesos nuevos y alterna el transporte. Tras confirmar, contrasta inspect_attempt, "
       "el número de consultas y la conservación de la segunda hoja pendiente.",
       "En entrega_local_case guarda las dos referencias de seguimiento y relee primero la más antigua "
       "cuando ambas hojas tengan entrega. Contrasta cada respuesta con el comprobante y la ejecución "
       "persistidos en su propio evento. La lectura debe conservar la huella de la base.",
       "En recuperacion_local_case contrasta el corte existente tras el informe de uso con otro antes de "
       "registrarlo. Ambos deben permitir recuperar el comprobante en otro proceso. Solo el primero "
       "debe reflejar medición confirmada. Coteja ejecución, entrega y cobertura tras el acuse.",
       "En entrega_local_case conserva una instantánea de la primera entrega y su recibo local antes de "
       "iniciar la segunda por el otro transporte. Reabre el proyecto y verifica que ambas fuentes de datos "
       "del primer turno se mantengan idénticas y los identificadores de ejecución sigan separados.",
       "En recuperacion_local_case interrumpe la propia consulta get_outcome tras recibir una respuesta "
       "válida y antes de devolverla al cliente. Debe conservarse la bandeja sin acuse. Reanuda desde "
       "otro proceso y contrasta los estados de ambas hojas sin repetir submit_delivery.",
)

_group("T001 T027 T029 T031", "t/reserva_local_case t/recorrido_local_case",
       "En reserva_local_case contrasta los enlaces guardados antes de abrir el segundo turno y al cerrar "
       "el kit. Intercala una lectura del seguimiento de la primera hoja. Verifica que la segunda operación "
       "agregue solo su enlace y conserve el contenido y la fecha del archivo anterior.",
       "En recorrido_local_case extiende check_interrupt con un segundo intento interrumpido antes de "
       "publicar la base. Comprueba que cada salida limpie únicamente sus temporales y que el arranque "
       "siguiente produzca un único proyecto con las dos ofertas previstas.",
       "En check_shared ejecuta dos lectores simultáneos de la base publicada con elecciones diferentes. "
       "Comprueba que cada proceso informe su propia hoja, las mismas ofertas y la misma versión del "
       "proyecto. Contrasta la huella en disco antes y después.",
       "En check_changes verifica que una selección tomada antes de pedir ayuda siga siendo válida para la "
       "hoja hermana disponible y que la retirada solo afecte a la destinataria. Relee la oferta tras "
       "reconectar y comprueba que la mera selección no deje reservas ni entradas de sesión.",
       "En reserva_local_case prueba dos lecturas en procesos nuevos del seguimiento tras una reserva "
       "liberada sin entrega pública. Verifica el vínculo entre channel.join, avance, liberación y cierre "
       "de la misma hoja. La consulta no debe recrear el perfil ni añadir eventos.",
)

_group("T001 T002 T003 T005", "t/restauracion t/test_restauracion",
       "En test_restauracion verifica que inventory rechace cada copia SQLite con diario, WAL o escritura "
       "auxiliar pendiente. Tras retirar únicamente el archivo simulado comprueba que restore pueda "
       "reutilizar el mismo destino y que el inventario original se conserve.",
       "Ensaya dos restauraciones independientes de la misma copia en destinos privados distintos. Completa "
       "una tarea en uno de ellos y contrasta el inventario del segundo y el de la copia para demostrar que "
       "los archivos y comprobantes permanecen independientes.",
       "En linked_inventory prueba dos referencias de versiones distintas al mismo archivo físico. Conserva "
       "ambas relaciones evidencia y evento. Una discordancia de tamaño en cualquier referencia debe "
       "impedir validar el almacén aunque los bytes coincidan con la otra.",
       "Interrumpe la publicación de la copia entre la última comprobación del inventario y el cambio de "
       "nombre. Verifica la limpieza del directorio provisional y la integridad del origen. Reintenta la "
       "restauración al mismo destino y comprueba que la tarea pendiente sea recuperable.",
       "En rehearse_mixed provoca una reversión tras tomar la tarea pendiente en el destino restaurado. "
       "Cierra la conexión y comprueba que el inventario de tareas vuelve al estado previo. Completa solo "
       "la pendiente y verifica los campos íntegros de la tarea ya finalizada.",
)

_group("T001 T003 T005 T029", "t/test_restauracion_postgres",
       "Amplía test_pending_and_confirmed_survive_restore con una segunda restauración en frío una vez "
       "confirmado el acuse de D2 pero antes de procesarla. Comprueba con rows que el acuse y el resultado "
       "pendiente sigan separados y que D1 conserve todas sus fechas.",
       "En PostgresRecoveryTests comprueba el orden inverso de transición con la muestra mixta. Completa D2 "
       "antes del acuse, restaura en frío y verifica que el resultado sobreviva y el acuse siga pendiente. "
       "Registrar el acuse después debe dejar las tareas intactas.",
       "En el PostgreSQL monousuario simula una transacción revertida al tomar una tarea en el destino "
       "restaurado. Compara las filas con el inventario previo y luego usa complete. Comprueba que la copia "
       "cerrada conserve sus archivos y que la única tarea pendiente se procese.",
       "Prueba una copia en frío con dos versiones de evidencia para el mismo artefacto enlazadas a eventos "
       "distintos. Contrasta el inventario tras retirar el origen y verifica que la falta de la versión que "
       "no usa la primera entrega también invalide la copia.",
       "En test_restauracion_postgres restaura una muestra mixta en un segundo directorio y ejecuta dos "
       "veces complete sobre la misma tarea. Comprueba la identidad de las filas de ambas lecturas, "
       "incluidas las marcas de tiempo y la reserva. La otra tarea y los acuses deben conservarse.",
)

_group("T001 T002 T003 T007", "t/test_storage_postgres",
       "En test_storage_single_user prueba una transacción que inserte entrega y tarea y se revierta antes "
       "de confirmar. Al reabrir el motor monousuario verifica ausencia de ambas, conserva la evidencia y "
       "repite con los mismos identificadores. Comprueba los enlaces mediante la consulta final.",
       "Amplía test_delivery_binding_single_user para revertir una actualización de acuse con dos entregas "
       "ya vinculadas. Al reabrir PostgreSQL contrasta ambas filas completas y después confirma solo la "
       "elegida. Conserva referencia, sesión y recibo de la otra.",
       "En test_source_clarification_single_user guarda dos fuentes con revisiones intercaladas y la misma "
       "numeración por fuente. Comprueba que el control de revisión vigente y la unicidad de la aclaración "
       "operen sobre la fuente correcta. Contrasta las respuestas tras reabrir el motor.",
       "En test_source_document_single_user revierte la instalación de las columnas documentales antes de "
       "confirmar mediante el auxiliar ddl ya disponible. Contrasta las filas y fechas heredadas, instala "
       "otra vez y verifica la convivencia de la fuente antigua y la nueva con título y emisor.",
       "En test_storage_single_user registra otra versión de la pregunta y una evidencia nueva antes de "
       "finalizar la primera tarea. Contrasta por evento los dos registros de evidencia y verifica que el "
       "resultado y los tokens del primer comprobante continúen ligados a la edición inicial.",
)


JOBS = []
for _step in range(5):
    for _tasks, _refs, _goals in _GROUPS:
        JOBS.append((f"D{len(JOBS) + 13:02d}", f"{_tasks} · {_goals[_step]}", _refs))
