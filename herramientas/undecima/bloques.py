"""La Horda · contratos y archivos de la undécima jornada.

El TSV fija el orden, los responsables y las dependencias. Las rutas y
las interfaces entre talleres se declaran aquí, nunca en una respuesta
de un agente. J01–J03 se comprueban antes de abrir el reloj compartido.
"""
import csv
from io import StringIO
from pathlib import Path
import re

from herramientas import jornada
from herramientas.taller8 import MAX_SOURCE, read_bytes, safe_name
from herramientas.undecima import clientes


TABLE = Path("docs/equipo/undecima-tareas.tsv")
PREPARATION = ("J01", "J02", "J03")
_COLUMNS = "id tramo responsable revisor depende_de fichas entrega criterio".split()
_PHASES = (("preparación", 3), ("inicio", 12), ("conexión", 9), ("ejecución", 8),
           ("recorrido", 6), ("cierre", 2), ("reserva", 12))
_PHASE = dict(zip([f"J{i:02}" for i in range(1, 41)] + [f"R{i:02}" for i in range(1, 13)],
                  (phase for phase, count in _PHASES for _ in range(count)), strict=True))


def _read(root):
    tasks = {}
    try:
        content = read_bytes(root / TABLE).decode("utf-8")
        rows = csv.reader(StringIO(content), delimiter="\t", quoting=csv.QUOTE_NONE)
        if next(rows, []) != _COLUMNS:
            raise jornada.Halt("Cabecera de encargos de la undécima no válida")
        for row in rows:
            if len(row) != len(_COLUMNS) or any(not s.strip() or "\0" in s for s in row):
                raise jornada.Halt(f"Fila incompleta de la undécima · {rows.line_num}")
            item = dict(zip(_COLUMNS, row))
            key, owner, reviewer = item["id"], item["responsable"], item["revisor"]
            if (key in tasks or item["tramo"] != _PHASE.get(key)
                    or owner not in clientes.ROLES or reviewer not in clientes.ROLES or owner == reviewer):
                raise jornada.Halt(f"Reparto de la undécima no válido · {key}")
            deps = item["depende_de"].split()
            if key == "J01":
                if deps != ["-"]:
                    raise jornada.Halt("J01 necesita ser el inicio de la preparación")
            elif (not deps or len(set(deps)) != len(deps) or not set(deps) <= tasks.keys()
                  or any(not dep.startswith("J") for dep in deps)):
                raise jornada.Halt(f"Dependencia no válida · {key}")
            if not re.fullmatch(r"T[0-9]{3}( T[0-9]{3})*", item["fichas"]):
                raise jornada.Halt(f"Referencia de tarea no válida · {key}")
            tasks[key] = item
    except (OSError, UnicodeError, csv.Error) as exc:
        raise jornada.Halt("No se pudo leer el reparto de la undécima") from exc
    if list(tasks) != list(_PHASE) or {x["responsable"] for x in tasks.values()
                                      if x["tramo"] == "reserva"} != set(clientes.ROLES):
        raise jornada.Halt("Faltan encargos o reservas en la undécima")
    return tasks


TASKS = _read(jornada.ROOT)

# Interfaz entre los talleres. El titular conserva las credenciales. Se
# conserva O07 original sin campos adicionales en sus acuses históricos.
_VERSION = ("Mantén project_id, event_id, target_version, task_id y task_version. "
            "El permiso expreso por proyecto y versión de ejecución no se deriva de planning.enable manual.")
_RUN = ("Persistir run_id y reservation_id antes de inferir. Reutilizar request_id al recuperar un acuse. "
        "Si el resultado es incierto, retener la reserva sin repetir la llamada, ni inventar uso cero.")
_O07 = ("O07 round_proposal conserva el formato anterior. En la nueva versión, dentro de proposal, "
        "schema_version=2 y activities es una lista no vacía de objetos con objective_index "
        "(índice entero desde 0 de specific_objectives), text y criterion (textos no vacíos). "
        "Conservar el acuse de request_id y sequence.")
_BUDGET = ("Cinco identidades persistentes, dos sesiones fundadoras globales y una llamada por sesión. "
           "Techo de 140 créditos por periodo, sin recargas. Límite diario explícito al conectar. "
           "La actividad de los voluntarios se mide aparte.")
_UI = ("Conservar el diseño aprobado, jerarquía, teclado y móvil en español e inglés. "
       "El formulario crea el proyecto. El botón administrativo junto a P1 inicia la investigación.")
_PANEL = ("Derivar de los eventos de cada proyecto y corte la fase, pregunta, actor, "
          "última actividad, bloqueo y próxima acción. Separar reservas, estimaciones y medidas incompletas.")
_TREE = ("Usar bounded, independent_check y little_gain con justificación por condición. "
         "Un límite o dato faltante deja la espera visible. Mantener el disenso y la revisión científica aparte.")

# La responsabilidad de contraste del relevo se conserva aunque Astra
# 1 ya haya descartado o integrado la propuesta original. Los talleres
# solo reciben sus fuentes declaradas, no los informes de los demás.
LEGACY = {
    "J06": ("N9-D01", "D07"), "J07": ("D15",), "J08": ("O16",),
    "J10": ("D20", "M17"), "J11": ("M30",), "J12": ("M28",),
    "J14": ("A04", "A09", "D06"),
    "J15": ("G08", "G09", "G11", "N9-qwen4-25bafa091e8442d6", "M06", "M09", "M32"),
    "J20": ("D05", "D09", "D12"), "J21": ("M02", "M05", "M08", "M11"),
    "J22": ("M29", "M31"), "J32": ("D14",),
    "R03": ("M35", "M36"), "R06": ("M33", "M34"),
}

_PREFIX = {
    "s": "servidor", "a": "servidor/administracion", "g": "servidor/agentes",
    "i": "servidor/investigacion", "e": "servidor/telemetria", "c": "servidor/conocimiento",
    "p": "servidor/administracion/templates/portal", "k": "kit", "n": "kit/nucleo",
    "b": "kit/adaptadores", "t": "pruebas",
}


def _path(name):
    prefix, suffix = name.split("/", 1)
    return _PREFIX[prefix] + "/" + suffix + ("" if "." in suffix else ".py")


_MIGRATIONS = frozenset(map(_path, (
    "a/migrations/0010_project_template", "g/migrations/0009_founder_attempt",
)))
NEW = _MIGRATIONS | frozenset(map(_path, (
    "g/ejecucion", "g/catalogo", "g/intentos", "a/fundadores", "p/fundadores.html",
    "p/configuracion.css", "p/configuracion.js", "p/actividad.js",
    "k/ejecutor", "b/modelos", "i/motor",
    "t/test_ejecutor", "t/test_propuestas", "t/test_intentos", "t/test_motor",
    "t/test_ejecucion", "t/test_catalogo_fundadores", "t/test_actividad_viva",
)))
JOBS = {role: [] for role in clientes.ROLES}


def _assign(key, paths, *instructions):
    item = TASKS[key]
    legacy = ("Contraste del relevo " + ", ".join(LEGACY[key]) +
              ". Identifica lo comprobable en las fuentes recibidas y deriva lo demás a Astra 1.") if key in LEGACY else ""
    goal = " ".join(s for s in (item["fichas"], "·", item["entrega"] + ".", item["criterio"] + ".",
                                 *instructions, legacy) if s)
    JOBS[item["responsable"]].append((key, goal, tuple(map(_path, paths.split()))))


_assign("J04", "g/ejecucion g/planificacion a/proyectos a/configuracion i/acciones t/test_ejecucion",
        "Fija ejecucion.start(project_id, event_id, *, user, ...) y status(project_id, event_id, ...) "
        "en servidor/agentes/ejecucion.py. Reutiliza el snapshot y la ronda existentes. "
        "Deja a Opus la validación del alta y a Astra 1 la integración de los contratos y del arranque local.",
        _VERSION, _RUN)
_assign("J05", "t/test_ronda t/test_recursos8",
        "Clasifica antes de mezclar originales. Da prioridad a un conjunto ordinario con pruebas. "
        "Conserva una sola reserva de escritura. Registra el motivo de cada derivación.")
_assign("J06", "t/test_postgresql t/test_storage_postgres t/test_piloto",
        "Programa casos aislados de cambio de dispositivo conservando rutas, propietario e identidad "
        "y de copia ajena. Contrasta test_activation_concurrent con reenvío y dos altas nuevas. "
        "Comunica a Astra 1 la corrección del diagnóstico y el orden de las URL. Ningún acceso al piloto activo.")
_assign("J07", "k/cliente k/planificar k/ejecutor n/identidad n/envios t/test_kit_perfiles t/test_ejecutor",
        "En kit/ejecutor.py vincula el perfil local con el titular verificado. Publica solo identificación "
        "pública, capacidad, modelo y último contacto. Mantén la identidad al reconectar y recupera la bandeja.",
        _VERSION)
_assign("J08", "a/configuracion a/vistas p/nueva.html p/configuracion.css p/configuracion.js "
        "a/locale/en/LC_MESSAGES/django.po t/test_configuracion t/nueva_visual",
        "Implementa las trece opciones de la plantilla y sus ayudas, conservando effective_settings() "
        "sin parámetros para la versión previa. Valida los cambios en servidor y conserva los campos al "
        "volver de un error o cambiar de idioma. Mantén los textos traducibles en el catálogo fuente.",
        _UI, _BUDGET)
_assign("J09", "n/propuestas i/criterios t/test_criterios_ronda t/test_propuestas",
        "Extiende validate_proposal sin normalizar ni reescribir una v1. Comprueba índices fuera de "
        "rango, booleanos como índices, criterios ausentes y estructuras desconocidas.", _O07)
_assign("J10", "g/fundadores g/catalogo t/fundadores_case t/test_catalogo_fundadores",
        "En catalogo.py valida modelos y tarifas aplicables por perfil. Desacopla los valores de ensayo "
        "de la política real. Comprueba vigencia y trazabilidad del proveedor sin consultar servicios.", _BUDGET)
_assign("J11", "a/observatorio t/observatorio_case",
        "Aísla la sexta etapa de M30 en capacity. Verifica sobrecupo, crecimiento nulo y proyección "
        "fuera del calendario, con barra acotada y porcentaje real. No reproduzcas las cinco etapas ya guardadas.",
        _PANEL)
_assign("J12", "i/navegacion i/grafo t/mapa_case t/graph_case",
        "Contrasta _map_groups, _dependency_map y snapshot al reutilizar una pregunta desde dos ramas. "
        "Conserva vecinos compartidos, dependencias y esperas a través del corte histórico.", _TREE)
_assign("J13", "g/fundadores g/planificacion g/participacion b/entrada t/acreditacion_case t/comprobantes_case",
        "Dictamina por original y huella. Separa la revisión de requisitos de la de una implementación. "
        "Identifica permisos, recibos, gasto y cambios de titular que necesiten segunda lectura.")
_assign("J14", "g/fundadores n/limites g/relevo g/pendientes t/test_kit_limites t/comprobantes_case",
        "En lectura, distingue la cuota de cada titular de la del fondo y comprueba la recuperación "
        "tras relevo y caducidad. Indica las evidencias que falten por identificador.")
_assign("J15", "a/estado g/canales i/grafo g/memoria e/muestra e/protocolo c/valoracion t/muestra_case",
        "En lectura, contrasta bloqueos, visibilidad de propuestas, recuperación y separación entre "
        "seguimiento operativo y estudio voluntario. Señala límites de cada fragmento.")

_assign("J16", "a/configuracion a/proyectos a/models a/migrations/0010_project_template "
        "a/vistas p/nueva.html t/test_configuracion t/portal_case",
        "Conserva variantes reutilizables y versiones previas. Vincula los ajustes al contenido del "
        "formulario y a la recuperación del acuse. Si el esquema requiere modelo, incluye la migración "
        "de administración asignada. Mantén intacta la identidad de P1 en proyectos anteriores.", _UI)
_assign("J17", "g/fundadores g/catalogo t/fundadores_case t/test_catalogo_fundadores",
        "Versiona el catálogo al conectar. Reconstruye cada reserva y su liquidación a la tarifa vigente "
        "al reservar, aunque el siguiente periodo ya esté abierto. Respeta saldos y límites individuales.",
        _BUDGET, _RUN)
_assign("J18", "k/ejecutor k/cliente k/planificar b/modelos b/entrada t/test_ejecutor t/test_kit_cliente",
        "Conecta kit/ejecutor.py con un adaptador de proveedor autorizado por el titular y sustituible "
        "en pruebas. El encargo dicta criterios, nunca la respuesta. Verifica atribución y alcance de "
        "los datos. No ejecutes llamadas reales ni instales herramientas.", _O07, _RUN)
_assign("J19", "i/rondas i/criterios a/ronda_local t/round_case t/test_criterios_ronda",
        "Usa _store_proposal, reveal y discuss en el corte vigente, fuera de las funciones simulate_*. "
        "Comprueba la espera de al menos dos autores acreditados, confidencialidad y recuperación. "
        "Conserva en la comparación los campos de actividades y criterios.", _O07)
_assign("J20", "g/models g/migrations/0009_founder_attempt g/intentos i/queue "
        "t/test_intentos t/test_storage_postgres t/queue_case",
        "En intentos.py registra la relación de ejecución, titular, versión, reserva y comprobante. "
        "Usa operación atómica breve y unicidad persistente. Incluye migración solo si hace falta. "
        "Prueba reanudación en orden inverso entre proyectos. Contrasta D09 antes de D12.", _VERSION, _RUN)
_assign("J21", "a/observatorio a/actividad g/consumo t/actividad_panel t/consumo_tarea_case",
        "Une _next_step y board con los datos por corte, usuario y proyecto. Una mera alta carece "
        "de actividad comprobada. Impide mezclar dos ejecuciones o sumar otra vez un reenvío.", _PANEL)
_assign("J22", "i/estructura a/estado t/structure_case t/ayuda_rama_case",
        "Evalúa en decide, proposed_children y open_leaves la decisión atómica, el alcance de la "
        "evidencia, las dependencias pendientes y la espera localizada. Mantén las pruebas de "
        "procedencia histórica de las decisiones.", _TREE)
_assign("J23", "s/urls a/fundadores p/fundadores.html g/fundadores g/catalogo g/ejecucion "
        "t/test_ejecucion t/test_portal",
        "Integra la configuración administrativa de los fundadores y su fondo desde el portal. "
        "Guarda sus perfiles, registra la disponibilidad comprobada y permite volver a P1. "
        "Define la entrada de inicio para Opus y comprueba el acceso restringido.", _BUDGET, _VERSION)
_assign("J24", "t/test_ronda t/test_criterios_ronda",
        "Coteja tiempo hasta la primera revisión exacta y la salida del primer lote ordinario. "
        "Registra la escalada si falta cobertura o caduca la base. No fuerces una publicación.")
_assign("J25", "a/vistas a/proyectos p/proyecto.html p/nueva.html p/configuracion.css "
        "a/locale/en/LC_MESSAGES/django.po t/portal_case t/nueva_visual",
        "Enlaza con el inicio de J23. Solo POST administrativo protegido para iniciar. Mantén la "
        "pregunta y el proyecto al configurar faltantes. Doble envío, recarga y acceso público "
        "deben conservar la misma raíz y abstenerse de gastos adicionales.", _UI, _VERSION)
_assign("J26", "k/ejecutor k/cliente b/modelos b/entrada n/envios t/test_envios t/test_ejecutor",
        "Implementa el ciclo de petición en el equipo del titular. Valida destino y vigencia antes "
        "de cada envío y después de la respuesta. Contrasta reintentos de lectura, depósito y "
        "acuse con consumo pendiente, tarifa versionada y resultado tardío.", _RUN, _O07)
_assign("J27", "i/motor i/rondas i/criterios a/ronda_local t/round_case t/test_motor",
        "En servidor/investigacion/motor.py implementa advance(project_id, event_id, ...) para "
        "avanzar un paso comprobable. Recibe respuestas de agentes, valida la evidencia y usa "
        "estructura.decide. Registra permisos derivados al abrir hijas. Reintentar conserva el corte.",
        _TREE, _O07)
_assign("J28", "s/tareas g/ejecucion g/planificacion g/intentos i/queue t/test_ejecucion t/test_piloto",
        "Desde el proceso supervisado conecta ejecución, convocatorias y permisos de hijas. "
        "La web y la tarea periódica delegan la inferencia al equipo del titular. Conserva "
        "latidos, equidad entre proyectos y recuperación tras caída.", _VERSION, _RUN)
_assign("J29", "g/mercado g/hoja_local t/hojas_case t/ofertas_case",
        "Distingue publish_trial_tasks de la ruta autorizada de producto. Revalida permisos, "
        "criterios de cierre, dependencias y versión al ofrecer y al reservar. Si la tarea queda "
        "desierta, permite el primer avance de un fundador y el relevo voluntario posterior.", _TREE, _RUN)
_assign("J30", "a/actividad p/control.html p/nodo.html p/actividad.css p/actividad.js "
        "t/actividad_panel t/observatorio_visual t/test_actividad_viva",
        "Conserva el DOM estable y el foco. Recupera cambios del mismo proyecto y corte al "
        "reconectar. Evita sondeos solapados y mutaciones de vistas históricas. Documenta para "
        "Astra 1 la inclusión del script desde proyecto.html y las traducciones que falten.", _PANEL, _UI)
_assign("J31", "g/fundadores t/fundadores_case t/pausa_relevo_case",
        "Prueba una pausa con una solicitud en vuelo, revocación y reanudación sobre dos proyectos "
        "que comparten fondo. La pausa detiene nuevas reservas en su alcance. El cargo anterior "
        "mantiene su origen y una tercera sesión espera.", _BUDGET)
_assign("J32", "i/history i/queue t/test_storage_postgres t/test_piloto t/history_case t/queue_case",
        "Programa pruebas de dos escritores, reversión al registrar una versión y recuperación "
        "del árbol y cola con sus comprobantes tras un corte. Usa una instancia desechable. "
        "Identifica las pruebas que Astra debe ejecutar con escucha habilitada.")

_assign("J33", "s/tareas g/ejecucion i/motor g/mercado k/ejecutor t/test_piloto t/recorrido_local_case",
        "Integra el portal y el kit, incluidas traducciones compiladas y scripts. Contrasta "
        "un recorrido local con entradas variables, PostgreSQL y navegador cuando estén disponibles. "
        "Separa la evidencia por entorno. No invoques al proveedor.", _VERSION, _O07)
_assign("J34", "k/cliente k/ejecutor b/entrada n/reservas t/test_kit_cliente t/relevo_hoja_case",
        "Usa una segunda identidad local sin cuenta ni permisos de fundador. Comprueba que "
        "el traspaso conserva el progreso, libera la plaza y produce un seguimiento propio "
        "sin revelar información privada del titular anterior.")
_assign("J35", "p/nueva.html p/proyecto.html p/fundadores.html p/control.html "
        "t/nueva_visual t/revision_octava",
        "En lectura, recorre crear, configurar, iniciar, observar y pausar con ambos idiomas. "
        "Comprueba visibilidad separada para administración y visita pública. Distingue lectura "
        "de código de verificación visual en navegador.", _UI)
_assign("J36", "g/ejecucion g/fundadores g/intentos k/ejecutor t/test_ejecucion t/test_intentos",
        "En lectura, coteja las versiones realmente integradas. Busca evidencia de dos "
        "proyectos, doble clic, pérdida de respuesta, aislamiento de acuses y cobro único.", _RUN)
_assign("J37", "g/ejecucion g/planificacion g/fundadores g/intentos k/ejecutor b/modelos "
        "t/test_ejecucion t/test_intentos",
        "Revisa la versión integrada y señala cualquier cambio posterior que invalide el dictamen. "
        "Registra expresamente límites de evidencia y condiciones de bloqueo. No autorices gasto.", _RUN, _BUDGET)
_assign("J38", "k/ejecutor g/ejecucion i/motor a/observatorio t/test_piloto t/recorrido_local_case",
        "La prueba de proveedor requiere autorización independiente y límite diario configurado "
        "por el titular. La jornada de desarrollo por sí sola no los otorga. Si faltan, deja "
        "los pasos de verificación desde el portal y la parte pendiente en el cierre. Distingue "
        "el recorrido local de la evidencia con modelos reales.")
_assign("J39", "t/test_ronda t/test_recursos8",
        "Registra identificador, versión, propietario, dictamen, pruebas y tiempo en espera de "
        "cada original. Conserva los pendientes, incluidas etapas parciales y derivaciones.")
_assign("J40", "t/test_piloto t/recorrido_local_case t/revision_octava",
        "Integra, repite la suite local y contrasta el inventario de la versión final. "
        "Separa las omisiones del entorno de los fallos del producto. Registra reproducción, "
        "próximo responsable y pendientes, aunque falte autorización para la prueba real.")

_assign("R01", "t/test_restauracion t/test_restauracion_postgres t/test_postgresql",
        "Usa únicamente directorios temporales de prueba. Comprueba que el destino no se "
        "confunda con el origen y que un corte permita repetir la operación sin modificar la instancia activa.")
_assign("R02", "a/configuracion a/proyectos t/test_configuracion t/portal_case",
        "Prueba versiones concurrentes, cambio de idioma y corrección de un borrador sin perder "
        "contexto, tema, autor o selección. No sobrescribas el último envío confirmado.", _UI)
_assign("R03", "k/ejecutor b/modelos t/test_ejecutor t/test_kit_perfiles",
        "Simula pérdida y recuperación de contacto, incluso cuando ya se generó un acuse. "
        "Registra cuándo debe aparecer una espera, un aviso o recuperación manual.", _RUN)
_assign("R04", "i/rondas i/criterios t/test_criterios_ronda t/round_case",
        "Diseña entradas equivalentes y contradicciones verificables por unidad, alcance y "
        "fecha. El agrupamiento conserva cada original y permite objeción independiente.")
_assign("R05", "i/grafo i/movimientos t/graph_case t/reinicio_arbol_case",
        "Reproduce una rama compartida por tres consumidores y otra con datos pendientes. "
        "Verifica reanudación por corte y ausencia de ciclos. Conservar un solo avance por hoja.")
_assign("R06", "g/consumo a/observatorio t/consumo_tarea_case",
        "Contrasta liquidaciones fuera de periodo según procedencia. Una revisión o relevo no "
        "duplica el número de ejecuciones ni altera el corte previo.", _PANEL)
_assign("R07", "g/catalogo g/fundadores t/test_catalogo_fundadores",
        "Conserva tarifa y vigencia de la primera reserva cuando se sustituye el modelo. "
        "La identidad permanece en el titular y una tarifa desconocida impide otra llamada.", _BUDGET)
_assign("R08", "p/proyecto.html p/control.html p/actividad.js p/configuracion.css t/teclado_visual",
        "En lectura, comprueba orden del foco, anuncio de bloqueos y navegación sin ratón. "
        "Diferencia hallazgos comprobables de los que requieran navegador.", _UI)
_assign("R09", "n/limites n/envios n/reservas t/test_kit_limites",
        "En lectura, coteja cómo se respetan los topes personales al ceder una plaza, recuperar "
        "un comprobante o retomar desde otro proyecto.")
_assign("R10", "t/test_recursos8 t/test_ronda",
        "Contrasta recuperación antes y después de anotar una publicación. Conserva un solo "
        "escritor y señala versiones que requieran contraste manual.")
_assign("R11", "g/relevo g/pendientes t/comprobantes_case t/recuperacion_doble_case",
        "Asocia cada objeción pendiente a la huella actual y una prueba concreta. Evita adoptar "
        "dictámenes sobre una base reemplazada.")
_assign("R12", "g/ejecucion g/fundadores g/planificacion t/test_ejecucion t/pausa_relevo_case",
        "Pausa y reanuda un proyecto, manteniendo otro en curso. Contrasta la política por "
        "versión y los efectos en el fondo con las mediciones del panel.", _BUDGET)


def check(root):
    """Comprueba el reparto y devuelve las entradas de NaN que habría que dividir."""
    root = Path(root).resolve()
    if _read(root) != TASKS or set(JOBS) != set(clientes.ROLES):
        raise jornada.Halt("Cambió el catálogo de la undécima jornada")
    sizes = {}

    def size(name):
        if name in sizes:
            return sizes[name]
        path = root / name
        try:
            if path.resolve() != path or path.is_symlink():
                raise jornada.Halt(f"Referencia enlazada · {name}")
            if name in NEW and not path.exists():
                return 0
            if not path.is_file() or path.stat().st_size > MAX_SOURCE:
                raise jornada.Halt(f"Referencia ausente o excesiva · {name}")
            sizes[name] = path.stat().st_size
        except (OSError, RuntimeError) as exc:
            raise jornada.Halt(f"No se pudo comprobar la referencia · {name}") from exc
        return sizes[name]

    for task in TASKS.values():
        for code in task["fichas"].split():
            size(f"docs/tareas/{code}.md")
    legacy = [key for ids in LEGACY.values() for key in ids]
    if len(legacy) != 32 or len(set(legacy)) != 32 or not LEGACY.keys() <= TASKS.keys():
        raise jornada.Halt("Relevo incompleto o duplicado")
    jobs, paths, owners, oversized = set(), set(), {}, []
    for owner, entries in JOBS.items():
        for key, goal, refs in entries:
            if (key not in TASKS or key in jobs or owner != TASKS[key]["responsable"]
                    or not isinstance(goal, str) or not goal.startswith(TASKS[key]["fichas"] + " · ")
                    or TASKS[key]["criterio"] not in goal):
                raise jornada.Halt(f"Encargo de la undécima no válido · {key}")
            jobs.add(key)
            if (not isinstance(refs, tuple) or not 1 <= len(refs) <= 8
                    or len(set(refs)) != len(refs) or not any(n.startswith("pruebas/") for n in refs)):
                raise jornada.Halt(f"Faltan pruebas o el inventario no es válido · {key}")
            for name in refs:
                if (not safe_name(name) or Path(name).suffix not in {".py", ".po", ".css", ".html", ".js"}
                        or "migrations" in Path(name).parts and name not in _MIGRATIONS):
                    raise jornada.Halt(f"Ruta no permitida · {key} · {name}")
                if owner in (*clientes.CLAUDE, *clientes.EDITORS) and owners.setdefault(name, owner) != owner:
                    raise jornada.Halt(f"Dos talleres asignados al mismo archivo · {name}")
            paths.update(refs)
            total = sum(size(n) for n in refs)
            if owner in clientes.EDITORS and total > clientes.source_limit(owner):
                oversized.append(key)
    if jobs != TASKS.keys() - set(PREPARATION) or not NEW <= paths:
        raise jornada.Halt("Encargos o archivos de alta sin asignar")
    return oversized


validate = check
