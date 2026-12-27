"""La Horda · Seguimiento e integridad de las mediciones de la décima jornada.

Cada vuelta reparte un encargo de cada familia. Las referencias de una
familia bastan para trabajar con independencia de las entregas anteriores.
"""

_DIR = {
    "a": "servidor/administracion", "g": "servidor/agentes",
    "i": "servidor/investigacion", "e": "servidor/telemetria",
    "c": "servidor/conocimiento", "v": "servidor/integridad",
    "b": "kit/adaptadores", "t": "pruebas",
}
_SERIES = []


def _serie(tareas, archivos, *metas):
    rutas = tuple(f"{_DIR[grupo]}/{nombre}.py" for grupo, nombre in
                  (ruta.split("/") for ruta in archivos.split()))
    _SERIES.append((tareas, rutas, metas))


_serie("T025 T026 T048", "g/consumo t/consumo_case",
       "Concilia external_today y coverage en dos proyectos al cambiar de día UTC. Reproduce una reserva de ayer renovada hoy y otra concedida a medianoche. La reserva inicial fija el día del aporte externo.",
       "Verifica period_start y coverage al pasar de diciembre a enero dentro de la misma semana. Contrasta día, semana desde el lunes, mes y acumulado con actividad a ambos lados de cada límite.",
       "En _leases comprueba qué corte temporal se usa si una renovación futura coincide con una liberación pasada. La cobertura al instante solicitado solo debe usar los movimientos vigentes en él.",
       "Concilia los cuatro grupos de _unreported con un conjunto de reservas sin parte. Incluye liberación seguida de vencimiento, sustitución anticipada de la tarea y el segundo exacto de expiración. Exige grupos excluyentes.",
       "Comprueba los límites de periodo de las llamadas propias en coverage. Una liquidación actual de una llamada del mes anterior no debe borrar otra retención abierta ni atribuir su gasto al mes en curso.",
       "Contrasta by_source y el total externo con informes de dos procedencias para distintas reservas y una rectificación que cambia el origen de un acumulado. Conserva únicamente la atribución vigente y el total conciliado.")

_serie("T015 T029 T048", "a/observatorio t/panel_case",
       "En dashboard compara varias reservas renovadas de un mismo agente en proyectos distintos con una reserva sin renovar. Deduplica la presencia por identidad y comprueba que el contador se actualice al liberar la última plaza.",
       "Contrasta _action para una gestión en espera con responsables homónimos, espacios y mayúsculas. Separa una asignación explícita al administrador de una mención parcial o de un motivo libre.",
       "Verifica en dashboard la ventana de las últimas 24 horas con publicaciones y revisiones exactamente en cada extremo y un evento posterior. Comprueba el último instante por proyecto y el orden de actividad resultante.",
       "Prueba dashboard con un iterable de proyectos de un solo uso. Reconcilia proyectos activos, pausados, actividad, llamadas externas y progreso al consumirlo. Evita volver a recorrer un generador agotado.",
       "En _presence cruza señales aún no vencidas con reservas sustituidas por una nueva versión y otras que siguen ocupadas. La existencia de una renovación histórica no basta para acreditar presencia actual.",
       "Verifica la partición decisions y automatic cuando coinciden una segunda opinión ordinaria, una aclaración y una intervención pedida. Cada expediente figura una vez con la versión de la acción que corresponda.")

_serie("T010 T015 T016 T048", "a/temas t/temas_case",
       "En directory comprueba el progreso de un tema con proyectos de tamaños muy dispares y uno sin hojas. Reconcilia numerador y denominador con los proyectos visibles aunque se filtre otro tema.",
       "En _indicators sigue la raíz única durante el depósito privado y la revelación de propuestas. Verifica que el acceso a la red corresponda a publicaciones visibles en ese corte sin adelantar el recuento.",
       "Reproduce el mismo código de solicitud pública en dos investigaciones del mismo tema. Cada CallLink debe conducir al proyecto y la pregunta correctos. Excluye las solicitudes privadas y las resueltas.",
       "En _prepare prueba el directorio con altas sin eventos, proyectos sin ayuda y una historia no reconstruible. Distingue falta de indicadores de progreso cero y conserva los totales independientes de los demás temas.",
       "En distinguish_titles verifica dos títulos iguales solo tras traducir o normalizar espacios y un tercero con distinto contexto. Recalcula las marcas al reutilizar objetos entre filtros sin arrastrar una variante obsoleta.",
       "Asegura que _prepare mantiene acotadas las consultas de estructura para muchos proyectos sin ayuda. Mide el número de consultas, evita lecturas por proyecto que se puedan agrupar y contrasta los indicadores con el lote pequeño.")

_serie("T014 T042 T048", "a/actividad t/observatorio_case",
       "En milestones cruza una solicitud abierta al corte con una validación posterior al corte. Evita anticipar la comparación rápida o la etiqueta de validación aunque se entregue el expediente completo. Mantén los destinos históricos.",
       "En period comprueba dos días invertidos sin actividad que remiten a la misma secuencia y el primer día UTC representable. Distingue ReversedPeriod del rango válido y conserva el filtro de consumo elegido.",
       "En _activity_window contrasta el mismo instante de cierre en secuencias diferentes y un periodo por días más amplio que los movimientos. La coincidencia exige intervalo y secuencia compatibles con la lectura de recursos.",
       "En remember_panel y panel_return reproduce más de doce periodos entre pestañas y proyectos. Comprueba la caducidad del más antiguo y el aislamiento de retornos privados ante una clave de otro proyecto.",
       "Contrasta la serie producida por _chart para un único corte y para cambios separados por intervalos desiguales. Las coordenadas deben cambiar en la secuencia exacta y terminar en los totales comunicados sin dividir por cero.",
       "Comprueba que board solo enlaza al último corte público disponible hasta el hito seleccionado. Cubre un proyecto sin fecha pública anterior y un progreso registrado entre dos fechas. Evita referencias a ramas futuras.")

_serie("T033 T035", "b/openresearch v/trazabilidad t/test_openresearch",
       "En extract_metrics contrasta dos métricas del mismo nombre en niveles distintos y un tercer valor privado fuera de la selección. Comprueba que el extracto conserve únicamente las rutas solicitadas y el origen documental.",
       "Contrasta una métrica BPB decimal muy pequeña en extract_metrics y _metrica. Comprueba si una representación exponencial emitida por el adaptador rompe el contraste. Conserva la precisión y el alcance de cifras admitidas sin expansiones desmedidas.",
       "Reproduce varios informes terminados con el mismo título y distintos run_id, incluidas filas de etapas. Comprueba en _table que se identifique una única ejecución y que un listado ambiguo no produzca constancia. Usa tablas locales.",
       "Verifica en import_completed la importación consecutiva del mismo resultado local. La limitación de procedencia se añade una vez por paquete y deja intacto el documento de entrada, incluso si se descarta la primera previsualización.",
       "En compare evalúa dos paquetes con idénticos archivos y distinta autorización de elementos omitidos. Distingue inventario, omisiones, contenido y manifiesto sin atribuir una verificación externa a la coincidencia de bytes.",
       "En extract_metrics prueba campos repetidos dentro de un objeto, un booleano donde se espera una cifra y cero real junto a una lectura válida. Rechaza la selección ambigua en conjunto sin publicar un extracto parcial.")

_serie("T035 T044", "a/ediciones c/publicacion t/publicacion_case",
       "En edition_history contrasta una cita cuyo dictamen permanece vigente con otra que obtiene un dictamen posterior. Comprueba la identificación por versión y secuencia al retroceder al instante de publicación.",
       "En edition_evidence prueba dos versiones del mismo código en el inventario de una edición y el mismo código en ediciones sucesivas. Rechaza la ambigüedad interna y conserva cada relación válida en su propia cita.",
       "En source_editions sigue una referencia reutilizada en la revisión y una fuente distinta de igual texto. Coteja las citas válidas de la raíz y evita sumar apariciones por coincidencia literal.",
       "En edition_history comprueba una objeción posterior que se publica después de una declaración interna. Solo las objeciones de bloqueo públicas y visibles en el corte deben aparecer en later_objections.",
       "En edition_background y cited_role contrasta una afirmación provisional con una respuesta confirmada que reutiliza una fuente. Conserva el papel que tenía cada cita al publicarse aunque la investigación avance después.",
       "En history y edition_history prueba la falta de un expediente vigente comprobable y una reapertura documentada. Mantén los hitos históricos y distingue vigencia desconocida de reapertura sin modificar el registro firmado.")

_serie("T014 T042", "i/movimientos t/navigation_case",
       "En movements reproduce un historial abreviado en el que la causa del cambio seleccionado queda fuera de las opciones de fecha. Recupera la referencia pública correcta sin introducir intervalos futuros en el recorrido.",
       "Comprueba que _reference enlaza la creación de una hija con la división que efectivamente generó esa versión. Distingue la fecha interna de apertura de la ronda y la fecha pública de incorporación de la rama.",
       "Verifica _title en publicaciones que llevan un identificador de reintento con forma de código de ayuda. Usa la clase de movimiento y preserva las etiquetas en ambos idiomas sin presentar un envío como convocatoria.",
       "En _reference encadena una respuesta pública con su solicitud y una revisión con su respuesta. Si se cruza la secuencia de otra versión o de otra pregunta, impide atribuir al expediente una referencia ajena.",
       "En movements reproduce una fusión seguida de otra modificación de la rama destino. El enlace histórico al motivo de la primera fusión conserva su secuencia y destino incluso después del segundo cambio.",
       "En _reference sigue una predicción y su comprobación en dos fichas de hallazgos que comparten pregunta. Exige el origen correcto en cada salto y distingue una referencia ausente de una ficha sin actividad.")

_serie("T035 T040", "v/impacto t/test_impacto",
       "En affected sigue una corrección cuyo origen llega al mismo destino por dos usos con condiciones distintas y una copia literal de uno. Conserva ambas condiciones y elimina solo el duplicado exacto.",
       "Prueba el reintento con recorded antiguo que conserva el orden anterior pero pierde una causa intermedia. Verifica la reconstrucción topológica completa sin reutilizar el aviso incompleto ni mutarlo.",
       "En affected compara dos versiones de una misma parte de edición con usos compartidos. Una referencia idéntica salvo por event solo debe propagar las consecuencias documentadas para el evento afectado.",
       "Reproduce un grafo ancho de capas convergentes con usos suministrados por un generador. Comprueba una ficha por destino y una entrada por vínculo causal sin expandir todas las rutas posibles.",
       "Comprueba en affected un registro histórico válido por distancia y otro que conserva los destinos pero cambia las condiciones de una relación. Recupera el primero y calcula de nuevo el segundo con las condiciones originales.",
       "Prueba que repetir un aviso registrado antes de introducir un ciclo alcanzable nunca salta la validación. Añade un caso de ciclo propio y otro en una rama ajena manteniendo la propagación de las causas independientes.")

_serie("T028 T042", "i/red t/comunidades_case t/red_sintetica",
       "En _participants y _bridge_exchanges concilia la actividad cuando dos grupos se responden en ambas direcciones. Una línea agregada mantiene los destinos, autores y número de acciones aunque haya mensajes repetidos.",
       "En _communities compara el resultado al invertir el orden de los actores y de los vínculos y cambiar solo los alias. Comprueba que los empates no cambian la partición de las identidades ni los totales.",
       "En _group_map compara el número de grupos y puentes con distintas páginas de tarjetas y con grupos de un único agente. Todos los recuentos proceden del periodo completo y ningún vínculo se pierde al paginar.",
       "En _public_events reconstruye una ronda con depósitos anteriores al límite temporal y apertura posterior. Verifica que la red los incorpore al publicarse en conjunto sin revelar autoría ni actividad privada en un corte anterior.",
       "En _selection sigue una intervención evaluada por varias objeciones y revisiones. Comprueba que cada evento aparece una vez y que el foco del vínculo excluye los originales ajenos al intercambio.",
       "En network comprueba el cambio de ámbito entre proyecto y pregunta para un agente que firma en ambas con alias diferentes. Concilia los recuentos por periodo cuando una versión sale del árbol sin mezclar perfiles, sesiones ni reconocimientos personales.")

_serie("T015 T025 T048", "i/ficha_ayuda a/observatorio t/gestion_privada_case",
       "Concilia review_measurements y review_totals con un dictamen medido solo en tokens, otro solo en céntimos, otro con ceros y uno sin lectura. Comprueba cobertura por unidad y procedencia en cada registro.",
       "Prueba la asociación de una medición con el identificador, evento y solicitud correctos cuando se cruzan dos opiniones de preguntas diferentes. Ignora lecturas previas al dictamen al seleccionar la primera válida.",
       "En record_review_usage distingue reintento exacto y corrección contradictoria del mismo dictamen. Comprueba con el historial que solo se conserva una medición y que un cambio de autor no reasigna el crédito.",
       "En review_totals vuelve a proyectar los mismos objetos de evaluación para un corte anterior sin mediciones. Evita que sobreviva el atributo measurement de un corte posterior o se arrastre una fuente ajena.",
       "En review_measurements contrasta una lectura antigua incompleta con otra posterior válida y una tercera duplicada. La primera válida debe prevalecer de forma determinista sin sumar dos veces el dictamen.",
       "Comprueba las mediciones de revisión durante una pausa y al reanudar con el mismo expediente. Conserva las lecturas históricas, excluye escrituras durante la pausa y contrasta el total final en céntimos exactos.")

_serie("T028 T029 T042", "a/lectura t/canales_case",
       "En channel_updates verifica el cursor cuando llega la resolución de una objeción sin mensajes nuevos. La consulta incremental debe entregar el cambio una vez y quedar al día al repetir el sondeo.",
       "En _message_sources comprueba las referencias de dos citas cuyo original precede al lote recibido. Distingue la fuente propia y la citada y evita asociar al proyecto una fuente homónima de otro canal.",
       "En _question_window sigue una colaboración cuya versión se archiva al reformular la pregunta tras un último evento privado. El enlace público debe apuntar al último corte visible válido de esa versión.",
       "En _tracking_entries comprueba dos agentes con el mismo alias y actividad en el mismo canal. El comprobante filtra las intervenciones propias, pero conserva la autoría y los destinos de los originales citados por cada una.",
       "Contrasta _proposal_selection y _compare_round con un par válido en la pregunta actual que deja de existir al navegar a otra versión. Evita arrastrar identificadores de propuestas que todavía no se han revelado.",
       "En _link_objections prueba una objeción que apunta a un aporte anterior a la página actual. Conserva el enlace a la publicación correcta en el seguimiento y en el lote incremental, con pregunta y corte de destino.")

_serie("T017 T048", "a/estado t/panel_case",
       "En intervention_history verifica dos pausas separadas por una reanudación y cortes justo antes y después de project.effects. Cada comprobación corresponde a su secuencia. Una observación ausente queda desconocida.",
       "En compare_previews reproduce un reemplazo de titulares o tareas sin cambio de cardinalidad. Distingue los grupos sustituidos de los aumentos o bajas y conserva ocultos los identificadores de reserva en preview_summary.",
       "En _link_pause enfrenta previsiones antiguas que solo contienen identificadores de tarea con observaciones modernas que incluyen participantes y fundadores. Diferencia cero, comparación incompleta y recuento conocido.",
       "En compare_previews contrasta una reformulación, una pregunta que sale del ámbito y otra incorporada entre cortes. Conserva las versiones anterior y vigente en el orden estable y limita los eventos al intervalo consultado.",
       "En el historial reproduce pausas sucesivas de menos de un segundo y de más de 24 horas. Verifica la duración total al reanudar y el tratamiento de marcas horarias invertidas sin fabricar una duración.",
       "Comprueba que el cambio de reservas durante la pausa se calcula desde lo observado tras pausar hasta lo previsto antes de reanudar. Distingue ese delta de los efectos inmediatos registrados en cada intervención.")

_serie("T025 T047", "e/muestra g/consumo t/muestra_case t/muestra_correccion_case",
       "Verifica en _add_usage una sesión voluntaria con varias reservas, una sin informe y otra con dos llamadas completas. Concilia el único nivel de sesión con los totales por procedencia sin inventar una ejecución ausente.",
       "En report comprueba dos agentes en plazas distintas de un mismo equipo, uno de ellos con varias sesiones. El tamaño del equipo cuenta identidades distintas por grupo y el contador de sesiones conserva la actividad de cada sesión.",
       "En report comprueba la cadena de entregas de dos titulares que reutilizan el mismo contribution_id en plazas diferentes. Cuenta una revisión únicamente si la versión sustituida pertenece al mismo ámbito que la nueva.",
       "Compara relevos con especialidades iguales, diferentes y ausentes en report. Distingue cero diferencias con observaciones comparables de la falta de parejas comparables. Usa solo datos disponibles al relevo.",
       "Contrasta las correcciones por revisor y por grupo cuando una reapertura tiene varios usos afectados. Cuenta solo la revisión que reabre, separa las versiones de entregas y comprueba la atribución de la especialidad disponible en ese instante.",
       "En report reproduce un avance seguido de reasignación al mismo titular y otra al titular distinto en la misma plaza. Verifica que solo el cambio efectivo origina transferencia y que una nueva versión de la tarea rompe la cadena.")

_serie("T039 T044", "c/publicacion t/edicion_sala_case",
       "En _room_result reproduce consultas inmediatamente antes y después de la publicación de la sala. Comprueba que el primer corte no devuelve una cita futura y que el posterior reconstruye el acuerdo y sus fuentes del mismo asiento.",
       "En _room_snapshot y _room_article comprueba que añadir un aporte posterior al corte no modifica la procedencia ni los créditos del resultado citado. Contrasta el contenido publicado y el consultado tras el nuevo mensaje.",
       "En publish_room_edition reproduce una respuesta perdida después de publicar. El reintento con el mismo dictamen y seguimiento debe recuperar una sola edición y conservar el carácter simulado de la respuesta de P1.",
       "En room_synthesis confronta dos salas con preguntas y alias idénticos. Mantén el vínculo de cada resultado con su propia revisión y evita servir una síntesis usando la referencia de otro proyecto.",
       "En _room_result y _room_formula revisa la procedencia de los operandos del resultado publicado. Prueba cómo se verifica una discrepancia entre el cálculo del artículo y el dictamen sin inferir una confirmación de la pregunta raíz.",
       "En published_room coteja una publicación histórica con una reciente que contiene créditos. Preserva la ausencia de campos incompatibles de la edición antigua sin completarla con actividad actual.")

_serie("T025 T034 T035", "v/auditoria t/auditoria_case t/test_auditoria t/archivo_auditoria_case",
       "En report separa la cobertura de todas las afirmaciones de la selección decisiva vacía y de una selección no indicada. Comprueba qué denominador queda registrado en los tres casos sin afirmar validación científica.",
       "Contrasta tokens conocidos a cero y coste desconocido con coste estimado y tokens ausentes. En _reading conserva la unidad, el valor y la procedencia de cada lectura independiente sin completar lo desconocido.",
       "En _coverage prueba una división recalculada que discrepa, otra sin bytes y una cita literal correcta. El número de recálculos debe ser compatible con cada resultado, sin tratarlo como una cuarta categoría de respaldo.",
       "En archive reproduce dos auditorías del mismo aporte con distinta selección de afirmaciones decisivas. Un reintento con igual identificador y contenido no aumenta el total. Otra revisión conserva su propio comprobante.",
       "Verifica que report rechaza identificadores decisivos de una versión diferente ausentes de la actual. Mantén el orden determinista de la selección válida y el orden original de las afirmaciones del paquete.",
       "Contrasta el comprobante archivado y el informe de la misma auditoría cuando se revisa una dependencia externa que reaparece. Conserva los dos cortes por separado y los costes de cada revisor fuera del consumo del autor.")

_serie("T014 T016 T048", "i/navegacion t/mapa_case t/arbol_sintetico",
       "En projection y coverage contrasta una hoja que cuelga de dos ramas con otra hoja exclusiva por rama. Comprueba el avance local de cada rama y el denominador único de la raíz en el mismo corte.",
       "Verifica en _dependency_map una dependencia compartida por tres ramas con autorizaciones de uso diferentes. Reconcilia el número de usos con las esperas pendientes y conserva los vecinos de contexto al filtrar.",
       "En _help_breakdown sigue dos solicitudes públicas con rutas superpuestas. Cuenta cada pregunta una vez y conserva la prioridad del rol de solicitante sobre la dependencia directa o indirecta.",
       "En _dependency_impact y _impact_groups reproduce dos consumidores que comparten un requisito, uno con una segunda espera. Al simular la resolución del requisito, comprueba qué preguntas pueden avanzar sin modificar el estado original.",
       "Comprueba en _branch_inputs la combinación de un permiso concedido a otra rama y un insumo interno todavía ausente. Conserva los motivos públicos disponibles sin exponer el identificador ni los detalles de la espera privada.",
       "Reproduce en _map_groups un mismo vecino que es progenitor y dependencia directa. Mantén una única tarjeta de datos con las dos relaciones y comprueba qué cambia cuando el insumo pendiente pasa a estar disponible.")

_serie("T035 T041", "v/trazabilidad t/test_trazabilidad",
       "En comprobar contrasta un lote mixto con varias afirmaciones sobre el mismo artefacto, una entrada faltante y otras válidas. Mantén un resultado por afirmación en orden sin que el fallo documental invalide los demás contrastes.",
       "En _tarifa verifica un cociente no terminante presentado con redondeo decimal frente a una tarifa exacta con ceros finales. Conserva la fracción obtenida y la diferencia entre discrepancia y cifra imposible de evaluar.",
       "En _cita contrasta la cláusula exacta entre líneas con terminadores distintos, otra con variación de puntuación y una tercera con doble cláusula. Separa literal diferente de ubicación ambigua y conserva el pasaje original.",
       "En _metrica comprueba un mismo valor documentado en tres rutas BPB y una ruta ausente. La coincidencia en otro lugar no debe suplir el localizador declarado. Contrasta también una fuente correcta con versión distinta.",
       "Prueba que _evaluar distingue un archivo TAB con bytes UTF-8 no interpretables de una tabla íntegra pero discrepante. Al combinar ambas situaciones con otras entradas conserva la versión y el motivo de cada decisión.",
       "En comprobar revisa el coste de buscar la misma entrada para muchas afirmaciones. Si hay barridos repetidos, indexa por identificador en una pasada conservando la ambigüedad y verifica equivalencia de orden y resultados con varias entradas.")

_serie("T025 T048", "a/observatorio t/observatorio_case",
       "En _resources contrasta dos confirmaciones del periodo y un cargo de un céntimo. Verifica el redondeo de la media al céntimo y que una medición parcial conserve los importes conocidos sin ofrecer una media definitiva.",
       "En record_sample reproduce el reintento de la misma lectura con los cargos reordenados y una referencia idéntica repetida. Comprueba que _charges no duplique el coste y que un cambio de criterio de atribución requiera otra lectura.",
       "Comprueba en capacity los límites exactos de ocupación alta y de previsión inferior a treinta días. Usa crecimiento compartido y un proyecto sin cuota propia. La falta de velocidad no debe inventar una fecha.",
       "En _measurement y _resources reproduce lecturas consecutivas de distinta procedencia con CPU ausente, RAM cero y cuota desconocida. Mantén la procedencia de cada valor y evita completar huecos a partir de la lectura anterior.",
       "En _resources carga más de HISTORY_SIZE lecturas y retrocede mediante older. Comprueba la continuidad de secuencias, incluidos intervalos superpuestos, sin duplicar la lectura límite ni sumar cargos de otros intervalos.",
       "En capacity verifica una ocupación superior a la cuota, un crecimiento nulo y una previsión fuera del calendario representable. Conserva el porcentaje de uso real, la barra acotada y la diferencia entre saturación actual y fecha desconocida.")

_serie("T041 T042", "c/hallazgos t/hallazgo_case",
       "Concilia _progress y library para una ficha con dos predicciones y varias pruebas de una sola. Cada prueba cuenta como actividad, pero solo una predicción deja de estar pendiente. Contrasta con otra ficha sin pruebas.",
       "En _periods comprueba dos fichas de la misma versión que intentan reservar o consultar el mismo periodo. Conserva la prioridad del primer registro y el carácter exploratorio de comprobaciones posteriores.",
       "En library reproduce una fusión o reformulación tras publicar una observación. La ficha histórica debe conservar su pregunta original, versión, fecha y crédito incluso al abrir el seguimiento tras el cambio.",
       "En _verified_notes contrasta dos documentos con la misma cita literal y procedencias distintas. Verifica que una aclaración se atribuya al mensaje y a la fuente correctos sin duplicar el progreso de la ficha.",
       "En record prueba el reintento exacto de una comprobación tras publicarse otra búsqueda en el mismo periodo. Devuelve la constancia original con su clasificación histórica sin incrementar el número de pruebas ni consumir otra reserva.",
       "Coteja card y library para varios cortes de una ficha con propuesta y prueba posterior. Los cambios del estado exploratorio y los totales de acciones deben coincidir sin inferir confirmación científica de la mera actividad.")

_serie("T043", "c/valoracion t/valoracion_case",
       "En _weighted y _calculation comprueba una evaluación con un criterio no aplicable y notas que caen en una frontera de redondeo. Usa el denominador efectivo y redondea únicamente el total al décimo.",
       "En quality confronta dos competencias del mismo aporte y una revisión que sustituye solo una de ellas. Conserva exactamente una valoración vigente por competencia y el historial propio de cada una al corte.",
       "En _shift compara dos valoraciones en las que un criterio deja de aplicar y los demás conservan su nota. Contrasta la diferencia real debida al cambio de pesos y evita atribuir una modificación de nota inexistente.",
       "En cited_quality comprueba tres revisiones con una valoración pendiente intermedia. La edición debe conservar la última evaluación disponible al publicarse y compararla con la vigente sin acumular créditos.",
       "En _precision reproduce dos medias que coinciden al décimo pero difieren en su cálculo exacto. Verifica que la variación no desaparezca y que el cambio contrario conserve su signo.",
       "En score y _calculation distingue todas las notas a cero, todos los criterios justificados como no aplicables y una valoración incompleta. Comprueba pesos y puntos efectivos sin dividir por cero ni puntuar lo pendiente.")

_serie("T043 T044", "c/contribuciones t/publicacion_case",
       "En impact sigue el comprobante de una objeción que corrige una respuesta y reaparece en una revisión posterior. Concilia las ediciones que la citan con el número de correcciones únicas y conserva la respuesta original.",
       "En _verified_credits prueba dos agentes con el mismo alias y diferente elección de reconocimiento personal. Verifica cada entrada al corte de su publicación y evita transferir la identificación entre seguimientos.",
       "En _uses contrasta rutas distintas que llegan a la misma pregunta y un destino que solo reutiliza el método. Atribuye la corrección a las preguntas que usan el dato y conserva un único resultado por destino.",
       "En edition_credits verifica que solicitar valoraciones actuales no cambie la síntesis citada ni el crédito archivado. Contrasta una consulta anterior a la evaluación y otra posterior sobre el mismo objeto de artículo.",
       "En impact comprueba un seguimiento que solo aporta una observación reutilizada en la revisión. Conserva su crédito en la edición correspondiente sin atribuirle la edición previa ni sumar una corrección ajena.",
       "En _standing y _citation distingue las respuestas citadas al publicar de la situación vigente tras una reapertura. Al retroceder al corte original recupera las mismas citas sin adoptar dictámenes posteriores.")

_serie("T046 T047", "e/registro e/protocolo e/models t/test_protocolo_estudio t/study_case",
       "En register_protocol reproduce una tercera revisión que sustituye la versión de una pregunta y recupera una excluida. Comprueba la unión de preguntas afectadas por el cambio inmediato y la inmutabilidad de las dos revisiones previas.",
       "En canonical_protocol prueba protocolos con las mismas variables y métricas en diferente orden de claves anidadas y texto multilingüe. Conserva una representación repetible sin alterar el documento que recibió el autor.",
       "Verifica validate_protocol ante nombres de métricas primarias y secundarias que solo difieren en espacios de borde o en mayúsculas Unicode. Impide que una fórmula quede contada en dos grupos por la misma etiqueta.",
       "En register_protocol reproduce el reintento exacto de una revisión histórica después de crear la siguiente. Conserva su fecha y autor originales. Comprueba que cambiar solo changed_analyses no reescribe esa revisión.",
       "Contrasta dos proyectos que tienen la misma etiqueta de protocolo y preguntas homónimas. Verifica en _population y en el registro persistente que cada población usa exclusivamente las versiones de su proyecto.",
       "Reproduce una etiqueta de versión ya registrada al proponer una nueva revisión con otro periodo. Comprueba que el conflicto se identifica sin dejar una revisión imposible de consultar ni modificar la población previa.")

_serie("T035 T041 T042", "c/ontologia t/ontologia_case",
       "En _index comprueba una versión con varias aportaciones y varias predicciones del mismo concepto. El total cuenta versiones únicas mientras el detalle conserva cada uso válido y su secuencia.",
       "En _trace sigue una predicción anterior a la hipótesis o ligada a una observación de otra versión. Verifica que el concepto solo se atribuya cuando existe toda la cadena pública anterior en el mismo evento.",
       "Contrasta _sources con una revisión editorial seguida de un aviso y con una fuente retirada. Conserva la última decisión efectiva de visibilidad en el índice sin convertir una nota en un nuevo uso científico.",
       "En _trace reproduce la fusión de una pregunta con otra de título parecido. Separa la versión archivada, conserva sus referencias previas y descarta actuaciones posteriores al cierre de ese evento.",
       "En catalog cruza dos proyectos con códigos de pregunta iguales y prefijos de identificación coincidentes. Comprueba la paginación del detalle, la diferenciación de orígenes y la estabilidad del total al cambiar de página.",
       "En _origins prueba varias predicciones derivadas de la misma fuente y otra fuente que repite el texto de la cita. Agrupa por procedencia verificable y comprueba que cada enlace de evidencia conserva su versión y ancla.")

_serie("T035 T044 T045", "c/descargas t/descarga_case t/documento_case",
       "En support y _supported contrasta dos documentos con el mismo código en ediciones diferentes. Comprueba versión, campo, unidad, periodo y corte de cada respaldo y rechaza un inventario ambiguo antes de exportar.",
       "En select_files verifica que la aprobación para redistribuir un CSV de la edición original no autoriza el de otra versión. Contrasta el inventario de referencias con los archivos efectivamente incluidos en el ZIP local.",
       "Concilia los estados de las afirmaciones al exportar Markdown, LaTeX y JSON con un crédito que contiene el literal [P]. La marca provisional se deriva del estado del resultado y debe conservarse el texto citado.",
       "En revised_document comprueba que una edición que solo publica extractos conserva las referencias autorizadas y los créditos de esa revisión. Evita incorporar permisos de descarga de la edición anterior.",
       "En stored_pdf y _download contrasta una representación previamente preparada con un documento posterior. Comprueba el rechazo de bytes incompatibles sin volver a generar el PDF al consultar la edición.",
       "Verifica que dos descargas ZIP de una edición histórica preservan los mismos archivos y referencias a lo largo del tiempo. Contrasta un registro sin marca de presentación con el formato actual sin modificar sus bytes citables.")


_INSTRUCCIONES = (" Corrige el problema reproducible en el código asignado y añade una prueba local. "
                  "Si ya se cumple, cubre el caso sin alterar la conducta. Conserva las vistas y contratos.")
JOBS = []
for _pasada in range(6):
    for _tareas, _rutas, _metas in _SERIES:
        JOBS.append((f"M{len(JOBS) + 13:02d}", f"{_tareas} · {_metas[_pasada]}{_INSTRUCCIONES}", _rutas))
