"""Recorrido reproducible de T001. Solo bases y archivos ficticios desechables."""
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest import TestCase
from unittest.mock import patch
from uuid import UUID

from herramientas import postgresql as pg

SOURCE = b"Ensayo ficticio. Sala 17. Tarifa por hora: 15.\n"
SECOND_SOURCE = b"Descuento.\n"
EVIDENCE = dict(artifact_id="F1", version=1)
QUESTION = dict(project_id="01", question_id="P17", event_id="E1",
                version=1, text="¿Cuánto cuesta una hora de uso de la sala?",
                author_id="Ana", origin="acta", rule_id="R", rule_version=1,
                reason="Pregunta ficticia del ensayo")
AGENT = dict(agent_id="Vega", delivery_id="D1")
DELIVERY = dict(**AGENT, event_id="E1", content="15 por hora", tokens=420)
check = TestCase()


def prepare(store):
    from django.core.management import call_command
    from servidor.conocimiento.evidence import save_evidence
    from servidor.investigacion.history import record_version
    from servidor.investigacion.queue import accept_delivery

    call_command("migrate", verbosity=0)
    record_version(**QUESTION)
    save_evidence(store, **EVIDENCE, event_id="E1", content=SOURCE)
    accept_delivery(**DELIVERY)
    # Una edición posterior no debe cambiar ni la tarea ni el archivo original.
    record_version(**dict(QUESTION, event_id="E2", version=2,
                          text="¿Cuánto cuesta una hora con descuento?"))
    save_evidence(store, artifact_id="F1", version=2, event_id="E2", content=SECOND_SOURCE)


def inspect_delivery(store):
    from servidor.conocimiento.evidence import read_evidence
    from servidor.conocimiento.models import Evidence
    from servidor.investigacion.models import Delivery, Task
    from servidor.investigacion.queue import get_receipt

    receipt = get_receipt(**AGENT)
    check.assertIsNotNone(receipt)
    event = receipt.event
    check.assertEqual({k: getattr(event, k) for k in QUESTION}, QUESTION)
    artifact = Evidence.objects.get(event_id=event.pk)
    check.assertEqual((artifact.artifact_id, artifact.version), ("F1", 1))
    data = read_evidence(store, artifact_id=artifact.artifact_id, version=artifact.version)
    check.assertEqual(data, SOURCE)
    check.assertEqual((artifact.digest, artifact.size), (sha256(data).hexdigest(), len(data)))
    check.assertEqual((Delivery.objects.count(), Task.objects.count()), (1, 1))
    return {
        "pregunta": event.question_id, "proyecto": event.project_id,
        "texto": event.text, "evento": event.pk, "versión": event.version,
        "fuente": artifact.artifact_id, "versión_fuente": artifact.version,
        "sha256": artifact.digest, "bytes": len(data), "tokens": receipt.tokens,
        "entrega": receipt.delivery_id, "comprobante": str(receipt.pk),
        "tarea": str(receipt.task_id), "resultado": receipt.task.result,
        "resultados": Task.objects.filter(result__isnull=False).count(),
    }


def inspect_versions(store):
    """Abrir la segunda fuente por versión y volver a la original mediante el comprobante."""
    from servidor.conocimiento.evidence import read_evidence
    from servidor.conocimiento.models import Evidence

    second = Evidence.objects.get(artifact_id=EVIDENCE["artifact_id"], version=2)
    data = read_evidence(store, artifact_id=second.artifact_id, version=second.version)
    check.assertEqual((second.event_id, data), ("E2", SECOND_SOURCE))
    check.assertEqual((second.digest, second.size), (sha256(data).hexdigest(), len(data)))
    original = inspect_delivery(store)
    check.assertNotEqual(original["evento"], second.event_id)
    check.assertNotEqual(original["sha256"], second.digest)
    check.assertNotEqual(SOURCE, data)
    return original


def web(store, operation):
    from django.http import JsonResponse
    from django.test import Client
    from django.urls import path
    from servidor.investigacion.queue import accept_delivery

    def endpoint(request):
        if request.method == "POST":
            if operation == "crear":
                prepare(store)
            else:
                accept_delivery(**DELIVERY)
        return JsonResponse(inspect_versions(store) if operation == "segunda" else inspect_delivery(store))

    # Este recurso pertenece únicamente al proceso de prueba, nunca a servidor.urls.
    global urlpatterns
    urlpatterns = [path("ensayo/", endpoint)]
    client = Client(HTTP_HOST="localhost")
    request = client.post if operation in ("crear", "reenviar") else client.get
    response = request("/ensayo/")
    check.assertEqual(response.status_code, 200)
    return response.json()


def worker(store, operation):
    from servidor.investigacion.queue import claim, finish

    if operation == "interrumpir":
        # Solo este proceso pierde la lectura. No confundirla con un fallo anterior.
        with patch("servidor.conocimiento.evidence.read_evidence", side_effect=InterruptedError) as read:
            with check.assertRaises(InterruptedError):
                inspect_delivery(store)
            read.assert_called_once_with(store, **EVIDENCE)
        return {"interrumpida": True}
    if operation == "segunda":
        return inspect_versions(store)
    before = inspect_delivery(store)
    if operation == "observar":
        return before
    check.assertIsNone(before["resultado"])
    lease = claim(before["tarea"], worker_id="trabajador-2")
    check.assertIsNotNone(lease)
    for _ in range(2):
        check.assertEqual(finish(lease.pk, worker_id=lease.worker_id,
                                 lease_id=lease.lease_id, result=DELIVERY["content"]),
                          DELIVERY["content"])
    check.assertIsNone(claim(lease.pk, worker_id="otro"))
    return inspect_delivery(store)


def run_process(root, engine, role, action):
    from pruebas.history_case import configure

    configure(engine, root, additional_apps=["servidor.conocimiento"],
              ROOT_URLCONF=__name__, ALLOWED_HOSTS=["localhost"], SECRET_KEY=os.urandom(40))
    process = web if role == "web" else worker
    print(json.dumps(dict(pid=os.getpid(), datos=process(root / "files", action))))


def step(root, engine, role, action):
    process = subprocess.run(
        [sys.executable, "-B", "-m", "pruebas.relevo", root, engine, role, action],
        cwd=pg.ROOT, env={"PATH": os.defpath, "TMPDIR": str(root)}, stdin=subprocess.DEVNULL,
        capture_output=True, text=True, timeout=30,
    )
    if process.returncode:
        raise RuntimeError(f"{role} · {action}\n{process.stderr}")
    return json.loads(process.stdout)


def verify_readings(inventory, *, before, after):
    """T004 local. El inventario esperado se fija antes de reiniciar ambos procesos."""
    if (type(inventory) is not dict or inventory.get("origen") != "simulacion"
            or type(inventory.get("lecturas")) is not dict):
        raise ValueError("Este recorrido requiere la simulación local con ambas lecturas")
    fields = dict(evento="evento", version_evento="versión", archivo="fuente",
                  version_archivo="versión_fuente", bytes="bytes", sha256="sha256")
    fixture = dict(evento=QUESTION["event_id"], version_evento=QUESTION["version"],
                   archivo=EVIDENCE["artifact_id"], version_archivo=EVIDENCE["version"],
                   bytes=len(SOURCE), sha256=sha256(SOURCE).hexdigest())
    pairs = {}
    for phase, readers in (("antes", before), ("después", after)):
        if type(readers) is not dict or readers.keys() != {"web", "tareas"}:
            raise ValueError("Se requieren las lecturas de web y tareas en ambos momentos")
        for role, record in readers.items():
            expected = inventory["lecturas"].get(role)
            if (type(expected) is not dict or expected.get("base_privada") is not True
                    or expected.get("archivo_privado") is not True):
                raise ValueError("El ejemplo requiere las dos lecturas privadas simuladas")
            if type(record) is not dict or record.get("entrega") != DELIVERY["delivery_id"]:
                raise ValueError("Falta la entrega original")
            for name, key in (("proyecto", "project_id"), ("pregunta", "question_id"), ("texto", "text")):
                if record.get(name) != QUESTION[key]:
                    raise ValueError(f"Discrepancia en {phase}, {role}, {name}")
            for key, name in fields.items():
                for value in (expected.get(key), record.get(name)):
                    if type(value) is not type(fixture[key]) or value != fixture[key]:
                        raise ValueError(f"Discrepancia en {phase}, {role}, {key}")
            pair = tuple(record.get(k) for k in ("comprobante", "tarea"))
            if any(type(v) is not str or str(UUID(v)) != v for v in pair):
                raise ValueError("Falta el identificador del comprobante o de la tarea")
            pairs[(phase, role)] = pair
    if len(set(pairs.values())) != 1:
        raise ValueError("La entrega se vinculó a otro comprobante o tarea")
    return dict(lecturas=len(pairs), inventario=fixture, entorno="local", despliegue_verificado=False)


def verify_completed(pending, *, web, tareas):
    """Solo el resultado y su contador cambian al terminar la tarea original."""
    expected = dict(pending, resultado=DELIVERY["content"], resultados=1)
    for role, record in (("web", web), ("tareas", tareas)):
        if type(record) is not dict or record.keys() != expected.keys():
            raise ValueError(f"Lectura final incompleta de {role}")
        for name, value in expected.items():
            if type(record[name]) is not type(value) or record[name] != value:
                raise ValueError(f"Discrepancia final en {role}, {name}")


def rehearse(root, engine="sqlite3"):
    # Cada proceso termina antes del siguiente. Solo comparten datos persistidos.
    inventory = json.loads((pg.ROOT / "despliegue/simulacion.json").read_text())
    created = step(root, engine, "web", "crear")
    interrupted = step(root, engine, "trabajador", "interrumpir")
    check.assertEqual(interrupted["datos"], {"interrumpida": True})
    first = step(root, engine, "trabajador", "observar")
    check.assertNotEqual(interrupted["pid"], first["pid"])
    restarted = step(root, engine, "web", "segunda")
    resent = step(root, engine, "web", "reenviar")
    second = step(root, engine, "trabajador", "segunda")
    check.assertNotEqual(first["pid"], second["pid"])
    check.assertNotEqual(created["pid"], restarted["pid"])
    comparison = verify_readings(inventory,
                                 before=dict(web=created["datos"], tareas=first["datos"]),
                                 after=dict(web=restarted["datos"], tareas=second["datos"]))
    pending = created["datos"]
    check.assertIsNone(pending["resultado"])
    check.assertEqual((pending["resultados"], pending["tokens"]), (0, 420))
    for snapshot in (first, restarted, resent, second):
        check.assertEqual(snapshot["datos"], pending)
    completed = dict(pending, resultado=DELIVERY["content"], resultados=1)
    check.assertEqual(step(root, engine, "trabajador", "retomar")["datos"], completed)
    check.assertEqual(step(root, engine, "web", "reenviar")["datos"], completed)
    verify_completed(pending, web=step(root, engine, "web", "consultar")["datos"],
                     tareas=step(root, engine, "trabajador", "observar")["datos"])
    return {"motor": engine, "contraste": comparison, "web": [created["pid"], restarted["pid"]],
            "trabajador": [first["pid"], second["pid"]], "pendiente_recuperada": True,
            "final": completed}


if __name__ == "__main__":
    if len(sys.argv) == 1:
        with tempfile.TemporaryDirectory(prefix="relevo-") as tmp:
            print(json.dumps(rehearse(Path(tmp)), indent=2, ensure_ascii=False))
    elif len(sys.argv) == 5:
        run_process(Path(sys.argv[1]), *sys.argv[2:])
    else:
        raise SystemExit("Uso de ensayo · python -B -m pruebas.relevo")
