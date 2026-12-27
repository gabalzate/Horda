"""La Horda · Ver el arranque, la reanudación y el relevo de una hoja con Firefox.

Ejecutar desde la raíz con Python -I -B. El formulario y el sondeo de P1
funcionan en Firefox. Django Client atiende en memoria cada lectura y el POST
con CSRF. El ejecutor local y los procesos del kit usan una única base SQLite
desechable. No se abre un servidor ni se llama a modelos externos.
"""
from contextlib import ExitStack, contextmanager, redirect_stdout
import errno
from io import StringIO
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory, gettempdir
from time import sleep
from types import SimpleNamespace
from unittest.mock import patch


@contextmanager
def workspace(root):
    base = Path(gettempdir()).resolve()
    if base.is_relative_to(root):
        base = Path("/tmp")
    folder = TemporaryDirectory(prefix="autonomia-firefox-", dir=base)
    try:
        yield Path(folder.name)
    finally:
        # Firefox puede terminar de vaciar la caché justo después de cerrar.
        for attempt in range(10):
            try:
                folder.cleanup()
                break
            except OSError as exc:
                if exc.errno != errno.ENOTEMPTY or attempt == 9:
                    raise
                sleep(0.2)


def send_form(page, origin, client, url, fields):
    project = url.removeprefix("/gestion").removesuffix("iniciar/")
    page.goto(origin + project + "?pregunta=P1", wait_until="domcontentloaded")
    form = page.locator("#inicio-investigacion")
    assert form.evaluate("form => form.action") == origin + url
    assert form.get_attribute("method") == "post"
    button = page.locator("#iniciar-investigacion")
    assert button.evaluate("""b => b.form === b.closest('form') && !b.form.target &&
        !b.matches('[formaction],[formmethod],[formtarget]')""")
    # Entregar a Django los campos del formulario real, incluidos los ocultos.
    form.evaluate("""(form, values) => {
        for (const [key, value] of Object.entries(values)) {
            const field = form.elements[key];
            if (field.type === "checkbox") field.checked = Boolean(value);
            if (field.type === "number") field.value = value;
        }
        form.addEventListener("submit", event => {
            event.preventDefault();
            window.submitted = Array.from(new FormData(form));
        }, {once: true});
    }""", fields)
    button.click()
    entries = page.evaluate("window.submitted")
    posted = dict(entries)
    assert len(posted) == len(entries) and posted.get("csrfmiddlewaretoken")
    assert {k: v for k, v in posted.items() if k != "csrfmiddlewaretoken"} == {
        k: str(v) for k, v in fields.items()}
    assert posted["allow_children"] == "1"
    response = client.post(url, posted)
    assert response.status_code == 302 and response.url == project + "?vista=red&pregunta=P1"
    return response


def observe(page, owner, path, stage, readings):
    # El ejecutor ya ha persistido su paso. Solo se lee la respuesta esperada.
    # El JavaScript de P1 debe obtenerla y actualizar el mismo panel por sí solo.
    reply = owner.get(path)
    assert reply.status_code == 200
    page.wait_for_function("""html => {
        const panel = document.getElementById("inicio-sondeo");
        const fresh = new DOMParser().parseFromString(html, "text/html");
        return panel === window.initialPanel && panel.isEqualNode(fresh.getElementById("inicio-sondeo"));
    }""", arg=reply.content.decode(), timeout=30000)
    stages = page.evaluate("""() => Array.from(
        document.querySelectorAll('#inicio-sondeo [data-reached="1"]'),
        item => [item.dataset.stage, Number(item.dataset.sequence)])""")
    assert len(stages) == len(readings) + 1 and stages[:-1] == readings
    assert stages[-1][0] == stage and stages[-1][1] > (readings[-1][1] if readings else 0)
    readings.append(stages[-1])


def public_receipt(page, origin, result, leaf):
    link = result["tracking_url"]
    assert link.startswith(f"/p/{leaf['project_id']}/seguimiento/")
    assert result["database"] == "sqlite" and result["advance"] < result["delivery"]
    assert result["usage_reports"] == 1 and result["measured"] == 73
    page.goto(origin + link, wait_until="domcontentloaded")
    receipt = "#comprobante-" + result["receipt"]
    assert "Solo lectura" in page.locator(".tracking-head").text_content()
    assert page.evaluate("id => document.querySelectorAll(id).length", receipt) == 1
    history = page.locator("#entregas .handoff")
    assert "retomó el trabajo" in history.text_content() and leaf["question_id"] in history.text_content()
    previous = page.locator("#entregas .handoff a").get_attribute("href")
    assert previous.startswith(f"/p/{leaf['project_id']}/seguimiento/") and previous != link
    page.locator("#entregas .handoff a").click()
    page.wait_for_function("url => location.href === url", arg=origin + previous, timeout=12000)
    assert page.evaluate("id => document.querySelectorAll(id).length", receipt) == 1
    assert page.locator("#entregas .handoff a").get_attribute("href") == link + "#entregas"


def run():
    if not __debug__ or not sys.flags.isolated or not sys.dont_write_bytecode:
        raise SystemExit("Ejecuta con Python -I -B y comprobaciones activas")
    root = Path.cwd().resolve()
    if not (root / "pruebas/test_autonomia.py").is_file():
        raise SystemExit("Ejecuta desde la raíz de La Horda")
    os.umask(0o077)
    sys.path.insert(0, str(root))
    cache = Path(os.environ.get("PLAYWRIGHT_BROWSERS_PATH", Path.home() / ".cache/ms-playwright")).resolve()
    with ExitStack() as stack:
        work = stack.enter_context(workspace(root))
        os.environ.clear()
        os.environ.update(PATH=os.defpath, HOME=str(work), TMPDIR=str(work),
                          LC_ALL="C.UTF-8", PLAYWRIGHT_BROWSERS_PATH=str(cache),
                          LA_HORDA_SOLO_FICTICIOS="1", LA_HORDA_BASE_RESERVADA=f"sqlite:{work}/history.db")
        from apoyo12.panel30 import firefox, intercepted
        from pruebas import portal_case, relevo_hoja_case, test_autonomia
        from django.db import connections

        stack.callback(connections.close_all)
        page, version = stack.enter_context(firefox(work))
        administrator, submit = portal_case.administrator, portal_case.submit
        handoff = relevo_hoja_case.exercise_founder
        reader = SimpleNamespace()
        origin = stack.enter_context(intercepted(page, reader))
        stack.callback(page.goto, "about:blank", wait_until="domcontentloaded")
        owner = None
        readings, polls, workers, receipts = [], [], [], []
        project = None

        def identify():
            nonlocal owner
            owner, user = administrator()
            return owner, user

        def through_form(client, url, fields=None):
            nonlocal project
            # Conservar los POST negativos de otro administrador y el segundo
            # proyecto, donde no se transmite el permiso a las subpreguntas.
            if client is not owner or not url.endswith("/iniciar/") or project is not None:
                return submit(client, url, fields)
            from servidor.agentes.autonomia import Worker
            from servidor.investigacion.acciones import timeline

            from servidor.agentes.models import FounderEvent
            contact = FounderEvent.objects.filter(kind="presence").latest("sequence")
            target = contact.data["project_id"]
            if url != f"/gestion/p/{target}/iniciar/":
                return submit(client, url, fields)
            project = target
            destination = f"/p/{project}/?vista=red&pregunta=P1"

            def serve(path):
                if path == destination:
                    polls.append(path)
                return client.get(path)

            reader.get = serve
            response = send_form(page, origin, client, url, fields)
            page.goto(origin + response.url, wait_until="domcontentloaded")
            page.evaluate("() => {window.initialPanel = document.getElementById('inicio-sondeo')}")
            observe(page, owner, destination, "start", readings)
            grant = timeline(project).get(kind="execution.start")
            assert grant.sequence == readings[0][1] and grant.data["allow_children"]
            assert page.locator("#inicio-sondeo").get_attribute("data-execution") == grant.pk.hex
            step = Worker.step

            def after_step(worker):
                state = step(worker)
                if worker.pid != project:
                    return state
                if not workers or worker is not workers[-1]:
                    if workers:
                        assert workers[-1].closed and len(readings) == 2
                        assert {k: v.agent_id for k, v in workers[-1].links.items()} == {
                            k: v.agent_id for k, v in worker.links.items()}
                    workers.append(worker)
                expected = {1: ("completed", "activity"), 2: ("discuss", "critique"), 3: ("published", "offer")}
                if len(readings) in expected and state == expected[len(readings)][0]:
                    stage = expected[len(readings)][1]
                    observe(page, owner, destination, stage, readings)
                    sequence = readings[-1][1]
                    if stage == "offer":
                        # El corte del lote acredita varias hojas a la vez.
                        # El enlace corresponde a la primera en orden de publicación.
                        batch = [row for row in timeline(project, until=sequence).filter(
                            kind="market.publish", data__leaf_cut__isnull=False).order_by("sequence")
                            if row.data.get("visible_from", row.sequence) == sequence]
                        assert len(workers) == 2 and len(batch) == 2
                        assert len({row.event_id for row in batch} - {grant.event_id}) == 2
                        assert page.locator("#inicio-sondeo").get_attribute("data-complete") == "1"
                        first = page.locator('#inicio-sondeo [data-stage="offer"] a:first-of-type')
                        question = batch[0].data["question_id"]
                        assert first.text_content() == question
                        assert first.get_attribute("href") == f"/p/{project}/?pregunta={question}#ficha"
                    else:
                        row = timeline(project).get(sequence=sequence)
                        assert row.kind == {"activity": "round.initial", "critique": "round.comment"}[stage]
                        assert row.event_id == grant.event_id
                return state

            stack.enter_context(patch.object(Worker, "step", after_step))
            return response

        def remember(root, leaf, founder_id, **kwargs):
            result = handoff(root, leaf, founder_id, **kwargs)
            assert leaf["project_id"] == project and founder_id == workers[-1].links["Atlas"].agent_id
            receipts.append((result, leaf))
            return result

        with patch.object(portal_case, "administrator", identify), patch.object(portal_case, "submit", through_form), \
                patch.object(relevo_hoja_case, "exercise_founder", remember), redirect_stdout(StringIO()) as log:
            test_autonomia.exercise(work)
        assert "OK autonomía" in log.getvalue()
        assert [stage for stage, _ in readings] == ["start", "activity", "critique", "offer"]
        assert len(polls) >= 4 and len(workers) == 2 and all(w.closed for w in workers)
        (result, leaf), = receipts
        # Cambiar el cliente usado por la interceptación sin reutilizar sesiones.
        page.goto("about:blank", wait_until="domcontentloaded")
        reader.get = portal_case.client().get
        public_receipt(page, origin, result, leaf)
        print(f"La Horda · Firefox {version} · SQLite · {len(polls) - 1} sondeos")
        for title, (_, sequence) in zip(("Inicio", "Actividad", "Crítica", "Oferta"), readings, strict=True):
            print(f"{title} · #{sequence}")
        print("Reinicio tras el primer original · Atlas y Nara conservan sus identidades")
        print(f"Relevo público de {leaf['question_id']} · 1 comprobante · 1 informe · 73 tokens ficticios")


if __name__ == "__main__":
    run()

