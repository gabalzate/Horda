"""La Horda · Repetir J33 y J34 con Firefox local y la base de ensayo del motor.

Firefox usa el formulario y el sondeo de la ficha. Django Client atiende en
memoria el envío, la redirección y cada lectura. No requiere un servidor.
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


ROOT = Path(__file__).resolve().parents[3]


@contextmanager
def workspace():
    # El kit exige que las dos instalaciones estén fuera del proyecto.
    base = Path(gettempdir()).resolve()
    if base.is_relative_to(ROOT):
        base = Path("/tmp")
    tmp = TemporaryDirectory(prefix="j33-", dir=base)
    try:
        yield Path(tmp.name)
    finally:
        # Firefox puede terminar de vaciar la caché justo después de cerrar.
        for attempt in range(10):
            try:
                tmp.cleanup()
                break
            except OSError as exc:
                if exc.errno != errno.ENOTEMPTY or attempt == 9:
                    raise
                sleep(0.2)


def run():
    if not __debug__ or not sys.flags.isolated:
        raise SystemExit("Ejecuta con Python -I -B y comprobaciones activas")
    os.umask(0o077)
    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT))
    cache = Path.home() / ".cache/ms-playwright"
    with ExitStack() as stack:
        work = stack.enter_context(workspace())
        os.environ.clear()
        os.environ.update(PATH=os.defpath, HOME=str(work), TMPDIR=str(work),
                          LC_ALL="C.UTF-8", PLAYWRIGHT_BROWSERS_PATH=str(cache),
                          LA_HORDA_SOLO_FICTICIOS="1", LA_HORDA_BASE_RESERVADA=f"sqlite:{work}/history.db")
        from apoyo12.panel30 import firefox, intercepted
        from pruebas import portal_case, test_motor
        from django.db import connections

        portal_case.setup(work)
        stack.callback(connections.close_all)
        page, version = stack.enter_context(firefox(work))
        submit = portal_case.submit
        readings, polls = [], []

        def through_form(client, url, fields=None):
            if not url.endswith("/iniciar/"):
                return submit(client, url, fields)
            assert not readings
            project = url.removeprefix("/gestion").removesuffix("iniciar/")
            destination = project + "?vista=red&pregunta=P1"
            get = client.get

            def serve(path):
                if path == destination:
                    polls.append(path)
                return get(path)

            origin = stack.enter_context(intercepted(page, SimpleNamespace(get=serve)))
            stack.callback(page.goto, "about:blank", wait_until="domcontentloaded")
            page.goto(origin + project + "?pregunta=P1", wait_until="domcontentloaded")
            form = page.locator("#inicio-investigacion")
            assert form.evaluate("form => form.action") == origin + url
            assert form.get_attribute("method") == "post"
            button = page.locator("#iniciar-investigacion")
            assert button.evaluate("""b => b.form === b.closest('form') && !b.form.target &&
                !b.matches('[formaction],[formmethod],[formtarget]')""")
            # Recoger lo que envía el navegador y entregarlo al mismo cliente
            # autenticado. Django sigue verificando el CSRF y los permisos.
            form.evaluate("""(form, values) => {
                for (const [key, value] of Object.entries(values)) {
                    const field = form.elements[key];
                    if (field.type === "checkbox") field.checked = Boolean(value);
                    if (field.type === "number") field.value = value;
                }
                form.addEventListener("submit", event => {
                    event.preventDefault();
                    window.submitted = Object.fromEntries(new FormData(form));
                }, {once: true});
            }""", fields)
            button.click()
            posted = page.evaluate("window.submitted")
            assert posted.get("csrfmiddlewaretoken")
            assert {k: v for k, v in posted.items() if k != "csrfmiddlewaretoken"} == {
                k: str(v) for k, v in fields.items()}
            response = client.post(url, posted)
            assert response.status_code == 302 and response.url == destination
            page.goto(origin + response.url, wait_until="domcontentloaded")
            page.evaluate("() => {window.initialPanel = document.getElementById('inicio-sondeo')}")

            def compare(path, *args, **kwargs):
                reply = get(path, *args, **kwargs)
                if path != destination or len(readings) >= 4:
                    return reply
                # Ningún paso inserta el resultado en el panel. Lo hace el
                # JavaScript de la ficha al obtener otra respuesta de Django.
                page.wait_for_function("""html => {
                    const panel = document.getElementById("inicio-sondeo");
                    const fresh = new DOMParser().parseFromString(html, "text/html");
                    return panel === window.initialPanel &&
                        panel.isEqualNode(fresh.getElementById("inicio-sondeo"));
                }""", arg=reply.content.decode(), timeout=30000)
                stages = page.evaluate("""() => Array.from(
                    document.querySelectorAll('#inicio-sondeo [data-reached="1"]'),
                    item => [item.dataset.stage, Number(item.dataset.sequence)])""")
                assert len(stages) == len(readings) + 1 and stages[:-1] == readings
                readings.append(stages[-1])
                return reply

            stack.enter_context(patch.object(client, "get", compare))
            return response

        with patch.object(portal_case, "submit", through_form), redirect_stdout(StringIO()) as log:
            test_motor.exercise(work)
        assert [name for name, _ in readings] == ["start", "activity", "critique", "offer"]
        assert len(polls) >= 4  # Redirección inicial y al menos tres sondeos.
        print(f"La Horda · Firefox {version} · SQLite · {len(polls) - 1} sondeos")
        for title, (_, sequence) in zip(("Inicio", "Actividad", "Crítica", "Oferta"), readings, strict=True):
            print(f"{title} · #{sequence}")
        print(next(line for line in log.getvalue().splitlines() if line.startswith("J33 y J34")))


if __name__ == "__main__":
    run()
