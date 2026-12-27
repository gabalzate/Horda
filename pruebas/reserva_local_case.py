"""I10. El cliente sin Django firma y la consola instalada habla MCP con el proyecto de I09."""

import json
import os
from pathlib import Path
from shutil import copyfile
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from django.db import connection

from kit import ensayo
from kit.nucleo.instalar import MANUAL
from pruebas import recorrido_local as local
from pruebas.portal_case import check, client
from pruebas.recorrido_local_case import fingerprint, run


def saved_receipts(kit):
    receipts = kit / "agentes" / "agente-01" / "recibos"
    check.assertEqual(receipts.stat().st_mode & 0o777, 0o700)
    saved = {}
    for path in receipts.iterdir():
        info = path.stat()
        check.assertEqual(info.st_mode & 0o777, 0o600)
        saved[path.name] = (path.read_bytes(), info.st_mtime_ns)
    return saved


def saved_links(kit):
    return [data.decode("ascii") for data, _ in saved_receipts(kit).values()]


def client_library(library):
    """Copia mínima para ejecutar el cliente con -S sin servidor, consola ni base."""
    for name in ("pruebas/cliente_local.py", "kit/__init__.py", "kit/cliente.py",
                 "kit/nucleo/__init__.py", "kit/nucleo/instalar.py", "kit/nucleo/identidad.py",
                 "kit/nucleo/contadores.py", "kit/nucleo/envios.py", "kit/nucleo/paquetes.py",
                 "kit/nucleo/reservas.py",
                 "kit/nucleo/limites.py", "kit/adaptadores/__init__.py", "kit/adaptadores/entrada.py",
                 "kit/adaptadores/informe.py", "kit/adaptadores/recursos.py", "kit/adaptadores/tuberias.py"):
        target = library / name
        target.parent.mkdir(parents=True, exist_ok=True)
        copyfile(ensayo.ROOT / name, target)
    return library


def isolated_client(folder, kit, leaf):
    from pruebas import reserva_local
    from servidor.agentes import transportes
    from servidor.investigacion.acciones import timeline

    library = client_library(kit.parent / "biblioteca")
    original = transportes.serve_mcp
    calls, children = [], []

    def observe(dispatch, source, pipe):
        children.append(pipe.child)
        check.assertEqual(pipe.child.args[-2:], ["--operar", "mcp"])
        check.assertEqual(Path(pipe.child.args[-3]).parent.parent, kit / "programa")
        check.assertNotIn(str(folder), str(pipe.child.args))

        def frames():
            for line in source:
                check.assertNotIn(str(folder), line)
                check.assertNotIn("PRIVATE KEY", line)
                frame = json.loads(line)
                if frame["method"] == "tools/call":
                    params = frame["params"]
                    check.assertEqual(params["arguments"].keys(), local.VERSIONS.keys() | {"input"})
                    check.assertTrue({"proof", "nonce", "signature", "reviewed_open", "tracking_url"}
                                     .isdisjoint(params["arguments"]["input"]))
                    if params["name"] == "lahorda_select_task":
                        joined = rows.get(kind="channel.join")
                        check.assertFalse(rows.filter(kind="market.reserve").exists())
                        url = f"/p/{leaf['project_id']}/seguimiento/{joined.pk}/"
                        check.assertEqual(saved_links(kit), [url + "\n"])
                        page = client().get(url)
                        check.assertEqual(page.status_code, 200)
                        check.assertTrue(page.wsgi_request.user.is_anonymous)
                    calls.append(params["name"])
                yield line

        original(dispatch, frames(), pipe)

    rows = timeline(leaf["project_id"])
    initial = rows.last()
    read, send = reserva_local.Pipes.read, reserva_local.Pipes.send

    def withdraw_choice(pipe, frame):
        if "offers" in frame:
            # La orden conserva su hoja. El cliente solo recibe la otra opción disponible.
            menu = frame["offers"]
            check.assertEqual(menu["project_id"], leaf["project_id"])
            check.assertEqual(len(menu["leaves"]), 2)
            menu["leaves"] = [row for row in menu["leaves"] if row["task_id"] != leaf["task_id"]]
            check.assertEqual(len(menu["leaves"]), 1)
        return send(pipe, frame)

    def unauthorized_credit(pipe):
        frame = read(pipe)
        if frame.get("op") == "open_session":
            # Aun si ambos mensajes coinciden, el ensayo solo autorizó el alias.
            for obj in (frame["reviewed_open"], frame["envelope"]["input"]):
                obj["credit_name"] = "Crédito ajeno a la orden"
        return frame

    with patch.object(reserva_local, "ROOT", library), patch.object(transportes, "serve_mcp", observe):
        with patch.object(reserva_local.Pipes, "send", withdraw_choice), check.assertRaises(OSError):
            reserva_local.reserve(folder, leaf, kit, "es")
        check.assertFalse(kit.exists())
        check.assertEqual(rows.last(), initial)
        check.assertFalse(calls)
        # Una distribución firmada pero incoherente debe fallar antes de instalar o abrir.
        artifacts = ensayo.artifacts()
        artifacts[MANUAL] = artifacts[MANUAL].replace(b"reserve_task |", b"otra_tarea |")
        with patch.object(ensayo, "artifacts", return_value=artifacts), check.assertRaises(OSError):
            reserva_local.reserve(folder, leaf, kit, "es")
        check.assertFalse(kit.exists())
        check.assertEqual(rows.last(), initial)
        check.assertFalse(calls)
        with patch.object(reserva_local.Pipes, "read", unauthorized_credit), check.assertRaises(local.Rejected) as denied:
            reserva_local.reserve(folder, leaf, kit, "es")
        check.assertEqual(denied.exception.error["code"], "permission_denied")
        check.assertEqual(rows.last(), initial)
        check.assertEqual(calls, ["lahorda_explore"])
        calls.clear()
        link = reserva_local.reserve(folder, leaf, kit, "es")
    check.assertEqual(calls, ["lahorda_" + op for op in ("explore", "open_session", "select_task", "reserve_task",
                                                        "save_progress", "release_task", "close_session")])
    check.assertTrue(all(p.returncode == 0 and p.stdin.closed and p.stdout.closed for p in children))
    check.assertEqual(list(rows.filter(sequence__gt=initial.sequence).values_list("kind", flat=True)),
                      ["study.start", "channel.join", "market.reserve", "handoff.progress", "market.release",
                       "usage.declared"])
    return link


def check_link(project, leaf, link, *, confirmed=0, source="kit"):
    from pruebas.participacion_case import read_only
    from pruebas.relevo_hoja_case import check_turn
    from servidor.agentes.canales import public_tracking
    from servidor.investigacion.acciones import timeline

    rows = timeline(project.pk, event_id=leaf["event_id"])
    joined = rows.get(kind="channel.join")
    reserved = rows.get(kind="market.reserve")
    progress = rows.get(kind="handoff.progress")
    released = rows.get(kind="market.release")
    sid, rid = reserved.data["session_id"], reserved.data["reservation_id"]
    check_turn(dict(leaf, project_id=project.pk), joined, reserved, progress, released, link)
    closure = rows.get(kind="usage.declared")
    check.assertEqual(closure.data["join_sequence"], joined.sequence)
    check.assertEqual(closure.data["tokens"], dict(confirmed=confirmed, source=source, pending=0))
    check.assertEqual(public_tracking(project.pk, joined.pk)["entries"], [])
    for lang in ("es", "en"):
        visitor = client()
        page = visitor.get(link, HTTP_ACCEPT_LANGUAGE=lang)
        check.assertEqual((page.status_code, page["Content-Language"]), (200, lang))
        check.assertTrue(page.wsgi_request.user.is_anonymous)
        text = page.content.decode()
        for visible in ("Nube", "Solo lectura" if lang == "es" else "Read-only", leaf["question_id"]):
            check.assertIn(visible, text)
        for hidden in (sid, rid, joined.data["session_key"], "PRIVATE KEY", "signature", "tracking_url",
                       *(progress.data["input"][k] for k in ("finding", "doubt", "next_step", "progress_id"))):
            check.assertNotIn(hidden, text)
    read_only(project.pk, link)
    return joined.actor_id


def exercise(base):
    folder, kit = base / "salas #1", base / "kit de ensayo"
    view = run(folder, "--iniciar", "--json")
    first, second = view["leaves"]
    database = folder / "history.db"
    before = fingerprint(database)
    run(folder, "--hoja", "P1", "--reservar", kit, status=2)
    run(folder, "--hoja", first["question_id"], "--reservar", folder / "kit", status=1)
    check.assertFalse(kit.exists())
    check.assertEqual(fingerprint(database), before)
    with local.open_trial(folder, write=True) as project:
        from servidor.agentes.consumo import coverage
        from servidor.agentes.models import AgentReportConsent, FounderEvent
        from servidor.investigacion.acciones import timeline

        choice = local.select_leaf(view, first["question_id"])
        path = isolated_client(folder, kit, choice)
    check.assertIsNone(connection.connection)
    check.assertEqual(database.stat().st_ino, before[0])
    check.assertTrue((kit / "programa/vigente").is_file())
    print("Cliente sin Django · 7 operaciones MCP · 1 reserva · 1 enlace")

    receipts = saved_receipts(kit)
    check.assertEqual(saved_links(kit), [path + "\n"])
    closed = fingerprint(database)
    reading = run(folder, "--seguimiento", path, "--json")
    check.assertEqual((reading["tracking_url"], reading["question_id"], reading["publications"]),
                      (path, first["question_id"], 0))
    check.assertEqual(fingerprint(database), closed)
    check.assertEqual(saved_receipts(kit), receipts)

    # Nueva autorización, misma identidad. Cada enlace sigue identificando su propia hoja.
    result = run(folder, "--hoja", second["question_id"], "--reservar", kit, "--idioma", "en", "--json")
    check.assertEqual((result["status"], result["reservation"], result["transport"]),
                      ("closed", "released", "mcp-stdio"))
    for field in ("task_id", "task_version", "target_version"):
        check.assertEqual(result[field], second[field])
    check.assertEqual(json.dumps(result).count("/seguimiento/"), 1)
    other = result["tracking_url"]
    check.assertNotEqual(path, other)
    check.assertCountEqual(saved_links(kit), [path + "\n", other + "\n"])
    both = saved_receipts(kit)
    check.assertLess(receipts.items(), both.items())
    disconnected = kit.rename(base / "kit desconectado")
    after = fingerprint(database)
    with local.open_trial(folder) as project:
        check.assertEqual(check_link(project, first, path), check_link(project, second, other))
        check.assertFalse(AgentReportConsent.objects.exists())
        check.assertFalse(FounderEvent.objects.exists())
        counts = coverage(project.pk)
        check.assertEqual(counts["unreported_reservations"], 2)
        check.assertEqual(counts["unreported"], dict(active=0, expired=0, released=2, superseded=0))
        check.assertEqual(counts["founder_reserved_tokens"], 0)
        check.assertEqual(counts["founders"]["runs"], 0)
        check.assertEqual(counts["volunteers"]["runs"], 0)
        check.assertEqual(counts["by_source"], {})
        check.assertFalse(timeline(project.pk).filter(kind="study.decision").exists())
        check.assertEqual(local.available(project, "es")["leaves"], view["leaves"])
    for leaf, link in ((first, path), (second, other)):
        output = run(folder, "--seguimiento", link, "--idioma", "en")
        check.assertEqual(output.count(link), 1)
        check.assertIn("Read-only tracking", output)
        check.assertIn("Public contributions · 0", output)
        check.assertIn("Alias · Nube", output)
        check.assertEqual(fingerprint(database), after)
        check.assertFalse(kit.exists())
        public = run(folder, "--seguimiento", link, "--json")
        check.assertEqual(public, dict(project_id=view["project_id"], question_id=leaf["question_id"],
                                      version=leaf["version"], tracking_url=link, access="read_only",
                                      publications=0, alias="Nube"))
        check.assertEqual(fingerprint(database), after)
        check.assertFalse(kit.exists())
        check.assertEqual(saved_receipts(disconnected), both)
    for invalid in ("https://lahorda.example" + path, path + "?corte=1", path.replace(view["project_id"], uuid4().hex),
                    path.rsplit("/", 2)[0] + f"/{uuid4()}/"):
        run(folder, "--seguimiento", invalid, status=2)
    check.assertEqual(fingerprint(database), after)
    print("2 sesiones · 2 hojas · lectura ES/EN sin kit ni cuenta · 0 cargos")


def founder_trial():
    """Reservar un destino privado antes de iniciar Django y los procesos del tercero."""
    with TemporaryDirectory(prefix="j34-") as tmp:
        database = Path(tmp) / "history.db"
        env = dict(PATH=os.defpath, TMPDIR=tmp, LA_HORDA_BASE_RESERVADA=f"sqlite:{database}")
        result = subprocess.run([sys.executable, "-B", "-W", "error", "-m", "pruebas.relevo_hoja_case", "--local"],
                                env=env, capture_output=True, text=True, timeout=35)
        check.assertEqual(result.returncode, 0, result.stderr)
        check.assertEqual(result.stdout.strip(), "Atlas por REST · Luz por MCP · 1 entrega · 73 tokens externos")
        print(result.stdout.strip())


if __name__ == "__main__":
    if sys.argv[1:] != ["--fundador"]:
        exercise(Path(sys.argv[1]))
    founder_trial()
