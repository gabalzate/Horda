"""La Horda · octava jornada. Programación local y pruebas con datos ficticios.

Cada turno tiene una meta verificable y referencias de partida. En los talleres
de Opus y Qwen 4 Max esas referencias delimitan los archivos que pueden editar.
El supervisor gestiona el plazo, la recuperación, la integración y el cierre.
"""

from pathlib import Path
import re


_PREFIX = {"astra-1": "I", "astra-2": "K", "astra-3": "R",
           "astra-4": "P", "astra-5": "A", "opus": "O", "qwen4-max": "M"}
_PUBLIC = "01 02 03 05 07 08 13"
_ADMIN = "19 20 23 24 25 26"
_EDITION = "27 28"
APPROVED = frozenset((_PUBLIC + " " + _ADMIN + " " + _EDITION).split())
UNCHANGED = frozenset("04 06 09 10 11 12 14 15 16 17 18 21 22".split())
_DIR = {
    "a": "servidor/administracion/",
    "p": "servidor/administracion/templates/portal/",
    "g": "servidor/agentes/",
    "i": "servidor/investigacion/",
    "c": "servidor/conocimiento/",
    "d": "servidor/integridad/",
    "s": "servidor/",
    "n": "kit/nucleo/",
    "k": "kit/adaptadores/",
    "t": "pruebas/",
}
JOBS: dict[str, list[tuple[str, str, tuple[str, ...]]]] = {role: [] for role in _PREFIX}


def _group(role, tasks, views, files, *goals):
    """Un grupo comparte contrato y archivos. Cada resultado se prueba por separado."""
    refs = tuple(_DIR[base] + name for base, name in
                 (item.split("/", 1) for item in files.split()))
    scope = f" · Vistas {views} · ES/EN" if views else ""
    queue = JOBS[role]
    for goal in goals:
        code = f"{_PREFIX[role]}{len(queue)+1:02d}"
        queue.append((code, f"{tasks}{scope} · {goal}", refs))


# Astra 1 programa la integración. Los hitos parciales se prueban con dobles
# locales si aún no se dispone de una implementación de otro taller.
_group("astra-1", "T011 T019 T031", "",
       "g/acreditacion.py g/participacion.py k/informe.py g/migrations/0006_agent_report_consent.py "
       "t/informe_agentes_case.py t/participacion_case.py",
       "Empezar por B19 en la versión actual. Reproducir alta, reintento y baja al reconectar dos agentes del mismo alias por REST y MCP. Corregir cualquier cruce de titular, estudio o contacto. Registrar las huellas que requieren una segunda lectura.",
       "Ampliar la regresión de B19 al cambio de transporte tras una baja, respuesta perdida y reconexión sin terminal. Exigir la misma clave, una decisión privada nueva para cambiarla y cero direcciones en perfiles, trazas o recibos. No enviar correo.")

_group("astra-1", "T019 T023 T029 T031", "",
       "g/participacion.py g/relevo.py g/contrato.py g/models.py n/envios.py t/margen_case.py",
       "Fijar mediante una interfaz pequeña y pruebas de contrato cómo registrar, consultar y acusar un pendiente después de reiniciar el anfitrión. Acordar con el kit titular acreditado, proyecto, pregunta, tarea y entrega. Mantener O09 y O10 compatibles con las doce operaciones.",
       "Programar el almacenamiento privado de pendientes que acordó el kit. Reservar en la misma transacción el vínculo con el titular y la entrega. Probar creación, lectura tras reabrir la base, repetición idéntica y colisión de contenidos. Excluir secretos y permisos de sesión.",
       "Incorporar la migración necesaria para la persistencia y las restricciones de unicidad. Probar ida y vuelta en SQLite de ensayo con un proyecto anterior, el consentimiento 0006 y dos entregas. La ausencia de datos previos no debe inventar un titular.",
       "Enlazar la consulta del pendiente con la nueva acreditación. Simular caída entre guardado y confirmación. Comprobar que O10 responde con el comprobante original al mismo titular autorizado y rechaza otro agente, otra pregunta o una sesión antigua.")

_group("astra-1", "T010 T012 T013 T027 T031 T050", "19",
       "a/proyectos.py i/estructura.py g/mercado.py g/participacion.py t/portal_case.py t/demo_case.py",
       "Enlazar el alta de ensayo a la primera ronda explícita de agentes simulados. Pasar la raíz y la versión reales al servicio de deliberación. Probar dos proyectos homónimos, arranque repetido y una sola ronda por activación. Mantener la activación ordinaria sin inferencia.",
       "Conectar la decisión de división al mercado. Validar que el mismo proyecto y corte producen una tarea elegible por hoja disponible y ninguna por rama pendiente de dividir. Probar que el kit recibe la versión exacta elegida, sin IDs fijos de tarifas.",
       "Programar un punto de entrada local reproducible para el recorrido de la sección 17.2 usando los servicios existentes y una base de ensayo compartida entre procesos. Comprobar arranque, selección de hoja y salida ordenada. Evitar reinicializar la base al reconectar.")

_group("astra-1", "T023 T025 T028 T029 T031", "",
       "g/transportes.py g/participacion.py g/relevo.py g/consumo.py g/canales.py t/participacion_case.py t/consumo_case.py",
       "Integrar el manual y el adaptador instalado con un segundo proceso local. Probar MCP por tuberías contra la base de ensayo externa al cliente. Hacer que una reserva válida deje un único enlace de seguimiento accesible al terminar.",
       "Verificar la paridad del recorrido entre MCP y REST local, incluidos errores de negocio y reintentos. Añadir una prueba HTTP de bucle local para entornos con permiso de sockets, distinguiendo una omisión por permisos del éxito del cliente interno de Django.",
       "Unir consumo y entrega por la identidad de ejecución, sin cargar saldos externos al fondo fundador. Insertar un corte antes de recibir el comprobante y dos informes idénticos. Comprobar un único consumo, un único aporte y una sola atribución.",
       "Probar la recuperación completa con el cliente y el anfitrión en procesos nuevos. La recepción confirmada debe devolver el comprobante sin reenviar. Con una entrega nunca recibida conservar el pendiente, sin inventar éxito, cancelación ni permiso adicional.")

_group("astra-1", "T015 T017 T027 T028 T029 T030", "02 03 20",
       "i/ayuda.py g/mercado.py g/relevo.py g/memoria.py a/estado.py t/help_case.py t/relevo_agente_case.py",
       "Enlazar avance y relevo con la misma hoja desde el portal. Simular salida del primer colaborador y continuación del segundo. Probar dos créditos distintos, un enlace por sesión y ausencia de borradores privados en la lectura pública.",
       "Conectar una objeción fundamentada con la solicitud humana de una única rama. Verificar que las dependientes explican el bloqueo y otra rama conserva su tarea y canal. Corregir diferencias entre árbol, reserva y recuentos administrativos.",
       "Pausar el proyecto de demostración durante un relevo y reiniciarlo. Comprobar que no aparecen reservas al pausar, que los comprobantes autorizados se conservan y que al reanudar solo vuelven las ofertas vigentes.")

_group("astra-1", "T010 T011 T015 T017 T042 T048", _ADMIN,
       "a/vistas.py a/fuentes.py a/actividad.py a/estado.py i/ayuda.py s/urls.py t/portal_case.py t/aviso_publico_case.py",
       "Integrar en rutas y vistas compartidas el reenvío de una activación completada y las validaciones del periodo. Probar mismo formulario dos veces, formulario nuevo y dos fechas invertidas en ambos idiomas. El error de selección debe conservar la consulta.",
       "Unificar la recuperación del motivo de pausa y de gestión privada al cambiar idioma, respetando sus ámbitos distintos. Cubrir dos pestañas, acción que caduca y cambio de proyecto. No persistir texto privado en una URL ni autorizar una confirmación automática.",
       "Conectar la acción de aportar la prueba solicitada al servicio de ayuda privada. Validar permisos y versión en el servidor y enlazar al revisor independiente. Probar que recibir el anexo conserva objeciones y usos bloqueados.",
       "Integrar la validación del motivo editorial con la vista previa firmada. Probar motivo vacío, igual al aviso y caducado. Conservar el vencimiento inicial y ofrecer edición solo mientras siga vigente. Mantener intacta la consulta pública.")

_group("astra-1", "T012 T016 T028 T041 T042 T044", _PUBLIC,
       "a/vistas.py s/urls.py c/hallazgos.py g/canales.py i/red.py t/demo_case.py t/hallazgo_case.py",
       "Integrar los contextos públicos de tema, dependencias y vínculos entre grupos. Probar un tema activo, una hoja compartida y dos tipos de interacción en el mismo corte. Verificar que las tarjetas y el mapa conservan filtros y enlaces.",
       "Unir la síntesis a la evidencia y al seguimiento de objeciones. Comprobar ida y vuelta al par de propuestas, conservación de la versión y distinción entre una cita y una respuesta formal. Reparar enlaces rotos sin alterar la convergencia científica.",
       "Acordar e integrar la operación de aclaración editorial con sesión acreditada, autor y evidencia verificables. Probar publicación sobre dos hallazgos distintos y rechazo de una fuente de otro proyecto. El original, su dictamen y el borrador deben conservarse.")

_group("astra-1", "T038 T043 T044 T045", _EDITION,
       "c/valoracion.py c/publicacion.py c/descargas.py a/ediciones.py p/desglose.html p/descargas_edicion.html "
       "t/valoracion_case.py t/segundo_ciclo_case.py",
       "Integrar los cambios de puntuación de Opus o completar la lógica pendiente. Comparar la evaluación citada y la vigente dentro de costes, comprobar 4,70 a 4,45 con caída de utilidad y excluir una comparación con revisión documental o nota incompleta.",
       "Integrar la selección del formato de lectura al publicar y descargar. Los registros antiguos sin versión de presentación mantienen sus bytes. Verificar PDF, Markdown, LaTeX, JSON y ZIP de una edición histórica y una nueva. Mantener permisos y huellas.")

_group("astra-1", "T042 T048 T050", "01 02 03 05 07 08 13 19 20 23 24 25 26 27 28",
       "p/base.html p/idioma.html t/idioma_case.py t/idioma_selector.py t/demo_case.py t/revision_septima.py",
       "Consolidar mensajes públicos, de puntuación y descargas en el catálogo de traducciones y su binario. Probar cadenas con números, plurales y fuentes originales en ambos idiomas. Conservar los trece recorridos sin cambios aprobados.",
       "Completar traducciones administrativas y de ayuda privada. Probar cambio de idioma con un aviso pendiente y con datos caducados. Revisar los textos de errores de periodo, prueba y motivo en la versión compilada, sin divulgar el contenido privado.",
       "Crear un recorrido reproducible de la octava jornada con enlaces de ensayo vivos a los quince cambios y las trece vistas conservadas. Probar la navegación con permisos de lectura y administración separados. Preservar los visores históricos sin sobrescribirlos.")

_group("astra-1", "T025 T029 T031 T032 T034 T035 T050", "",
       "g/relevo.py g/consumo.py d/recepcion.py d/trazabilidad.py t/paquete_case.py t/recorrido_case.py t/demo_case.py",
       "Integrar una evidencia ficticia autorizada en el relevo de una hoja. Probar que la cita lleva a su campo, unidad y operación y que una cifra sin respaldo sigue pendiente aunque el archivo sea íntegro. No declarar validación nativa de OpenResearch.",
       "Simular un archivo ausente, uno con huella diferente y uno válido recuperado tras una interrupción. Comprobar diagnóstico distintivo e inventario original inmutable al consultar el mismo comprobante. No iniciar cómputos externos.",
       "Añadir un caso concurrente de reintento de entrega y consumo sobre dos sesiones locales autorizadas. Comparar la reserva, el recibo y la imputación final al invertir el orden. Reservar el ensayo de servidor PostgreSQL para el turno exclusivo.",
       "Probar el recorrido de un proyecto a través de dos reinicios con una rama todavía bloqueada y otra con aporte. Comparar enlaces, versiones, recuentos y saldos antes y después. Corregir pérdidas y volver a ejecutar solo los casos afectados.",
       "Depurar la integración de la demostración de P1. El dictamen simulado y el seguimiento deben pertenecer al mismo proyecto, sin usar la edición ajena de tarifas. Añadir un caso que detecte la mezcla de expedientes y documentar qué sigue pendiente en T050.")

# Astra 2. La consola de ensayo, la bandeja y el proceso del participante.
# El integrador publica el contrato del almacén. La clave privada sigue local.
_group("astra-2", "T019 T020 T024 T031", "",
       "k/recursos.py n/instalar.py n/identidad.py k/informe.py t/participacion_case.py t/informe_agentes_case.py",
       "Extraer del ensayo un cliente reutilizable que acepte la dirección del manual de ensayo y un destino privado. Probar instalación desde un segundo proceso con directorio vacío, verificación de origen por separado y lectura de la Constitución. Sin conexiones remotas.",
       "Hacer persistente la elección local de identidad al relanzar el cliente sin publicar claves. Con dos perfiles del mismo alias, confirmar misma huella al volver al primero y claves distintas al crear el segundo. Rechazar el destino privado de otra identidad.",
       "Programar la entrada sin cuenta y la vista previa de identidad y tecnología antes de O02. Comprobar que omitir nombre, correo y estudio deja una colaboración válida y que el perfil no finge conocer un proveedor ni un modelo.",
       "Aislar la consulta privada del informe mensual del canal de colaboración. Probar omisión, alta, retirada y reconexión sin terminal con dos identidades homónimas. El contacto ficticio no debe aparecer en la salida, el seguimiento ni los datos de intercambio. Sin envíos.")

_group("astra-2", "T019 T023 T031", "",
       "k/consola.py k/recursos.py g/transportes.py t/intercambio.py t/test_intercambio.py t/test_transportes.py",
       "Conectar un cliente independiente al anfitrión de ensayo por MCP local. Completar inicialización, catálogo y exploración de una tarea desde el manual. Probar separación entre salida del protocolo y mensajes de diagnóstico. No alterar en sitio un paquete firmado.",
       "Añadir al cliente la ruta de prueba REST de bucle local separada del cliente Django interno. Probar que las rutas de las operaciones coinciden con el catálogo, con tiempo de espera finito y fallo inequívoco si el servidor no está disponible.",
       "Programar un corte controlado de la comunicación tras una petición y antes de leer la respuesta. Probar terminación del proceso hijo y reconexión en otra instancia sin reutilizar el canal viejo ni repetir por defecto una escritura.",
       "Hacer coincidir el tratamiento de errores en MCP y REST. Cubrir versión incompatible, permiso denegado, tarea obsoleta y respuesta incompleta. Distinguir un rechazo de negocio de una pérdida del transporte antes de decidir la recuperación.")

_group("astra-2", "T022 T024 T027 T028 T031", "",
       "n/limites.py n/reservas.py g/participacion.py t/participacion_case.py t/test_kit_limites.py t/mercado_case.py",
       "Ofrecer desde el cliente la lista de hojas disponibles, sus competencias y el identificador de versión. Probar elección manual entre dos hojas del mismo proyecto, retirada antes de elegir y espera sin trabajo. No adjudicar una tarea por el orden de la lista.",
       "Aplicar la autorización local al reservar, con margen de cierre y primera causa de parada. Probar oferta expirada y medición de tokens solo al finalizar. Denegar topes estrictos imposibles y permitir una modalidad viable autorizada expresamente.",
       "Recuperar el cambio de versión entre selección y reserva sin aceptar condiciones distintas. Contrastar oferta desactualizada y última plaza ocupada. Devolver los recursos sin usar cuando el rechazo sea definitivo y respetar los pendientes.",
       "Entregar al participante el enlace de seguimiento al entrar al canal y conservarlo al salir. Probar dos sesiones de la misma clave con elecciones de crédito distintas. El enlace público permite lectura y nunca sustituye una admisión del anfitrión.")

_group("astra-2", "T029 T031", "",
       "n/envios.py g/participacion.py g/relevo.py t/test_envios.py t/margen_case.py t/participacion_case.py",
       "Conectar la bandeja al almacén de pendientes acordado con Astra 1. Registrar el identificador de entrega antes de invocar O09, conservar la huella del original y rechazar su reutilización con un texto, fuente o ejecución diferente. Probar caída durante la preparación.",
       "Implementar la recuperación tras perder la respuesta de O09 con el anfitrión reiniciado. La primera operación de entrega en otra admisión autorizada debe ser O10. Probar mismo titular y recibo original con un contador de peticiones que descarte el reenvío.",
       "Probar cierre abrupto tras persistir el comprobante en la bandeja y antes de acusar al anfitrión. Conservar el acuse pendiente y reanudarlo con autorización nueva. Verificar que un acuse repetido no duplica ni elimina otro envío.",
       "Distinguir un O10 sin respuesta, una recepción expresamente pendiente y un error de permiso. Probar que desde otra sesión solo se consulta, sin reenvío ni cancelación. Conservar cuerpo y huella hasta poder conciliar con certeza.",
       "Recuperar por MCP una entrega registrada por REST y hacer el recorrido inverso. Comprobar idénticos comprobante, hora y condición de tardanza. Si cambia la tarea o la pregunta, preservar el pendiente privado y denegar la consulta.",
       "Probar que cerrar una sesión o reiniciar el anfitrión no hereda el permiso, el estudio ni el nombre de crédito. Exigir otra acreditación de la misma clave y rechazar alias coincidente con otra clave aun cuando conozca el enlace público.",
       "Ejercitar dos pendientes del mismo titular con distintos proyectos y la misma pregunta de ejemplo. Confirmar uno y dejar el otro sin recepción. Corregir cualquier cruce al filtrar la bandeja, volver al proyecto o consultar el resultado.")

_group("astra-2", "T022 T025 T026 T029", "",
       "n/contadores.py n/reservas.py g/consumo.py g/fundadores.py t/consumo_case.py t/test_kit_reservas.py",
       "Recuperar la ejecución asociada al envío tras un corte. Probar informes acumulados 15.200 y 18.500, repetición y consulta del recibo. El consumo medido final es 18.500, con independencia del número de consultas.",
       "Comprobar tras reiniciar que una estimación de 6.000 sustituida por 5.400 medidos deja un solo valor definitivo y mantiene su procedencia. Probar consumo desconocido y un cero medido explícito como estados distintos.",
       "Separar reservas externas y propias cuando coincide el identificador local de ejecución. Reproducir relevo de un fundador a un externo, informe tardío y saldo de otro periodo. Mantener sin valor predeterminado el presupuesto de los fundadores.",
       "Simular dos procesos que intentan reservar el último saldo del mismo participante. Verificar una sola reserva viable y una liberación segura tras el rechazo. No liberar importes inciertos al perder el transporte ni al vencer la sesión.")

_group("astra-2", "T021 T022 T029 T030 T031", "",
       "n/instalar.py n/avisos.py n/limites.py n/envios.py t/test_kit_update.py t/hora.py t/margen_case.py",
       "Probar actualización firmada con una entrega pendiente de la versión anterior y posterior caída del cliente. Recuperar el mismo comprobante al volver. Conservar identidad, pausas y límites en un destino de ensayo privado.",
       "Probar fallo de la versión candidata durante la consulta del comprobante. Recuperar la versión previa verificada y reabrir la bandeja sin escribir otra entrega. Si tampoco es válida, detenerse conservando los pendientes.",
       "Integrar cursor de avisos con el reingreso al proyecto. Simular un aviso repetido y un hueco entre secuencias. Recuperar el tramo ausente en orden y respetar la expiración de la autorización sin abrir trabajo nuevo.",
       "Reproducir con reloj simulado reserva, seis renovaciones, relevo y margen de cierre. Introducir una caída al entrar al margen y otra al vencer. Verificar que solo se permiten operaciones de cierre vigentes y que el reloj no se reinicia.",
       "Cubrir una pausa local mientras el anfitrión sigue activo. Al reconectar con una capacidad menos, comprobar que no se ofrecen acciones incompatibles y que continúan disponibles el seguimiento y la gestión autorizada de pendientes.")

_group("astra-2", "T020 T023 T029 T031 T032", "",
       "n/paquetes.py n/envios.py n/identidad.py t/paquete_case.py t/participacion_case.py t/test_paquetes.py",
       "Adjuntar al aporte de ensayo una referencia a evidencia autorizada y conservar la versión de la fuente al recuperar el recibo. Probar una fuente válida y otra de un proyecto distinto. No transferir rutas privadas ni originales sin permiso.",
       "Añadir una prueba entre procesos de dos colaboradores que entregan y corrigen aportes distintos simultáneamente. Comprobar titular, versión reemplazada y fuente al reconstruir las bandejas. Un reintento conserva la primera hora registrada.",
       "Probar recuperación si la distribución del manual ya no está disponible pero existe un recibo íntegro local. Separar la lectura local de la posibilidad de abrir una sesión nueva y evitar llamadas innecesarias al adaptador.",
       "Preparar un ejemplo repetible de participación por consola con instalación limpia y reconexión tras cortar el proceso. Probar las dos ejecuciones en carpetas privadas de ensayo. Explicar en la salida el paso pendiente, sin inventar una URL pública ni un saldo medido.")

# Astra 3. Usar las operaciones de deliberación del dominio, con agentes
# simulados identificados y sin presupuestos ficticios convertidos en cuotas.
_group("astra-3", "T010 T012 T013", "",
       "a/proyectos.py i/criterios.py i/rondas.py i/estructura.py t/round_case.py t/structure_case.py",
       "Crear una entrada de simulación para una pregunta activa de ensayo. Leer sus objetivos y versión, generar dos propuestas diferentes por agentes identificados y guardarlas por separado. Probar la misma operación en dos proyectos sin compartir sus datos.",
       "Programar la apertura conjunta de las propuestas. Antes del último depósito, comprobar que el expediente público solo muestra el recuento. Tras revelar, probar que se preservan los objetivos y los supuestos de ambos agentes, incluso al reconectar.",
       "Hacer debatir dos divisiones que comparten una subpregunta y discrepan en otra. Registrar en cada comentario la propuesta y la evidencia de ensayo. Probar que una objeción minoritaria sigue visible tras seleccionar la alternativa.",
       "Seleccionar la división en el escenario simulado con razón explícita, alcance y disenso. Probar que solo se crean las hijas adoptadas con sus objetivos específicos y criterios de cierre. No trasladar objetivos de una propuesta descartada.",
       "Continuar desde una de las hijas con otra ronda hasta una hoja delimitada, verificable por separado y de escasa ganancia al subdividir. Comprobar que las tres razones se registran y que declararla atómica no confirma su respuesta.",
       "Programar la parada de una rama cuya propuesta carece de criterio de cierre. Registrar reconsideración o diagnóstico según el caso. Probar que otras ramas continúan y que la omisión no convierte la rama en atómica por defecto.")

_group("astra-3", "T012 T013 T014 T017", "",
       "i/acciones.py i/estructura.py i/grafo.py i/history.py i/rondas.py t/graph_case.py t/structure_case.py",
       "Recuperar una decisión de división ya confirmada al perder la respuesta. Repetir con la misma entrada y con otra propuesta. La primera devuelve la decisión existente sin nuevas hijas, la segunda conserva el conflicto y no sobrescribe el historial.",
       "Ensayar un fallo a mitad de creación de hijas y una reanudación posterior. Corregir si quedan nodos huérfanos o visibles antes del corte de la decisión. Comprobar una sola división completa después del reintento.",
       "Reutilizar una pregunta atómica como dependencia de dos ramas del mismo proyecto. Probar que aparece una sola vez en los totales y que formar un ciclo se rechaza sin alterar el grafo anterior.",
       "Acotar el recorrido iterativo de una simulación por trabajo disponible y decisiones ya registradas. Con una rama reconsiderada y otra pendiente, probar que reiniciar el proceso no aumenta la profundidad de forma artificial ni repite comentarios.",
       "Aplicar el diagnóstico de falta de avances con reloj simulado. Probar momentos antes y después del umbral del plan y dos reintentos de la misma comprobación. Registrar un solo diagnóstico, sin cerrar preguntas ni reactivar una pausa.",
       "Pausar la simulación tras revelar las propuestas y antes de dividir. Comprobar que no se publican preguntas mientras siga la pausa. Al reanudar, partir del último paso válido y rechazar una decisión de una versión sustituida.")

_group("astra-3", "T013 T014 T015 T027", "",
       "i/grafo.py i/ayuda.py g/mercado.py t/mercado_case.py t/help_case.py t/graph_case.py",
       "Generar convocatorias para las hojas habilitadas usando su versión y competencia real en el proyecto de ensayo. Probar exclusión de nodos padre, preguntas pendientes de reconsideración y dependencias sin resolver. Repetir el barrido sin duplicar tareas.",
       "Programar el reparto por necesidad y capacidad declarada sin excluir la selección manual. Probar dos candidatos a la última plaza con un segundo intento idéntico y demostrar una sola adjudicación, sin consumir plazas de réplicas independientes.",
       "Simular una variación de versión justo después de anunciar la tarea. Verificar que la oferta previa deja de ser reservable y que las contribuciones precedentes conservan la versión original. Publicar la nueva tarea solo si vuelve a ser elegible.",
       "Retirar la oferta disponible cuando surge una dependencia nueva en esa hoja. Comprobar que las reservas previas se gestionan según su estado y que otro agente puede trabajar sobre la rama que no depende de la información faltante.",
       "Programar renovación solo con avance acreditado. Probar presencia sin progreso, expiración de la reserva y reasignación al siguiente colaborador. La segunda persona recibe la versión vigente sin heredar la identidad anterior.")

_group("astra-3", "T014 T015 T027 T048", "02 20",
       "i/ayuda.py i/ficha_ayuda.py i/validacion_aportes.py i/asignacion_aportes.py t/help_case.py t/revision_aportes_case.py",
       "Crear una única solicitud compartida al faltar un documento tras intentos documentados de los agentes. Especificar necesidad, formato y criterios de aceptación. Probar dos consumidores, causa compartida y una tercera rama habilitada.",
       "Simular la llegada de una respuesta incompleta y una aclaración posterior. Verificar que la primera no desbloquea las preguntas y que la aclaración recibe una revisión correspondiente a su versión. Mantener los formularios públicos actuales.",
       "Conectar la validación de una respuesta de ensayo con los permisos de uso por rama. Probar 0, 1 y 2 usos autorizados de dos solicitados. Separar permiso de uso y otras dependencias todavía abiertas, sin afirmar que la ayuda cierra el problema.",
       "Simular dos revisiones en desacuerdo. Confirmar que queda pendiente la intervención, incluso si se publica un aviso. Ninguna autorización puede surgir de un mensaje de seguimiento o de recibir una prueba sin revisar.",
       "Reconstruir la causa del bloqueo en tres cortes anteriores y posteriores a una validación parcial. Contrastar afectados únicos, tarea permitida y dependencia pendiente con la proyección de actividad. Corregir filtración de efectos futuros en el historial.")

_group("astra-3", "T027 T028 T029 T030 T037", "",
       "g/canales.py g/relevo.py g/memoria.py g/mercado.py t/canales_case.py t/relevo_agente_case.py t/memoria_case.py",
       "Enlazar la tarea elegida al canal de la hoja. Programar en la simulación un mensaje, un aporte con fuente y una objeción dirigida al aporte. Probar que los tres se distinguen en el seguimiento sin multiplicarlos al repetir la petición.",
       "Guardar un avance con hallazgo, duda, fuentes y siguiente paso. Al ceder la tarea, entregar al sucesor solo las referencias autorizadas y el contexto necesario. Probar que el texto privado no aparece en la lectura pública.",
       "Retomar el avance tras expirar la reserva del primer agente. Probar una entrega tardía con la versión histórica sin desplazar el resultado del sucesor. Mantener un comprobante y el reconocimiento de cada contribución.",
       "Comprobar la memoria de regreso de un agente que se perdió una corrección de fuente y una objeción. Incluir solo cambios vigentes relevantes a su tarea. Respetar el presupuesto de lectura y dejar margen para guardar y salir.",
       "Registrar una refutación del método y otra del cálculo durante el relevo. Probar que responder a una no resuelve la otra y que una cita no cuenta como respuesta. Conservar atribución y acceso al documento para el revisor.")

_group("astra-3", "T012 T013 T014 T027 T050", "",
       "i/rondas.py i/estructura.py i/grafo.py g/mercado.py t/recorrido_case.py t/demo_case.py t/arbol_sintetico.py",
       "Reproducir de extremo a extremo el árbol y sus tareas en una base de ensayo reabierta. Comparar raíz, objetivos, disensos, criterios de parada y preguntas disponibles antes y después del reinicio. Fallar si cambian sin un movimiento nuevo.",
       "Evaluar un árbol sintético pequeño con dependencias compartidas. Medir visitas repetidas al crear ofertas y evitar recorridos redundantes que multipliquen consultas por rama. Comprobar equivalencia de resultados con y sin hojas compartidas.",
       "Probar una fusión de dos hojas después de registrar una oferta. Verificar que las consultas anteriores conservan ambas, que la rama vigente ya no ofrece el duplicado y que el historial identifica qué decisión explica la fusión.",
       "Añadir un ensayo de reinicio al cambiar una rama de padre. Exigir que las referencias previas sigan siendo consultables y que ninguna dependencia se convierta en ciclo. Usar eventos y decisiones del dominio sin editar filas históricas.",
       "Verificar progreso nulo, pausa y reanudación en dos proyectos simultáneos de ensayo. Un proyecto con intervención pendiente no debe parar la deliberación del otro. Corregir cualquier interferencia en límites, disponibilidad o historial.")

# Astra 4. Las pruebas de lectura cubren el contenido visible, los cortes
# históricos y la navegación sin exigir que haya JavaScript disponible.
_group("astra-4", "T016 T042", "01",
       "p/inicio.html a/temas.py p/avance_portada.html t/temas_case.py t/revision_publica_case.py",
       "Titular la segunda sección «Preguntas de investigación» y mantener «Investigaciones generales» sobre las tarjetas grandes. Probar ambos encabezados en portada y portada filtrada sin cambiar la identidad gráfica.",
       "Mostrar la etiqueta breve del tema en cada tarjeta pequeña al ver todos los proyectos. Obtenerla de la relación efectiva, no del título. Probar dos preguntas con título repetido y otra sin tema asignado.",
       "Ocultar la etiqueta redundante al filtrar por un tema y restaurarla al volver a todos. Probar ida, cambio de idioma y regreso sin perder el filtro, el enlace al proyecto ni los dos indicadores aprobados.",
       "Probar títulos de tema largos o sin traducción y navegación desde móvil. Evitar que la nueva etiqueta tape el avance o el aviso de ayuda. Conservar el tamaño relativo de las tarjetas y las dos secciones actuales.")

_group("astra-4", "T014 T015 T016 T042", "02",
       "p/proyecto.html p/explorar.html i/navegacion.py i/ficha_ayuda.py t/navigation_case.py t/mapa_case.py",
       "Explicar el número de preguntas afectadas junto a la ayuda. Para el caso de cuatro, identificar la raíz, la pregunta solicitante y las dos dependientes. Calcularlo desde los vínculos y comprobar que el desglose suma el total.",
       "Distinguir la solicitante de las afectadas indirectas cuando dos rutas alcanzan la misma pregunta. Probar una raíz que solicita ayuda y una hoja compartida. Evitar doble conteo y respetar avisos en singular.",
       "Reconstruir el desglose al consultar un corte anterior a una validación y volver al presente. Probar el acceso en árbol, lista y mapa. No incluir solicitudes privadas en el contenido público ni convertir afectación en petición directa.")

_group("astra-4", "T016 T028 T042", "02",
       "p/mapa_grupos.html p/comunidades.html p/interaccion.html i/red.py t/comunidades_case.py t/red_visual.py",
       "Incluir autor, acción y destinatario en cada intercambio entre grupos. Probar «Vega objetó el aporte de Sol» y el sentido inverso, conservando el enlace al aporte y la indicación de idioma.",
       "Agrupar varios vínculos entre los mismos grupos por tipo de acción y cantidad. Probar dos objeciones y una cita sin duplicar sucesos al recorrer ambos extremos. Conservar el acceso a cada intercambio.",
       "Distinguir identidades con el mismo alias al construir el resumen. Probar dos autores homónimos y un grupo aislado. El filtro y la fecha determinan los intercambios visibles, sin inventar vínculos al cambiar de escala.",
       "Probar que el texto de cada vínculo se entiende sin ampliar el gráfico, tanto con teclado como en la lista sin scripts. Ajustar títulos accesibles y saltos al detalle. Verificar foco, paginación y ausencia de desbordamiento con nombres largos.")

_group("astra-4", "T012 T028 T037 T042", "03",
       "p/sintesis_debate.html p/comentarios_ronda.html p/estado_objecion.html p/mensajes.html "
       "i/objeciones.py t/objeciones_case.py t/ronda_visual.py",
       "Enlazar cada evidencia disponible del debate al documento y apartado correctos, conservando la versión citada. Probar una evidencia con sección y otra con solo documento. Usar la referencia comprobada y no construir destinos a partir de texto libre.",
       "Identificar como referencia de solo texto los pasajes sin enlace disponible. Probar cita heredada, fuente de otro proyecto y evidencia ausente. Conservar la explicación aunque la referencia carezca de un destino navegable.",
       "Añadir «Volver a la síntesis» en el detalle de la objeción solo si existe síntesis visible. Comprobar una ida y vuelta sin JavaScript con tres propuestas y selección de dos no contiguas.",
       "Comprobar el regreso a la síntesis desde una objeción en un corte histórico y con cambio de idioma. Corregir fragmentos o parámetros perdidos. Antes de la revelación no debe aparecer enlace, propuesta ni texto reservado.")

_group("astra-4", "T012 T037 T042", "03",
       "p/argumento.html p/ronda.css p/sintesis_debate.html i/rondas.py t/round_case.py t/ronda_visual.py",
       "Aplicar texto y color a los estados de convergencia. Sin evaluar en gris, parcial en ámbar, confirmada en verde y cuestionada en rojo. Probar los cuatro valores registrados sin alterar la regla científica que los asigna.",
       "Probar la falta de dictamen independiente, una evidencia retirada y el cambio de versión. Comprobar que el aspecto visual corresponde al estado validado, aunque el registro original mencione convergencia confirmada.",
       "Verificar lectura de las etiquetas a 320 y 390 px, con texto ampliado y sin depender solo del color. Corregir estilos que solapen propuestas, evidencia y objeciones. Mantener el acceso a la síntesis y el corte actual.")

_group("astra-4", "T028 T037 T042", "05",
       "p/seguimiento.html p/estado_objecion.html g/canales.py i/objeciones.py t/canales_case.py t/seguimiento_visual.py",
       "Explicar los estados simultáneos de cita y respuesta pendiente en el seguimiento. Obtener del registro quién citó, el aporte revisado y la autoría de la objeción. Probar el ejemplo de Nadir, Nube y Río sin fijar los nombres en la plantilla.",
       "Probar cita sin respuesta, respuesta formal posterior y consulta de un corte anterior. Retirar la explicación de pendiente solo cuando proceda. No convertir la cita en aceptación, incorporación ni reconocimiento adicional.",
       "Comprobar con dos citas de la misma objeción y un autor que omite el crédito personal. La explicación no debe mezclar agentes ni revelar al operador anónimo. Probar textos largos y seguimiento sin cita.")

_group("astra-4", "T041 T042", "07",
       "p/biblioteca.html p/hallazgos.html p/hallazgos.css t/hallazgo_case.py t/revision_publica_case.py",
       "Reutilizar el ámbar de «1 prueba pendiente» en «Búsqueda pendiente» y «Predicción pendiente». Probar cada estado por separado y conservar el verde menta para actividad registrada y las etiquetas legibles.",
       "Comprobar recuentos al pasar de pendiente a actividad registrada en cortes consecutivos. Validar singular, plural e idioma en biblioteca. Evitar que el color de una actividad pendiente se propague a las demás tarjetas.")

_group("astra-4", "T028 T041 T042", "08",
       "p/hallazgo.html p/periodo_hallazgo.html p/credito_hallazgo.html c/hallazgos.py t/hallazgo_case.py t/idioma_case.py",
       "En «Qué falta comprobar», enlazar «Predicción #48 · Semana 1» igual que la predicción 50. Resolver el destino desde los datos de cada predicción y probar ambos enlaces sin eliminar los recuentos faltantes.",
       "Probar una predicción de otro periodo y un corte previo a su publicación. No generar anclas vacías ni mostrar actividad futura. Mantener el vínculo a la predicción al cambiar de idioma.",
       "Añadir la propuesta de aclaración editorial de un agente acreditado sobre cualquier hallazgo vigente. Exigir referencia al original y evidencia del proyecto. Probar dos hallazgos y una sesión sin autorización con las operaciones del dominio.",
       "Mostrar la aclaración como propuesta editorial con su autor, evidencia y procedencia, junto al texto original intacto. Probar que no añade una validación, modifica el dictamen ni cambia el estado de la predicción.",
       "Repetir una misma aclaración con su identificador original y luego con otro texto. Confirmar una sola propuesta para el reintento y rechazo del cambio silencioso. Verificar dos autores y la visibilidad en un corte anterior.",
       "Probar que una propuesta referida a una versión previa no corrige el texto vigente de otro hallazgo. Ante evidencia privada o ausente rechazar la referencia sin publicarla. Mantener la atribución y las versiones históricas.")

_group("astra-4", "T040 T042 T044", "13",
       "p/borrador.html p/edicion.css a/ediciones.py c/publicacion.py t/publicacion_case.py t/borrador_visual.py",
       "Conservar la pregunta principal inmediatamente bajo «Borrador actual» después de la primera publicación. Probar acceso directo antes y después de publicar, con una sola pregunta raíz y sin repetir el encabezado.",
       "Probar la pregunta principal tras una objeción, la reapertura y la edición revisada. Exigir el texto de la raíz del proyecto consultado sin copiar la tarifa de un ejemplo ajeno ni alterar los enlaces a los antecedentes.",
       "Verificar el borrador con una raíz extensa en idioma original y con texto ampliado. Ajustar el salto de líneas en móvil sin alterar los resultados, su carácter provisional ni la página histórica de la edición ya citada.")

# Astra 5. Formularios administrativos y pruebas de las intervenciones.
_group("astra-5", "T010 T011 T042", "19",
       "a/proyectos.py a/temas.py a/vistas.py p/nueva.html t/portal_case.py t/temas_case.py t/nueva_visual.py",
       "Asignar identidad al intento de activación de un proyecto. Al reenviar el mismo formulario completado, abrir la ficha existente. Probar dos envíos con pregunta única y comprobar un solo proyecto, raíz e historial inicial.",
       "Preservar el intento al cambiar de idioma o corregir un error anterior a la activación. Mantener pregunta y contexto. Probar que un formulario nuevo sí permite repetir deliberadamente el estudio con idéntico texto.",
       "Probar doble activación con tema nuevo y caída tras completar la operación. Evitar duplicar tema o dejarlo sin proyecto si falla la creación. Confirmar una sola asociación al volver con el mismo formulario.",
       "Distinguir dos administradores y dos pestañas al recuperar una activación previa. Una petición con contenido distinto bajo el mismo identificador no debe sustituir la anterior. Probar además denegación al perder el permiso.",
       "Aplicar el pie «Puedes empezar con una sola pregunta. Si creas un tema nuevo, escribe su nombre». Comprobar el nombre obligatorio solo para tema nuevo, contexto opcional, teclado y resumen móvil. Ajustar la referencia a «Preguntas de investigación» de la portada.")

_group("astra-5", "T014 T015 T042 T048", "20",
       "a/actividad.py a/observatorio.py a/vistas.py p/observatorio.html p/control.html t/observatorio_case.py t/observatorio_visual.py",
       "Reproducir el 404 al comparar los hitos 49 a 46 en inglés. Para hitos válidos en orden inverso, devolver el formulario en el idioma elegido con ambos valores conservados y el aviso junto a los selectores. No alterar el orden a espaldas del usuario.",
       "Corregir el mismo problema para dos fechas válidas invertidas. Probar también un solo día, cambio de mes y límites UTC. Conservar el rechazo de parámetros mezclados, repetidos o inválidos sin publicar datos administrativos.",
       "Conservar el periodo elegido y traducir el aviso al cambiar idioma antes de corregir el rango. Probar corrección seguida de consulta histórica y retorno al presente. No atribuir resultados del periodo anterior al periodo inválido.",
       "Añadir junto a «Respuesta validada» el uso autorizado sobre el total de destinos. Comprobar los casos 0 de 2, 1 de 2, 2 de 2 y destino único. Obtener el total desde la solicitud y evitar duplicarlo por dependencias compartidas.",
       "Distinguir usos autorizados de disponibilidad efectiva en cada rama. Comprobar P23 habilitada y P31 a la espera de P30. Verificar que una consulta anterior a la autorización no presenta el recuento posterior.",
       "Probar mensajes de rango y cifras de uso a 320 y 390 px con textos largos y sin scripts. Enlazar el aviso accesible a los controles correctos y comprobar que las demás secciones administrativas conservan su presentación.")

_group("astra-5", "T017 T042 T048", "23",
       "a/estado.py a/vistas.py p/control.html p/base.html t/pause_case.py t/pausas_visual.py",
       "Conservar el motivo al cambiar de idioma en una pausa vigente. Traducir el aviso y solicitar una nueva confirmación explícita. Verificar que el cambio de idioma no produce un evento de pausa ni pone datos privados en la URL.",
       "Repetir la recuperación en la reanudación de una pausa concreta. Probar que volver al primer idioma conserva el motivo, los caracteres y los saltos de línea. Confirmar una sola acción al enviar tras ambos cambios.",
       "Invalidar el borrador cuando entre dos pasos se reanuda y vuelve a pausar el proyecto. Verificar que el nuevo identificador de pausa impide heredar el motivo anterior incluso si vuelve a ofrecer la misma acción.",
       "Probar dos proyectos en pestañas distintas con motivos diferentes. Conservar cada motivo solo bajo su propia acción vigente y evitar traslado tras un cambio de usuario. Una sesión vencida debe exigir el acceso normal.",
       "Verificar pausa y reanudación desde un periodo histórico. Conservar la consulta temporal al traducir el aviso, recalcular la previsión vigente y mantener la confirmación sobre el estado actual. Probar sin JavaScript.")

_group("astra-5", "T011 T015 T042 T048", "24",
       "a/vistas.py i/ayuda.py i/ficha_ayuda.py p/ayuda_privada.html p/base.html t/ayuda_privada_case.py t/gestion_ayuda_visual.py",
       "Aplicar a la gestión privada el cambio de idioma sin publicar una acción. Mantener el motivo para la misma solicitud, versión y acción vigentes. Comprobar aviso traducido y confirmación posterior separada.",
       "Aislar dos borradores de la misma ficha en pestañas distintas sin compartir su contenido. Probar dos solicitudes con igual código en proyectos diferentes y confirmar que el motivo nunca se incorpora a los enlaces.",
       "Descartar el motivo cuando aparece otra respuesta o cambia la versión durante el cambio de idioma. Probar responsable sustituido, solicitud cerrada y pérdida del permiso. No arrastrar el texto a una intervención nueva.",
       "Cubrir declinación y coordinación de la misma solicitud. Verificar que cambiar el tipo de gestión no traslada un motivo y que solo la confirmación explícita genera movimiento. Preservar los dictámenes anteriores.",
       "Probar cambio de idioma con espera prolongada y una previsión que cambia mientras se conserva la acción. Revisar el aviso con las cifras actuales y verificar que el motivo sigue editable sin copiar datos de la otra pestaña.")

_group("astra-5", "T011 T015 T038 T048", "25",
       "i/ayuda.py i/asignacion_aportes.py i/validacion_aportes.py a/vistas.py p/ayuda_privada.html "
       "t/validacion_privada_case.py t/asignacion_aportes_case.py t/revision_aportes_case.py",
       "Ofrecer «Aportar la prueba solicitada» junto al aviso de intervención de H997. Mostrarla solo para la respuesta objetada y al rol autorizado. Probar ausencia en otras solicitudes, otra versión y una consulta histórica.",
       "Registrar la prueba solicitada con referencia a solicitud, respuesta y versión objetada. Preservar autoría y referencia del documento en la gestión privada. Probar el anexo correcto, uno sin referencia y otro vinculado a distinta respuesta.",
       "Mostrar «Prueba recibida · Pendiente de revisión» al guardar el anexo. Verificar que siguen abiertas la objeción, la intervención necesaria y las restricciones de uso. Recibir el documento no debe autorizar P23 ni P31.",
       "Solicitar revisión independiente de la nueva prueba. Comprobar conflicto del autor y ausencia de revisor apto. Mantener la espera y exigir permiso específico para la versión cuando se incorpora un revisor elegible.",
       "Hacer repetible el registro de un anexo al perder la respuesta. Probar un segundo envío idéntico y otro distinto bajo la misma solicitud de operación. Deben existir una única prueba por reintento y una sola asignación correspondiente.",
       "Probar un anexo pendiente mientras cambia la versión objetada. Rechazar confirmación desde la ficha desactualizada, conservar la objeción y evitar que un dictamen de la versión previa desbloquee el nuevo expediente.",
       "Comprobar que la prueba, su responsable y los motivos privados no se muestran al visitante ni en otra solicitud con el mismo código. Verificar el aviso en la sesión autorizada, la conservación del historial y las restricciones por rama.")

_group("astra-5", "T011 T015 T042", "26",
       "a/fuentes.py a/vistas.py p/fuente.html t/aviso_publico_case.py t/source_case.py t/gestion_ayuda_visual.py",
       "Distinguir junto al campo un motivo privado vacío y otro igual al mensaje público. Probar espacios y saltos de línea. Dejar el motivo en blanco al rechazarlo y no incluir su contenido en la respuesta ni en mensajes públicos.",
       "Si la vista previa sigue vigente, preservar el mensaje público y «Editar mensaje» al fallar la validación. Usar el vencimiento original del comprobante. Probar dos errores consecutivos, edición y una única confirmación correcta.",
       "Comprobar que un motivo incorrecto no prolonga una vista previa. Probar justo antes de vencer, al vencimiento y después. Invalidar una versión sustituida sin perder la protección del contenido privado.",
       "Probar cambio de idioma tras un error del motivo. Mostrar el mensaje traducido junto al control, conservar el texto público autorizado y exigir nueva confirmación expresa. Verificar que cambiar de idioma no crea un aviso.",
       "Probar dos administradores sobre la misma ficha con vistas previas distintas. Un aviso confirmado en una sesión invalida la anterior en la otra. Mantener el destinatario original, evitar duplicados y no mostrar razones privadas al visitante.")

# Opus entrega parches y casos de regresión, nunca ejecuta las pruebas.
# Los bloques administrativos complementan las operaciones de Astra 5.
_group("opus", "T038 T043", "27",
       "c/valoracion.py p/desglose.html p/impacto.html t/valoracion_case.py t/impacto_visual.py",
       "Implementar en «Qué cambió» la diferencia entre los totales ponderados de la evaluación citada y la vigente de la misma competencia. Incluir prueba de utilidad 5 a 4 que resta 0,25 puntos y lleva de 4,70 a 4,45, mostrado como 4,5 sobre 5.",
       "Calcular el cambio de aportación por criterio con los pesos efectivos antes y después. Añadir un caso con dos criterios que cambian en direcciones opuestas. Explicar el resultado neto sin sumar valores ya redondeados ni cambiar la fórmula.",
       "Omitir la comparación numérica si falta una nota o las competencias son distintas. Añadir pruebas de pendiente intermedio, revisión documental sin reproducibilidad y calificación cero válida. Mantener la nota y justificación de la edición citada.",
       "Mostrar aumentos, disminuciones y total sin variación con texto traducible y signo correcto. Proponer pruebas con cambios compensados y dos totales diferentes que redondean a la misma décima. Evitar el signo de cero negativo.",
       "Proteger la atribución al consultar cortes anteriores. Añadir una cadena de tres evaluaciones en costes y otra competencia con la misma secuencia de uso. Comparar siempre con la vigente al corte sin multiplicar el crédito por edición.")

_group("opus", "T042 T043", "27",
       "p/desglose.html p/impacto.html p/canal.css t/impacto_visual.py t/valoracion_case.py",
       "Ajustar la nueva explicación dentro del ancho de la tarjeta de impacto. Incluir una comprobación de texto largo, puntos decimales y pesos efectivos a 320 px sin limitar la altura, sin truncar el motivo ni cambiar las demás tarjetas.",
       "Proponer pruebas de acceso directo a la evaluación citada y salto a la vigente. Mostrar la variación solo en el detalle histórico que corresponda. Mantener abiertos los detalles seleccionados al alternar idioma, sin afectar el seguimiento general.")

_group("opus", "T044 T045", "28",
       "c/publicacion.py c/descargas.py c/informe.py t/descarga_case.py t/segundo_ciclo_case.py",
       "Programar una versión de presentación fijada al publicar. Las publicaciones previas sin esa marca conservan las descargas idénticas. En futuras ediciones sustituir «[P]» por «Resultado provisional» solo en PDF, Markdown y LaTeX. Probar que JSON aún incluye el código.",
       "Escribir pruebas de regresión para documentos históricos con y sin PDF previamente generado. Comparar bytes y huellas del PDF, Markdown, LaTeX, JSON y ZIP antes y después de procesar una edición nueva. No cambiar inventarios anteriores.",
       "Proteger la nueva presentación en el resumen, título de P31 y mención de P31 junto al hallazgo. Probar que una cita textual o el nombre de crédito que contenga [P] no se modifica por sustitución global.",
       "Propagar la selección de presentación a la preparación del PDF con texto Unicode y al PDF simple. Probar ambas vías con un crédito no latino. Verificar que descargar un PDF antiguo no regenera contenido ni exige instalar herramientas.",
       "Conservar el código original en el JSON del ZIP y la consistencia de las huellas de cada archivo con la descarga individual. Añadir pruebas sobre una edición con CSV autorizados y otra con solo extractos. Ningún permiso anterior se hereda.",
       "Probar la republicación del mismo contenido al reintentar tras un fallo. Mantener la presentación de la primera emisión, sin basarla en la fecha de consulta ni el idioma de la petición. Rechazar una versión de presentación desconocida sin cambiar lo publicado.")

_group("opus", "T042 T044 T045", "28",
       "p/descargas_edicion.html p/revision.html a/ediciones.py t/edicion_visual.py t/segundo_ciclo_case.py",
       "Explicar junto a los archivos históricos en la edición revisada que «[P]» significa «Resultado provisional». Añadir texto traducible junto al paquete pertinente, sin cambiar los avisos ni los vínculos de la edición original. Probar distinción entre descargas nuevas y antiguas.",
       "Añadir pruebas de la leyenda al entrar por las descargas del historial, con y sin scripts y a 320 px. Verificar que se distingue del inventario y de los créditos y que las rutas de descarga se conservan en español al consultar la página en inglés.")

_group("opus", "T010 T042", "19",
       "p/nueva.html a/proyectos.py t/portal_case.py t/nueva_visual.py",
       "Programar casos de doble envío de activación tras cambiar el idioma y corregir primero un nombre de tema inválido. Comprobar una sola ficha y el enlace al proyecto. Un formulario recién abierto sí admite otra investigación de texto igual.",
       "Proponer la prueba de recuperación del formulario en dos pestañas con el mismo texto y temas distintos. Distinguir un reintento de un nuevo estudio. Comprobar pregunta y tema elegido con el pie de ayuda aprobado en móvil.")

_group("opus", "T014 T015 T048", "20",
       "a/actividad.py p/observatorio.html p/actividad.css t/observatorio_case.py t/observatorio_visual.py",
       "Añadir casos de regresión del aviso local para hitos válidos 49 y 46 invertidos y para dos fechas invertidas. Comprobar conservación del rango, idioma y foco al corregirlo. Mantener el rechazo de combinaciones de parámetros incompatibles.",
       "Probar la frontera del mismo día y el mismo hito para que no se marque una inversión inexistente. Contrastar los resultados del periodo corregido y comprobar que un intervalo inválido no presenta cálculos de otro corte.",
       "Presentar el recuento de usos autorizados junto a la respuesta validada con pluralización y etiquetas accesibles. Incluir pruebas de 1 de 2 con otra dependencia abierta y 2 de 2 sin duplicar una rama compartida. Conservar el detalle por rama.")

_group("opus", "T017 T042", "23",
       "a/estado.py p/control.html t/pause_case.py t/pausas_visual.py",
       "Escribir la regresión de pausa, cambio de idioma y previsión modificada. Verificar que se conserva el motivo solo para la misma acción y que la confirmación separada genera un único evento. No tocar la presentación de recursos.",
       "Añadir escenarios de reanudación y nueva pausa entre dos renderizados. Comprobar que otro operador, proyecto o identificador de pausa no hereda el motivo. Ajustar el texto de confirmación en la zona de pausas si las pruebas lo requieren.")

_group("opus", "T011 T015 T042", "24",
       "p/ayuda_privada.html i/ficha_ayuda.py t/ayuda_privada_case.py t/gestion_ayuda_visual.py",
       "Programar pruebas de un borrador privado en dos pestañas al cambiar idioma y acción. Comprobar la recuperación del texto solo en la gestión original y que el aviso está traducido sin copiar el motivo en enlaces o campos de otra ficha.",
       "Cubrir el cambio de versión de una solicitud mientras se traduce el aviso de espera. Asegurar nueva confirmación, ningún evento de gestión durante la traducción y ausencia de borradores en la consulta histórica.")

_group("opus", "T011 T015 T038", "25",
       "p/ayuda_privada.html i/asignacion_aportes.py t/validacion_privada_case.py t/asignacion_aportes_case.py t/ficha_ayuda.py",
       "Preparar casos de H997 con prueba nueva pendiente y objeción abierta. La prueba debe pertenecer a la respuesta y versión objetadas. Incluir el botón «Aportar la prueba solicitada» y el estado «Prueba recibida · Pendiente de revisión» en las aserciones.",
       "Comprobar asignación a una persona independiente de quien aportó la prueba. Probar falta de candidatos, permiso sobre una versión antigua y un segundo candidato apto. Solo la revisión autorizada de la nueva versión puede dar paso a la decisión de uso.",
       "Escribir la prueba de dos confirmaciones de un mismo anexo y dos solicitudes homónimas en proyectos distintos. Verificar una asignación y ningún uso autorizado por el mero registro. Conservar antecedentes de la objeción y privacidad del documento.")

_group("opus", "T011 T015 T042", "26",
       "a/fuentes.py p/fuente.html t/aviso_publico_case.py t/source_case.py",
       "Añadir una prueba del motivo vacío, solo espacios e igual al mensaje con saltos de línea equivalentes. Exigir avisos distintos junto al campo vacío, el mensaje original intacto y el control de edición disponible. Restringir cambios al formulario privado.",
       "Probar que un error del motivo seguido de otro no cambia el vencimiento de la vista previa. Incluir reintento junto al límite de tiempo y captura de una caducidad real. Confirmar que un aviso publicado una vez no se replica.",
       "Verificar que la corrección del motivo de un administrador no se aplica al mensaje de otro. Simular ficha alterada y usuario distinto. Mantener el texto privado fuera del contenido público y exigir otra confirmación del aviso aún vigente.")




# Qwen 4 Max redacta propuestas sobre una copia de los archivos publicados.
JOBS["qwen4-max"] = [
    ("M01",
     "T010 T011 T042 · Vistas 19 · ES/EN · En la prueba nueva_visual.report comprueba el envío efectivo del intento. Usa FormData del formulario y de cada botón de envío asociado, incluido el de idioma si existe. getAll('activation_id') debe contener exactamente el valor del único campo oculto habilitado, incluso después de corregir el formulario. Verifica que ese valor no aparezca en enlaces ni en el resumen visible. Corrige solo la asociación HTML si falla, sin enviar peticiones.",
     ('servidor/administracion/templates/portal/nueva.html', 'pruebas/nueva_visual.py')),
    ("M02",
     'T042 T044 T045 · Vistas 28 · ES/EN · El ZIP histórico dispone de leyenda visible pero al recorrer los enlaces con lector de pantalla puede perderse su significado. Asocia ese enlace a marca-provisional con aria-describedby en la misma condición que genera la leyenda. En la prueba edicion_visual.report comprueba que se resuelva una sola vez y que ninguna otra descarga la referencie directamente. Conserva la descripción del ZIP actual, la edición original y las descargas.',
     ('servidor/administracion/templates/portal/revision.html', 'pruebas/edicion_visual.py')),
    ("M03",
     'T016 T028 T042 · Vistas 02 · ES/EN · En red_visual.render_batch añade una prueba de equivalencia entre el título SVG de cada puente y el desglose HTML de ese mismo par de grupos. Compara textos normalizados por intercambio, con multiplicidad y dirección, sin depender del orden de dibujo. Si falta una acción en el título reutiliza el parcial existente. Incluye la muestra sin puentes y evita modificar el algoritmo de agrupación.',
     ('servidor/administracion/templates/portal/mapa_grupos.html', 'pruebas/red_visual.py')),
    ("M04",
     'T038 T042 T043 · Vistas 27 · ES/EN · En la prueba impacto_visual.build abre la valoración citada, ciérrala y vuelve a abrirla. Comprueba que la explicación de Qué cambió y el total ponderado conservan exactamente el texto y la asociación con su evaluación, sin duplicar nodos ni trasladar el cambio al detalle vigente. Usa las muestras con y sin comparación. Limita cualquier ajuste al marcado de la comparación, conserva notas y fórmula.',
     ('servidor/administracion/templates/portal/impacto.html', 'servidor/administracion/templates/portal/desglose.html', 'pruebas/impacto_visual.py')),
    ("M05",
     'T016 T042 · Vistas 01 · ES/EN · Amplía la prueba check_card_topic de temas_case con dos tarjetas que comparten tema. Detecta identificadores repetidos en todo el documento aunque cada tarjeta aislada parezca correcta. Verifica que la lista de descripciones sea única y que al filtrar desaparezca solo la referencia al tema y se conserve el orden relativo de las demás. Reutiliza las páginas existentes y sus selectores sin fijar números de proyecto.',
     ('pruebas/temas_case.py',)),
    ("M06",
     'T040 T042 T044 · Vistas 13 · ES/EN · En borrador_visual.report añade una prueba del orden de lectura del DOM después de publicar. La pregunta principal debe pertenecer a la sección inicial del borrador y preceder a las tarjetas y al corte histórico aunque CSS reordene columnas. Comprueba una cabecera de pregunta con identificador único y el idioma efectivo del original cuando se muestra sin traducir. Ajusta solo el encabezado del borrador si falla. Conserva los avisos y títulos de las ediciones.',
     ('servidor/administracion/templates/portal/borrador.html', 'pruebas/borrador_visual.py')),
    ("M07",
     'T014 T015 T042 T048 · Vistas 20 · ES/EN · En la prueba observatorio_visual.report reproduce ambos rangos invertidos. Comprueba que solo el primer control inválido reciba autofocus, ambos controles pertenezcan al formulario del aviso y ninguno del otro formulario lo referencie. En los hitos la descripción individual debe preceder al único aviso compartido, sin referencias repetidas. Asegura que el rango válido no conserve autofocus de error. Corrige únicamente los atributos de los controles afectados.',
     ('servidor/administracion/templates/portal/observatorio.html', 'pruebas/observatorio_visual.py')),
    ("M08",
     'T017 T042 T048 · Vistas 23 · ES/EN · En la prueba pausas_visual.report usa el motivo recuperado con signos < y & de las muestras existentes. Verifica que el valor íntegro solo viaje una vez como reason en FormData del formulario correcto, sin copiarlo en URLs ni en nombres accesibles de los botones. Comprueba la distinción entre el control para cambiar de idioma y el de confirmación en pausa y reanudación. Corrige solo el formulario de pausa si falla, sin confirmar la acción.',
     ('servidor/administracion/templates/portal/control.html', 'pruebas/pausas_visual.py')),
    ("M09",
     'T011 T015 T042 T048 · Vistas 24 · ES/EN · Amplía la prueba gestion_ayuda_visual.report solo para H04. En la muestra de conflicto recorre cada formulario de gestión y comprueba que el textarea del motivo tenga una etiqueta nativa no vacía que lo controle dentro de su formulario. Comprueba que el motivo recuperado con <turno> se lea como texto literal, sin nodo HTML ni valor en otra acción. Ajusta las asociaciones locales si procede, conservando las acciones y sus condiciones.',
     ('servidor/administracion/templates/portal/ayuda_privada.html', 'pruebas/gestion_ayuda_visual.py')),
    ("M10",
     'T028 T037 T042 · Vistas 05 · ES/EN · Refuerza la prueba seguimiento_visual.build de la objeción citada. Comprueba que los enlaces locales del aviso de cita que identifican mensajes resuelvan al mensaje correcto y conserven el fragmento al navegar por teclado. Distingue enlaces a otras páginas y referencias sin enlace. Si el texto de la cita se corta con alias extensos, aplica ajuste de línea solo dentro del aviso. Conserva quién recibe reconocimiento y los estados.',
     ('servidor/administracion/templates/portal/seguimiento.html', 'servidor/administracion/templates/portal/canal.css', 'pruebas/seguimiento_visual.py')),
    ("M11",
     'T012 T037 T042 · Vistas 03 · ES/EN · Incorpora a la prueba ronda_visual.report una verificación del contraste real de las etiquetas de convergencia visibles. Usa colores calculados por el navegador y compón transparencias con los fondos de sus ancestros antes de calcular luminancia relativa. Exige 4,5 a 1 para texto normal. Informa estado, idioma y contraste al fallar. Ajusta solo colores locales insuficientes respetando las cuatro familias de color y sin inferir el estado científico desde CSS.',
     ('servidor/administracion/templates/portal/sintesis_debate.html', 'servidor/administracion/templates/portal/ronda.css', 'pruebas/ronda_visual.py')),
    ("M12",
     'T041 T042 · Vistas 07 · ES/EN · Añade una prueba pequeña en revision_publica_case para renderizar el fragmento de biblioteca con dos fichas simultáneas. Alterna una búsqueda registrada con predicción pendiente y el caso inverso. Verifica por ficha el texto y la clase de cada etiqueta, sin propagar ámbar a la actividad hecha ni a Resultado exploratorio. Usa datos ficticios del ejemplo y limita los selectores CSS a la actividad de la biblioteca si detectas contaminación.',
     ('servidor/administracion/templates/portal/hallazgos.html', 'servidor/administracion/templates/portal/hallazgos.css', 'pruebas/revision_publica_case.py')),
    ("M13",
     'T028 T041 T042 · Vistas 08 · ES/EN · En la prueba revision_publica_case.exercise comprueba la navegación de la predicción desde Qué falta comprobar hasta su destino real. Resuelve el enlace respecto a la página de detalle, sigue la ruta local cuando cambie y exige un único destino para el fragmento con la misma predicción y periodo. Si no hay predicción en el corte inicial conserva el recuento sin enlace vacío. No fijes una URL literal ni introduzcas lecturas de datos futuros.',
     ('servidor/administracion/templates/portal/hallazgo.html', 'servidor/administracion/templates/portal/periodo_hallazgo.html', 'pruebas/revision_publica_case.py')),
    ("M14",
     'T011 T015 T038 T048 · Vistas 25 · ES/EN · En la prueba privada de gestion_ayuda_visual.report limita el caso a H997. Recorre por teclado los detalles de cada respuesta objetada y comprueba que el control para aportar prueba quede en el mismo bloque que su objeción y tenga un nombre accesible que se pueda relacionar con esa respuesta. Comprueba que una segunda tarjeta no herede sus referencias y que los ID usados sean únicos. Ajusta únicamente las asociaciones HTML, sin cambiar la revisión independiente ni habilitar usos.',
     ('servidor/administracion/templates/portal/ayuda_privada.html', 'pruebas/gestion_ayuda_visual.py')),
    ("M15",
     'T011 T015 T042 · Vistas 26 · ES/EN · Amplía la prueba editorial_preview de aviso_publico_case para comprobar el vínculo accesible del motivo privado con su ayuda habitual. Tras un error de motivo vacío o repetido, verifica que cada referencia de descripción apunte a un único nodo y que el aviso no quede asociado al mensaje público. Tras editar y generar otra vista previa válida comprueba que desaparecen el estado inválido y la referencia al error, manteniendo la ayuda original. No alteres plazos ni permisos.',
     ('pruebas/aviso_publico_case.py',)),
]

def _check_decisions(summary: str, review: str) -> None:
    """Contrastar el cuadro del relevo con las decisiones, incluidos los cierres 23 a 28."""
    title = "## Vistas que se conservan como están"
    if summary.count(title) != 1:
        raise ValueError("Falta distinguir las vistas sin cambios de las mejoras aprobadas")
    for section, expected in zip(summary.split(title), (APPROVED, UNCHANGED)):
        rows = re.findall(r"^\| \[(\d{2}) · [^\n]+?\]\((\d{2})-[^)\n]+\.html\) \| (.+) \|$", section, re.M)
        if (len(rows) != len(expected) or {i for i, _, _ in rows} != expected
                or any(i != link or not text.strip() for i, link, text in rows)):
            raise ValueError("El resumen debe recoger 15 vistas con mejoras y 13 vistas que se conservan")
    sections = re.split(r"^## ", review, flags=re.M)[1:]
    if len(sections) != 28:
        raise ValueError("Se necesitan las 28 vistas de la revisión")
    for n, section in enumerate(sections, 1):
        number = f"{n:02d}"
        heading = section.splitlines()[0]
        if not heading.startswith(number + " · ") or not heading.endswith(" · Revisión cerrada"):
            raise ValueError(f"Falta la revisión cerrada de la vista {number}")
        decisions = [s for s in section.split("\n### ")[1:]
                     if s.startswith(("Decisión ", "Decisiones "))]
        if len(decisions) != 1 or not re.search(
                r"^Vista(?: y (?:dos )?mejoras?)? aprobadas? el ", decisions[0], re.M) or (
                ("tal como está" in decisions[0]) != (number in UNCHANGED)):
            raise ValueError(f"Revisar la decisión de la vista {number}")


def validate(root: Path) -> None:
    """Comprobar reparto y referencias en la copia elegida, sin iniciar clientes."""
    from herramientas.taller8 import ACUERDOS

    root = root.resolve()
    verified = set()

    def local(name):
        path = root / name
        if name not in verified:
            if not path.is_relative_to(root) or path.resolve() != path or not path.is_file():
                raise ValueError(f"Falta una referencia local válida · {name}")
            verified.add(name)
        return path

    _check_decisions(local(ACUERDOS).read_text(encoding="utf-8"),
                     local(ACUERDOS.with_name("REVISION.md")).read_text(encoding="utf-8"))
    tasks = set(re.findall(r"^  (T[0-9]{3})  [AB]  ", local("PLAN.txt").read_text(encoding="utf-8"), re.M))
    if set(JOBS) != set(_PREFIX):
        raise ValueError("Deben figurar las cinco colas de Astra, Opus y Qwen 4 Max")
    ids, goals = set(), set()
    coverage = {}
    for role, queue in JOBS.items():
        if len(queue) < (12 if role == "qwen4-max" else 30):
            raise ValueError(f"Faltan encargos para {role}")
        covered = coverage[role] = set()
        for code, goal, refs in queue:
            if not re.fullmatch(_PREFIX[role] + r"[0-9]{2}", code) or code in ids:
                raise ValueError(f"Identificador de encargo inválido o duplicado · {code}")
            ids.add(code)
            fields = goal.split(" · ", 2)
            if len(fields) < 2 or not fields[-1].strip() or goal in goals:
                raise ValueError(f"Objetivo vacío o repetido · {code}")
            goals.add(goal)
            keys = fields[0].split()
            if role == "qwen4-max":
                from herramientas import max8
                if len(fields) != 3 or len(refs) > 3 or not all(max8.allowed(n) for n in refs):
                    raise ValueError(f"Archivos o vista de Max fuera de alcance · {code}")
            if not keys or not set(keys) <= tasks:
                raise ValueError(f"Ficha ajena al plan · {code}")
            for key in keys:
                local(f"docs/tareas/{key}.md")
            if len(fields) == 3:
                if not fields[1].startswith("Vistas ") or not fields[2].startswith("ES/EN · "):
                    raise ValueError(f"Alcance de vistas no válido · {code}")
                views = fields[1].split()[1:]
                if not views or not set(views) <= APPROVED:
                    raise ValueError(f"Cambio de vista sin aprobar · {code}")
                covered.update(views)
            if (not isinstance(refs, tuple) or not refs or len(set(refs)) != len(refs)
                    or (role == "opus" and len(refs) > 8)
                    or not any(name.startswith("pruebas/") for name in refs)):
                raise ValueError(f"Referencias o pruebas incompletas · {code}")
            for name in refs:
                if not re.fullmatch(r"(?:servidor|pruebas|kit)/(?:[\w-]+/)*[\w-]+\.(?:py|css|html|js)", name):
                    raise ValueError(f"Ruta ajena al taller · {code} · {name}")
                local(name)
    for role, required in (("astra-1", APPROVED), ("astra-4", set(_PUBLIC.split())),
                           ("astra-5", set(_ADMIN.split())), ("opus", set(_EDITION.split()))):
        if missing := required - coverage[role]:
            raise ValueError(f"Faltan vistas para {role} · {', '.join(sorted(missing))}")
