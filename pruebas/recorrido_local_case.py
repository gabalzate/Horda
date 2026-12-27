"""I09 · Arranque y selección desde procesos sin una configuración Django heredada."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr
from datetime import UTC, datetime, timedelta
from hashlib import sha256
import inspect
from io import StringIO
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from unittest.mock import AsyncMock, Mock, patch
from urllib.parse import urlsplit

from django.db import OperationalError, connection

from pruebas import recorrido_local as local
from pruebas.portal_case import check, client, reconnect
from pruebas.round_case import sample_admin
from servidor.agentes.contrato import Rejected


def run(folder, *options, status=0):
    result = subprocess.run([sys.executable, "-B", "-W", "error", "-m", "pruebas.recorrido_local",
                             str(folder), *options],
                            capture_output=True, text=True, timeout=15,
                            env={"PATH": os.defpath, "TMPDIR": os.environ["TMPDIR"]})
    check.assertEqual(result.returncode, status, result.stderr)
    if status:
        check.assertFalse(result.stdout)
        check.assertNotIn("Traceback", result.stderr)
        check.assertNotIn(str(folder), result.stderr)
        return result.stderr
    check.assertFalse(result.stderr)
    return json.loads(result.stdout) if "--json" in options else result.stdout


def fingerprint(database):
    info = database.stat()
    return info.st_ino, info.st_mtime_ns, sha256(database.read_bytes()).digest()


def check_start(directory):
    """Ni un error de ruta ni un corte durante la carga autorizan una base nueva."""
    directory.mkdir(mode=0o700)
    database = directory / "history.db"
    run(directory, status=1)
    check.assertFalse(database.exists())
    foreign = directory / "ajena"
    foreign.write_bytes(b"Datos ajenos al ensayo")
    run(directory, "--iniciar", status=1)
    check.assertFalse(database.exists())
    database.symlink_to(foreign)
    run(directory, "--iniciar", status=1)
    check.assertEqual(foreign.read_bytes(), b"Datos ajenos al ensayo")
    database.unlink()
    foreign.rename(database)
    database.chmod(0o600)
    before = fingerprint(database)
    run(directory, "--iniciar", status=1)
    check.assertEqual(fingerprint(database), before)
    unrelated = directory / "otra"
    unrelated.mkdir(mode=0o700)
    other = unrelated / "history.db"
    db = sqlite3.connect(other)
    try:
        db.execute("CREATE TABLE conservar (id INTEGER)")
    finally:
        db.close()
    other.chmod(0o600)
    before = fingerprint(other)
    run(unrelated, "--iniciar", status=1)
    check.assertEqual(fingerprint(other), before)


def check_interrupt(folder):
    """Cada corte limpia su base provisional y respeta los archivos ajenos."""
    populate = local._populate
    foreign = folder / "ajena"

    def stop():
        populate()
        foreign.write_bytes(b"Datos ajenos al ensayo")
        raise KeyboardInterrupt

    error = StringIO()
    with (patch.object(local, "_populate", stop), redirect_stderr(error),
          patch.object(sys, "argv", ["recorrido_local", str(folder), "--iniciar"])):
        check.assertEqual(local.main(), 130, error.getvalue())
    check.assertIn("Interrumpido", error.getvalue())
    check.assertIsNone(connection.connection)
    check.assertEqual(list(folder.iterdir()), [foreign])
    check.assertEqual(foreign.read_bytes(), b"Datos ajenos al ensayo")
    foreign.unlink()


def check_offer_scope(view):
    """La lista respeta el perfil de consulta y no incorpora datos de reservas."""
    from servidor.agentes.mercado import Session
    from servidor.agentes.participacion import leaf_offers

    def listing(skill, tokens):
        profile = Session("visitante", "consulta", frozenset({skill}), 60, tokens)
        return leaf_offers(view["project_id"], session=profile, until=view["cut"])["leaves"]

    fields = ("question_id", "event_id", "leaf_cut", "task_id", "task_version", "target_version",
              "skill", "role", "estimated_minutes", "estimated_tokens")
    for leaf in view["leaves"]:
        only, = listing(leaf["skill"], leaf["estimated_tokens"])
        check.assertEqual(only, {field: leaf[field] for field in fields})
        check.assertEqual(listing(leaf["skill"], leaf["estimated_tokens"] - 1), [])


def check_progress(key, records):
    """J33 · Cronología real del ensayo en cuatro cortes.

    El ensayo no contiene `execution.start`. Se añade en memoria, sin escribir la base, y
    se contrastan permisos discordantes y ofertas sin procedencia de una hoja vigente.
    El contrato real del evento se comprueba en `check_portal_progress`.
    """
    from types import SimpleNamespace
    from uuid import uuid4
    from django.template.loader import render_to_string
    from django.utils.translation import override
    from servidor.administracion import fundadores as portal
    from servidor.administracion.models import Project

    project = Project.objects.select_related("root").get(pk=key)
    asyncio.run(_check_start_targets(key))
    root = records.filter(event_id=project.root_id).order_by("sequence")
    opening = root.get(kind="round.start")
    first, second = root.filter(kind="round.initial")
    reveal = root.get(kind="round.reveal")
    comments = root.filter(kind="round.comment")
    comment = comments.first()
    all_comments = set(comments.values_list("sequence", flat=True))
    check.assertEqual(len(all_comments), 3)
    publications = records.filter(kind="market.publish").order_by("sequence")
    published = publications.first()
    sibling = publications.exclude(event_id=published.event_id).first()
    visible = published.data["visible_from"]
    check.assertEqual(visible, sibling.sequence)
    check.assertGreater(visible, published.sequence)
    decisions = set(root.filter(kind="tree.decision").values_list("sequence", flat=True))
    check.assertLess(opening.sequence, first.sequence)
    check.assertLess(first.sequence, second.sequence)
    check.assertLess(second.sequence, reveal.sequence)
    check.assertLess(reveal.sequence, comment.sequence)
    check.assertLess(comment.sequence, published.sequence)
    check.assertNotEqual(published.event_id, project.root_id)
    check.assertIsNotNone(sibling)
    check.assertTrue(any(comment.sequence < sequence < published.sequence for sequence in decisions))
    check.assertFalse(records.filter(kind="execution.start").exists())
    execution, other = uuid4(), uuid4()
    grant = dict(project_id=key, event_id=project.root_id, execution_id=execution.hex,
                 status="started", start=opening.sequence, cut=records.last().sequence,
                 target_version="V1", task_id="P1-ensayo", task_version="t1")
    real = portal._chronology

    def row(kind, event_id, sequence, data):
        return SimpleNamespace(kind=kind, event_id=event_id, sequence=sequence, data=data)

    def permit(uid=execution, event_id=project.root_id, data=None, sequence=opening.sequence):
        if data is None:
            data = dict(project_id=key, event_id=event_id, target_version=grant["target_version"])
        return SimpleNamespace(kind="execution.start", event_id=event_id, sequence=sequence, pk=uid, data=data)

    def chronology(*extra, drop=()):
        """Cronología real con filas añadidas en memoria. Ante un empate, las añadidas van antes."""
        def rows(project_id, cut):
            kept = [item for item in real(project_id, cut) if item.sequence not in drop]
            added = [item for item in extra if cut is None or item.sequence <= cut]
            return sorted([*added, *kept], key=lambda item: item.sequence)
        return patch.object(portal, "_chronology", rows)

    def reached(info):
        return [step["reached"] for step in info["steps"]]

    pending = portal.progress(key)
    check.assertEqual([step["stage"] for step in pending["steps"]], ["start", "activity", "critique", "offer"])
    check.assertFalse(any(step["reached"] for step in pending["steps"]))
    check.assertFalse(pending["complete"])
    # Defecto 1 · Sin el permiso de esta ejecución no se acredita el inicio ni etapa alguna.
    check.assertEqual(portal.progress(key, grant), pending)
    for wrong in (permit(other), permit(event_id=published.event_id), permit(data="E-ensayo"),
                  permit(other, data=dict(permit().data, execution_id=execution.hex)),
                  permit(data=dict(permit().data, target_version="V2")),
                  permit(data=dict(permit().data, project_id=key + "-otro")),
                  permit(data=dict(execution_id=None)), row("round.start", project.root_id, opening.sequence,
                                                            dict(execution_id="E-ensayo"))):
        with chronology(wrong):
            check.assertEqual(portal.progress(key, grant), pending, wrong)
    with chronology(permit()):
        for cut in (None, False, opening.sequence - 1):
            check.assertEqual(portal.progress(key, dict(grant, cut=cut)), pending)
        check.assertEqual(reached(portal.progress(key, dict(grant, start="inválido"))),
                          [True, False, False, False])
        check.assertEqual(portal.progress(key + "-otro", grant), pending)
        check.assertEqual(portal.progress(key, dict(grant, event_id=published.event_id)), pending)
        check.assertEqual(portal.progress(key, dict(grant, status="authorization_required")), pending)
        check.assertEqual(portal.progress(key, dict(grant, execution_id="E-otra")), pending)
        # La actividad posterior de las hijas no suple un original de P1.
        late = portal.progress(key, dict(grant, start=comment.sequence))
        check.assertEqual(reached(late), [True, False, False, False])
        check.assertEqual(late["steps"][0]["sequence"], opening.sequence)
        # Sin la crítica de P1 no se completa, aun con actividad en las hijas.
        with patch.object(portal, "timeline", return_value=records.exclude(sequence__in=all_comments)):
            missing = portal.progress(key, grant)
            check.assertEqual(reached(missing), [True, True, False, False])
            check.assertIsNone(missing["steps"][-1]["task_id"])

    # Convocatoria ya visible al cargar P1. Sustituir el primer original por el permiso
    # deja un único aporte posterior, suficiente para actividad y no para crítica.
    later = permit(sequence=first.sequence)
    with chronology(later, drop={first.sequence}):
        check.assertEqual(portal.progress(key, dict(grant, cut=opening.sequence)), pending)
        state = portal.progress(key, grant)
        check.assertEqual([step["sequence"] for step in state["steps"]],
                          [first.sequence, second.sequence, None, None])

    # Ni las aperturas de las hijas ni una crítica previa a la apertura completan P1.
    with chronology(permit(), drop={opening.sequence}):
        check.assertEqual(reached(portal.progress(key, grant)), [True, False, False, False])
    for missing in (second, reveal):
        with chronology(permit(), drop={missing.sequence}):
            check.assertEqual(reached(portal.progress(key, grant)), [True, True, False, False])
    # El reenvío del primer registro no equivale a un original independiente.
    with chronology(permit(), first, drop={second.sequence}):
        check.assertEqual(reached(portal.progress(key, grant)), [True, True, False, False])
    early = row("round.comment", project.root_id, second.sequence, comment.data)
    with chronology(permit(), early, drop=all_comments):
        check.assertEqual(reached(portal.progress(key, grant)), [True, True, False, False])
    with chronology(permit(), early):
        check.assertEqual(portal.progress(key, grant)["steps"][2]["sequence"], comment.sequence)
    # Otra convocatoria de P1 conserva la actividad ya acreditada. Sin dos originales en la
    # nueva ronda, la apertura conjunta posterior no acredita la crítica.
    reopened = row("round.start", project.root_id, reveal.sequence, {})
    with chronology(permit(), reopened):
        state = portal.progress(key, grant)
        check.assertEqual(reached(state), [True, True, False, False])
        check.assertEqual(state["steps"][1]["sequence"], first.sequence)

    def continuity(*extra, drop=()):
        """Leer cada corte como el sondeo. Un hito acreditado conserva su secuencia y uno nuevo
        solo puede aparecer después del corte anterior."""
        accredited, previous_cut = {}, opening.sequence - 1
        with chronology(permit(), *extra, drop=drop):
            for cut in range(opening.sequence, records.last().sequence + 1):
                state = portal.progress(key, dict(grant, cut=cut))
                flags = reached(state)
                check.assertEqual(flags, sorted(flags, reverse=True), cut)
                check.assertEqual(state["complete"], all(flags), cut)
                for step in state["steps"]:
                    known = accredited.get(step["stage"])
                    if known is not None:
                        check.assertEqual((step["reached"], step["sequence"]), (True, known), (cut, step))
                    elif step["reached"]:
                        check.assertTrue(previous_cut < step["sequence"] <= cut, (cut, step))
                        accredited[step["stage"]] = step["sequence"]
                previous_cut = cut
        return accredited

    check.assertEqual(continuity(), dict(start=opening.sequence, activity=first.sequence,
                                         critique=comment.sequence, offer=visible))
    check.assertEqual(continuity(reopened), dict(start=opening.sequence, activity=first.sequence))
    # Un corte distinto por evento. El permiso precede a las convocatorias y la
    # publicación conserva su secuencia real para contrastarla con el catálogo.
    division = root.filter(kind="tree.decision", sequence__gt=comment.sequence).first()
    scenario = (opening, first, opening, first, second, reveal, comment, division, opening)
    again = [row(event.kind, project.root_id, sequence, event.data)
             for sequence, event in enumerate(scenario, opening.sequence + 1)]
    check.assertLess(again[-1].sequence, published.sequence)
    replaced = set(records.filter(sequence__lt=published.sequence).values_list("sequence", flat=True))
    # La segunda ronda no puede completar la crítica con un original de la primera.
    check.assertEqual(continuity(*again[:4], *again[5:], drop=replaced),
                      dict(start=opening.sequence, activity=again[1].sequence))
    # La tercera convocatoria, posterior a la crítica, tampoco borra los hitos.
    check.assertEqual(continuity(*again, drop=replaced),
                      dict(start=opening.sequence, activity=again[1].sequence,
                           critique=again[6].sequence, offer=visible))
    with chronology(permit(), permit(other, sequence=reveal.sequence)):
        check.assertEqual(portal.progress(key, grant), pending)
        check.assertEqual(reached(portal.progress(key, dict(grant, execution_id=other.hex))),
                          [True, False, False, False])

    # Defecto 2 · La oferta debe proceder de una hoja vigente de la división posterior a la crítica.
    forged = (row("market.publish", project.root_id, published.sequence, dict(published.data)),
              row("market.publish", published.event_id, published.sequence, dict(published.data, task_version="t0")),
              row("market.publish", published.event_id, published.sequence, dict(published.data, task_id="P1-ensayo")),
              row("market.publish", published.event_id, published.sequence,
                  dict(published.data, target_version="V0")),
              row("market.publish", published.event_id, published.sequence,
                  dict(published.data, leaf_cut=published.sequence + 1)),
              row("market.publish", published.event_id, published.sequence,
                  dict(published.data, estimated_minutes=published.data["estimated_minutes"] + 1)),
              row("market.publish", sibling.event_id, published.sequence, dict(published.data)),
              row("market.publish", published.event_id, published.sequence, "sin datos"))
    without = set(publications.values_list("sequence", flat=True))
    for fake in forged:
        with chronology(permit(), fake, drop=without):
            check.assertEqual(reached(portal.progress(key, grant)), [True, True, True, False], fake)
        # Precede a la publicación real en el mismo corte y no la sustituye.
        with chronology(permit(), fake):
            offer = portal.progress(key, grant)["steps"][-1]
            check.assertEqual((offer["sequence"], offer["task_id"], offer["task_version"]),
                              (visible, published.data["task_id"], published.data["task_version"]))
    # Sin una decisión de P1 posterior a la crítica, la publicación real de una hoja no basta.
    with chronology(permit(), drop=decisions):
        check.assertEqual(reached(portal.progress(key, grant)), [True, True, True, False])
    with chronology(permit(), drop={sequence for sequence in decisions if sequence > comment.sequence}):
        check.assertEqual(reached(portal.progress(key, grant)), [True, True, True, False])
    # El catálogo se consulta en el corte de la publicación, con su propia hoja.
    calls = []
    offers = portal.leaf_offers

    def spy(project_id, **options):
        calls.append((project_id, options["until"], options["session"].__class__))
        return offers(project_id, **options)

    with chronology(permit()), patch.object(portal, "leaf_offers", spy):
        check.assertTrue(portal.progress(key, grant)["complete"])
    check.assertEqual(calls, [(key, visible, portal.Session)])
    with chronology(permit()), patch.object(portal, "leaf_offers", side_effect=ValueError("hoja retirada")):
        check.assertEqual(reached(portal.progress(key, grant)), [True, True, True, False])
    # Si la primera publicación no corresponde a una hoja, se conserva la siguiente válida.
    with chronology(permit(), forged[0], drop={published.sequence}):
        alternative = portal.progress(key, grant)["steps"][-1]
        check.assertEqual((alternative["sequence"], alternative["question_id"]),
                          (sibling.sequence, sibling.event.question_id))

    def panel(info, history=False):
        return render_to_string("portal/proyecto.html#progress-panel", dict(
            project=project, root=project.root, selected=project.root, research_start=info, history=history))

    check.assertNotIn("inicio-sondeo", panel(None))
    check.assertNotIn("fetch(", panel(dict(grant=None, progress=pending)))
    events = (opening, first, comment, sibling)
    # Sin permiso de la ejecución, el panel no marca ninguna etapa en ningún corte.
    for event in events:
        with (override("es"), patch.object(portal.ejecucion, "status",
                                           return_value=dict(grant, cut=event.sequence))):
            html = panel(portal.project_start(project, sample_admin()))
        check.assertNotIn('data-reached="1"', html)
        check.assertIn('data-complete="0"', html)
        check.assertNotIn("Permiso local registrado", html)
        check.assertNotIn("fetch(", html)
    with chronology(permit()):
        previous = pending
        for count, event in enumerate(events, 1):
            # Entre dos hitos ningún evento intermedio debe anticipar la siguiente etapa.
            check.assertEqual(portal.progress(key, dict(grant, cut=event.sequence - 1)), previous)
            with (override("es"), patch.object(portal.ejecucion, "status",
                                               return_value=dict(grant, cut=event.sequence))):
                info = portal.project_start(project, sample_admin())
                html = panel(info)
            state = info["progress"]
            check.assertEqual([step["reached"] for step in state["steps"]], [True] * count + [False] * (4 - count))
            check.assertEqual([step["sequence"] for step in state["steps"][:count]],
                              [row.sequence for row in events[:count]])
            check.assertEqual(state["complete"], count == 4)
            check.assertEqual(html.count('data-reached="1"'), count)
            check.assertIn("Permiso local registrado", html)
            check.assertIn(f'data-execution="{execution.hex}"', html)
            check.assertIn(f'data-project="{key}"', html)
            check.assertIn('data-root="P1"', html)
            check.assertEqual('id="inicio-sondeo-script"' in html, count < 4)
            check.assertIn(f'data-cut="{event.sequence}"', html)
            check.assertEqual("fetch(" in html, count < 4)
            if count < 4:
                check.assertIn(render_to_string("portal/proyecto.html#progress-update"), html)
            check.assertEqual(html.count("?pregunta=P1#debate"), min(2, count - 1))
            check.assertNotIn("inicio-sondeo", panel(info, history=True))
            previous = state

        # Las dos publicaciones se ven juntas. Se mantiene el orden de emisión.
        check.assertEqual(portal.progress(key, grant), state)
    offer = state["steps"][-1]
    for field in ("task_id", "task_version"):
        check.assertEqual(offer[field], published.data[field])
        check.assertIn(offer[field], html)
    check.assertIn(f'/p/{key}/?pregunta={published.event.question_id}#ficha', html)
    check.assertIn("Primera oferta", html)
    check.assertIn("First offer", panel(dict(info, en=True)))

    # Una decisión atómica de P1 termina la espera aun cuando ya exista una
    # oferta para la raíz. No se inventa una división ni un cuarto hito.
    atomic = row("tree.decision", project.root_id, division.sequence, dict(decision="atomic"))
    own = row("market.publish", project.root_id, published.sequence,
              dict(published.data, question_id="P1", event_id=project.root_id))
    with chronology(permit(), atomic, own, drop=decisions | without):
        previous = portal.progress(key, dict(grant, cut=atomic.sequence - 1))
        check.assertFalse(previous["atomic"])
        check.assertIn('id="inicio-sondeo-script"', panel(dict(grant=grant, progress=previous)))
        with patch.object(portal, "leaf_offers", side_effect=AssertionError("P1 no es una hija")):
            for cut in (atomic.sequence, grant["cut"]):
                status = dict(grant, cut=cut, status="atomic")
                terminal = portal.progress(key, status)
                check.assertTrue(terminal["atomic"])
                check.assertFalse(terminal["complete"])
                check.assertEqual(reached(terminal), [True, True, True, False])
                check.assertIsNone(terminal["steps"][-1]["sequence"])
                for en, label in ((False, "P1 es atómica"), (True, "P1 is atomic")):
                    html = panel(dict(grant=status, en=en, progress=terminal))
                    check.assertIn(label, html)
                    check.assertIn('data-atomic="1"', html)
                    check.assertIn('data-complete="0"', html)
                    check.assertNotIn("inicio-sondeo-script", html)
                    check.assertNotIn("fetch(", html)


async def _check_progress_updates(panel):
    """Ejercitar el código de la ficha en copias del panel, sin alterar el documento ni la red."""
    from asgiref.sync import sync_to_async
    from django.template.loader import render_to_string

    update = await sync_to_async(render_to_string)("portal/proyecto.html#progress-update")
    check.assertIn(update, await panel.evaluate("node => node.nextElementSibling.textContent"))
    results = await panel.evaluate("""complete => {
    """ + update + """
        const pending = item => {
            item.dataset.reached = "0";
            item.dataset.sequence = "";
            item.textContent = "…";
        };
        const prefix = count => {
            const base = complete.cloneNode(true);
            Array.from(base.children).slice(count).forEach(pending);
            base.dataset.complete = "0";
            base.dataset.cut = base.children[count - 1].dataset.sequence;
            return base;
        };
        const prior = prefix(3);
        const rejected = (fresh, base = prior) => {
            const current = base.cloneNode(true);
            return !updateProgress(current, fresh) && current.isEqualNode(base);
        };
        const rollback = prior.cloneNode(true);
        pending(rollback.children[2]);
        rollback.dataset.cut = complete.dataset.cut;
        const changed = prior.cloneNode(true);
        // El segundo original deja espacio para otra secuencia ordenada antes de la crítica.
        const shifted = String(BigInt(prior.children[1].dataset.sequence) + 1n);
        changed.children[1].dataset.sequence = shifted;
        // Mismo cambio de un original acreditado, pero con un corte mayor y el resto ordenado.
        const moved = complete.cloneNode(true);
        moved.children[1].dataset.sequence = shifted;
        // Una etapa pendiente no se acredita sin aumentar el corte.
        const sameCut = prior.cloneNode(true);
        sameCut.dataset.cut = complete.dataset.cut;
        // Aunque avance el corte, no se puede rellenar una laguna del corte ya leído.
        const retroactive = [1, 2, 3].every(index => {
            const base = prefix(index);
            base.dataset.cut = complete.children[index].dataset.sequence;
            const later = complete.cloneNode(true);
            later.dataset.cut = String(BigInt(complete.dataset.cut) + 1n);
            return rejected(later, base);
        });
        const foreign = ["project", "question", "root", "path", "control", "version", "execution"].every(key => {
            const other = complete.cloneNode(true);
            other.dataset[key] += "-otro";
            return rejected(other);
        });
        // Incluso con metadatos correctos, ningún enlace puede salir del proyecto.
        const links = [[1, 0], [2, 0], [3, 0], [3, 1]].every(([index, position]) => {
            const other = complete.cloneNode(true);
            const link = other.children[index].querySelectorAll("a")[position];
            link.setAttribute("href", "/otro" + link.getAttribute("href"));
            return rejected(other, prefix(index));
        });
        const withoutOffer = complete.cloneNode(true);
        withoutOffer.children[3].querySelector("a").remove();
        const premature = prior.cloneNode(true);
        premature.children[3].append(complete.children[3].querySelector("a").cloneNode(true));
        // El ejecutor puede completar las tres etapas entre dos lecturas.
        const started = prefix(1);
        const current = prior.cloneNode(true);
        const repeated = complete.cloneNode(true);
        const atomic = prior.cloneNode(true);
        atomic.dataset.atomic = "1";
        atomic.dataset.cut = complete.dataset.cut;
        atomic.children[3].textContent = "P1 es atómica";
        const terminal = prior.cloneNode(true);
        const both = complete.cloneNode(true);
        both.dataset.atomic = "1";
        return {
            rollback: rejected(rollback),
            changed: rejected(changed),
            moved: rejected(moved),
            early: rejected(complete.cloneNode(true), sameCut),
            retroactive,
            foreign,
            links,
            missing: rejected(withoutOffer),
            premature: rejected(premature),
            atomic: updateProgress(terminal, atomic.cloneNode(true)) && terminal.isEqualNode(atomic) &&
                    rejected(complete.cloneNode(true), terminal) && rejected(both),
            jump: updateProgress(started, complete.cloneNode(true)) && started.isEqualNode(complete),
            advance: updateProgress(current, complete.cloneNode(true)) && current.isEqualNode(complete),
            repeat: updateProgress(repeated, complete.cloneNode(true)) && repeated.isEqualNode(complete)
        };
    }""")
    check.assertEqual(results, dict(rollback=True, changed=True, moved=True, early=True,
                                    retroactive=True, foreign=True, links=True, missing=True, premature=True,
                                    atomic=True, jump=True, advance=True, repeat=True))


def _start_target(page_url, key):
    """Derivar el destino del proyecto autorizado sin confiar en el formulario recibido."""
    from django.urls import reverse

    url = urlsplit(page_url)
    check.assertIn(url.scheme, ("http", "https"))
    check.assertIn(url.hostname, ("localhost", "127.0.0.1", "::1"))
    check.assertIsNone(url.username)
    check.assertIsNone(url.password)
    check.assertEqual((url.path, url.query, url.fragment), (reverse("project", args=[key]), "pregunta=P1", ""))
    return url._replace(path=reverse("start_research", args=[key]), query="").geturl()


async def _submit_start(form, expected):
    """Verificar la URL ya resuelta por el navegador y el botón antes del único clic."""
    check.assertEqual(await form.evaluate("form => form.action"), expected, "Destino de inicio incorrecto")
    check.assertEqual(await form.get_attribute("method"), "post")
    button = form.locator('button#iniciar-investigacion[type="submit"]')
    check.assertTrue(await button.evaluate("""button =>
        button.form === button.closest("form") &&
        !button.matches("[formaction], [formmethod], [formtarget]") &&
        !button.form.target"""), "El botón cambia el envío del formulario")
    await button.click()


async def _check_start_targets(key):
    """Sin red. Un cambio de destino debe fallar sin llegar a pulsar el botón."""
    origin = "http://127.0.0.1:43821"
    target = _start_target(f"{origin}/p/{key}/?pregunta=P1", key)
    path = f"/gestion/p/{key}/iniciar/"
    check.assertEqual(target, origin + path)
    button = Mock(evaluate=AsyncMock(return_value=True), click=AsyncMock())
    form = Mock(locator=Mock(return_value=button), get_attribute=AsyncMock(return_value="post"),
                evaluate=AsyncMock())
    for wrong in ("https://127.0.0.1:43821" + path, "http://localhost:43821" + path,
                  "http://127.0.0.1:43822" + path, f"{origin}/gestion/p/otro/iniciar/",
                  f"{origin}/gestion/p/{key}/fundadores/", target + "?pregunta=P1", target + "#inicio"):
        form.evaluate.return_value = wrong
        with check.assertRaisesRegex(AssertionError, "Destino de inicio incorrecto"):
            await _submit_start(form, target)
        button.click.assert_not_awaited()
    form.evaluate.return_value = target
    button.evaluate.return_value = False
    with check.assertRaisesRegex(AssertionError, "El botón cambia"):
        await _submit_start(form, target)
    button.click.assert_not_awaited()
    button.evaluate.return_value = True
    await _submit_start(form, target)
    button.click.assert_awaited_once_with()


async def check_portal_progress(page, key, executor, *, timeout=120_000, release=None):
    """J33 · Para el supervisor, con Playwright asíncrono y PostgreSQL desechable.

    Abrir /p/<key>/?pregunta=P1 como administrador de un proyecto nuevo.
    Pasar el proceso del ejecutor externo con dos fundadores ficticios ya conectados.
    No interceptar HTTP ni adelantar ramas desde la prueba.

    Sin `release`, el ejecutor avanza libremente. Si publica la oferta antes de servirse la
    redirección, el documento completo es válido y no hay sondeo. En otro caso se exige el
    sondeo hasta las cuatro etapas en el mismo documento.

    Con `release`, el ejecutor ficticio queda retenido antes de publicar la oferta hasta que
    la prueba llame a `release()` (función o corrutina) tras recibir el primer GET del sondeo.
    Se exigen entonces el documento inicial y el primer sondeo incompletos, y la oferta por
    sondeo sin recargar. Si la prueba falla antes, el supervisor libera y cierra el ejecutor.

    Devuelve el modo observado («completo» o «sondeo»), los sondeos y los hitos acreditados.
    """
    from asgiref.sync import sync_to_async
    from servidor.administracion.models import Project
    from servidor.investigacion.acciones import timeline

    check.assertEqual(connection.vendor, "postgresql")
    check.assertNotEqual(executor.pid, os.getpid())
    check.assertIsNone(executor.poll())
    # Al contrastar dos pestañas, el sondeo solo se ejecuta en la visible.
    await page.bring_to_front()
    action = _start_target(page.url, key)
    url = urlsplit(page.url)
    panel = page.locator("#inicio-sondeo")
    check.assertEqual(await panel.get_attribute("data-project"), str(key))
    check.assertEqual(await panel.get_attribute("data-question"), "P1")
    check.assertEqual(await panel.locator('[data-reached="1"]').count(), 0)
    before = int(await panel.get_attribute("data-cut"))
    form = page.locator("#inicio-estado form").filter(has=page.locator('[name="estimated_minutes"]'))
    version = await form.locator('[name="target_version"]').input_value()
    check.assertTrue(version)
    check.assertEqual(version, await panel.get_attribute("data-version"))
    for field, value in (("estimated_minutes", "30"), ("estimated_tokens", "3000"), ("margin", "300")):
        await form.locator(f'[name="{field}"]').fill(value)
    await form.locator('[name="allow_children"]').check()
    source = f"{url.scheme}://{url.netloc}{url.path}?vista=red&pregunta=P1"
    transitions = []
    documents = []
    polls = []
    polled = asyncio.Event()
    matches = """([node, html]) => {
        const page = new DOMParser().parseFromString(html, "text/html");
        return node === document.getElementById("inicio-sondeo") &&
               node.isEqualNode(page.getElementById("inicio-sondeo"));
    }"""

    def track(request):
        if request.is_navigation_request() or request.method not in ("GET", "HEAD", "OPTIONS"):
            transitions.append((request.method, request.url))

    def observe(response):
        request = response.request
        if response.url == source and request.method == "GET" and response.status == 200:
            if request.is_navigation_request():
                documents.append(response)
            elif request.resource_type == "fetch":
                polls.append(response)
                polled.set()

    # Observar desde el clic para incluir la redirección y el primer sondeo, incluso si
    # el ejecutor completa varias etapas mientras el navegador carga el documento.
    page.on("request", track)
    page.on("response", observe)
    try:
        async with page.expect_response(lambda r: r.url == action and r.request.method == "POST"
                                        and r.request.is_navigation_request()) as sent:
            await _submit_start(form, action)
        submitted = await sent.value
        check.assertEqual(submitted.status, 302)
        check.assertFalse(submitted.from_service_worker)
        check.assertIsNotNone(await submitted.server_addr(), "Falta el transporte HTTP del inicio")
        await page.wait_for_url(source)
        original = await panel.element_handle()
        start = panel.locator('[data-stage="start"][data-reached="1"]')
        started = int(await start.get_attribute("data-sequence"))
        check.assertGreater(started, before)
        execution = await panel.get_attribute("data-execution")
        check.assertTrue(execution)
        if release is not None:
            # Sincronización determinista: la oferta solo puede publicarse tras el primer sondeo.
            check.assertEqual(await panel.get_attribute("data-complete"), "0",
                              "El ejecutor retenido publicó la oferta antes del documento")
            try:
                await asyncio.wait_for(polled.wait(), timeout / 1000)
            except TimeoutError:
                check.fail("Falta el primer GET del sondeo con el ejecutor retenido")
            check.assertEqual(len(documents), 1)
            # El evento response solo acredita las cabeceras. Esperar también al cuerpo
            # y a su reflejo en el panel original antes de permitir la publicación.
            held = await polls[-1].text()
            await page.wait_for_function(matches, arg=[original, held], timeout=timeout)
            check.assertEqual(await panel.get_attribute("data-complete"), "0")
            freed = release()
            if inspect.isawaitable(freed):
                await freed
        await page.locator('#inicio-sondeo[data-complete="1"]').wait_for(timeout=timeout)
    finally:
        page.remove_listener("request", track)
        page.remove_listener("response", observe)
    check.assertEqual(transitions, [("POST", action), ("GET", source)])
    check.assertEqual(len(documents), 1)
    snapshots = []
    for response in [*documents, *polls]:
        check.assertFalse(response.from_service_worker)
        check.assertIsNotNone(await response.server_addr(), "Falta el transporte HTTP al servidor local")
        check.assertIn("text/html", response.headers.get("content-type", ""))
        snapshots.append(await response.text())
    check.assertEqual(page.url, source)
    check.assertTrue(await page.evaluate(matches, [original, snapshots[-1]]))
    check.assertEqual(await panel.get_attribute("data-execution"), execution)
    check.assertEqual(await panel.get_attribute("data-project"), str(key))
    check.assertEqual(await panel.get_attribute("data-question"), "P1")
    check.assertEqual(await panel.locator('[data-reached="1"]').count(), 4)
    check.assertIn(executor.poll(), (None, 0))
    stages = ("start", "activity", "critique", "offer")
    views = []
    for html in snapshots:
        fresh = await page.evaluate("""html => {
            const node = new DOMParser().parseFromString(html, "text/html").getElementById("inicio-sondeo");
            if (!node) return null;
            const {project, question, execution, version, cut, complete} = node.dataset;
            const script = node.ownerDocument.getElementById("inicio-sondeo-script");
            return {identity: [project, question, execution, version], cut, complete,
                    polling: !!script && script === node.nextElementSibling,
                    steps: Array.from(node.children, ({dataset: step}) =>
                        [step.stage, step.reached, step.sequence])};
        }""", html)
        check.assertIsNotNone(fresh)
        check.assertEqual(fresh["identity"], [str(key), "P1", execution, version])
        check.assertRegex(fresh["cut"], r"^[0-9]+$")
        # El canal de conversación puede incluir su propio fetch en el mismo documento.
        check.assertEqual(fresh["polling"], fresh["complete"] == "0")
        views.append(fresh)

    # El documento redirigido puede llegar completo si el ejecutor ya publicó la oferta.
    mode = "completo" if views[0]["complete"] == "1" else "sondeo"
    if mode == "completo":
        check.assertIsNone(release, "El ejecutor retenido completó la oferta antes del sondeo")
        check.assertEqual(polls, [], "Un documento completo no debe sondear")
        check.assertEqual(await page.locator("#inicio-sondeo-script").count(), 0)
    else:
        check.assertTrue(polls, "Falta el GET del sondeo de la ficha")
        # El sondeo se detiene al completar. Solo la última respuesta trae la oferta.
        check.assertEqual([view["complete"] for view in views], ["0"] * (len(views) - 1) + ["1"])
        if release is not None:
            check.assertGreaterEqual(len(polls), 2, "La oferta llegó en el primer sondeo retenido")

    @sync_to_async
    def reconstruct(cuts):
        """Reconstruir cada respuesta solo con los eventos de su propio corte, sin el selector del portal."""
        from servidor.agentes.mercado import Session
        from servidor.agentes.participacion import leaf_offers

        check.assertEqual(connection.vendor, "postgresql")
        project = Project.objects.get(pk=key)
        fields = ("task_id", "task_version", "target_version", "leaf_cut", "skill",
                  "role", "estimated_minutes", "estimated_tokens")

        def listed(published, visible):
            # Contrastar la hoja con el catálogo de J29 cuando el lote ya se puede elegir.
            data = published.data
            if published.event_id == project.root_id or not isinstance(data, dict):
                return False
            try:
                profile = Session("visitante", "consulta", frozenset({data["skill"]}),
                                  max(60, data["estimated_minutes"]), data["estimated_tokens"])
                leaves = leaf_offers(key, session=profile, until=visible)["leaves"]
            except (KeyError, TypeError, ValueError, Rejected):
                return False
            expected = dict(event_id=published.event_id, question_id=published.event.question_id,
                            **{field: data.get(field) for field in fields})
            return expected in leaves

        def at(cut):
            found = [None] * 4
            rows = list(timeline(key, until=cut).order_by("sequence"))
            root = [row for row in rows if row.event_id == project.root_id]
            # Contrato real del permiso. A lo sumo un execution.start de esta ejecución tras la carga.
            permits = [row for row in rows if row.kind == "execution.start" and row.sequence > before
                       and row.pk.hex == execution]
            check.assertLessEqual(len(permits), 1)
            if not permits:
                return found, None
            permission, = permits
            check.assertEqual(permission.event_id, project.root_id)
            check.assertEqual((permission.data["project_id"], permission.data["event_id"],
                               permission.data["target_version"]), (key, project.root_id, version))
            found[0] = permission.sequence
            # Contar secuencias distintas por ronda independientemente del selector del portal.
            opening = revealed = None
            originals = set()
            for row in root:
                if row.kind == "round.start":
                    opening = row.sequence
                    originals.clear()
                    revealed = None
                elif opening is None or row.sequence <= max(opening, permission.sequence):
                    continue
                elif row.kind == "round.initial":
                    originals.add(row.sequence)
                    if found[1] is None:
                        found[1] = row.sequence
                elif row.kind == "round.reveal" and len(originals) >= 2 and max(originals) < row.sequence:
                    revealed = row.sequence
                elif row.kind == "round.comment" and revealed is not None and row.sequence > revealed:
                    found[2] = row.sequence
                    break
            if found[1] is None or found[2] is None:
                return found, None
            division = next((row.sequence for row in root
                             if row.kind == "tree.decision" and row.sequence > found[2]
                             and row.data["decision"] == "split"), None)
            if division is None:
                return found, None
            visible = []
            for row in rows:
                if row.kind != "market.publish" or row.sequence <= division:
                    continue
                opening = row.data.get("visible_from", row.sequence)
                if row.sequence <= opening <= cut and listed(row, opening):
                    visible.append((opening, row.sequence, row))
            if not visible:
                return found, None
            found[3], _, offer = min(visible)
            return found, (offer.event.question_id, offer.data)

        return {cut: at(cut) for cut in set(cuts)}

    expected = await reconstruct([int(view["cut"]) for view in views])
    # Cada respuesta coincide con la reconstrucción de su propio corte.
    for view in views:
        sequences, _ = expected[int(view["cut"])]
        check.assertEqual(view["steps"], [
            [stage, "1", str(sequence)] if sequence is not None else [stage, "0", ""]
            for stage, sequence in zip(stages, sequences, strict=True)
        ], view["cut"])
        check.assertEqual(view["complete"], "1" if sequences[-1] is not None else "0")
    # Continuidad, por separado: un hito acreditado durante la ejecución no cambia ni
    # retrocede, y uno nuevo aparece después del corte ya leído.
    accredited = {}
    previous_cut = before
    for view in views:
        current_cut = int(view["cut"])
        check.assertGreaterEqual(current_cut, previous_cut)
        pending = False
        for stage, reached, sequence in view["steps"]:
            if stage in accredited:
                check.assertEqual([reached, sequence], ["1", str(accredited[stage])], (view["cut"], stage))
            elif reached == "1":
                check.assertFalse(pending, (view["cut"], stage))
                check.assertTrue(previous_cut < int(sequence) <= current_cut, (view["cut"], stage))
                accredited[stage] = int(sequence)
            else:
                pending = True
        previous_cut = current_cut
    check.assertEqual(tuple(accredited), stages)
    check.assertEqual(accredited["start"], started)
    sequences = tuple(accredited[stage] for stage in stages)
    question, data = expected[int(views[-1]["cut"])][1]
    if mode == "sondeo":
        await _check_progress_updates(original)
    for stage, sequence in zip(stages, sequences, strict=True):
        item = panel.locator(f'[data-stage="{stage}"]')
        check.assertEqual(await item.get_attribute("data-sequence"), str(sequence))
        if stage in ("activity", "critique"):
            check.assertEqual(await item.locator("a").get_attribute("href"), f"/p/{key}/?pregunta=P1#debate")
    offer = panel.locator('[data-stage="offer"]')
    check.assertEqual(await offer.locator("a").first.get_attribute("href"), f"/p/{key}/?pregunta={question}#ficha")
    for field in ("task_id", "task_version"):
        check.assertIn(data[field], await offer.inner_text())
    return dict(mode=mode, polls=len(polls), sequences=sequences)


async def check_portal_contrast(fast, synced, *, timeout=120_000):
    """J33 · Caso demostrativo sobre dos proyectos y ejecutores independientes.

    `fast` y `synced` son dict(page=..., key=..., executor=...), cada página ya abierta en su
    /p/<key>/?pregunta=P1. `synced` añade `release`, que libera al ejecutor retenido antes de
    la oferta. El rápido puede completar antes de la redirección; el retenido debe sondear.
    """
    check.assertNotEqual(fast["key"], synced["key"])
    check.assertIsNot(fast["page"], synced["page"])
    check.assertNotEqual(fast["executor"].pid, synced["executor"].pid)
    check.assertIsNotNone(synced.get("release"))
    free = await check_portal_progress(fast["page"], fast["key"], fast["executor"], timeout=timeout)
    held = await check_portal_progress(synced["page"], synced["key"], synced["executor"],
                                       timeout=timeout, release=synced["release"])
    check.assertEqual(held["mode"], "sondeo")
    check.assertGreaterEqual(held["polls"], 2)
    return free, held


def check_shared(folder):
    # El mismo arranque con elección simultánea debe devolver una única rama y convocatoria.
    with ThreadPoolExecutor(max_workers=2) as pool:
        view, other = pool.map(lambda _: run(folder, "--iniciar", "--hoja", "P3", "--json"), range(2))
    check.assertEqual(view, other)
    initial = view.pop("selected")
    check.assertEqual(initial["question_id"], "P3")
    check.assertEqual(run(folder, "--iniciar", "--json"), dict(view, selected=None))
    database = folder / "history.db"
    check.assertEqual(list(folder.iterdir()), [database])
    check.assertEqual(database.stat().st_mode & 0o077, 0)
    before = fingerprint(database)
    key, root = view["project_id"], view["root"]
    check.assertEqual(root["text"], local.QUESTION)
    check.assertFalse(view["waiting"])
    check.assertEqual(len(view["leaves"]), 2)
    check.assertEqual(len({row["task_id"] for row in view["leaves"]}), 2)
    check.assertEqual({row["skill"] for row in view["leaves"]}, {"observación", "inventario"})
    # Con la base ya publicada, ambos procesos confirman la misma versión sin inicializarla.
    options = ("--hoja", initial["question_id"], "--version-tarea", initial["task_version"], "--json")
    with ThreadPoolExecutor(max_workers=2) as pool:
        for confirmed in pool.map(lambda _: run(folder, *options), range(2)):
            check.assertEqual(confirmed, dict(view, selected=initial))

    def read_choice(leaf):
        return run(folder, "--hoja", leaf["question_id"], "--version-tarea", leaf["task_version"], "--json")

    # Cada proceso elige su propia hoja del mismo catálogo y corte.
    with ThreadPoolExecutor(max_workers=2) as pool:
        for leaf, reading in zip(view["leaves"], pool.map(read_choice, view["leaves"]), strict=True):
            selected = reading.pop("selected")
            check.assertEqual(reading, view)
            for field in ("question_id", "event_id", "task_id", "task_version", "target_version"):
                check.assertEqual(selected[field], leaf[field], field)
    check.assertEqual(fingerprint(database), before)
    with patch("pruebas.portal_case.call_command", side_effect=AssertionError("No migrar al reconectar")):
        with local.open_trial(folder, initialize=True) as project:
            from servidor.administracion.models import Project
            from servidor.investigacion.acciones import timeline

            check.assertEqual(Project.objects.count(), 1)
            check.assertEqual((project.pk, project.root_id), (key, root["event_id"]))
            records = timeline(key)
            for kind, count in (("round.start", 3), ("round.initial", 6), ("round.reveal", 3),
                                ("round.comment", 3), ("tree.decision", 3), ("market.publish", 2)):
                check.assertEqual(records.filter(kind=kind).count(), count, kind)
            check.assertFalse(records.filter(kind__in=("market.reserve", "trial.result")).exists())
            check.assertLess(view["public_cut"], view["cut"])
            check_progress(key, records)
            check.assertEqual(local.available(project, "es"), view)
            check_offer_scope(view)
            with connection.cursor() as cursor, check.assertRaises(OperationalError):
                cursor.execute("PRAGMA user_version = 1")
            for language, leaf in zip(("es", "en"), view["leaves"], strict=True):
                code = leaf["question_id"]
                received = run(folder, "--idioma", language, "--hoja", code,
                               "--version-tarea", leaf["task_version"], "--json")
                selected = received.pop("selected")
                check.assertEqual(received, local.available(project, language))
                reversed_view = dict(received, leaves=received["leaves"][::-1])
                check.assertEqual(selected, local.select_leaf(reversed_view, code))
                if code == initial["question_id"]:
                    check.assertEqual(selected["task_id"], initial["task_id"])
                    check.assertEqual(selected["event_id"], initial["event_id"])
                check.assertEqual((selected["project_id"], selected["event_id"]), (key, leaf["event_id"]))
                published = records.get(event_id=leaf["event_id"], kind="market.publish")
                for field in ("task_id", "task_version", "target_version", "leaf_cut", "skill",
                              "role", "estimated_minutes", "estimated_tokens"):
                    check.assertEqual(leaf[field], published.data[field])
                    check.assertEqual(selected[field], published.data[field])
                check.assertEqual(selected["target_version"], f"V{leaf['version']}")
                check.assertEqual(selected["path"], f"/p/{key}/?pregunta={code}&corte={view['public_cut']}#ficha")
                page = client().get(selected["path"], HTTP_ACCEPT_LANGUAGE=language)
                check.assertEqual((page.status_code, page["Content-Language"]), (200, language))
                check.assertIn(selected["text"], page.content.decode())
                check.assertNotIn('id="inicio-sondeo"', page.content.decode())
                check.assertEqual(leaf["text"] == selected["text"], language == "es")
                wrong = dict(view, leaves=[dict(leaf, task_version="t0")])
                with check.assertRaises(Rejected) as stale:
                    local.select_leaf(wrong, code)
                check.assertEqual(stale.exception.error["code"], "task_version_changed")
            check.assertEqual(records.last().sequence, view["cut"])
        check.assertIsNone(connection.connection)
        with check.assertRaises(Rejected), local.open_trial(folder):
            local.select_leaf(view, root["question_id"])
        check.assertIsNone(connection.connection)
    check.assertIn("Hoja no disponible", run(folder, "--hoja", root["question_id"], status=2))
    check.assertIn("Leaf unavailable", run(folder, "--idioma", "en", "--hoja", "P999", status=2))
    shown = run(folder, "--iniciar")
    check.assertIn("Conexión cerrada. Sin reserva.", shown)
    for leaf in view["leaves"]:
        for field in ("question_id", "skill", "task_version", "event_id"):
            check.assertIn(leaf[field], shown)
    check.assertIn("Hoja no disponible", run(folder, "--hoja", view["leaves"][1]["question_id"],
                                            "--version-tarea", "t0", status=2))
    check.assertIn("Connection closed. No reservation.", run(folder, "--idioma", "en"))
    check.assertEqual(before, fingerprint(database))
    print("2 arranques · 1 base sin cambios · 2 hojas · ES/EN · 0 reservas")
    return view


def check_delegated(folder, view):
    """Los dos clientes eligen con permisos del kit y consultan sin tomar una plaza."""
    from kit.nucleo.limites import Environment, Grant, Session

    database = folder / "history.db"
    before = fingerprint(database)
    now = datetime(2030, 1, 1, tzinfo=UTC)
    env = Environment(frozenset({"one_off", "duration_limit"}))
    leaves = view["leaves"]
    expected = next(row for row in leaves if row["question_id"] == "P2")
    results = []
    for mode in ("autonomous", "manual"):
        grant = Grant(mode="one_off", selection=mode, authorized=True, starts_at=now,
                      ends_at=now + timedelta(hours=1), tasks=frozenset(row["task_id"] for row in leaves))
        session = Session(grant, lambda: now)
        check.assertTrue(session.start(env, trigger="person").allowed)
        if mode == "manual":
            check.assertFalse(session.check(env, expected["task_id"]).allowed)
            session.select(expected["task_id"])
        options = [row for row in leaves if session.check(
            env, row["task_id"], duration=timedelta(minutes=row["estimated_minutes"]),
            estimated_tokens=row["estimated_tokens"]).allowed]
        check.assertEqual(len(options), 1 if mode == "manual" else 2)
        chosen = min(options, key=lambda row: (row["estimated_minutes"], row["question_id"]))
        check.assertEqual(chosen, expected)
        result = run(folder, "--hoja", chosen["question_id"], "--version-tarea", chosen["task_version"], "--json")
        selected = result.pop("selected")
        check.assertEqual(result, view)
        check.assertEqual(selected["event_id"], chosen["event_id"])
        check.assertEqual(selected["task_version"], chosen["task_version"])
        check.assertEqual(selected["target_version"], f"V{chosen['version']}")
        check.assertEqual(selected["path"], f"/p/{view['project_id']}/?pregunta=P2&corte={view['public_cut']}#ficha")
        results.append(selected)
        session.finish()
    check.assertEqual(*results)
    check.assertEqual(fingerprint(database), before)
    print("Delegación y elección manual · misma versión y enlace · 0 reservas")


def check_changes(folder, view):
    """La conexión de escritura sigue abierta mientras otros procesos leen cada cambio."""
    from pruebas.arranque_demo_case import check_trial_leaf
    from servidor.administracion import estado
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.ayuda import request_help

    admin = sample_admin()
    key = view["project_id"]
    reconnect(folder)
    try:
        check.assertEqual(run(folder, "--json"), dict(view, selected=None))
        check_trial_leaf(admin, view)
        for action in ("pause", "resume"):
            plan = estado.preview(key, user=admin, action=action)
            change = estado.apply_change(key, user=admin, action=action, reason="Ventana de ensayo",
                                         expected_sequence=plan["sequence"], expected_fingerprint=plan["fingerprint"])
            effects = timeline(key).get(kind="project.effects", data__reference=change.sequence)
            current = run(folder, "--iniciar", "--json")
            check.assertEqual((current["project_id"], current["cut"]), (key, effects.sequence))
            check.assertEqual(current["public_cut"], view["public_cut"])
            check.assertEqual(current["leaves"], [] if action == "pause" else view["leaves"])
            check.assertEqual(current["waiting"], action == "pause")
            check.assertIsNone(current["selected"])
            if action == "pause":
                with check.assertRaises(Rejected):
                    local.select_leaf(view, view["leaves"][0]["question_id"])
        # Revalidar la elección original cuando solo se retira su hermana.
        first, second = view["leaves"]
        previous = current
        selected = local.select_leaf(previous, first["question_id"])
        check.assertEqual(timeline(key).last(), effects)
        for number, withdrawn in enumerate((second, first), 1):
            last = request_help(key, withdrawn["event_id"], actor_id="Equipo", request_id=f"H{number}",
                                category="datos", attempts="Lectura del registro", need="Detalle privado",
                                action="Revisar la semana", responsible="Sede")
            with check.assertRaises(Rejected) as rejected:
                local.select_leaf(view, withdrawn["question_id"])
            check.assertEqual(rejected.exception.error["code"], "task_no_longer_open")
            current = run(folder, "--json")
            check.assertEqual(current["leaves"], [first] if number == 1 else [])
            check.assertEqual(current["waiting"], number == 2)
            check.assertIsNone(current["selected"])
            check.assertNotIn("Detalle privado", str(current))
            if number == 1:
                check.assertEqual(local.select_leaf(previous, first["question_id"]), selected)
                fresh = local.select_leaf(current, first["question_id"])
                for field in ("event_id", "task_id", "task_version", "target_version"):
                    check.assertEqual(fresh[field], selected[field], field)
                check.assertEqual(timeline(key).last(), last)
        check.assertIn("En espera de trabajo", run(folder))
        check.assertEqual(timeline(key).last(), last)
        check.assertFalse(timeline(key).filter(kind__in=("study.start", "channel.join", "market.reserve")).exists())
    finally:
        connection.close()
    print("Pausa y reanudación visibles entre procesos · salida ordenada")


if __name__ == "__main__":
    base = Path(sys.argv[1])
    if sys.argv[2:] == ["--interrumpir"]:
        check_interrupt(base)
        raise SystemExit(0)
    check_start(base / "ajeno")
    trial = base / "ensayo #1 ?"
    # Cada arranque configura Django una sola vez, como en la consola.
    for _ in range(2):
        subprocess.run([sys.executable, "-B", "-W", "error", "-m", "pruebas.recorrido_local_case",
                        str(trial), "--interrumpir"], check=True, timeout=15)
        check.assertEqual(list(trial.iterdir()), [])
    view = check_shared(trial)
    check_delegated(trial, view)
    check_changes(trial, view)
