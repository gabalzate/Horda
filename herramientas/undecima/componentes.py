"""La Horda · tramos de programación aislables de la undécima jornada.

A trabaja con un contrato ya disponible. B reúne las dependencias del
encargo completo y el resultado de A. La relación entre encargos distintos
siempre apunta a su identificador original, también si ya se entregaron
antes del cambio de reparto. El catálogo no altera el TSV ni los turnos.
"""

from herramientas.undecima import bloques, clientes


PARTES = {}


def _repartir(padre, previas, inicio, objetivo, cierre, verificacion, *contratos):
    tarea = bloques.TASKS[padre]
    if padre in PARTES or tarea["responsable"] not in (*clientes.CLAUDE, *clientes.EDITORS):
        raise ValueError(f"Reparto no válido · {padre}")
    prefijo = "F" + padre.removeprefix("J")
    primera = prefijo + "A"
    ultima = prefijo + "B"
    fichas = tarea["fichas"] + " · "
    relevo = bloques.LEGACY.get(padre, ())
    contraste = ("Contrasta " + ", ".join(relevo) + " solo en las fuentes de este tramo. "
                 "Deriva lo demás a Astra 1.") if relevo else ""
    PARTES[padre] = [
        (primera, " ".join((fichas + objetivo, *contratos)),
         tuple(map(bloques._path, inicio.split())), tuple(previas.split())),
        (ultima, " ".join(filter(None, (fichas + verificacion,
                                         "Criterio global de " + padre + " · " + tarea["criterio"] + ".",
                                         *contratos, contraste))),
         tuple(map(bloques._path, cierre.split())),
         (*tarea["depende_de"].split(), primera)),
    ]


# Los primeros tramos no ocupan las rutas de N10-N9-D01, N10-D15 ni N10-D07.
_repartir(
    "J06", "J02 J03",
    "t/test_postgresql t/test_piloto",
    "Reproduce en una copia desechable el cambio de st_dev sin cambiar ruta, propietario "
    "ni identidad. Rechaza una copia ajena. Comprueba el diagnóstico técnico y el orden de "
    "las URL con la portada primero. Comunica la corrección de producto a Astra 1.",
    "t/test_storage_postgres",
    "Contrasta test_activation_concurrent con un reenvío y con dos altas nuevas. "
    "Verifica la unicidad de la raíz por solicitud con conexiones independientes.",
    "Mantén intactos el piloto del administrador y su base.",
)
_repartir(
    "J07", "J02 J03",
    "k/ejecutor n/identidad t/test_kit_perfiles",
    "Vincula el perfil local de kit/ejecutor.py al titular verificado. Prueba la continuidad "
    "de la identidad al reconectar y el rechazo de otro titular. Aísla la conexión de la bandeja.",
    "k/ejecutor k/cliente k/planificar n/envios t/test_ejecutor",
    "Conecta el perfil al cliente y al planificador. Recupera la bandeja sin duplicar envíos. "
    "Comprueba la pérdida de contacto y que desconectado no figure disponible.",
    "Publica solo identificación pública, capacidad, modelo y último contacto. "
    "Las credenciales permanecen en el equipo del titular.", bloques._VERSION,
)
_repartir(
    "J16", "J04 J08",
    "a/configuracion a/proyectos a/models a/migrations/0010_project_template t/test_configuracion",
    "Versiona y reutiliza variantes de plantilla. Registra los ajustes aplicados al alta y "
    "su acuse. Incluye la migración asignada solo si se requiere modelo. Prueba aislamiento, "
    "reenvío con ajustes distintos e identidad de P1 y versiones previas.",
    "a/vistas p/nueva.html t/portal_case",
    "Vincula la selección y previsualización de consumo al alta y recuperación del acuse. "
    "Comprueba en el portal variantes, reenvío y la diferencia entre cero, automático y pendiente.",
    bloques._UI,
)

# Contratos locales que no necesitan la conexión completa ni acceso al proveedor.
_repartir(
    "J18", "J04",
    "b/modelos t/test_kit_cliente",
    "Implementa el adaptador sustituible del proveedor en el equipo del titular. Prueba con "
    "un doble local el permiso, alcance de los datos, salida estructurada, atribución y uso. "
    "Expón una interfaz que pueda consumir el ejecutor sin importar el perfil de J07.",
    "k/ejecutor k/cliente k/planificar b/modelos b/entrada t/test_ejecutor",
    "Conecta el adaptador al ejecutor, identidad, planificador y entrada del kit. El encargo "
    "dicta criterios, nunca la respuesta. Prueba la atribución y el alcance de cada perfil.",
    "No llames a proveedores reales ni instales herramientas.", bloques._O07, bloques._RUN,
)
_repartir(
    "J19", "J04 J09",
    "i/rondas a/ronda_local t/round_case",
    "Usa _store_proposal, reveal y discuss fuera de simulate_*. Prueba propuesta privada, "
    "espera de dos autores acreditados distintos, apertura conjunta, recuperación y crítica "
    "en el corte vigente. Mantén actividades y criterios en compare_proposals.",
    "i/criterios t/test_criterios_ronda",
    "Comprueba los criterios de apertura y espera ante propuestas insuficientes o repetidas. "
    "Conserva razones y objeciones al comparar actividades y objetivos en versiones distintas.",
    bloques._O07,
)
_repartir(
    "J20", "J04",
    "g/models g/migrations/0009_founder_attempt g/intentos t/test_intentos",
    "En intentos.py persiste ejecución, titular, versión, reserva, respuesta y comprobante "
    "con operación atómica breve y unicidad. Incluye la migración solo si hace falta. "
    "Prueba reenvío, corte antes y después del depósito y conciliación tardía sin tocar la cola.",
    "g/intentos i/queue t/test_storage_postgres t/queue_case",
    "Conecta los intentos a la cola. Comprueba carreras con dos procesos, cargo único y "
    "recuperación de dos proyectos en orden inverso sobre PostgreSQL desechable. "
    "Contrasta D09 antes de D12.",
    bloques._VERSION, bloques._RUN,
)
_repartir(
    "J21", "J04",
    "g/consumo t/consumo_tarea_case",
    "Calcula el consumo por procedencia, ejecución y corte con runs_at_cut y task_totals. "
    "Prueba dos proyectos y reenvío de la misma medición sin duplicar uso. "
    "Aísla estos cálculos de la presentación del observatorio.",
    "a/observatorio a/actividad t/actividad_panel",
    "Une _next_step y board con la actividad por corte, usuario y proyecto. Prueba que un "
    "alta sin actividad, la falta de recursos, la espera y el trabajo comprobado se distingan.",
    bloques._PANEL,
)
_repartir(
    "J22", "J09",
    "i/estructura t/structure_case",
    "Valida en decide y proposed_children la evidencia, su alcance y los motivos de "
    "atomicidad. Prueba que un límite de profundidad no cierre la rama. Trabaja con la "
    "interfaz actual del grafo sin asumir cambios en navegación ni en los cortes de J12.",
    "i/estructura a/estado t/ayuda_rama_case",
    "Comprueba open_leaves con reutilización, dependencias y decisiones históricas de J12. "
    "Localiza la espera y la intervención humana en su rama sin paralizar las demás.",
    bloques._TREE,
)

# La ejecución y el recorrido conservan la validación conjunta en el segundo tramo.
_repartir(
    "J25", "J08",
    "p/nueva.html p/configuracion.css a/locale/en/LC_MESSAGES/django.po t/nueva_visual",
    "Separa Crear proyecto del inicio en P1. Comprueba ayuda, traducciones, errores y "
    "retorno del formulario en ambos idiomas. Usa el contrato del alta existente de J08 "
    "sin anticipar rutas ni permisos de inicio.",
    "a/vistas a/proyectos p/proyecto.html t/portal_case",
    "Enlaza el inicio de J23 con la acción e impedimentos de J21. Solo POST administrativo "
    "protegido. Conserva P1 y proyecto al completar recursos. Prueba acceso público, recarga "
    "y doble envío sin duplicar raíz ni gasto. Indica a Astra 1 las traducciones pendientes.",
    bloques._UI, bloques._VERSION,
)
_repartir(
    "J26", "J07",
    "n/envios t/test_envios",
    "Prueba la recuperación local de la bandeja por identificador tras cortes de lectura, "
    "depósito y acuse. Verifica destino y vigencia antes y después. Trabaja con respuestas "
    "ficticias sin liquidar importes ni depender de una tarifa o un servidor.",
    "k/ejecutor k/cliente b/modelos b/entrada t/test_ejecutor",
    "Integra reserva, petición fuera de transacción en el equipo del titular, validación, "
    "depósito y conciliación con la bandeja. Verifica destino y vigencia antes y después, "
    "consumo pendiente, tarifa versionada, resultado tardío y pérdida del acuse.",
    "Usa un proveedor simulado y no autorices gasto.", bloques._RUN, bloques._O07,
)
_repartir(
    "J27", "J09",
    "i/motor t/test_motor",
    "Implementa en motor.py la selección de un solo paso de advance(project_id, event_id, ...) "
    "según fase, versión, crítica, evidencia y permiso. Prueba con entradas O07 la espera, "
    "el disenso y el reintento sobre el mismo corte. Aísla la decisión de las escrituras "
    "y del alta de hijas hasta disponer de J19 y J22.",
    "i/motor i/rondas i/criterios a/ronda_local t/round_case",
    "Conecta advance con las respuestas acreditadas y estructura.decide. Registra permisos "
    "derivados al abrir hijas, reutiliza duplicadas y prueba recursión, desacuerdo y reintento "
    "sin repetir un paso ni fabricar consenso.",
    bloques._TREE, bloques._O07,
)
_repartir(
    "J29", "J22",
    "g/mercado t/ofertas_case",
    "Aísla la elegibilidad de una oferta atómica de publish_trial_tasks. Comprueba permisos, "
    "versión, criterios de cierre y dependencias al ofrecer y reservar. Prueba revocación y "
    "oferta única sin habilitar publicación ni avance fundador antes de J28.",
    "g/mercado g/hoja_local t/hojas_case",
    "Conecta la publicación autorizada y la reserva a J28. Ensaya una tarea desierta, "
    "primer avance de fundador con saldo, espera explicada sin saldo y relevo voluntario.",
    bloques._TREE, bloques._RUN,
)
_repartir(
    "J30", "J04",
    "p/actividad.js t/test_actividad_viva",
    "Implementa el sondeo del panel con transporte sustituible. Prueba respuestas fuera "
    "de orden, desconexión, recuperación del corte y cancelación al cambiar de proyecto. "
    "Sin solapamiento, pérdida de foco ni mutación de vistas históricas. No inventes URL "
    "ni campos de servidor pendientes de J21 o J28.",
    "a/actividad p/control.html p/nodo.html p/actividad.css p/actividad.js "
    "t/actividad_panel t/observatorio_visual",
    "Conecta el panel y el árbol a eventos reales del proyecto y corte. Conserva el DOM "
    "y foco. Verifica los cambios al reconectar. Documenta para Astra 1 la inclusión del "
    "script desde proyecto.html y las traducciones que falten.",
    bloques._PANEL, bloques._UI,
)
_repartir(
    "J31", "J17",
    "g/fundadores t/fundadores_case",
    "Prueba las reglas del fondo con dos proyectos y una reserva en vuelo. La pausa o "
    "revocación impide nuevas reservas en su alcance. El reintento no duplica el cargo, "
    "su periodo y tarifa se conservan y el tercer fundador espera. Usa eventos locales "
    "sin depender del ejecutor ni de la tarea periódica.",
    "t/pausa_relevo_case",
    "Contrasta pausa, revocación y reanudación entre proyectos con la ruta integrada de "
    "J26 y J28. Prueba una solicitud en vuelo, relevo, espera y aislamiento del consumo externo.",
    bloques._BUDGET,
)
_repartir(
    "J32", "J20",
    "i/queue t/queue_case",
    "Prueba dos escritores sobre la cola y la recuperación de comprobantes tras un corte "
    "en la interfaz de J20. Comprueba la reversión de una operación interrumpida sin suponer "
    "que el supervisor de J28 esté conectado.",
    "i/history i/queue t/test_storage_postgres t/test_piloto t/history_case",
    "Prueba arranque, dos escritores, reversión al registrar una versión y recuperación "
    "de árbol, cola y comprobantes tras reiniciar con conexiones reales. Distingue falta "
    "de sockets de fallo de producto e indica a Astra las pruebas que requieren escucha.",
    "Solo usa una instancia desechable.",
)

# Reserva que sí puede adelantarse mientras queda pendiente la carrera de altas de J06.
_repartir(
    "R01", "J02 J03",
    "t/test_restauracion",
    "Prueba que destino y origen nunca se confundan y que una restauración interrumpida "
    "se pueda repetir en directorios temporales, sin depender de PostgreSQL.",
    "t/test_restauracion_postgres t/test_postgresql",
    "Contrasta con PostgreSQL desechable las marcas, rutas, propietarios y la identidad de "
    "la copia restaurada tras un corte.",
    "No accedas al piloto ni a la instancia del administrador.",
)

PLANOS = {clave: padre for padre, partes in PARTES.items() for clave, *_ in partes}
