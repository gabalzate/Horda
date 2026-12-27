"""Criterios de T012 con una ronda y una fuente ficticias."""

from datetime import UTC, datetime, timedelta, timezone, tzinfo
import unittest
from unittest.mock import patch

from kit.nucleo import propuestas
from servidor.investigacion.criterios import (diagnose_round, group_claims, parse_claim, relate_claims, stall_cause,
                                              trial_proposals, validate_proposal)


def proposal():
    return {
        "general_objective": "Comparar el coste de reservar una sala.",
        "specific_objectives": ["Precisar la unidad de cobro.", "Identificar los descuentos."],
        "assumptions": ["Se usa la misma sede."],
        "sources": ["F1, versión 1"],
    }


class ProposalTests(unittest.TestCase):
    def test_only_validated_values_survive_changes_to_input(self):
        """Intercalar una edición entre la comprobación de un texto y su uso."""
        branch = dict(text="¿Cuánto dura el turno?", contribution="Convertir turnos a horas")
        original = dict(proposal(), branches=[branch])
        expected = dict(proposal(), branches=[branch.copy()])
        validate_text = propuestas._text

        def edit_after_check(value, field):
            validate_text(value, field)
            if field == "general_objective":
                original[field] = None
            elif field == "specific_objectives":
                original[field].clear()
            elif field == "aporte":
                branch["text"] = ""

        with patch.object(propuestas, "_text", edit_after_check):
            self.assertEqual(validate_proposal(original), expected)

    def test_separate_copy(self):
        original = proposal()
        stored = validate_proposal(original)
        for field in ("specific_objectives", "assumptions", "sources"):
            original[field].clear()
        self.assertEqual(stored, proposal())
        initial = dict(proposal(), assumptions=[], sources=[])
        self.assertEqual(validate_proposal(initial), initial)

    def test_shape_and_text(self):
        for missing in proposal():
            data = proposal()
            del data[missing]
            with self.subTest(missing=missing), self.assertRaises(ValueError):
                validate_proposal(data)
        for change in (dict(general_objective=" \t"), dict(specific_objectives=[]),
                       dict(specific_objectives=[""]), dict(assumptions="Un supuesto"),
                       dict(sources=[None]), dict(sources=["F1\0"]), dict(sources=["\ud800"]),
                       dict(agent_id="Vega"), dict(round_id="R2"), dict(consensus=True)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate_proposal(proposal() | change)

    def test_free_content_with_optional_branches(self):
        free = dict(proposal(), general_objective="Medir 3 m² · ñandú, «cita» y 10 % ¿sin guion?",
                    assumptions=[], sources=[])
        self.assertEqual(validate_proposal(free), free)
        self.assertEqual(validate_proposal(dict(free, branches=[])), dict(free, branches=[]))
        branches = [dict(text="¿Qué cambia los festivos?", contribution="Separar los días especiales."),
                    dict(text="¿Quién abre la sala?", contribution="Identificar a la persona responsable.")]
        stored = validate_proposal(dict(free, branches=branches))
        self.assertEqual(stored["branches"], branches)
        branches[0]["text"] = "Editado después"
        branches.append(dict(text="¿Otra?", contribution="Otra."))
        self.assertEqual([b["text"] for b in stored["branches"]],
                         ["¿Qué cambia los festivos?", "¿Quién abre la sala?"])
        for invalid in (None, "¿Una?", {}, (), [None], [dict(text="¿Sola?")],
                        [dict(text="¿Una?", contribution=" ")], [dict(text="", contribution="Aporte")],
                        [dict(text="¿Una?", contribution="Aporte", author="Vega")]):
            with self.subTest(branches=invalid), self.assertRaises(ValueError):
                validate_proposal(dict(free, branches=invalid))

    def test_trial_originals_stay_previous_version(self):
        node = dict(question_id="P1", version=2, text="¿Cuánto cuesta la sala?")
        originals = trial_proposals(node, criteria="Coste por hora", background=None)
        self.assertEqual(len(originals), 2)
        self.assertNotEqual(originals[0][0], originals[1][0])
        for agent, original in originals:
            with self.subTest(agent=agent):
                self.assertNotIn("schema_version", original)
                self.assertEqual(validate_proposal(original), original)

    def test_only_plain_dictionaries(self):
        class Subclass(dict):
            pass

        for value in (None, [], "propuesta", Subclass(proposal())):
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_proposal(value)


class DiagnosisTests(unittest.TestCase):
    start = datetime(2030, 1, 1, tzinfo=UTC)
    due = start + timedelta(hours=24)

    def review(self, **changes):
        values = dict(last_progress_at=self.start, now=self.due, proposal_count=0, review_hours=24)
        return diagnose_round(**(values | changes))

    def test_exact_deadline_and_new_progress(self):
        self.assertIsNone(self.review(now=self.due - timedelta(microseconds=1)))
        self.assertIsNone(self.review(last_progress_at=self.start + timedelta(hours=1)))
        at_cutoff = self.review(now=self.due.astimezone(timezone(timedelta(hours=-5))))
        self.assertEqual(at_cutoff["review_due_at"], self.due.isoformat())
        self.assertEqual(at_cutoff, self.review(now=self.due + timedelta(days=1)))
        self.assertIsNone(self.review(review_hours=48))

    def test_review_only(self):
        for count, suggestion in ((0, "convocatoria"), (1, "La Horda fundadora"),
                                  (7, "perspectivas")):
            with self.subTest(count=count):
                result = self.review(proposal_count=count)
                self.assertEqual(set(result), {"reason", "next_action", "proposal_count",
                                               "review_due_at"})
                self.assertEqual(result["proposal_count"], count)
                self.assertIn("Falta", result["reason"])
                self.assertIn(suggestion, result["next_action"])

    def test_invalid_inputs(self):
        for change in (dict(now=self.start.replace(tzinfo=None)), dict(now=self.start - timedelta(1)),
                       dict(last_progress_at=None), dict(proposal_count=-1), dict(proposal_count=True),
                       dict(review_hours=0), dict(review_hours=True), dict(review_hours=10**15)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.review(**change)


class _HusoConCambio(tzinfo):
    """Huso ficticio y determinista, sin depender de tzdata del sistema.

    UTC+1 en invierno y UTC+2 desde 2030-03-31T01:00Z hasta 2030-10-27T01:00Z.
    Sigue PEP 495: en la hora repetida, fold=0 es la primera pasada (UTC+2).
    """
    STD, DST = timedelta(hours=1), timedelta(hours=2)
    SPRING, AUTUMN = datetime(2030, 3, 31, 1), datetime(2030, 10, 27, 1)

    def utcoffset(self, dt):
        if dt is None:
            return self.STD
        wall = dt.replace(tzinfo=None, fold=0)
        if self.SPRING + self.DST <= wall < self.AUTUMN + self.STD:
            return self.DST
        if self.SPRING + self.STD <= wall < self.SPRING + self.DST:
            return self.DST if dt.fold else self.STD
        if self.AUTUMN + self.STD <= wall < self.AUTUMN + self.DST:
            return self.STD if dt.fold else self.DST
        return self.STD

    def dst(self, dt):
        return self.utcoffset(dt) - self.STD

    def tzname(self, dt):
        return "FIC"

    def fromutc(self, dt):
        if not isinstance(dt, datetime) or dt.tzinfo is not self:
            raise ValueError("fromutc requiere este huso")
        moment = dt.replace(tzinfo=None)
        if self.SPRING <= moment < self.AUTUMN:
            return (moment + self.DST).replace(tzinfo=self)
        fold = int(self.AUTUMN <= moment < self.AUTUMN + timedelta(hours=1))
        return (moment + self.STD).replace(tzinfo=self, fold=fold)


HUSO_CAMBIO = _HusoConCambio()
HUSOS = (UTC, timezone(timedelta(hours=-5)), timezone(timedelta(hours=5, minutes=45)), HUSO_CAMBIO)


class ControlledClockTests(unittest.TestCase):
    """T012. Reloj controlado: «now» es explícito y la función no lee el reloj real."""

    def review(self, start, now, hours):
        return diagnose_round(last_progress_at=start, now=now, proposal_count=1, review_hours=hours)

    def test_same_instant_in_every_zone_across_dst_change(self):
        for label, start in (("primavera", datetime(2030, 3, 30, 12, tzinfo=UTC)),
                             ("otoño", datetime(2030, 10, 26, 12, tzinfo=UTC))):
            due = start + timedelta(hours=24)
            local_start, local_due = start.astimezone(HUSO_CAMBIO), due.astimezone(HUSO_CAMBIO)
            # El intervalo cruza de verdad el cambio: la hora de pared no avanza 24 h.
            self.assertNotEqual(local_start.utcoffset(), local_due.utcoffset())
            self.assertNotEqual(local_due.replace(tzinfo=None) - local_start.replace(tzinfo=None),
                                timedelta(hours=24))
            expected = self.review(start, due, 24)
            self.assertEqual(expected["review_due_at"], due.isoformat())
            self.assertEqual(set(expected), {"reason", "next_action", "proposal_count", "review_due_at"})
            for start_zone in HUSOS:
                for now_zone in HUSOS:
                    with self.subTest(cambio=label, inicio=str(start_zone), ahora=str(now_zone)):
                        progress = start.astimezone(start_zone)
                        before = (due - timedelta(microseconds=1)).astimezone(now_zone)
                        self.assertIsNone(self.review(progress, before, 24))
                        self.assertEqual(self.review(progress, due.astimezone(now_zone), 24), expected)

    def test_deadline_at_the_clock_change(self):
        # En ambos cambios vence a las 01:00 UTC, justo cuando salta el reloj local.
        for day, start_hour, due_hour, fold in (
            (datetime(2030, 3, 31, tzinfo=HUSO_CAMBIO), 1, 3, 0),
            (datetime(2030, 10, 27, tzinfo=HUSO_CAMBIO), 2, 2, 1),
        ):
            with self.subTest(fecha=day.date()):
                start = day.replace(hour=start_hour)
                before = start.replace(minute=59, second=59, microsecond=999999)
                cutoff = day.replace(hour=due_hour, fold=fold)
                due_utc = datetime(2030, day.month, day.day, 1, tzinfo=UTC)
                self.assertIsNone(self.review(start, before, 1))
                notice = self.review(start, cutoff, 1)
                self.assertEqual(notice["review_due_at"], due_utc.isoformat())
                self.assertEqual(set(notice), {"reason", "next_action", "proposal_count", "review_due_at"})
                self.assertEqual(notice, self.review(start, due_utc + timedelta(microseconds=1), 1))

    def test_repeated_hour_is_distinguished_by_fold(self):
        first = datetime(2030, 10, 27, 2, 30, tzinfo=HUSO_CAMBIO)
        second = first.replace(fold=1)
        self.assertEqual(first.astimezone(UTC), datetime(2030, 10, 27, 0, 30, tzinfo=UTC))
        self.assertEqual(second.astimezone(UTC), datetime(2030, 10, 27, 1, 30, tzinfo=UTC))
        self.assertEqual(datetime(2030, 10, 27, 1, 30, tzinfo=UTC).astimezone(HUSO_CAMBIO).fold, 1)
        # Misma hora de pared, una hora real después: vence exactamente en la segunda pasada.
        # Restar en UTC: la aritmética local pondría fold=0 y saltaría a la primera pasada.
        just_before = (second.astimezone(UTC) - timedelta(microseconds=1)).astimezone(HUSO_CAMBIO)
        self.assertEqual((just_before.fold, just_before.hour, just_before.minute), (1, 2, 29))
        self.assertIsNone(self.review(first, just_before, 1))
        result = self.review(first, second, 1)
        self.assertEqual(result["review_due_at"], "2030-10-27T01:30:00+00:00")
        # Aviso, no cierre: el resultado no cambia al seguir pasando el tiempo.
        self.assertEqual(result, self.review(first, second + timedelta(days=3), 1))
        self.assertEqual(set(result), {"reason", "next_action", "proposal_count", "review_due_at"})

        # Un avance en la segunda pasada reinicia el plazo una hora real más tarde.
        with self.assertRaises(ValueError):
            self.review(second, first, 1)
        self.assertIsNone(self.review(second, second, 1))
        next_due = datetime(2030, 10, 27, 2, 30, tzinfo=UTC)
        self.assertIsNone(self.review(second, next_due - timedelta(microseconds=1), 1))
        self.assertEqual(self.review(second, next_due, 1)["review_due_at"], next_due.isoformat())


class StallCauseTests(unittest.TestCase):
    def test_phase_and_priority(self):
        for values, cause in (
            (dict(proposal_count=0), "sin_propuestas"),
            (dict(proposal_count=1), "una_propuesta"),
            (dict(proposal_count=3), "apertura_pendiente"),
            (dict(proposal_count=2, opened=True), "debate_sin_avance"),
            (dict(proposal_count=2, opened=True, reconsidered=True), "reconsideracion_pendiente"),
            (dict(proposal_count=2, opened=True, reconsidered=True, missing_criteria=True), "criterio_pendiente"),
        ):
            with self.subTest(values=values):
                self.assertEqual(stall_cause(**values), cause)

    def test_invalid_inputs(self):
        for values in (dict(proposal_count=-1), dict(proposal_count=True), dict(proposal_count="1"),
                       dict(proposal_count=2, opened=1), dict(proposal_count=2, reconsidered=None),
                       dict(proposal_count=2, missing_criteria="sí")):
            with self.subTest(values=values), self.assertRaises(ValueError):
                stall_cause(**values)


# Datos ficticios. Sala A y B, turnos de marzo de 2026.
MINUTES = "Duración del turno = 90 min · Sala A · 2026-03-02"
HOURS = "duracion del turno = 1,5 h · sala a · 2026-03-02"
LONGER = "Duración del turno = 2 h · Sala A · 2026-03-02"
OTHER_ROOM = "Duración del turno = 2 h · Sala B · 2026-03-02"
LATER = "Duración del turno = 2 h · Sala A · 2026-03-09"
MONTH = "Duración del turno = 2 h · Sala A · 2026-03"


class ClaimTests(unittest.TestCase):
    def test_parse_equivalent_units(self):
        self.assertEqual(parse_claim(MINUTES)["canonical"], parse_claim(HOURS)["canonical"])
        self.assertEqual(parse_claim(MINUTES)["canonical"], "90")
        self.assertEqual(parse_claim("Recorrido = 1,2 km · Parque ficticio · 2026-03-02")["canonical"],
                         parse_claim("Recorrido = 1200 m · Parque ficticio · 2026-03-02")["canonical"])
        rate = parse_claim("Tarifa = 20 €/h · Sala A · 2026-03")
        self.assertEqual((rate["dimension"], rate["base_unit"], rate["canonical"]),
                         ("coste/tiempo", "EUR/min", "1/3"))
        self.assertEqual(parse_claim("Ocupación = 0,125 km · Sala A · 2026-03-02")["canonical"], "125")
        stored = parse_claim(HOURS)
        self.assertEqual((stored["subject"], stored["scope"], stored["value"], stored["unit"]),
                         ("duracion del turno", "sala a", "1,5", "h"))

    def test_free_text_is_not_a_claim(self):
        for text in ("Medir 90 min por turno", "Ficha de ensayo P1 v1 · ¿Cuánto dura?", "",
                     "Inventario de ensayo E1 · La sala A dispone de dos equipos y la B de uno."):
            with self.subTest(text=text):
                self.assertIsNone(parse_claim(text))

    def test_malformed_claims(self):
        for text in ("Duración = 1.500 h · Sala A · 2026-03-02", "Duración = 1,500 h · Sala A · 2026-03-02",
                     "Duración = 90 parsecs · Sala A · 2026-03-02", "Duración = 90 min/h/h · Sala A · 2026-03-02",
                     "Duración = 90 min · Sala A · 2026-02-30", "Duración = 90 min · Sala A · 2026-13",
                     "Duración = 90 min ·   · 2026-03-02", " = 90 min · Sala A · 2026-03-02",
                     "Duración = noventa min · Sala A · 2026-03-02", "Duración = ٩٠ min · Sala A · 2026-03-02"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_claim(text)
        for value in (None, 90, b"Duracion = 90 min"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_claim(value)

    def test_relations_list_every_difference(self):
        def relate(left, right):
            return relate_claims(parse_claim(left), parse_claim(right))

        self.assertEqual(relate(MINUTES, MINUTES), dict(status="equivalente", differences=[]))
        self.assertEqual(relate(MINUTES, HOURS),
                         dict(status="equivalente", differences=["redaccion", "unidad", "valor"]))
        self.assertEqual(relate(MINUTES, LONGER), dict(status="contradictoria", differences=["unidad", "valor"]))
        self.assertEqual(relate(LONGER, OTHER_ROOM), dict(status="contexto_distinto", differences=["alcance"]))
        self.assertEqual(relate(LONGER, LATER), dict(status="contexto_distinto", differences=["fecha"]))
        # Un mes y un día de ese mes no se contrastan como si fueran la misma fecha.
        self.assertEqual(relate(LONGER, MONTH)["status"], "contexto_distinto")
        self.assertEqual(relate(MINUTES, "Duración del turno = 90 m · Sala A · 2026-03-02")["status"],
                         "no_comparable")
        self.assertEqual(relate(MINUTES, "Duración de la pausa = 90 min · Sala A · 2026-03-02")["status"],
                         "sin_relacion")
        for left, right in ((MINUTES, HOURS), (MINUTES, LONGER), (LONGER, OTHER_ROOM)):
            with self.subTest(left=left, right=right):
                self.assertEqual(relate(left, right), relate(right, left))

    def test_grouping_keeps_every_original(self):
        entries = [
            dict(sequence=3, actor="Iris", field="assumptions", text=LONGER),
            dict(sequence=4, actor="Vega", field="assumptions", text=MINUTES),
            dict(sequence=5, actor="Lira", field="assumptions", text=HOURS),
            dict(sequence=6, actor="Sol", field="assumptions", text=MINUTES),
            dict(sequence=6, actor="Sol", field="sources", text="Registro ficticio R7"),
            dict(sequence=7, actor="Iris", field="assumptions", text=OTHER_ROOM),
            dict(sequence=8, actor="Vega", field="evidence", text=LATER, target=4, action="corregir"),
            dict(sequence=9, actor="Lira", field="evidence", text="Duración = 1.500 h · Sala A · 2026-03-02",
                 target=3, action="refutar"),
        ]
        saved = [dict(entry) for entry in entries]
        result = group_claims(entries)
        self.assertEqual(entries, saved)
        shared, room, later = result["groups"]
        self.assertEqual([m["sequence"] for m in shared["members"]], [3, 4, 5, 6])
        self.assertEqual([{k: v for k, v in m.items() if k != "claim"} for m in shared["members"]], saved[:4])
        self.assertEqual(shared["status"], "contradictoria")
        # Orden de llegada. Dos apoyos para 90 min no desplazan ni ocultan el primer valor.
        self.assertEqual([(v["canonical"], v["sequences"]) for v in shared["values"]],
                         [("120", [3]), ("90", [4, 5, 6])])
        for key in ("consensus", "selected", "adopted", "majority", "text"):
            self.assertNotIn(key, shared)
        self.assertEqual((room["status"], later["status"]), ("unica", "unica"))
        self.assertEqual(later["members"][0]["target"], 4)
        self.assertEqual(shared["related"], [dict(group=1, differences=["alcance"]),
                                             dict(group=2, differences=["fecha"])])
        self.assertEqual(room["related"], [dict(group=0, differences=["alcance"]),
                                           dict(group=2, differences=["alcance", "fecha"])])
        invalid, = result["invalid"]
        self.assertEqual((invalid["sequence"], invalid["target"], invalid["error"]),
                         (9, 3, "Separador numérico ambiguo"))
        entries[1]["text"] = "Editado después"
        self.assertEqual(shared["members"][1]["text"], MINUTES)

    def test_equivalent_group_and_invalid_entries(self):
        result = group_claims([dict(sequence=1, actor="Vega", text=MINUTES),
                               dict(sequence=2, actor="Lira", text=HOURS)])
        group, = result["groups"]
        self.assertEqual((group["status"], group["related"]), ("equivalente", []))
        self.assertEqual([m["text"] for m in group["members"]], [MINUTES, HOURS])
        self.assertEqual(group_claims([]), dict(groups=[], invalid=[]))
        for entry in (None, dict(text=MINUTES), dict(sequence="1", text=MINUTES),
                      dict(sequence=True, text=MINUTES), dict(sequence=1, text=None)):
            with self.subTest(entry=entry), self.assertRaises(ValueError):
                group_claims([entry])

    def test_rates_keep_contradiction_apart_from_fixed_amount(self):
        """Dos tarifas equivalentes no resuelven la discrepancia ni absorben el importe fijo."""
        per_hour = "Tarifa = 30 €/h · Sala A · 2026-03-02"
        fixed = "Tarifa = 30 € · Sala A · 2026-03-02"
        per_minute = "Tarifa = 0,5 EUR/min · Sala A · 2026-03-02"
        higher = "Tarifa = 0,51 EUR/min · Sala A · 2026-03-02"
        hour, amount, minute, other = map(parse_claim, (per_hour, fixed, per_minute, higher))
        for claim, canonical in ((hour, "1/2"), (minute, "1/2"), (other, "51/100")):
            self.assertEqual((claim["dimension"], claim["base_unit"], claim["canonical"]),
                             ("coste/tiempo", "EUR/min", canonical))
        self.assertEqual((amount["dimension"], amount["base_unit"], amount["canonical"]), ("coste", "EUR", "30"))
        self.assertEqual(relate_claims(hour, minute)["status"], "equivalente")
        self.assertEqual(relate_claims(minute, other)["status"], "contradictoria")
        self.assertEqual(relate_claims(hour, amount)["status"], "no_comparable")

        # Vega firma tanto la tarifa como el importe intercalado, con la misma cifra.
        entries = [dict(sequence=1, actor="Vega", field="assumptions", text=per_hour),
                   dict(sequence=2, actor="Vega", field="assumptions", text=fixed),
                   dict(sequence=3, actor="Lira", field="assumptions", text=per_minute),
                   dict(sequence=4, actor="Iris", field="assumptions", text=higher)]
        saved = [dict(entry) for entry in entries]
        result = group_claims(entries)
        self.assertEqual(entries, saved)
        self.assertEqual(result["invalid"], [])
        rate, total = result["groups"]
        self.assertEqual((rate["dimension"], rate["base_unit"], rate["status"]),
                         ("coste/tiempo", "EUR/min", "contradictoria"))
        self.assertEqual((total["dimension"], total["base_unit"], total["status"]), ("coste", "EUR", "unica"))
        self.assertEqual(rate["members"], [dict(saved[0], claim=hour), dict(saved[2], claim=minute),
                                           dict(saved[3], claim=other)])
        self.assertEqual(total["members"], [dict(saved[1], claim=amount)])
        self.assertEqual(rate["values"], [dict(canonical="1/2", base_unit="EUR/min", sequences=[1, 3]),
                                          dict(canonical="51/100", base_unit="EUR/min", sequences=[4])])
        self.assertEqual(total["values"], [dict(canonical="30", base_unit="EUR", sequences=[2])])
        for group in (rate, total):
            self.assertEqual(group["related"], [])
            for key in ("count", "votes", "support", "weight", "consensus",
                        "selected", "adopted", "majority", "text"):
                self.assertNotIn(key, group)
