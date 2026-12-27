"""Registro de revisiones observacionales con poblaciones ficticias de dos proyectos."""
import json
from pathlib import Path
import sys
from unittest import TestCase

from django.core.management import call_command
from django.db import IntegrityError, connection
from pruebas.history_case import configure

check = TestCase()


def exercise():
    from servidor.investigacion.history import record_version
    from servidor.telemetria.models import StudyProtocol
    from servidor.telemetria.protocolo import example_protocol
    from servidor.telemetria.registro import register_protocol

    call_command("migrate", verbosity=0)
    for event, project, question, revision in (
        ("E1", "01", "P17", 1), ("E2", "01", "P17", 2),
        ("E3", "02", "P17", 1), ("E4", "01", "P18", 1),
    ):
        record_version(event_id=event, project_id=project, question_id=question,
                       version=revision, text="Pregunta ficticia", author_id="Ana",
                       origin="acta", rule_id="R", rule_version=1, reason="Ejemplo")
    args = dict(project_id="01", author_id="Ana", reason="Registro de ensayo",
                changed_analyses="Análisis inicial", expected_revision=0)
    initial = args.copy()
    document = example_protocol()
    first = register_protocol(document=document, **args)
    check.assertEqual(first.recorded_at, register_protocol(document=document, **args).recorded_at)
    with check.assertRaises(ValueError):
        register_protocol(document=document, **dict(args, author_id="Otro"))
    # El orden de las claves no cambia la revisión. Reformular el objetivo sí.
    reordered = dict(reversed(list(document.items())))
    check.assertEqual(register_protocol(document=reordered, **args).recorded_at, first.recorded_at)
    reworded = dict(document, objectives="Describir los relevos con otras palabras.")
    with check.assertRaisesRegex(ValueError, "otra modificación"):
        register_protocol(document=reworded, **args)
    saved = StudyProtocol.objects.get(project_id="01")
    check.assertEqual((saved.pk, saved.recorded_at), (first.pk, first.recorded_at))
    check.assertEqual(json.loads(saved.document), example_protocol())
    document["period"]["duration_days"] = 14
    document["secondary_metrics"]["Duración"] = "Mediana por grupo en segundos."
    document["study_protocol_version"] = "obs-2"
    args.update(reason="Extensión de observación", changed_analyses="Duración por grupo",
                expected_revision=1)
    for invalid in (["E1", "E2"], ["E3"], ["E5"]):
        document["population"]["event_ids"] = invalid
        with check.assertRaises(ValueError):
            register_protocol(document=document, **args)
    document["population"]["event_ids"] = ["E4"]
    candidate = dict(project_id="01", revision=2, version="obs-2", document=json.dumps(document),
                     author_id="Ana", reason="Ejemplo", affected_questions='["P17","P18"]',
                     changed_analyses="Duración")
    invalid_rows = [
        {"document": "{}"}, {"document": "ensayo"}, {"document": first.document},
        {"author_id": "\u00a0"}, {"reason": ""}, {"changed_analyses": "\t"},
        {"affected_questions": "[]"}, {"version": "obs-9"},
        {"document": candidate["document"].replace("E4", "E3")},
        {"document": candidate["document"][:-1] + ', "population": {}}'},
        {"document": candidate["document"].replace('["E4"]', '["E4"],"event_ids": []')},
    ]
    for invalid in invalid_rows:
        with check.assertRaises(IntegrityError):
            StudyProtocol.objects.create(**dict(candidate, **invalid))
    with check.assertRaises(ValueError):
        register_protocol(document=document, **dict(args, expected_revision=2))
    second = register_protocol(document=document, **args)
    check.assertEqual(json.loads(second.affected_questions), ["P17", "P18"])
    check.assertEqual(second.changed_analyses, args["changed_analyses"])
    check.assertEqual(json.loads(second.document), document)
    check.assertEqual(first.revision, 1)
    check.assertEqual(second.revision, 2)
    check.assertLessEqual(first.recorded_at, second.recorded_at)
    records = StudyProtocol.objects.order_by("revision")
    with check.assertRaises(IntegrityError):
        records.update(author_id="Otro")
    with check.assertRaises(IntegrityError):
        records.filter(pk=first.pk).delete()
    with connection.cursor() as cursor:
        with check.assertRaises(IntegrityError):
            cursor.execute("INSERT OR REPLACE INTO telemetria_studyprotocol "
                           "SELECT * FROM telemetria_studyprotocol WHERE revision=1")
    connection.close()
    check.assertEqual(records.count(), 2)
    check.assertEqual(json.loads(records.get(revision=1).document), example_protocol())
    check.assertEqual(json.loads(records.get(revision=2).document), document)

    def snapshot():
        return list(records.filter(project_id="01").values())

    before = snapshot()
    record_version(event_id="E5", project_id="01", question_id="P17", version=3,
                   text="Pregunta ficticia revisada", author_id="Ana", origin="acta",
                   rule_id="R", rule_version=1, reason="Ejemplo")
    # La revisión 3 recupera P17 con otra versión. P18 solo procede de la 2.
    third_doc = json.loads(second.document)
    third_doc["study_protocol_version"] = "obs-3"
    third_doc["population"]["event_ids"] = ["E5"]
    third_args = dict(args, expected_revision=2, reason="Recuperar P17", changed_analyses="Excluir P18")
    with check.assertRaisesRegex(ValueError, "Falta la revisión"):
        register_protocol(document=third_doc, **dict(third_args, expected_revision=9))
    with check.assertRaisesRegex(ValueError, "una versión por pregunta"):
        register_protocol(document=dict(third_doc, population=dict(
            third_doc["population"], event_ids=["E2", "E5"])), **third_args)
    third = register_protocol(document=third_doc, **third_args)
    check.assertEqual(json.loads(third.affected_questions), ["P17", "P18"])
    check.assertEqual(register_protocol(document=third_doc, **third_args).recorded_at, third.recorded_at)
    check.assertEqual(snapshot()[:2], before)
    before = snapshot()
    replay = register_protocol(document=example_protocol(), **initial)
    check.assertEqual((replay.pk, replay.author_id, replay.recorded_at),
                      (first.pk, first.author_id, first.recorded_at))
    with check.assertRaisesRegex(ValueError, "otra modificación"):
        register_protocol(document=example_protocol(), **dict(initial, changed_analyses="Otro análisis"))
    for saved in (first, second):
        with check.assertRaises(IntegrityError):
            records.filter(pk=saved.pk).update(reason="Otro")
        with check.assertRaises(IntegrityError):
            records.filter(pk=saved.pk).delete()

    # Misma etiqueta y pregunta en el otro proyecto, con una población propia.
    other = example_protocol()
    other_args = dict(initial, project_id="02")
    for ids in (["E1"], ["E3", "E1"]):
        other["population"]["event_ids"] = ids
        with check.assertRaisesRegex(ValueError, "una versión por pregunta"):
            register_protocol(document=other, **other_args)
    other["population"]["event_ids"] = ["E3"]
    saved = register_protocol(document=other, **other_args)
    check.assertEqual((saved.project_id, saved.version, saved.revision), ("02", "obs-1", 1))
    check.assertEqual(json.loads(saved.affected_questions), ["P17"])
    check.assertEqual(json.loads(saved.document), other)
    check.assertEqual(records.filter(version="obs-1").count(), 2)

    # En SQLite study_guard_INSERT intercepta la etiqueta repetida antes del UNIQUE.
    fourth_doc = json.loads(third.document)
    fourth_doc["period"]["duration_days"] = 21
    fourth_doc["study_protocol_version"] = "obs-1"
    fourth_args = dict(args, expected_revision=3, changed_analyses="Tres semanas")
    with check.assertRaisesRegex(IntegrityError, "Protocolo inmutable") as conflict:
        register_protocol(document=fourth_doc, **fourth_args)
    check.assertEqual(conflict.exception.__cause__.sqlite_errorname, "SQLITE_CONSTRAINT_TRIGGER")
    check.assertEqual(snapshot(), before)
    fourth_doc["study_protocol_version"] = "obs-4"
    fourth = register_protocol(document=fourth_doc, **fourth_args)
    check.assertEqual((fourth.revision, fourth.version), (4, "obs-4"))
    check.assertEqual(json.loads(fourth.affected_questions), ["P17"])
    check.assertEqual(json.loads(fourth.document), fourth_doc)
    check.assertEqual(snapshot()[:3], before)
    print(" ".join(f"{row.version} {json.loads(row.document)['period']['duration_days']}"
                   for row in records.filter(project_id="01")))


if __name__ == "__main__":
    configure("sqlite3", Path(sys.argv[1]))
    exercise()
