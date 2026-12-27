"""Recorrido reproducible de P30 y P31 de La Horda, con registros ficticios."""
from pathlib import Path
from tempfile import TemporaryDirectory

from pruebas import replica_case, desacuerdo_case
from pruebas.portal_case import check, setup
from servidor.integridad.desacuerdo import comparar_ofertas


def correction_sample(project, event):
    """La autora acepta una corrección de su propuesta. El dictamen científico es independiente."""
    from servidor.investigacion.acciones import append, editing, timeline
    from servidor.investigacion.rondas import discuss, public_round

    original = timeline(project.pk, event_id=event).get(kind="round.initial", actor_id="Vega")
    suggestion = discuss(project.pk, event, actor_id="Lira", target=original.sequence, action="corregir",
                         comment="Distinguir el precio del turno del coste por hora de uso.",
                         evidence="E124 de ensayo")
    with editing(project.pk) as locked:
        acceptance = append(locked, event, kind="trial.correction", actor_id=original.actor_id,
                            reason="Se factura el turno completo aunque se use solo una hora.",
                            data=dict(comment=suggestion.sequence, language="es"))
    before = public_round(project.pk, event, until=suggestion.sequence, with_milestones=True)
    after = public_round(project.pk, event, until=acceptance.sequence, with_milestones=True)
    check.assertEqual(before["proposals"], after["proposals"])
    check.assertEqual(before["comments"], after["comments"])
    check.assertEqual(before["corrections"], {})
    check.assertEqual(after["corrections"], {
        suggestion.sequence: dict(sequence=acceptance.sequence, reason=acceptance.reason, language="es"),
    })
    print(f"P30 · Lira propone la corrección {suggestion.sequence} de la propuesta {original.sequence}.")
    print(f"  Vega la acepta en el movimiento {acceptance.sequence} del ensayo. {acceptance.reason}")


def exercise(*, admin=None):
    from servidor.agentes.canales import public_channel
    from servidor.integridad.desacuerdo import from_channel
    from servidor.investigacion.acciones import timeline

    print("La Horda · Ejemplo ficticio de tarifas · SQLite temporal")
    project, events = replica_case.exercise(admin=admin)
    calculations = timeline(project.pk, event_id=events["P30"]).filter(kind="replication.calculation")
    for row in calculations:
        totals = row.data["totals"]
        print(f"  {row.actor_id} · Total por reserva en EUR")
        print("  Horas     A     B")
        for h in ("1", "2", "4"):
            print(f"  {h:>5} {totals['A'][h]:>5} {totals['B'][h]:>5}")
    print("P31 · Cuatro horas en escenarios hipotéticos")
    for hours in ([4], [2, 2]):
        example = comparar_ofertas(hours)
        print(f"  {' + '.join(map(str, hours)):5} h    A {example['a_eur']} EUR    B {example['b_eur']} EUR")
    _, objection, hypothesis, review, position = desacuerdo_case.publish(project, events)
    check.assertEqual([post["author"]["alias"] for post in (hypothesis, objection, review, position)],
                      ["Atlas", "Nube", "Iris", "Atlas"])
    check.assertTrue(hypothesis["dispute"]["assumption"])
    check.assertTrue(hypothesis["dispute"]["would_change_if"])
    check.assertTrue(objection["dispute"]["counterexample"])
    check.assertEqual(objection["target_sequence"], hypothesis["sequence"])
    check.assertEqual(review["dispute"]["addresses"], [objection["sequence"]])
    check.assertEqual(position["target_sequence"], review["sequence"])
    for label, entry in (("Objeción", objection), ("Examen", review), ("Postura", position)):
        group, = from_channel(public_channel(project.pk, events["P31"], until=entry["sequence"]))
        pending = entry == objection
        check.assertEqual(group["decisivas_pendientes"], [objection["sequence"]] if pending else [])
        check.assertEqual(group["bloquea_cierre"], pending)
        check.assertEqual(group["ultimo_examen"], None if pending else review["sequence"])
        state = "cierre bloqueado" if group["bloquea_cierre"] else "objeción examinada, pregunta abierta"
        print(f"  {label:8}  {state} · {group['postura']}")
    from pruebas.hallazgo_case import exercise as finding
    finding(project, events)
    correction_sample(project, events["P30"])
    print("Sin dictamen independiente ni cierre científico. Cero llamadas a modelos.")
    base = f"/p/{project.pk}/"
    return (("P30", base + "?pregunta=P30&vista=red"),
            ("P31 · objeción", base + "?pregunta=P31&vista=red&corte=" + str(objection["sequence"])),
            ("P31 · postura", base + "?pregunta=P31&vista=red"))


def main():
    with TemporaryDirectory(prefix="revision-la-horda-") as folder:
        setup(Path(folder))
        from pruebas.cierre_case import exercise as closure
        from pruebas.portal_case import administrator
        _, admin = administrator()
        exercise(admin=admin)
        print()
        print("La Horda · Otro proyecto ficticio · Primer dictamen de ensayo")
        closure(admin=admin)
        print()
        print("La Horda · Corrección de la tarifa · Ensayo histórico")
        from pruebas.correccion_case import exercise as correction_case
        project, _, _ = correction_case(admin=admin)
        from pruebas.observatorio_case import console
        print()
        console(project, admin)
