"""La Horda · Ensayo por turnos con dos clientes locales y una pregunta compartida."""

import argparse
from dataclasses import asdict
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import shlex
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory, gettempdir, mkdtemp

from django.core.exceptions import ObjectDoesNotExist, PermissionDenied
from django.db import DatabaseError
from django.test import Client, override_settings

from kit import ensayo
from kit.adaptadores.mcp import explore_pipe, public_request
from kit.adaptadores.respuestas import checked_outcome, rejection_message
from kit.adaptadores.tuberias import Pipes
from kit.cliente import LeafOffer, discover_leaves
from kit.nucleo.instalar import BASE, MANUAL, TrialClient, encode, private, read_private_json, write_private_json
from pruebas import recorrido_local as local
from servidor.agentes.contrato import Rejected
from servidor.agentes.transportes import create_rest_urls, serve_stdio


CLIENTS = {"claude": "mcp", "pi": "rest"}
MODULE = "pruebas.dos_clientes"


class TrialError(Exception):
    """Aviso de ensayo que se puede mostrar sin rutas ni contenido privado."""


def prepare():
    """Crear una sola publicación. Descartar el editor antes de entregar las dos carpetas."""
    tmp = Path(gettempdir()).resolve()
    if tmp.is_relative_to(ensayo.ROOT):
        raise ValueError("El temporal debe estar fuera del proyecto")
    root = Path(mkdtemp(prefix="la-horda-", dir=tmp))
    artifacts = ensayo.artifacts()
    with TemporaryDirectory(dir=root) as stage:
        service, trust = ensayo.publish(Path(stage), artifacts)
        service.rename(root / "servicio")
    with local.open_trial(root / "proyecto", initialize=True) as project:
        choice = local.select_leaf(local.available(project, "es"), "P2")
        leaf = LeafOffer.from_row(project.pk, choice)
    write_private_json(root / "sala.json", dict(leaf=asdict(leaf), publisher=trust.decode("ascii"),
                                               manual_sha256=sha256(artifacts[MANUAL]).hexdigest()))
    for name in CLIENTS:
        desk = private(root / name)
        (desk / "manual.md").write_bytes(artifacts[MANUAL])
        (desk / "catalogo.json").write_bytes(artifacts[BASE + "catalogo.json"])
        # Solo rutas del anfitrión local. Ningún texto del manual determina la orden.
        command = shlex.join(["/usr/bin/env", "-i", "PATH=" + os.defpath, "TMPDIR=" + str(tmp),
                              sys.executable, "-B", "-m", MODULE, name, str(root)])
        script = desk / "ensayo"
        script.write_text(f'#!/bin/sh\nset -eu\ncd {shlex.quote(str(ensayo.ROOT))}\nexec {command} "$@"\n')
        script.chmod(0o700)
    return dict(directory=str(root), project_id=leaf.project_id, clients=list(CLIENTS),
                manual=(ensayo.ROOT / "docs/protocolo/manual.md").as_uri())


def public_host(leaf):
    from servidor.agentes.participacion import ConnectedTrial

    host = ConnectedTrial(leaf.project_id, leaf.event_id)

    def dispatch(op, envelope):
        if op != "explore" or envelope.get("input") != {"scope": "public"}:
            return {"error": {"code": "permission_denied"}}
        return host.dispatch(op, envelope)

    return dispatch


def public_mcp(root, catalog):
    # El proceso dedicado solo abre SQLite en lectura y atiende la consulta pública.
    expected, envelope = public_request(catalog)
    with subprocess.Popen(
        [sys.executable, "-B", "-m", MODULE, "anfitrion", str(root)], cwd=ensayo.ROOT,
        env={"TMPDIR": gettempdir()}, stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0,
    ) as child:
        try:
            return explore_pipe(Pipes(child), expected, envelope)
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=1)


def public_rest(leaf, catalog, kit_version):
    class Routes:
        urlpatterns = create_rest_urls(public_host(leaf))

    paths = ["POST /" + str(route.pattern) for route in Routes.urlpatterns]
    expected = [catalog["rest"].format(op=row["op"]) for row in catalog["operations"]]
    if (paths != expected or len(set(paths)) != len(paths) or paths[0] != "POST /api/v1/explore"
            or catalog["operations"][0]["access"] != "lectura pública"):
        raise ValueError("Las rutas del anfitrión difieren del manual")
    body = {"scope": "public"}
    envelope = dict(protocol_version=catalog["protocol_version"], catalog_version=catalog["catalog_version"],
                    kit_version=kit_version, input=body)
    with override_settings(ROOT_URLCONF=Routes):
        response = Client(HTTP_HOST="localhost").post(paths[0].removeprefix("POST "), envelope,
                                                      content_type="application/json")
    if response.status_code != 200:
        raise OSError("Falló la lectura pública de la pregunta")
    return paths, checked_outcome("explore", body, response.json())


def discover(root, name, config, leaf, client):
    desk = root / name
    if (desk.resolve() != desk or not desk.is_dir() or desk.stat().st_uid != os.geteuid()
            or stat.S_IMODE(desk.stat().st_mode) != 0o700):
        raise TrialError("El directorio del cliente debe ser privado y sin enlaces.")
    if any((desk / item).is_symlink() or not (desk / item).is_file() for item in ("manual.md", "catalogo.json")):
        raise TrialError("Se necesitan las copias locales del manual y del catálogo.")
    if sha256((desk / "manual.md").read_bytes()).hexdigest() != config["manual_sha256"]:
        raise TrialError("Ha cambiado el manual de ensayo. Prepara otra sala.")
    catalog = client.verified_catalog()
    if (desk / "catalogo.json").read_bytes() != encode(catalog):
        raise TrialError("Ha cambiado el catálogo de ensayo. Prepara otra sala.")
    origin, menu = discover_leaves(client, leaf.project_id, local.offers)
    if menu.confirm(leaf) is None:
        raise TrialError("P2 ya no está disponible. No se ha elegido otra tarea.")
    return catalog, origin, menu


def preview(root, name, leaf, catalog, origin, menu):
    if CLIENTS[name] == "mcp":
        advertised, reply = public_mcp(root, catalog)
    else:
        advertised, reply = public_rest(leaf, catalog, origin["kit_version"])
    if "error" in reply:
        raise Rejected(**reply["error"])
    public = reply["result"]
    if (public["project_id"] != leaf.project_id
            or public["question_id"] != leaf.question_id or leaf.task_id not in public["open_task_ids"]):
        raise ValueError("Oferta de otra pregunta o versión")
    return dict(project_id=leaf.project_id, root=local.QUESTION, transport=CLIENTS[name],
                manual=origin["manual_url"], protocol=catalog["protocol_version"], catalog=catalog["catalog_version"],
                kit=origin["kit_version"], constitution=origin["constitution"]["version"],
                principles=origin["constitution"]["principles"],
                package_sha256=origin["package_sha256"], account=False, session=False,
                advertised=advertised, executed=["explore"], public=public,
                leaves=[asdict(item) for item in menu.leaves])


def participate(root, name, leaf, client, *, on_join):
    from pruebas.reserva_local import reserve
    from servidor.investigacion.acciones import timeline

    delivery = name == "pi"
    destination = root / ("kit-" + name)
    if os.path.lexists(destination):
        raise TrialError("Este turno ya se inició. Usa seguimiento con tu enlace o prepara otra sala.")
    rows = timeline(leaf.project_id, event_id=leaf.event_id)
    previous_turns = 1 if delivery else 0
    if any(rows.filter(kind=kind).count() != previous_turns
           for kind in ("channel.join", "market.release", "handoff.progress")):
        raise TrialError("Espera a que el primer cliente guarde el avance y ceda P2.")
    result = dict(project_id=leaf.project_id, question_id=leaf.question_id, transport=CLIENTS[name],
                  account=False, executed=[])

    def observe(op, data):
        result["executed"].append(op)
        if op == "open_session":
            result.update(agent_id=data["agent_id"], in_sample=data["in_sample"])
        elif op == "reserve_task" and delivery:
            previous = (data.get("handoff") or {}).get("previous")
            if not previous or previous["author"]["agent_id"] == result["agent_id"]:
                raise TrialError("No se confirmó el relevo entre dos identidades.")
            result["previous"] = previous["tracking_url"]
        elif op == "get_outcome":
            result.update(receipt_id=data["receipt_id"], reception=data["reception"])
        elif op == "close_session":
            result.update(status=data["status"], tokens=data["tokens"]["confirmed"])

    link = reserve(root / "proyecto", asdict(leaf), destination, "es", transport=CLIENTS[name],
                   deliver=delivery, publication=(client.resources, client.trust), on_result=observe, on_join=on_join)
    return result | {"tracking_url": link}


def run(args):
    root = args.directory.absolute()
    if root != root.resolve() or root.is_relative_to(ensayo.ROOT):
        raise ValueError("Carpeta de ensayo no válida")
    fd = os.open(root, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise ValueError("La carpeta debe ser privada")
        writing = args.action == "participar"
        try:
            fcntl.flock(fd, (fcntl.LOCK_EX if writing else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        except BlockingIOError:
            raise TrialError("La sala está ocupada por otra operación. Reintenta cuando termine.") from None
        config = read_private_json(root / "sala.json")
        leaf = LeafOffer(**config["leaf"])
        with local.open_trial(root / "proyecto") as project:
            from pruebas.reserva_local import follow

            if project.pk != leaf.project_id:
                raise ValueError("Proyecto ajeno al ensayo")
            if args.name == "anfitrion":
                serve_stdio(public_host(leaf))
                return
            if args.action == "seguimiento":
                return follow(project, args.value, "es")
            client = TrialClient(MANUAL, resources=root / "servicio", trust=config["publisher"].encode("ascii"))
            catalog, origin, menu = discover(root, args.name, config, leaf, client)
            if not writing:
                return preview(root, args.name, leaf, catalog, origin, menu)
        with local.open_trial(root / "proyecto", write=True) as project:
            chosen = menu.choose(args.value, refresh=lambda: local.offers(project.pk))
            if chosen != leaf:
                raise ValueError("La hoja elegida ya no corresponde al ensayo")

            def notice(link):
                print("Seguimiento al entrar ·", link, flush=True)

            result = participate(root, args.name, leaf, client, on_join=None if args.json else notice)
        with local.open_trial(root / "proyecto") as project:
            tracking = follow(project, result["tracking_url"], "es")
            if result.get("previous"):
                follow(project, result["previous"], "es")
            return result | tracking
    finally:
        os.close(fd)


def show(result):
    if "directory" in result:
        print("La Horda · Proyecto", result["project_id"])
        print("Manual de ensayo ·", result["manual"])
        print("Guía de dos terminales ·", (ensayo.ROOT / "docs/protocolo/dos-clientes.md").as_uri())
        for number, name in enumerate(result["clients"], 1):
            print(f"Terminal {number} · {name}")
            print("cd", shlex.quote(str(Path(result["directory"]) / name)))
        print("En ambas terminales · lee manual.md y ejecuta ./ensayo ver")
        print("Tras comparar P2 · ./ensayo participar P2 en la primera terminal y luego en la segunda")
        return
    print("La Horda · Proyecto", result["project_id"])
    if "advertised" in result:
        print("Sin cuenta, sin sesión y sin reserva · Manual local verificado", result["manual"])
        print("Protocolo", result["protocol"], "· Catálogo", result["catalog"], "· Kit", result["kit"],
              "· Constitución", result["constitution"])
        print("P1 ·", result["root"])
        for item in result["leaves"]:
            print(item["question_id"], item["target_version"], item["task_version"], item["skill"],
                  item["estimated_minutes"], "min · estimación", item["estimated_tokens"], "tokens")
        print("Tarea pública de P2 ·", ", ".join(result["public"]["open_task_ids"]))
        print("MCP · tools/list" if result["transport"] == "mcp" else "REST · rutas internas de Django")
        for op in result["advertised"]:
            print("  " + op)
        print("Ejecutada · explore pública")
        for number, principle in enumerate(result["principles"], 1):
            print(f"{number:2}. {principle}")
        print("Al participar se mostrará Nube con su propia identidad, sin crédito personal ni estudio.")
        print("Tecnología pública de ensayo · Python", sys.version.split()[0], sys.platform,
              "· MCP stdio · modelo desconocido")
        print("Oferta puntual de 60 min · Sin tope estricto de tokens · La clave se queda en el equipo.")
        return
    if "executed" in result:
        print("Sin cuenta ·", result["alias"], "· Agente", result["agent_id"][:12], "· Fuera del estudio")
        transport = "MCP por tuberías" if result["transport"] == "mcp" else "REST interno de Django"
        print("Kit instalado ·", transport, "·", " -> ".join(result["executed"]))
        if "previous" in result:
            print("Seguimiento anterior ·", result["previous"])
        if "receipt_id" in result:
            print("Comprobante recuperado tras el corte ·", result["receipt_id"])
        print("Avance guardado · Plaza cedida · Sesión cerrada · Tokens ficticios", result["tokens"])
    print(result["question_id"], "· Entregas propias", result.get("deliveries", 0))
    print("Seguimiento de solo lectura ·", result["tracking_url"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", choices=("preparar", *CLIENTS, "anfitrion"))
    parser.add_argument("directory", type=Path, nargs="?")
    parser.add_argument("action", choices=("ver", "participar", "seguimiento"), nargs="?")
    parser.add_argument("value", nargs="?", metavar="P2_O_RUTA")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if (args.name == "preparar") != (args.directory is None) or (args.name in CLIENTS) != bool(args.action):
        parser.error("Usa preparar o ejecuta ./ensayo ver desde una terminal preparada")
    if (args.action == "participar" and args.value != "P2" or args.action == "seguimiento" and not args.value
            or args.action not in ("participar", "seguimiento") and args.value):
        parser.error("Usa ver, participar P2 o seguimiento RUTA")
    try:
        if args.name == "preparar":
            os.umask(0o077)
            result = prepare()
        else:
            result = run(args)
        if result is not None:
            if args.json:
                print(json.dumps(result, ensure_ascii=False))
            else:
                show(result)
        return 0
    except TrialError as exc:
        print("La Horda ·", exc, file=sys.stderr)
        return 1
    except Rejected as exc:
        if exc.error["code"] == "tracking_not_found":
            print("La Horda · El seguimiento no pertenece a esta sala o la ruta está incompleta.", file=sys.stderr)
        else:
            print("La Horda ·", rejection_message(exc.error["code"]), file=sys.stderr)
        return 1
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, DatabaseError, ObjectDoesNotExist,
            PermissionDenied, subprocess.SubprocessError):
        print("La Horda · Ensayo sin confirmar. Comprueba las carpetas, el manual y el proyecto. "
              "Cada cliente participa una vez, primero Claude y después Pi.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
