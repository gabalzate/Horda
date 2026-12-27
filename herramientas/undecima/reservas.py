"""La Horda · regresiones de la undécima sobre contratos ya integrados.

Cada taller recibe una sola prueba existente. Los casos Django se incorporan
a un recorrido que ya ejecuta pruebas.test_portal. Las reservas no amplían
los permisos de escritura del producto ni son requisitos del recorrido.
"""

from herramientas.undecima import clientes


JOBS = {rol: [] for rol in (*clientes.CLAUDE, *clientes.EDITORS)}


def _caso(rol, codigo, fichas, previas, modulo, objetivo, criterio, *, portal=None):
    prueba = "pruebas.test_portal.PortalTests." + portal if portal else "pruebas." + modulo
    texto = (
        f"{fichas} · {objetivo} {criterio} "
        f"Verificación dirigida de Astra · {prueba}. "
        "Añade una regresión breve y determinista al recorrido existente con datos ficticios. "
        "Conserva el producto, las vistas, las pruebas anteriores y sus salidas. "
        "Si descubres un fallo, deja un caso reproducible y señala a Astra el comportamiento observado. "
        "Distingue una prueba propuesta de una ejecutada."
    )
    JOBS[rol].append((codigo, texto, (f"pruebas/{modulo}.py",), tuple(previas.split())))


_caso(
    "claude-kit", "E01", "T019 T023 T028", "J07 J09", "test_kit_entrada",
    "En EntryTests ejercita round_proposal de O07 con schema_version=2 y dos objetivos. "
    "Usa activities con objective_index, text y criterion. Tras el primer envío, simula que "
    "el transporte modifica una actividad de su copia y pierde la respuesta.",
    "La propuesta local conserva los criterios originales. Al reintentar explícitamente se "
    "envían las mismas actividades, reserva y request_id, y solo se devuelve request_id y sequence.",
)
_caso(
    "claude-kit", "E02", "T019 T023 T028", "J07 J09", "test_transportes",
    "En TransportTests usa depósitos consecutivos de dos sesiones en una sola conexión MCP "
    "vinculada a SECOND. Al segundo original devuelve por error el acuse válido del primero "
    "y luego su acuse correcto en un tercer mensaje solicitado por el cliente.",
    "Exige éxito, error RPC del segundo mensaje y recuperación en el tercero con sus respectivos "
    "identificadores RPC. No expongas el original ni confundas request_id con el id de transporte. "
    "Comprueba las tres llamadas exactas a collaborate sin reenvío implícito.",
)
_caso(
    "claude-autonomia", "E03", "T012 T013 T014", "J19 J27", "test_motor",
    "En MotorTests usa reading y step con dos refutaciones de objetivos distintos en secuencias "
    "6 y 7. Una resuelta y otra pendiente. Alterna cuál sigue abierta manteniendo el orden temporal.",
    "Una decisión con dissent vacío espera sin acuse en ambos órdenes. Registrar el disenso "
    "permite evaluar la decisión. Con ambas cerradas prueba que la segunda crítica no deja un "
    "bloqueo residual y que la lectura original no fue mutada.",
)
_caso(
    "claude-autonomia", "E04", "T012 T013 T028", "J09 J19", "test_criterios_ronda",
    "En ClaimTests compara tarifas en un mismo alcance y fecha con group_claims. Usa 30 €/h, "
    "0,5 EUR/min y 0,51 EUR/min, además de un importe fijo de 30 € con el mismo enunciado.",
    "Las dos primeras coinciden exactamente en 1/2 EUR/min. La tercera mantiene la contradicción. "
    "El importe fijo pertenece a otra dimensión. Comprueba autores y secuencias, sin sumar votos "
    "ni mezclar el importe con la tarifa.",
)
_caso(
    "opus", "E05", "T010 T011 T048", "J23", "panel_case",
    "En check_resources usa los dos proyectos ya creados y el cliente administrador. Desde "
    "/gestion/fundadores/ entra en /gestion/p/<pk>/fundadores/ para cada proyecto y vuelve "
    "por su enlace a P1 en español e inglés. Alterna las visitas sin enviar formularios.",
    "El destino /p/<pk>/ conserva vista=red y pregunta=P1 del proyecto correcto. "
    "Las consultas no cambian los eventos de los dos proyectos ni los movimientos de FounderEvent. "
    "Comprueba destinos y estado, sin depender del orden del HTML.",
    portal="test_administrative_home",
)
_caso(
    "opus", "E06", "T010 T016 T042", "J08 J23", "temas_case",
    "En check_planning recorre con el visitante anónimo el filtro sedes y las fichas de los "
    "dos proyectos de título inglés coincidente. Abre P1 de cada uno e intercala el cambio de idioma.",
    "Los destinos mantienen el identificador del proyecto correspondiente. Ni las tarjetas ni "
    "las fichas públicas contienen enlaces o formularios de gestión del fondo o de inicio de "
    "investigación. Comprueba ambos idiomas sobre enlaces y formularios reales, sin fijar estilos.",
    portal="test_research_topics",
)
_caso(
    "max-integridad", "E07", "T022 T025 T026", "J10 J17", "test_catalogo_fundadores",
    "En CatalogoFundadores comprueba el relevo de tarifas entre dos modelos con igual versión "
    "y precio. Usa PROVIDER_RATES con fuentes ficticias distintas y ventanas contiguas dentro "
    "del mismo periodo general. Consulta justo antes, al comenzar la segunda y al terminar.",
    "La acreditación de cada proveedor termina exactamente en su límite y no se transfiere al "
    "otro modelo. El saldo sigue desconocido y no se autoriza inferencia. Modificar la copia "
    "devuelta para Atlas no cambia la de Nara ni las referencias de la consulta posterior.",
)
_caso(
    "max-integridad", "E08", "T025 T026", "J17", "test_kit_reservas",
    "En SharedBudgetTests reserva importes distintos para VEGA e IRIS. Tras END reabre el "
    "mismo libro, concilia primero IRIS con medición final cero y después VEGA con una medición "
    "parcial positiva seguida de la final. Repite el primer informe desde otra conexión.",
    "Tras cada paso comprueba la suma exacta de measured, pending, reserved, available y margin "
    "frente al límite. Solo se libera el máximo correspondiente y el reenvío de IRIS no altera "
    "el historial, saldo ni resto de VEGA. Usa el reloj ficticio del módulo.",
)
_caso(
    "deepseek-datos", "E09", "T023 T029", "J07", "test_pendientes",
    "En PendingStoreTests intercala dos entregas distintas del mismo agente, tarea, evento y "
    "ámbito, cada una desde una sesión distinta. Acusa la segunda antes de la primera. "
    "Intenta luego confirmar la primera con la sesión de la segunda.",
    "outstanding separa las dos sesiones en cada paso. El cruce se rechaza, la primera sigue "
    "pendiente y la segunda conserva su propio acuse. Finalmente se recuperan ambos comprobantes "
    "sin reabrir ninguna entrega al repetir una confirmación.",
)
_caso(
    "deepseek-datos", "E10", "T019 T023 T029", "J07 J18", "test_servicio",
    "En ServiceTests usa prepare con O09-first y dos copias independientes de la misma entrega "
    "válida. Conserva el delivery_id y varía solo el texto. Enfrenta ambos depósitos concurrentes "
    "en el mismo servicio local mediante dos hilos, sin pausas temporizadas.",
    "Sin presuponer qué texto gana, solo hay una entrega y un comprobante. El otro texto "
    "recibe delivery_conflict. Reenvía ambos cuerpos para comprobar que se mantiene el ganador "
    "y que la copia rechazada no sustituye el contenido registrado.",
)
_caso(
    "qwen4-max", "E11", "T016 T048", "J11", "observatorio_case",
    "Extiende check_capacity_projection con capacity para una cuota compartida de 1.500 MiB, "
    "crecimiento de 10 MiB diarios y uso de 1.199, 1.200 y 1.201 MiB. Repite con dos own_mib "
    "válidos distintos sin cambiar el uso compartido.",
    "En el mismo corte, high se enciende al llegar al 80 % y soon únicamente cuando restan "
    "menos de 30 días. Prueba las fechas exactas de llenado y que ambas alertas y la previsión "
    "dependan del total compartido, sin atribuirlo al proyecto.",
    portal="test_observatory",
)
_caso(
    "qwen4-max", "E12", "T016 T025 T048", "J21", "consumo_tarea_case",
    "En check_booking_cuts contrasta los cortes inmediatamente anterior y posterior a la primera "
    "medición externa usage.received de la misma reserva. Consúltalos en orden alternado después "
    "de la conciliación y usa check_observation para comprobar la proyección pública.",
    "No anticipes los 640 tokens voluntarios ni los sumes dos veces al volver al corte anterior. "
    "El gasto de fundadores permanece invariante, el total medido coincide con ambas procedencias "
    "y la lectura conserva intacto el historial.",
    portal="test_task_usage_after_reconnect",
)
_caso(
    "kimi", "E13", "T014 T015 T027", "J22", "ayuda_rama_case",
    "En exercise, con H04 pública en P17, abre dentro de transaction.atomic una necesidad "
    "privada distinta sobre P30, sin objection_sequence, y revierte el caso al terminar. "
    "Usa snapshot, ayuda.availability y ayuda.work_context en el corte común.",
    "P31 depende de ambas ramas y conserva los dos impedimentos internos. Solo H04 es pública. "
    "P23 sigue afectada únicamente por P17. Al revertir se recupera el corte previo con P30 "
    "disponible y sin rastro público de la petición privada.",
    portal="test_branch_help",
)
_caso(
    "kimi", "E14", "T014 T015", "J12 J22", "reinicio_arbol_case",
    "En check_shared_move, después del traslado confirmado y del reinicio, repite la orden "
    "desde el antiguo padre P1. Intenta además mover la pregunta archivada P2 tras su fusión "
    "en P5. Usa la misma API grafo.move y los argumentos del escenario.",
    "Ambos intentos obsoletos se rechazan sin crear movimientos. El corte, las dos relaciones "
    "de P5, la resolución de P2 y las ofertas se conservan al cerrar y reabrir la conexión. "
    "No añadas procesos al ensayo.",
    portal="test_tree_merge_restart",
)
