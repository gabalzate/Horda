"""Parámetros de T010 e independencia de la configuración de cada proyecto."""

import json
import unittest
from types import SimpleNamespace
from uuid import UUID, uuid5

from importlib.util import find_spec
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

from servidor.administracion.configuracion import (
    FIELD_PREFIX, INTEGER_ERROR, OPTIONS, TEXT_ERROR, applied_settings, effective_settings, parse_settings,
    reuse_variant, setting_names, template_variant, variant_differences, variant_form_data,
)

# Etiquetas y orden del resumen aprobado de la vista 19.
SUMMARY_LABELS = [
    "Plantilla", "Visibilidad", "Autonomía", "Frecuencia de publicación", "Versión del protocolo experimental",
    "Profundidad inicial", "Deliberación", "Umbral de participación", "Máximo de rondas",
    "Agentes fundadores", "Créditos máximos por periodo", "Tokens diarios de fundadores",
    "Consumo previsto de tokens", "Límites individuales",
]
EDITABLE = {
    ("publication", "edition_frequency"), ("experiments", "protocol_version"), ("tree", "initial_depth"),
    ("deliberation", "participation_threshold"), ("deliberation", "max_rounds"), ("budget", "token_forecast"),
}


class SettingsTests(unittest.TestCase):
    def test_prevision_solo_limita_la_representacion(self):
        from servidor.administracion.configuracion import real_estimates

        values = dict(estimated_minutes=1441, estimated_tokens=100_000_001, margin=100_000_002)
        self.assertEqual(real_estimates(**values), values)
        for field, value in (("estimated_minutes", 2**63), ("estimated_tokens", 2**63-1),
                             ("margin", 0), ("estimated_tokens", True)):
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                real_estimates(**dict(values, **{field: value}))

    def test_independent_json_snapshots(self):
        first = effective_settings()
        saved = json.loads(json.dumps(first, ensure_ascii=False, allow_nan=False))
        self.assertEqual(first, saved)
        self.assertEqual(saved["template"], {"id": "predeterminada", "version": 2})
        self.assertEqual(saved["visibility"], "pública")
        first["founders"]["profiles"][0]["name"] = "Otro perfil"
        first["overrides"]["tree"] = {"initial_depth": 3}
        first["template"]["version"] = 3
        first["budget"]["daily_founder_tokens"] = 77
        self.assertEqual(effective_settings(), saved)

    def test_limits_and_pending_decisions(self):
        settings = effective_settings()
        self.assertIsNone(settings["autonomy"]["mode"])
        self.assertIsNone(settings["tree"]["initial_depth"])
        self.assertIsNone(settings["deliberation"]["participation_threshold"])
        self.assertIsNone(settings["deliberation"]["max_rounds"])
        founders = settings["founders"]
        self.assertEqual(len(founders["profiles"]), 5)
        self.assertEqual(founders["max_concurrent_sessions"], 2)
        self.assertEqual(founders["max_inflight_requests_per_session"], 1)
        budget = settings["budget"]
        self.assertIsNone(budget["daily_founder_tokens"])
        self.assertEqual(budget["max_credits_per_billing_period"], 140)
        self.assertEqual(budget["additional_purchases_eur"], 0)
        self.assertEqual(budget["top_ups_eur"], 0)
        self.assertFalse(settings["experiments"]["include_without_consent"])

    def test_provisional_targets(self):
        settings = effective_settings()
        trial = settings["trial"]
        self.assertTrue(trial["provisional_parameters"])
        self.assertTrue(trial["simulated_agents"])
        self.assertEqual(trial["task_reservation_minutes"], 10)
        self.assertTrue(trial["renew_with_activity"])
        self.assertEqual(trial["no_progress_review_hours"], 24)
        self.assertFalse(settings["validation"]["deadline_closes_question"])
        self.assertEqual(trial["minutes_per_load_level"], 15)
        self.assertEqual(trial["branch_read_p95_max_seconds"], 2)
        self.assertEqual(trial["valid_request_error_percent_below"], 1)
        self.assertFalse(trial["continuous_queue_growth_at_stable_load_allowed"])


class TemplateOptionsTests(unittest.TestCase):
    """T011 y T042. Opciones con ayuda, validación en servidor y plantilla restaurable."""

    def test_options_follow_summary(self):
        self.assertEqual([option.label for option in OPTIONS], SUMMARY_LABELS)
        self.assertEqual(len({option.key for option in OPTIONS}), 14)
        for option in OPTIONS:
            self.assertTrue(option.help.strip(), option.key)
        self.assertEqual({option.path for option in OPTIONS if option.editable}, EDITABLE)
        names = setting_names()
        self.assertEqual(len(names), 6)
        self.assertTrue(all(name.startswith(FIELD_PREFIX) for name in names))
        # Las opciones editables parten pendientes. Un campo en blanco nunca es un ajuste.
        template = effective_settings()
        for section, field in EDITABLE:
            self.assertIsNone(template[section][field])

    def test_question_alone_keeps_template(self):
        for data in ({}, {name: "" for name in setting_names()}, {name: "  " for name in setting_names()}):
            self.assertEqual(parse_settings(data), ({}, {}))
        self.assertEqual(effective_settings(None), effective_settings())
        self.assertEqual(effective_settings({}), effective_settings())

    def test_valid_settings_are_recorded_as_overrides(self):
        overrides, errors = parse_settings({
            "cfg_initial_depth": " 3 ", "cfg_edition_frequency": "  Mensual ", "cfg_participation_threshold": "02",
            "cfg_max_rounds": "10", "cfg_protocol_version": "v1", "cfg_desconocido": "ignorado",
        })
        self.assertEqual(errors, {})
        self.assertEqual(overrides, {
            "tree": {"initial_depth": 3}, "publication": {"edition_frequency": "Mensual"},
            "deliberation": {"participation_threshold": 2, "max_rounds": 10},
            "experiments": {"protocol_version": "v1"},
        })
        snapshot = effective_settings(overrides)
        self.assertEqual(snapshot["overrides"], overrides)
        self.assertEqual(snapshot["tree"]["initial_depth"], 3)
        self.assertEqual(snapshot["deliberation"]["max_rounds"], 10)
        self.assertEqual(snapshot["template"], {"id": "predeterminada", "version": 2})
        self.assertEqual(json.loads(json.dumps(snapshot, ensure_ascii=False, allow_nan=False)), snapshot)
        # Ni la instantánea ni el diccionario de entrada alteran la plantilla ni otras copias.
        snapshot["overrides"]["tree"]["initial_depth"] = 9
        overrides["tree"]["initial_depth"] = 8
        self.assertEqual(effective_settings()["overrides"], {})
        self.assertIsNone(effective_settings()["tree"]["initial_depth"])

    def test_contracts_survive_any_override(self):
        snapshot = effective_settings({"tree": {"initial_depth": 1}, "deliberation": {"max_rounds": 1}})
        founders, budget = snapshot["founders"], snapshot["budget"]
        self.assertEqual(len(founders["profiles"]), 5)
        self.assertEqual(founders["max_concurrent_sessions"], 2)
        self.assertEqual(founders["max_inflight_requests_per_session"], 1)
        self.assertEqual(budget["max_credits_per_billing_period"], 140)
        self.assertEqual((budget["additional_purchases_eur"], budget["top_ups_eur"]), (0, 0))
        self.assertIsNone(budget["daily_founder_tokens"])
        self.assertIsNone(budget["individual_limits"])
        self.assertIsNone(snapshot["autonomy"]["mode"])

    def test_invalid_integers_are_rejected(self):
        for name, raw in (("cfg_initial_depth", "0"), ("cfg_initial_depth", "11"), ("cfg_initial_depth", "-1"),
                          ("cfg_initial_depth", "3.5"), ("cfg_initial_depth", "1e3"), ("cfg_initial_depth", "٣"),
                          ("cfg_initial_depth", "99999"), ("cfg_initial_depth", "tres"),
                          ("cfg_participation_threshold", "1"), ("cfg_max_rounds", "0")):
            with self.subTest(name=name, raw=raw):
                overrides, errors = parse_settings({name: raw})
                self.assertEqual(overrides, {})
                self.assertEqual(list(errors), [name])
                self.assertEqual(errors[name].message, INTEGER_ERROR)
                self.assertEqual(set(errors[name].params), {"minimum", "maximum"})

    def test_invalid_text_is_rejected(self):
        for raw in ("\n", "a\u2028b", "a\nb", "a\tb", "a\x00b", "a\u200bb", "x" * 81):
            with self.subTest(raw=raw):
                overrides, errors = parse_settings({"cfg_edition_frequency": raw})
                self.assertEqual(overrides, {})
                self.assertEqual(errors["cfg_edition_frequency"].message, TEXT_ERROR)
                self.assertEqual(errors["cfg_edition_frequency"].params, {"limit": 80})
        self.assertIn("cfg_protocol_version", parse_settings({"cfg_protocol_version": "v" * 41})[1])

    def test_errors_keep_valid_fields(self):
        overrides, errors = parse_settings({"cfg_initial_depth": "4", "cfg_max_rounds": "cero"})
        self.assertEqual(overrides, {"tree": {"initial_depth": 4}})
        self.assertEqual(list(errors), ["cfg_max_rounds"])

    def test_stored_overrides_are_checked(self):
        for overrides in (
            {"budget": {"max_credits_per_billing_period": 200}}, {"budget": {"daily_founder_tokens": 1000}},
            {"founders": {"max_concurrent_sessions": 3}}, {"autonomy": {"mode": "total"}},
            {"visibility": {"value": "privada"}}, {"tree": {"initial_depth": 0}}, {"tree": {"initial_depth": True}},
            {"tree": {"initial_depth": "3"}}, {"tree": {"initial_depth": None}},
            {"publication": {"edition_frequency": " Mensual"}}, {"publication": {"edition_frequency": ""}},
            False, [], {"tree": {}}, {"tree": [("initial_depth", 3)]}, [("tree", {"initial_depth": 3})],
        ):
            with self.subTest(overrides=overrides):
                with self.assertRaises(ValueError):
                    effective_settings(overrides)


# Datos ficticios del ensayo local.
SETTINGS_A = {"tree": {"initial_depth": 3}, "publication": {"edition_frequency": "Mensual"}}
SETTINGS_B = {"tree": {"initial_depth": 4}, "publication": {"edition_frequency": "Mensual"}}
ATTEMPT = UUID("0f0e0d0c-0b0a-4908-8706-050403020100")
ADMIN = SimpleNamespace(is_authenticated=True, is_active=True, is_superuser=True, pk=7)


def _previous_snapshot(overrides=None):
    """Instantánea tal como la guardaba la versión previa, ya pasada por JSON."""
    snapshot = effective_settings(overrides)
    snapshot["template"]["version"] = 1
    del snapshot["budget"]["token_forecast"]
    return json.loads(json.dumps(snapshot, ensure_ascii=False))


class TemplateVariantTests(unittest.TestCase):
    """T042. Variantes versionadas, reutilizables y aisladas, sin modelo nuevo."""

    def test_forecast_is_separate_from_daily_limit(self):
        for raw, value in (("", None), ("0", 0), ("1", 1), ("1234567", 1234567), ("automatic", "automatic")):
            settings, errors = parse_settings({"cfg_token_forecast": raw})
            self.assertFalse(errors)
            self.assertEqual(variant_form_data(settings)["cfg_token_forecast"], raw)
            budget = effective_settings(settings)["budget"]
            self.assertIsNone(budget["daily_founder_tokens"])
            self.assertEqual(budget["token_forecast"], value)
        for invalid in ("0", False, 0.0, -1, 10**16, "auto", "automatic "):
            with self.assertRaises(ValueError):
                effective_settings({"budget": {"token_forecast": invalid}})
        self.assertNotIn("variant", effective_settings())
        self.assertEqual(effective_settings()["template"], {"id": "predeterminada", "version": 2})

    def test_variant_identity_is_stable_and_versioned(self):
        self.assertEqual(template_variant(effective_settings()), "predeterminada@2")
        reordered = {"publication": {"edition_frequency": "Mensual"}, "tree": {"initial_depth": 3}}
        variant = template_variant(effective_settings(SETTINGS_A))
        self.assertTrue(variant.startswith("predeterminada@2-"))
        self.assertEqual(template_variant(effective_settings(reordered)), variant)
        self.assertNotEqual(template_variant(effective_settings(SETTINGS_B)), variant)
        later = effective_settings(SETTINGS_A)
        later["template"]["version"] = 3
        self.assertNotEqual(template_variant(later), variant)
        self.assertTrue(template_variant(later).startswith("predeterminada@3-"))

    def test_previous_snapshots_keep_their_variant(self):
        stored = _previous_snapshot(SETTINGS_A)
        self.assertTrue(template_variant(stored).startswith("predeterminada@1-"))
        record = applied_settings(stored)
        self.assertEqual(record, {"template": {"id": "predeterminada", "version": 1},
                                  "variant": template_variant(stored), "overrides": SETTINGS_A})
        # Una versión previa conserva su número aunque la variante se reutilice después.
        older = _previous_snapshot(SETTINGS_A)
        older["template"]["version"] = 1
        self.assertEqual(applied_settings(older)["template"]["version"], 1)

    def test_reuse_is_isolated(self):
        stored = _previous_snapshot(SETTINGS_A)
        first, second = reuse_variant(stored), reuse_variant(stored)
        self.assertEqual(first, SETTINGS_A)
        first["tree"]["initial_depth"] = 9
        self.assertEqual(second, SETTINGS_A)
        self.assertEqual(stored["overrides"], SETTINGS_A)
        record = applied_settings(stored)
        record["overrides"]["tree"]["initial_depth"] = 8
        self.assertEqual(stored["overrides"], SETTINGS_A)
        reused = effective_settings(reuse_variant(stored))
        self.assertNotEqual(template_variant(reused), template_variant(stored))
        self.assertEqual(reused["overrides"], stored["overrides"])
        self.assertEqual(reuse_variant(_previous_snapshot()), {})

    def test_reuse_rechecks_stored_values(self):
        tampered = _previous_snapshot(SETTINGS_A)
        tampered["overrides"]["budget"] = {"max_credits_per_billing_period": 500}
        other = _previous_snapshot(SETTINGS_A)
        other["template"]["id"] = "otra"
        for snapshot in (tampered, other, None, [], {"overrides": {}}, {"template": {"id": "predeterminada"}},
                         {"template": {"id": "predeterminada", "version": True}, "overrides": {}},
                         {"template": {"id": "predeterminada", "version": 1}, "overrides": []}):
            with self.subTest(snapshot=snapshot):
                with self.assertRaises(ValueError):
                    reuse_variant(snapshot)

    def test_form_data_round_trip(self):
        data = variant_form_data(SETTINGS_A)
        self.assertEqual(set(data), set(setting_names()))
        self.assertEqual(data["cfg_initial_depth"], "3")
        self.assertEqual(data["cfg_max_rounds"], "")
        self.assertEqual(parse_settings(data), (SETTINGS_A, {}))
        self.assertEqual(parse_settings(variant_form_data(None)), ({}, {}))


class VariantContrastTests(unittest.TestCase):
    """T042. Contrastar el borrador de otra pestaña con la variante confirmada."""

    def test_same_settings_have_no_differences(self):
        reordered = {"publication": {"edition_frequency": "Mensual"}, "tree": {"initial_depth": 3}}
        stored = effective_settings(SETTINGS_A)
        self.assertEqual(variant_differences(stored, SETTINGS_A), ())
        self.assertEqual(variant_differences(stored, reordered), ())
        self.assertEqual(variant_differences(effective_settings(), None), ())
        self.assertEqual(variant_differences(effective_settings(), {}), ())

    def test_differences_follow_form_order(self):
        stored = effective_settings(SETTINGS_A)
        self.assertEqual(variant_differences(stored, SETTINGS_B), ("cfg_initial_depth",))
        draft = {"tree": {"initial_depth": 5}, "budget": {"token_forecast": 0},
                 "deliberation": {"max_rounds": 2}}
        changed = variant_differences(stored, draft)
        self.assertEqual(changed, ("cfg_edition_frequency", "cfg_initial_depth", "cfg_max_rounds",
                                   "cfg_token_forecast"))
        self.assertEqual(list(changed), [name for name in setting_names() if name in changed])
        # 0 es una previsión explícita, distinta de dejarla por definir.
        self.assertEqual(variant_differences(effective_settings(), {"budget": {"token_forecast": 0}}),
                         ("cfg_token_forecast",))

    def test_previous_version_contrasts_by_fields(self):
        stored = _previous_snapshot(SETTINGS_A)
        self.assertEqual(variant_differences(stored, SETTINGS_A), ())
        self.assertNotEqual(template_variant(stored), template_variant(effective_settings(SETTINGS_A)))
        self.assertEqual(variant_differences(stored, SETTINGS_B), ("cfg_initial_depth",))

    def test_contrast_does_not_mutate(self):
        stored, draft = _previous_snapshot(SETTINGS_A), json.loads(json.dumps(SETTINGS_B))
        before = json.dumps([stored, draft], sort_keys=True)
        variant_differences(stored, draft)
        self.assertEqual(json.dumps([stored, draft], sort_keys=True), before)

    def test_contrast_rejects_invalid_inputs(self):
        stored = effective_settings(SETTINGS_A)
        for draft in ({"budget": {"max_credits_per_billing_period": 500}}, {"tree": {"initial_depth": "3"}},
                      {"tree": {}}, []):
            with self.subTest(draft=draft), self.assertRaises(ValueError):
                variant_differences(stored, draft)
        malformed = _previous_snapshot(SETTINGS_A)
        malformed["overrides"]["tree"] = [("initial_depth", 3)]
        for snapshot in (None, {"overrides": {}}, malformed):
            with self.subTest(snapshot=snapshot), self.assertRaises(ValueError):
                variant_differences(snapshot, SETTINGS_A)
        # Un valor guardado de otro tipo no se confunde con el ajuste vigente.
        tampered = effective_settings({"tree": {"initial_depth": 1}})
        tampered["overrides"]["tree"]["initial_depth"] = True
        self.assertEqual(variant_differences(tampered, {"tree": {"initial_depth": 1}}), ("cfg_initial_depth",))


class ActivationReceiptTests(unittest.TestCase):
    @unittest.skipUnless(find_spec("django"), "Falta Django")
    def test_versioned_activation(self):
        with TemporaryDirectory(prefix="variantes-") as root:
            result = subprocess.run(
                [sys.executable, "-B", "-W", "error", "-m", "pruebas.test_configuracion", root],
                cwd=Path(__file__).resolve().parents[1], env={"TMPDIR": root, "PATH": os.defpath},
                text=True, capture_output=True, timeout=40)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Variantes y acuses verificados", result.stdout)
        self.assertIn("Contraste de variantes verificado", result.stdout)


def check_receipts():
    from django.core.exceptions import PermissionDenied
    from servidor.administracion import configuracion, proyectos
    from servidor.investigacion.models import ResearchEvent

    check = unittest.TestCase()
    question = "¿Cuántos asientos hay en Sala Azul?"
    legacy = proyectos._form_receipt
    for index, overrides in enumerate((None, SETTINGS_A, SETTINGS_A)):
        attempt = UUID(int=ATTEMPT.int + index)
        fields = dict(user=ADMIN, form_id=attempt.hex + ":firma-ficticia", question=question, context="", topic="")
        # Reproducir el formato previo sin tocar los registros inmutables.
        def receipt(*args):
            return legacy(*args if index == 2 else args[:-1])

        with patch.object(proyectos, "_form_receipt", receipt), patch.object(
                proyectos, "effective_settings", _previous_snapshot):
            project = proyectos.activate(attempt=attempt, overrides=overrides, **fields)
        content = ["admin-7", question, "", "", None] + ([overrides] if overrides else [])
        check.assertEqual(project.root_id, uuid5(attempt, json.dumps(content, sort_keys=True, separators=(",", ":"))).hex)
        check.assertEqual(project.pk, uuid5(attempt, "project:admin-7").hex)
        rows = ResearchEvent.objects.filter(project_id=project.pk)
        data = rows.get(kind="round.start", sequence=1).data
        saved = data["activation"]
        check.assertNotIn("firma", json.dumps(saved))
        if index == 2:
            check.assertEqual(saved["settings"], applied_settings(project.settings_snapshot))
            with check.assertRaises(PermissionDenied):
                proyectos.reusable_settings(project.pk, user=SimpleNamespace(is_authenticated=False))
        else:
            check.assertEqual(set(saved), {"reference", "content"})
        with patch.object(configuracion, "TEMPLATE_VERSION", 2):
            prior = proyectos.completed_activation(overrides=overrides, **fields)
            check.assertEqual((prior.pk, prior.root_id), (project.pk, project.root_id))
            check.assertEqual(prior.settings_snapshot["template"]["version"], 1)
            check.assertEqual(proyectos.activate(attempt=attempt, overrides=overrides, **fields).pk, prior.pk)
            for changed in (SETTINGS_B, None if overrides else SETTINGS_A):
                with check.assertRaises(proyectos.ActivationError):
                    proyectos.completed_activation(overrides=changed, **fields)
                with check.assertRaises(proyectos.ActivationError):
                    proyectos.activate(attempt=attempt, overrides=changed, **fields)
            if index == 2:
                reused = proyectos.reusable_settings(project.pk, user=ADMIN)
                check.assertEqual(reused, SETTINGS_A)
                reused["tree"]["initial_depth"] = 4
                second = proyectos.activate(user=ADMIN, question=question, overrides=reused)
                check.assertNotEqual(second.root_id, project.root_id)
                check.assertEqual(second.settings_snapshot["template"]["version"], 2)
                check.assertEqual(second.settings_snapshot["overrides"], SETTINGS_B)
        check.assertEqual(rows.get().data, data)
        project.refresh_from_db()
        check.assertEqual(project.settings_snapshot, _previous_snapshot(overrides))
    print("Variantes y acuses verificados")


def check_contrast():
    """T042. Contrastar sin escribir, con acuses nuevos y previos, y conservar el último confirmado."""
    from django.core.exceptions import PermissionDenied
    from django.db import connection
    from django.test.utils import CaptureQueriesContext
    from servidor.administracion import proyectos
    from servidor.investigacion.models import ResearchEvent

    check = unittest.TestCase()
    attempt = UUID(int=ATTEMPT.int + 10)
    fields = dict(user=ADMIN, form_id=attempt.hex + ":firma-ficticia", question="¿Cuántas barcas hay en Muelle Gris?",
                  context="Puerto ficticio", topic="")
    check.assertIsNone(proyectos.contrast_activation(overrides=SETTINGS_A, **fields))
    project = proyectos.activate(attempt=attempt, overrides=SETTINGS_A, **fields)
    rows = list(ResearchEvent.objects.filter(project_id=project.pk).values())
    snapshot = project.settings_snapshot
    # Acuse previo, guardado con la versión 1 por check_receipts.
    legacy = dict(fields, form_id=UUID(int=ATTEMPT.int + 1).hex + ":firma-ficticia",
                  question="¿Cuántos asientos hay en Sala Azul?", context="")
    with CaptureQueriesContext(connection) as queries:
        same = proyectos.contrast_activation(overrides=SETTINGS_A, **fields)
        other = proyectos.contrast_activation(overrides=SETTINGS_B, **fields)
        moved = proyectos.contrast_activation(overrides=SETTINGS_A, **dict(fields, context="Otro puerto"))
        previous = proyectos.contrast_activation(overrides=SETTINGS_A, **legacy)
        stranger = proyectos.contrast_activation(overrides=SETTINGS_A, **dict(fields, user=SimpleNamespace(
            is_authenticated=True, is_active=True, is_superuser=True, pk=8)))
        unsent = proyectos.contrast_activation(overrides=SETTINGS_A, **dict(
            fields, form_id=UUID(int=ATTEMPT.int + 11).hex + ":firma-ficticia"))
    check.assertTrue(queries.captured_queries)
    for query in queries:
        check.assertNotRegex(query["sql"], r"(?i)^\s*(INSERT|UPDATE|DELETE|REPLACE)\b")
    check.assertEqual((same["project_id"], same["differences"], same["same_submission"]), (project.pk, (), True))
    check.assertEqual(same["confirmed"], applied_settings(snapshot))
    check.assertEqual(same["draft"]["variant"], same["confirmed"]["variant"])
    check.assertEqual((other["differences"], other["same_submission"]), (("cfg_initial_depth",), False))
    check.assertEqual(other["confirmed"], applied_settings(snapshot))
    check.assertNotEqual(other["draft"]["variant"], other["confirmed"]["variant"])
    check.assertEqual((moved["differences"], moved["same_submission"]), ((), False))
    check.assertEqual((previous["differences"], previous["same_submission"]), ((), True))
    check.assertEqual((previous["confirmed"]["template"]["version"], previous["draft"]["template"]["version"]), (1, 2))
    check.assertIsNone(stranger)
    check.assertIsNone(unsent)
    check.assertIsNone(proyectos.contrast_activation(
        overrides=SETTINGS_A, **dict(fields, form_id=attempt.hex + ":otra-firma")))
    # Simular un acuse incongruente al leer, sin alterar el historial.
    with patch.object(proyectos, "applied_settings", return_value=applied_settings(effective_settings(SETTINGS_B))):
        check.assertIsNone(proyectos.contrast_activation(overrides=SETTINGS_B, **fields))
    with check.assertRaises(PermissionDenied):
        proyectos.contrast_activation(overrides=SETTINGS_A, **dict(fields, user=SimpleNamespace(is_authenticated=False)))
    with check.assertRaises(ValueError):
        proyectos.contrast_activation(overrides={"budget": {"max_credits_per_billing_period": 500}}, **fields)
    # El último envío confirmado prevalece: la variante contrastada no lo sustituye.
    with check.assertRaises(proyectos.ActivationError):
        proyectos.activate(attempt=attempt, overrides=SETTINGS_B, **fields)
    check.assertEqual(proyectos.activate(attempt=attempt, overrides=SETTINGS_A, **fields).pk, project.pk)
    project.refresh_from_db()
    check.assertEqual(project.settings_snapshot, snapshot)
    check.assertEqual(list(ResearchEvent.objects.filter(project_id=project.pk).values()), rows)
    print("Contraste de variantes verificado")


if __name__ == "__main__":
    from pruebas.portal_case import setup

    setup(Path(sys.argv[1]))
    check_receipts()
    check_contrast()
