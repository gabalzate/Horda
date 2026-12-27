"""La Horda · Inicio de §17.2 con datos ficticios, sin puertos ni agentes reales."""

import argparse
from contextlib import contextmanager
from dataclasses import asdict
import fcntl
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from uuid import uuid4

from django.conf import settings
from django.core.exceptions import MultipleObjectsReturned, ObjectDoesNotExist, PermissionDenied
from django.db import DatabaseError, connection, connections, transaction
from django.urls import reverse

from kit.adaptadores.respuestas import checked_outcome, rejection_message
from kit.cliente import LeafChanged, LeafList, LeafOffer
from pruebas.portal_case import reconnect, setup
from servidor.agentes.contrato import Rejected, VERSIONS


QUESTION = "¿Qué sala ofrece más turnos de equipo esta semana?"
CONTEXT = "Salas A y B · Semana ficticia del 7 al 13 de enero de 2030"
APPLICATION_ID = int.from_bytes(b"LH09")


@transaction.atomic
def start_tree(*, admin, attempt):
    """Activar P1 y publicar las dos hojas del ensayo de salas en una sola transacción."""
    from servidor.administracion.proyectos import activate_trial, open_trial_debate
    from servidor.agentes import mercado
    from servidor.investigacion import estructura, grafo, rondas
    from servidor.investigacion.acciones import append, timeline

    project, (_, selected) = activate_trial(user=admin, attempt=attempt, question=QUESTION, context=CONTEXT)
    key, root = project.pk, project.root_id
    open_trial_debate(key, user=admin)
    turns = rondas.simulate_discussion(key, root, version=project.root.version)
    objection = timeline(key, event_id=root).get(sequence__in=turns, kind="round.comment",
                                                 data__action="refutar", data__target=selected)
    proposal = timeline(key, event_id=root).get(sequence=selected, kind="round.initial").data
    goals = (
        ("Identificar los turnos ofrecidos durante la semana.", "Citar el calendario fechado de cada sala."),
        ("Contar los equipos disponibles por sala.", "Contrastar cada equipo con el inventario de la semana."),
    )
    branches = [dict(branch, question_id=f"P{number}", scope=CONTEXT,
                     general_objective=branch["contribution"], specific_objectives=[goal],
                     closure_criteria=[criterion], assumptions=proposal["assumptions"])
                for number, (branch, (goal, criterion)) in enumerate(zip(proposal["branches"], goals, strict=True), 2)]
    actor = "Equipo de ensayo"
    decision = estructura.decide(
        key, root, actor_id=actor, selected=selected, scope=CONTEXT, children=branches,
        closure_criteria=["Comparar turnos disponibles para la misma semana."],
        reason="La comparación necesita el calendario y la cantidad de equipos de cada sala.",
        dissent=[objection.reason])
    children = decision.data["children"]
    for child in children:
        event, version = child["event_id"], child["version"]
        method, _ = rondas.simulate_proposals(key, event, version=version)
        rondas.simulate_reveal(key, event, version=version)
        estructura.decide(
            key, event, actor_id=actor, selected=method, scope=CONTEXT, dissent=[],
            closure_criteria=child["closure_criteria"],
            reason="Una semana acotada y un registro verificable por separado. Dividirlo no añade precisión.",
            assessment=dict(bounded=True, independent_check=True, little_gain=True))

    titles = ("Which room offers more equipment slots this week?",
              "What observations would help answer the question?",
              "What resources does each option require?")
    events = [root, *(child["event_id"] for child in children)]
    for event, title in zip(events, titles, strict=True):
        append(project, event, kind="trial.translation", actor_id=actor, reason="Pregunta ficticia en inglés",
               data=dict(original="es", language="en", text=title))
    graph = grafo.snapshot(key)
    estimates = (mercado.LeafWork("observación", 10, 1700), mercado.LeafWork("inventario", 15, 2400))
    work = {child["event_id"]: estimate for child, estimate in zip(children, estimates, strict=True)}
    mercado.publish_trial_tasks(key, user=admin, cut=graph.cut, work=work)
    return project


@transaction.atomic
def _populate():
    admin = SimpleNamespace(pk=1, is_authenticated=True, is_active=True, is_superuser=True)
    start_tree(admin=admin, attempt=uuid4())
    # La marca y los eventos se confirman juntos. Una base incompleta no se vuelve a sembrar.
    with connection.cursor() as cursor:
        cursor.execute(f"PRAGMA application_id = {APPLICATION_ID}")


def _connect(directory, initialize, write):
    if initialize:
        directory.mkdir(mode=0o700, exist_ok=True)
    database = directory / "history.db"
    fd = os.open(directory, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY)
    try:
        info = os.fstat(fd)
        if info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise ValueError("Directorio de ensayo no privado")
        # Coordinar solo el arranque. Una consola ociosa nunca bloquea a otro proceso.
        fcntl.flock(fd, fcntl.LOCK_EX if initialize else fcntl.LOCK_SH)
        # Abrir la enumeración tras obtener el bloqueo. En algunos sistemas el
        # descriptor abierto antes de esperar aún enumera la carpeta vacía.
        if not os.path.samestat(info, directory.lstat()):
            raise ValueError("Cambió el directorio de ensayo")
        if initialize and not any(directory.iterdir()):
            # Publicar solo un arranque completo. link falla si el destino ya existe.
            with TemporaryDirectory(dir=directory) as tmp:
                stage = Path(tmp)
                try:
                    setup(stage)
                    _populate()
                finally:
                    connection.close()
                source = stage / database.name
                source.chmod(0o600)
                os.link(source, database)
        info = database.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.geteuid()
                or info.st_mode & 0o077):
            raise ValueError("Base de ensayo no privada")
        reconnect(directory, read_only=not write)
        with connection.cursor() as cursor:
            cursor.execute("PRAGMA application_id")
            if cursor.fetchone() != (APPLICATION_ID,):
                raise ValueError("La base no pertenece al recorrido de La Horda")
    finally:
        os.close(fd)


@contextmanager
def open_trial(directory, *, initialize=False, write=False):
    """Un proceso Django por conexión. Solo el primer arranque prepara el esquema."""
    try:
        _connect(directory, initialize, write)
        from servidor.administracion.models import Project

        project = Project.objects.select_related("root").get(root__text=QUESTION, context=CONTEXT)
        yield project
    finally:
        if settings.configured:
            connections.close_all()


def _visitor():
    """El perfil de lectura de las salas se fija en el anfitrión."""
    from servidor.agentes.mercado import Session

    return Session("visitante", "lectura", frozenset({"observación", "inventario"}), 60, 5000)


def offers(project_id, *, until=None):
    from servidor.agentes.participacion import leaf_offers

    return leaf_offers(project_id, session=_visitor(), until=until)


def _public_cut(dates, listed):
    # Una convocatoria o una reserva no añade una fecha al selector del portal.
    return max(cut for cut in dates if cut <= listed)


@transaction.atomic
def available(project, language, *, until=None):
    """Leer la versión de pregunta, su evento y la oferta en el mismo corte."""
    from servidor.agentes.participacion import leaf_offers_at
    from servidor.investigacion import grafo, navegacion

    _, dates, live, _ = navegacion.public_cut(project, {})
    cut = live if until is None else until
    if type(cut) is not int or not 1 <= cut <= live:
        raise ValueError("Corte de ensayo desconocido")
    graph = grafo.snapshot_at_cut(project, cut)
    menu = LeafList(project.pk, leaf_offers_at(graph, session=_visitor(), recorded=until is not None))
    navegacion.translate_nodes(project.pk, graph.nodes, graph.cut, language)

    def question(code):
        node = graph.nodes[code]
        return dict(question_id=code, event_id=node["event_id"], version=node["version"],
                    text=node.get("translation", node["text"]))

    leaves = []
    for offer in menu.leaves:
        node = question(offer.question_id)
        if node["event_id"] != offer.event_id or offer.target_version != f"V{node['version']}":
            raise ValueError("La tarea no corresponde a la hoja vigente")
        leaves.append(node | asdict(offer))
    return dict(project_id=project.pk, cut=graph.cut, public_cut=_public_cut(dates, cut),
                root=question(graph.root), leaves=leaves, waiting=menu.status == "waiting")


def _check_leaf_reference(view, choice, version):
    """La lista y el enlace público tienen cortes distintos del mismo proyecto."""
    from servidor.administracion.models import Project
    from servidor.investigacion import grafo, navegacion
    from servidor.investigacion.acciones import timeline

    project = Project.objects.select_related("root").get(pk=choice.project_id)
    root, cut = view.get("root"), view.get("public_cut")
    if (not isinstance(root, dict) or project.root.project_id != project.pk or root.get("event_id") != project.root_id
            or root.get("question_id") != project.root.question_id
            or type(root.get("version")) is not int or root["version"] != project.root.version):
        raise Rejected("task_no_longer_open")
    _, dates, live, _ = navegacion.public_cut(project, {})
    listed = view.get("cut")
    if (type(cut) is not int or cut not in dates or type(listed) is not int or not cut <= listed <= live
            or cut != _public_cut(dates, listed)):
        raise Rejected("task_no_longer_open")
    graph = grafo.snapshot_at_cut(project, cut)
    node = graph.nodes.get(choice.question_id)
    if (not node or node["decision"] != "atomic" or node["event_id"] != choice.event_id
            or type(version) is not int or node["version"] != version
            or choice.target_version != f"V{node['version']}"):
        raise Rejected("task_version_changed")
    # El evento de la convocatoria debe apuntar a la versión de la hoja.
    # Una publicación intermedia aún no permite seleccionar parte del lote.
    tasks = timeline(project.pk, event_id=choice.event_id, until=listed).filter(
        kind="market.publish", event__project_id=project.pk, event__question_id=choice.question_id,
        event__version=version, data__task_id=choice.task_id, data__task_version=choice.task_version,
        data__event_id=choice.event_id, data__target_version=choice.target_version,
        data__question_id=choice.question_id, sequence__gt=choice.leaf_cut,
        data__leaf_cut=choice.leaf_cut, data__visible_from__lte=listed)
    if not tasks.exists():
        raise Rejected("task_no_longer_open")


@transaction.atomic
def select_leaf(view, code, *, task_version=None):
    """Cotejar la elección con el mercado actual, el árbol del enlace y O01, sin reservar."""
    from servidor.agentes.participacion import ConnectedTrial

    key = view["project_id"]
    menu = LeafList(key, view)
    try:
        choice = menu.choose(code, refresh=lambda: offers(key))
    except LeafChanged:
        raise Rejected("task_version_changed") from None
    if choice is None:
        raise Rejected("task_no_longer_open")
    leaf = next(row for row in view["leaves"] if row["question_id"] == code)
    if task_version is not None and task_version != choice.task_version:
        raise Rejected("task_version_changed")
    _check_leaf_reference(view, choice, leaf.get("version"))
    host = ConnectedTrial(key, choice.event_id)
    body = {"scope": "public"}
    reply = checked_outcome("explore", body, host.dispatch("explore", dict(VERSIONS, input=body)))
    if "error" in reply:
        raise Rejected(**reply["error"])
    result = reply["result"]
    if (result["project_id"] != key or result["question_id"] != code
            or choice.task_id not in result["open_task_ids"]):
        raise Rejected("task_no_longer_open")
    path = reverse("project", args=[key], query=dict(pregunta=code, corte=view["public_cut"]), fragment="ficha")
    return dict(asdict(choice), path=path, version=leaf["version"], text=leaf["text"])


@transaction.atomic
def _recovery_leaf(project, code):
    """Contrastar la convocatoria histórica incluso con la plaza ocupada o el proyecto en pausa."""
    from servidor.investigacion import grafo, navegacion
    from servidor.investigacion.acciones import timeline

    graph = grafo.snapshot(project.pk)
    node = graph.nodes.get(code)
    if node is None:
        raise Rejected("task_version_changed")
    publication = timeline(project.pk, event_id=node["event_id"], until=graph.cut).filter(
        kind="market.publish", data__question_id=code, data__leaf_cut__isnull=False).last()
    if not publication:
        raise Rejected("task_version_changed")
    choice = LeafOffer.from_row(project.pk, publication.data)
    if choice.event_id != node["event_id"]:
        raise Rejected("task_version_changed")
    public_cut, *_ = navegacion.public_cut(project, {})
    root = dict(event_id=project.root_id, question_id=project.root.question_id, version=project.root.version)
    _check_leaf_reference(dict(root=root, cut=graph.cut, public_cut=public_cut), choice, node["version"])
    return asdict(choice)


def _show(view, selected, english):
    root = view["root"]
    print("La Horda · " + ("Local trial" if english else "Ensayo local") + " · " + view["project_id"])
    print(f"{root['question_id']} v{root['version']} · {root['text']}")
    print("Available leaves · Skill and estimated effort" if english else
          "Hojas disponibles · Competencia y esfuerzo estimado")
    version_label = "Version ID" if english else "ID de versión"
    for leaf in view["leaves"]:
        print(f"  {leaf['question_id']} v{leaf['version']} · {leaf['task_version']} · {leaf['text']}")
        print(f"    {leaf['skill']} · {leaf['estimated_minutes']} min · {leaf['estimated_tokens']} tokens"
              f" · {version_label} {leaf['event_id']}")
    if view["waiting"]:
        print("  Waiting for work. Check again later." if english else
              "  En espera de trabajo. Vuelve a consultar más adelante.")
    if selected:
        print(("Selected" if english else "Selección") + f" · {selected['question_id']} · "
              f"{selected['target_version']} · {selected['task_version']} · {selected['path']}")


def _show_interruption(leaf, link, transport, *, english, as_json):
    code = leaf["question_id"]
    if as_json:
        print(json.dumps(dict(status="interrupted", question_id=code, tracking_url=link,
                              transport=transport, next_step="get_outcome")))
        return
    title = "Local trial" if english else "Ensayo local"
    print(f"La Horda · {title} · {code} · {transport}")
    if english:
        print("Kit verified. Progress saved. The client stopped before saving the receipt.")
        print("Keep both directories. With the same profile, check the receipt without resending.")
        print(f"Next step · --hoja {code} --recuperar KIT")
        print("Usage was not measured. Balance unknown.")
    else:
        print("Kit verificado. Avance guardado. El cliente se interrumpió antes de guardar el comprobante.")
        print("Conserva ambas carpetas. Usa el mismo perfil para consultar sin reenviar el aporte.")
        print(f"Paso pendiente · --hoja {code} --recuperar KIT")
        print("Consumo sin medir. Saldo desconocido.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, metavar="DIRECTORIO", help="carpeta privada del ensayo")
    parser.add_argument("--iniciar", action="store_true", help="crear el ensayo solo si la carpeta está vacía")
    parser.add_argument("--idioma", choices=("es", "en"), default="es")
    parser.add_argument("--corte", type=int, metavar="SECUENCIA",
                        help="reconstruir el listado en un corte anterior, solo en lectura")
    parser.add_argument("--version-tarea", metavar="VERSIÓN", help="exigir con --hoja la versión consultada")
    parser.add_argument("--hoja", metavar="PREGUNTA", help="elegir una hoja disponible, por defecto en lectura")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--reservar", type=Path, metavar="KIT",
                        help="instalar el kit de ensayo y reservar, guardar y ceder la hoja")
    action.add_argument("--recuperar", type=Path, metavar="KIT",
                        help="acreditar el perfil del kit y consultar un intento anterior sin reenviarlo")
    parser.add_argument("--entregar", action="store_true",
                        help="con --reservar, ensayar un aporte, corte y dos informes idénticos ficticios")
    parser.add_argument("--cortar-cliente", action="store_true",
                        help="con --entregar, interrumpir el cliente antes del informe de consumo y "
                             "dejar el comprobante para otra ejecución con --recuperar")
    parser.add_argument("--transporte", choices=("mcp", "rest"),
                        help="MCP por tuberías (predeterminado) o REST interno de Django")
    parser.add_argument("--seguimiento", metavar="RUTA", help="consultar el enlace público en esta base")
    parser.add_argument("--json", action="store_true", help="devolver el corte y las versiones en JSON")
    args = parser.parse_args()
    if args.corte is not None and (args.iniciar or args.hoja is not None or args.seguimiento is not None):
        parser.error("--corte solo permite consultar la lista de un ensayo existente")
    if args.version_tarea is not None and (not args.hoja or args.recuperar is not None):
        parser.error("--version-tarea requiere elegir una hoja disponible")
    if args.reservar is not None and not args.hoja:
        parser.error("--reservar requiere elegir una hoja con --hoja")
    if args.recuperar is not None and (not args.hoja or args.iniciar):
        parser.error("--recuperar requiere --hoja y una base existente sin --iniciar")
    participant = args.reservar is not None or args.recuperar is not None
    if args.transporte and not participant:
        parser.error("--transporte requiere --reservar o --recuperar")
    if args.entregar and args.reservar is None:
        parser.error("--entregar requiere --reservar")
    if args.cortar_cliente and not args.entregar:
        parser.error("--cortar-cliente requiere --entregar")
    transport = args.transporte or "mcp"
    transport_name = "mcp-stdio" if transport == "mcp" else "rest-django"
    if args.seguimiento is not None and (args.hoja is not None or args.iniciar):
        parser.error("--seguimiento solo admite una consulta de lectura")
    english = args.idioma == "en"
    tracking = None

    def show_tracking(link):
        label = "Read-only tracking" if english else "Seguimiento de solo lectura"
        print(f"{label} · {link}", flush=True)

    try:
        with open_trial(args.directory, initialize=args.iniciar, write=participant) as project:
            if args.seguimiento is not None:
                from pruebas.reserva_local import follow
                tracking = follow(project, args.seguimiento, args.idioma)
            elif args.recuperar is not None:
                from pruebas.reserva_local import recover
                result = recover(args.directory, _recovery_leaf(project, args.hoja), args.recuperar,
                                 args.idioma, transport=transport)
            else:
                view = available(project, args.idioma, until=args.corte)
                selected = (select_leaf(view, args.hoja, task_version=args.version_tarea)
                            if args.hoja is not None else None)
                if args.reservar is not None:
                    from pruebas.reserva_local import reserve
                    link = reserve(args.directory, selected, args.reservar, args.idioma,
                                   transport=transport, deliver=args.entregar,
                                   stop_after_delivery=args.cortar_cliente,
                                   on_join=None if args.json else show_tracking)
        if args.cortar_cliente:
            _show_interruption(selected, link, transport_name, english=english, as_json=args.json)
            return 0
        if args.reservar is not None:
            # La ruta debe seguir resolviendo sin anfitrión, sesión ni conexión de escritura.
            from pruebas.reserva_local import follow
            with open_trial(args.directory) as project:
                tracking = follow(project, link, args.idioma)
            tracking.update(status="closed", reservation="released",
                            transport=transport_name,
                            task_id=selected["task_id"], task_version=selected["task_version"],
                            target_version=selected["target_version"])
            if args.entregar:
                if tracking.get("deliveries") != 1:
                    raise ValueError("Se esperaba una entrega propia en el seguimiento")
                tracking.update(reception="recorded")
    except Rejected as exc:
        print("La Horda ·", rejection_message(exc.error["code"], args.idioma), file=sys.stderr)
        return 2
    except FileNotFoundError:
        print("La Horda · " + ("Trial not found. Use --iniciar in an empty private directory." if english else
                               "Falta el ensayo. Usa --iniciar en una carpeta privada vacía."), file=sys.stderr)
        return 1
    except (OSError, DatabaseError, ValueError, ObjectDoesNotExist, MultipleObjectsReturned,
            PermissionDenied, subprocess.SubprocessError, RuntimeError):
        if participant:
            message = ("Trial not confirmed. Check the kit and trial directories." if english else
                       "Ensayo sin confirmar. Revisa las carpetas del kit y del ensayo.")
            if args.entregar or args.recuperar is not None:
                message += (" If a delivery was sent, use --recuperar before resubmitting." if english else
                            " Si se envió un aporte, consulta el comprobante con --recuperar antes de reenviar.")
            print("La Horda ·", transport_name, "·", message, file=sys.stderr)
            return 1
        if args.corte is not None:
            print("La Horda · " + ("Check the trial directory and event sequence." if english else
                                   "Revisa la carpeta de ensayo y el número de corte."), file=sys.stderr)
            return 1
        print("La Horda · " + ("Check the private trial directory and database." if english else
                               "Revisa la carpeta privada y la base del ensayo."), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("La Horda · " + ("Interrupted" if english else "Interrumpido"), file=sys.stderr)
        return 130
    if args.recuperar is not None:
        pending = result["reception"] == "pending"
        if args.json:
            print(json.dumps(result, ensure_ascii=False))
        elif pending:
            print("La Horda · " + ("Receipt pending. Original retained without resending." if english else
                                   "Recepción pendiente. Se conserva el original sin reenviarlo."))
            print("Check again later with --recuperar." if english else
                  "Vuelve a consultar más adelante con --recuperar.")
        else:
            print("La Horda · " + ("Receipt" if english else "Comprobante"),
                  result["receipt_id"], "·", result["received_at"])
            print("Profile verified again. Receipt acknowledged without resending." if english else
                  "Perfil acreditado de nuevo. Acuse confirmado sin reenviar el aporte.")
            print("This check does not measure usage or determine the balance." if english else
                  "Esta consulta no mide el consumo ni determina el saldo.")
            print("For the review, use --seguimiento with this local path." if english else
                  "Para consultar la revisión del aporte, usa --seguimiento con esta ruta local.")
            print(result["tracking_url"])
        return 3 if pending else 0
    if tracking is not None:
        if args.json:
            print(json.dumps(tracking, ensure_ascii=False))
        else:
            print(f"La Horda · {tracking['question_id']} v{tracking['version']}")
            if args.reservar is not None:
                label = "MCP" if transport == "mcp" else ("REST · Django test client" if english
                                                         else "REST · Cliente interno de Django")
                print(label + (" · Progress saved. Slot released. Session closed." if english else
                               " · Avance guardado. Plaza cedida. Sesión cerrada."))
            if args.entregar:
                print("Receipt recovered after disconnect. Usage confirmed." if english else
                      "Comprobante recuperado tras el corte. Consumo confirmado.")
            if tracking["alias"]:
                print("Alias · " + tracking["alias"])
            if "deliveries" in tracking:
                print(("Deliveries received" if english else "Entregas recibidas") + f" · {tracking['deliveries']}")
                print(("Channel posts" if english else "Publicaciones del canal") + f" · {tracking['publications']}")
            else:
                print(("Public contributions" if english else "Aportes públicos") + f" · {tracking['publications']}")
            if args.reservar is None:
                show_tracking(tracking["tracking_url"])
    elif args.json:
        print(json.dumps(dict(view, selected=selected), ensure_ascii=False))
    else:
        if args.corte is not None:
            print(("Historical list at cut" if english else "Lista histórica al corte"), view["cut"])
        _show(view, selected, english)
        print("Connection closed. No reservation." if english else "Conexión cerrada. Sin reserva.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
