"""Muestra sintética de La Horda para medir las lecturas T016/T042 y ofertas T027.

Después de pruebas.portal_case.setup(directorio_temporal) y administrator(),
llamar a build(admin, count). Devuelve el Project con P1…P{count}. Las marcas
horarias proceden de SQLite. El contenido, el orden y las claves dependen del
tamaño. La inserción directa en lotes conserva los disparadores de integridad,
pero no prueba la activación, deliberación, validación científica ni carga real.
"""

import json
from pruebas.temporal8 import sqlite_de_ensayo


def _insert(cursor, statement, rows):
    # Diez campos por fila como máximo. El SQL solo recibe marcadores y literales fijos.
    placeholders = "(" + ",".join(["%s"] * len(rows[0])) + ")"
    for start in range(0, len(rows), 80):
        batch = rows[start:start + 80]
        cursor.execute(statement + " VALUES " + ",".join([placeholders] * len(batch)),
                       [value for row in batch for value in row])


def build(admin, count, *, with_help=True):
    """Crear un árbol en anchura con cuatro o cinco hijas por rama y al menos dos niveles."""
    from django.db import connection, transaction
    from servidor.administracion.configuracion import effective_settings
    from servidor.administracion.models import Project
    from servidor.administracion.proyectos import require_administrator

    if not sqlite_de_ensayo(connection):
        raise ValueError("Usa una base SQLite temporal de pruebas.portal_case.setup")
    if type(count) is not int or count < 31:
        raise ValueError("La muestra de navegación requiere al menos 31 preguntas")
    actor = require_administrator(admin)
    settings = effective_settings()
    rule = settings["template"]
    key = f"{count:032x}"
    # A tamaño 2000, el agregado coincide con el ejemplo del §9.5.
    branches = round(count * 480 / 2000)
    leaves = count - branches
    solved = round(leaves * 846 / 1520)
    reviews = round(count * 36 / 2000)
    width, extra = divmod(count - 1, branches)
    metadata = dict(scope="Laboratorio de ensayo", specific_objectives=["Comparar dos mediciones"],
                    assumptions=["Mismo periodo"], closure_criteria=["Repetir la medición"])
    nodes = {}
    questions = []
    for i in range(1, count + 1):
        label = ("¿Cómo equipar un laboratorio de bajo costo?" if i == 1
                 else f"¿Cuánto cuesta medir la muestra {i} en la sede de ensayo?")
        event_id = f"{count:016x}{i:016x}"
        nodes[i] = dict(metadata, question_id=f"P{i}", text=label, event_id=event_id, version=1,
                        contribution=f"Comparación {i}", general_objective=f"Medir el coste {i}")
        questions.append((event_id, key, f"P{i}", 1, label, actor if i == 1 else "equipo",
                          "Muestra de lectura", rule["id"], rule["version"], "Árbol sintético"))

    events = []

    def record(index, kind, data, author="equipo"):
        seq = len(events) + 1
        uid = f"{count:08x}000040008000{seq:012x}"
        events.append((uid, key, seq, nodes[index]["event_id"], kind, author, rule["id"],
                       rule["version"], "Ejemplo de navegación",
                       json.dumps(data, ensure_ascii=False, separators=(",", ":"))))
        return seq

    def start(index, visible):
        record(index, "round.start", dict(criteria="Comparar mediciones", background="Ensayo",
               visible_from=visible, review_hours=settings["trial"]["no_progress_review_hours"]),
               "sistema")

    start(1, None)
    next_child = 2
    for i, node in nodes.items():
        proposal = dict(general_objective=node["general_objective"],
                        specific_objectives=metadata["specific_objectives"],
                        assumptions=metadata["assumptions"], sources=["Catálogo ficticio"])
        selected = record(i, "round.initial", proposal, "Vega")
        alternative = record(i, "round.initial", dict(proposal, general_objective="Revisar costes"), "Lira")
        record(i, "round.reveal", dict(sequences=[selected, alternative]))
        size = width + int(1 < i <= extra + 1) if i <= branches else 0
        children = range(next_child, next_child + size)
        next_child += size
        visible = len(events) + size + 1
        for child in children:
            start(child, visible)
        record(i, "tree.decision", dict(metadata, decision="split" if size else "atomic",
               selected=selected, alternatives=[alternative], discussion=[], dissent=[],
               general_objective=node["general_objective"], children=[nodes[j] for j in children],
               assessment=None if size else dict(bounded=True, independent_check=True, little_gain=True)))
        if branches < i <= branches + solved + reviews:
            state = "confirmed" if i <= branches + solved else "review"
            record(i, "trial.result", dict(state=state, agreement="Ejemplo de cálculo",
                   validation="Resultado ficticio", reviewing=state == "review"), "muestra")
    assert next_child == count + 1
    if with_help:
        for consumer in (count - 1, count):
            record(consumer, "tree.requires", dict(source=f"P{consumer}", target=f"P{count - 2}",
                   source_event=nodes[consumer]["event_id"], target_event=nodes[count - 2]["event_id"]))
        record(count - 2, "help.request", dict(request_id="H04", category="datos", public=True,
               need="una tarifa vigente.", action="Incluye una cotización fechada.", responsible="Sede",
               attempts="El catálogo no indica la tarifa."))
    record(1, "trial.result", dict(state="provisional", agreement="Síntesis ficticia",
           validation="Revisión pendiente", reviewing=False), "muestra")

    with transaction.atomic(), connection.cursor() as cursor:
        _insert(cursor, """INSERT INTO telemetria_questionevent
            (event_id, project_id, question_id, version, text, author_id, origin,
             rule_id, rule_version, reason)""", questions)
        project = Project.objects.create(project_id=key, root_id=nodes[1]["event_id"],
                                         settings_snapshot=settings, context=metadata["scope"])
        _insert(cursor, """INSERT INTO investigacion_researchevent
            (uid, project_id, sequence, event_id, kind, actor_id, rule_id, rule_version,
             reason, data)""", events)
    return project


def build_map(admin):
    """T014/T016. Tres ramas distintas comparten la misma solicitud de P98."""
    from servidor.investigacion.acciones import append, editing
    from servidor.investigacion.grafo import depend, move, snapshot

    project = build(admin, 100)
    key = project.pk
    actor = dict(actor_id="equipo", reason="Comparar tarifas de sedes distintas")
    move(key, question="P99", from_parent="P24", to_parent="P6", **actor)
    move(key, question="P100", from_parent="P24", to_parent="P17", **actor)
    depend(key, consumer="P100", prerequisite="P90", **actor)
    # Una rama con las cuatro hojas resueltas sigue esperando revisión.
    event = snapshot(key).nodes["P15"]["event_id"]
    with editing(key) as locked:
        append(locked, event, kind="trial.result", actor_id="muestra", reason="Síntesis de ensayo",
               data=dict(state="provisional", agreement="Síntesis ficticia",
                         validation="Revisión pendiente", reviewing=True))
    return project
