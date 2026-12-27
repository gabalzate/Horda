"""T040. Una cifra, varias rutas, una edición y un método reutilizado."""
import unittest
from copy import deepcopy
from dataclasses import asdict, replace
from graphlib import CycleError

from servidor.integridad.impacto import Reference, Use, affected


class ImpactTests(unittest.TestCase):
    def test_cross_project_and_diamond(self):
        price = Reference("base", "e30", "1.0", "importe")
        method = replace(price, part="método")
        rate = replace(price, part="por hora")
        comparison = replace(price, event="e31", part="comparación")
        publication = Reference("otro", "e1", "1.1", "tabla")
        uses = [
            Use(price, rate, "Uso completo"),
            Use(price, comparison, "Por turno"),
            Use(rate, publication, "Cuatro horas"),
            Use(comparison, publication, "Primera edición"),
            Use(method, replace(publication, part="algoritmo"), "Sin datos de origen"),
            Use(replace(price, edition="1.1"), replace(publication, part="actual"), "Tarifa posterior"),
            Use(replace(price, project="otro"), replace(publication, part="otra"), "Otro proyecto"),
        ]
        output = affected(price, uses + uses)
        self.assertEqual([item["target"]["part"] for item in output], ["importe", "por hora", "comparación", "tabla"])
        self.assertEqual(len(output[-1]["inputs"]), 2)
        self.assertEqual(len(affected(method, uses)), 2)
        with self.assertRaises(CycleError):
            affected(price, uses + [Use(publication, price, "Ciclo")])
        with self.assertRaises(ValueError):
            Use(price, publication, " ")

    def test_method_with_local_data_and_second_path_to_the_value(self):
        price = Reference("base", "e30", "1.0", "importe")
        method = replace(price, part="método")
        formula = Reference("otro", "e1", "1.0", "fórmula")
        report = replace(formula, part="informe")
        uses = [Use(method, formula, "Con tarifas propias"), Use(formula, report, "Cálculo local")]
        self.assertEqual(affected(price, uses), [dict(target=asdict(price), inputs=[])])
        self.assertEqual([r["target"] for r in affected(method, uses)], list(map(asdict, (method, formula, report))))
        uses.append(Use(price, report, "Comparar con el importe publicado"))
        changed, comparison = affected(price, uses)
        self.assertEqual(changed["target"], asdict(price))
        self.assertEqual(comparison["target"], asdict(report))
        self.assertEqual(comparison["inputs"], [dict(source=asdict(price), conditions=uses[-1].conditions)])

    def test_uneven_paths_converge_once_after_all_causes(self):
        price = Reference("base", "e30", "1.0", "TAB/B/importe")
        clause = replace(price, part="c2")
        rate = replace(price, part="c1")
        check = replace(price, part="control")
        comparison = replace(price, event="e31", part="P31")
        edition = replace(price, event="e1", part="edición")
        uses = [
            Use(price, comparison, "B se compara por turno completo."),
            Use(price, rate, "Se divide el importe por las horas del turno."),
            Use(clause, rate, "E124 establece la unidad de cobro."),
            Use(rate, check, "Cuatro y dos horas."),
            Use(check, comparison, "Una reserva de cuatro horas."),
            Use(comparison, edition, "La edición recomienda la oferta de menor coste."),
        ]
        output = affected(price, uses + list(reversed(uses)))
        parts = [row["target"]["part"] for row in output]
        # P31 llega por un camino corto y otro largo. Aparece una vez, tras todas sus causas.
        self.assertEqual(parts, ["TAB/B/importe", "c1", "control", "P31", "edición"])
        causes = {row["target"]["part"]: [i["source"]["part"] for i in row["inputs"]] for row in output}
        self.assertEqual(causes, {"TAB/B/importe": [], "c1": ["TAB/B/importe"], "control": ["c1"],
                                  "P31": ["TAB/B/importe", "control"], "edición": ["P31"]})
        # La cláusula no cambia. No figura como causa ni como resultado.
        self.assertNotIn("c2", parts)
        self.assertEqual(sum(len(row["inputs"]) for row in output), 5)

        legacy = [output[i] for i in (0, 3, 1, 4, 2)]
        self.assertEqual(affected(price, uses, recorded=legacy), legacy)
        incomplete = [dict(row, inputs=[]) if row["target"]["part"] == "P31" else row for row in legacy]
        self.assertEqual(affected(price, uses, recorded=incomplete), output)
        # Los mismos destinos con una condición distinta ya no describen el aviso guardado.
        for recorded in (legacy, output):
            changed = deepcopy(recorded)
            row = next(item for item in changed if item["target"]["part"] == "P31")
            row["inputs"][1]["conditions"] = "Una reserva de seis horas."
            snapshot = deepcopy(changed)
            self.assertEqual(affected(price, uses, recorded=changed), output)
            self.assertEqual(changed, snapshot)
        extra = replace(uses[0], conditions="B se compara en temporada alta.")
        revised = affected(price, uses + [extra, extra], recorded=legacy)
        self.assertEqual([r["target"] for r in revised], [r["target"] for r in output])
        self.assertEqual([i["conditions"] for i in revised[3]["inputs"]],
                         [uses[0].conditions, extra.conditions, uses[4].conditions])

    def test_unrelated_reference_with_same_edition(self):
        price = Reference("base", "e30", "1.0", "importe")
        other = replace(price, part="otro")
        target = replace(price, event="e31", part="P31")
        uses = [Use(other, target, "Sin relación con el importe"), Use(price, target, "Por turno")]
        _, row = affected(price, uses)
        self.assertEqual(row["inputs"], [dict(source=asdict(price), conditions="Por turno")])

    def test_same_part_in_two_events_propagates_only_its_own_uses(self):
        turn = Reference("base", "e30", "1.0", "importe")
        other = replace(turn, event="e31")
        table = replace(turn, part="tabla")
        notice = replace(table, part="aviso")
        summary = replace(other, part="resumen")
        uses = [
            Use(turn, table, "El turno alimenta la tabla."),
            Use(other, table, "El otro evento también alimenta la tabla."),
            Use(other, summary, "Solo e31 publica el resumen."),
            Use(table, notice, "La tabla avisa del cambio."),
        ]
        first = affected(turn, uses)
        second = affected(other, uses)
        self.assertEqual([row["target"] for row in first], list(map(asdict, (turn, table, notice))))
        self.assertEqual([row["target"] for row in second], list(map(asdict, (other, table, summary, notice))))
        self.assertEqual(first[1]["inputs"], [dict(source=asdict(turn), conditions=uses[0].conditions)])
        self.assertEqual(second[1]["inputs"], [dict(source=asdict(other), conditions=uses[1].conditions)])
        self.assertEqual(affected(turn, uses, recorded=second), first)
        self.assertEqual(affected(other, uses, recorded=first), second)

    def test_only_cycles_reachable_from_the_changed_value_block_the_notice(self):
        price = Reference("base", "e30", "1.0", "importe")
        total = replace(price, part="total")
        method = Reference("otro", "e1", "1.0", "método")
        table = replace(method, part="tabla")
        uses = [Use(price, total, "Dos turnos")]
        notice = affected(price, uses)
        uses.extend([Use(method, table, "Método local"), Use(table, method, "Ciclo ajeno")])
        # Una causa adicional del total tampoco es un uso del importe.
        for extra in ([], [Use(table, total, "Datos propios")]):
            for saved in (None, notice):
                self.assertEqual(affected(price, iter(uses + extra), recorded=saved), notice)
                with self.assertRaises(CycleError):
                    affected(price, uses + extra + [Use(total, method, "Ahora usa el total")], recorded=saved)

    def test_outside_predecessor_does_not_reorder_new_notices(self):
        price = Reference("base", "e30", "1.0", "importe")
        first, second = (replace(price, part=part) for part in ("turno", "mes"))
        method = replace(price, part="método")
        table = replace(price, part="tabla")
        uses = [Use(price, first, "Por turno"), Use(price, second, "Por mes")]
        expected = affected(price, uses)
        # El orden topológico global retrasaba el turno hasta procesar la tabla.
        uses.extend([Use(method, table, "Tarifas"), Use(table, first, "Calendario")])
        previous = [expected[0], expected[2], expected[1]]
        self.assertEqual(affected(price, uses), expected)
        self.assertEqual(affected(price, uses, recorded=previous), previous)
        incomplete = [previous[0], previous[1], dict(previous[2], inputs=[])]
        self.assertEqual(affected(price, uses, recorded=incomplete), expected)

    def test_retry_with_previous_order_missing_an_intermediate_cause(self):
        price = Reference("base", "e30", "1.0", "importe")
        rate, month, check = (replace(price, part=part) for part in ("c1", "mes", "control"))
        comparison = replace(price, event="e31", part="P31")
        edition = replace(price, event="e1", part="edición")
        method = Reference("otro", "e1", "1.0", "método")
        table = replace(method, part="tabla")
        uses = [
            Use(price, rate, "Importe por hora"),
            Use(price, comparison, "Por turno completo"),
            Use(price, month, "Resumen mensual"),
            Use(rate, check, "Cuatro y dos horas"),
            Use(check, comparison, "Una reserva de cuatro horas"),
            Use(comparison, edition, "Oferta de menor coste"),
            Use(method, table, "Tarifas locales"),
            Use(table, rate, "Calendario de turnos"),
        ]
        expected = affected(price, uses)
        self.assertEqual([row["target"]["part"] for row in expected],
                         ["importe", "c1", "mes", "control", "P31", "edición"])
        # El calendario ajeno retrasaba c1 en el orden global anterior.
        previous = [expected[i] for i in (0, 2, 1, 3, 4, 5)]
        self.assertEqual(affected(price, uses, recorded=previous), previous)
        self.assertEqual(expected[4]["inputs"], [dict(source=asdict(price), conditions=uses[1].conditions),
                                                 dict(source=asdict(check), conditions=uses[4].conditions)])
        missing_cause = deepcopy(previous)
        missing_cause[4]["inputs"].pop()
        missing_row = deepcopy(previous)
        del missing_row[3]
        for incomplete in (missing_cause, missing_row):
            saved = deepcopy(incomplete)
            for _ in range(2):
                self.assertEqual(affected(price, uses, recorded=incomplete), expected)
                self.assertEqual(incomplete, saved)

    def test_recorded_notice_still_validates_a_later_reachable_cycle(self):
        price = Reference("base", "e30", "1.0", "importe")
        rate, month, check = (replace(price, part=part) for part in ("c1", "mes", "control"))
        comparison = replace(price, event="e31", part="P31")
        method = Reference("otro", "e1", "1.0", "método")
        table = replace(method, part="tabla")
        uses = [Use(price, comparison, "Por turno"), Use(price, rate, "Por hora"),
                Use(rate, check, "Control horario"), Use(check, comparison, "Cuatro horas"),
                Use(price, month, "Resumen mensual")]
        output = affected(price, uses)
        self.assertEqual([row["target"]["part"] for row in output], ["importe", "c1", "mes", "control", "P31"])
        self.assertEqual(output[4]["inputs"], [dict(source=asdict(price), conditions="Por turno"),
                                               dict(source=asdict(check), conditions="Cuatro horas")])
        self.assertEqual(sum(len(row["inputs"]) for row in output), len(uses))
        legacy = [output[i] for i in (0, 4, 1, 2, 3)]
        baseline = deepcopy((output, legacy))
        outside = [Use(method, table, "Método local"), Use(table, method, "Ciclo ajeno")]
        incomplete = deepcopy(legacy)
        incomplete[1]["inputs"].pop()
        self.assertEqual(affected(price, uses + outside, recorded=incomplete), output)
        for recorded in (None, output, legacy):
            self.assertEqual(affected(price, uses + outside, recorded=recorded),
                             output if recorded is None else recorded)
            for edge in (Use(price, price, "Autociclo del importe"), Use(check, check, "Autociclo del control"),
                         Use(comparison, rate, "Retorno a la tarifa"), Use(check, method, "Ahora usa el método")):
                with self.subTest(edge=edge, historical=recorded is legacy), self.assertRaises(CycleError):
                    affected(price, uses + outside + [edge], recorded=recorded)
        self.assertEqual((output, legacy), baseline)

    def test_wide_convergent_layers_from_a_generator(self):
        origin = Reference("base", "e30", "1.0", "importe")
        layers = [[origin]] + [[replace(origin, event=f"e{31 + level}", part=f"capa{level}.{index}")
                                for index in range(32)] for level in range(4)]
        # Una ficha por destino y una causa por vínculo, incluso con usos duplicados.
        links = [Use(source, target, f"{source.part} alimenta {target.part}")
                 for left, right in zip(layers, layers[1:]) for source in left for target in right]
        expected = {node: [] for layer in layers for node in layer}
        for use in links:
            expected[use.target].append(dict(source=asdict(use.source), conditions=use.conditions))
        for order in (links, reversed(links)):
            rows = affected(origin, (use for use in order for _ in range(2)))
            self.assertEqual(len(rows), len(expected))
            self.assertEqual(sum(len(row["inputs"]) for row in rows), len(links))
            positions = {Reference(**row["target"]): i for i, row in enumerate(rows)}
            self.assertEqual(positions.keys(), expected.keys())
            for target, index in positions.items():
                self.assertCountEqual(rows[index]["inputs"], expected[target])
            for left, right in zip(layers, layers[1:]):
                self.assertLess(max(map(positions.get, left)), min(map(positions.get, right)))

    def test_deep_chain(self):
        refs = [Reference("p", f"e{n}", "1.0", "dato") for n in range(1800)]
        rows = affected(refs[0], (Use(s, t, "Fecha común") for s, t in zip(refs, refs[1:])))
        self.assertEqual(len(rows), 1800)
