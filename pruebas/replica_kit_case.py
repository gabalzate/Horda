"""Entrada y cesión de un revisor acreditado sobre una tarea de P30."""
import json
from pathlib import Path
import sys
from uuid import uuid4

from kit import ensayo
from kit.nucleo import instalar
from pruebas.participacion_case import Participant
from pruebas.portal_case import administrator, check, setup
from pruebas.replica_case import project_sample, reviewer, sample


def exercise(directory):
    from servidor.administracion.fuentes import submit_source
    from servidor.agentes import mercado
    from servidor.agentes.participacion import ConnectedTrial
    from servidor.integridad.replica import TrialReview, receipt

    _, admin = administrator()
    project, events = project_sample(admin)
    key, event = project.pk, events["P30"]
    resources, trust = ensayo.publish(directory, ensayo.artifacts())
    profile = instalar.select_kit(json.loads(ensayo.artifacts()[instalar.BASE + "catalogo.json"]), instalar.PROFILE)
    now = 3600
    clock = lambda: now
    task = "replicar"
    mercado.publish_task(key, event, actor_id="equipo", task_id=task, role="independent_reproducer",
                         target_version="V4", skill="cost", estimated_minutes=10,
                         estimated_tokens=5000, priority=1, reason="Contraste de tarifa")
    host = ConnectedTrial(key, event, clock=clock)
    guest = Participant(resources, trust, directory / "equipo", "Nube")
    seat = guest.enter(host, "mcp", clock, profile, task)
    check.assertIsNone(seat["handoff"])
    ready = False
    trial = TrialReview(host, guest.session, guest.rid, sample(key, event, "61"), can_process=lambda: ready)
    with check.assertRaises(PermissionError):
        trial.inputs()
    ready = True
    inputs = trial.inputs(prior_exposure=True)
    check.assertIsNone(trial.receipt())
    with check.assertRaises(PermissionError):
        trial.compare()
    brief = host.brief(guest.session, task_version="t1", research_margin=5000, handoff_margin=1000)
    check.assertEqual(brief["restriction"], "independent_inputs_only")
    check.assertFalse(brief["context"])
    response = reviewer(inputs)
    guest.local.pause()
    with check.assertRaises(PermissionError):
        trial.submit(response)
    with check.assertRaises(PermissionError):
        trial.receipt()
    guest.local.resume(authorized=True)
    now += 20
    seq = trial.submit(response)
    check.assertEqual(trial.receipt(), dict(calculation=seq, inputs_sha256=response["inputs_sha256"]))
    ready = False
    with check.assertRaises(PermissionError):
        trial.receipt()
    with check.assertRaises(PermissionError):
        trial.compare()
    ready = True
    now += 20
    visible = trial.compare()
    check.assertTrue(visible["prior_exposure"])
    check.assertEqual(visible["independence"], "unverified")
    check.assertLess(seq, visible["release"])
    source = str(submit_source(project_id=key, event_id=event, contribution_id=uuid4(),
                               citation="Tarifa de ensayo E124").pk)
    guest.save("recalculo", source)
    guest.close(0)
    with check.assertRaises(PermissionError):
        receipt(key, session=guest.session, reservation_id=guest.rid, now=now)
    with check.assertRaises(PermissionError):
        trial.receipt()
    with check.assertRaises(PermissionError):
        trial.compare()
    print("P30 · sesión acreditada · exposición previa · recálculo y contraste · cesión")


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    setup(folder)
    exercise(folder)
