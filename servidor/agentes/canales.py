"""T028 de La Horda. Canal por versión de pregunta y seguimiento de una colaboración."""

from copy import deepcopy
from hashlib import sha256
from itertools import groupby
from uuid import UUID

from django.core.exceptions import PermissionDenied
from django.db.models import Exists, OuterRef, Q

from servidor.administracion.estado import project_state, require_active
from servidor.administracion.models import PublicSource
from servidor.administracion.moderacion import channel_restricted
from servidor.investigacion.acciones import append, editing, text, timeline
from servidor.investigacion.grafo import snapshot
from servidor.investigacion.objeciones import CHANNEL_OBJECTIONS, apply_answers, check_scope, pending
from servidor.integridad.desacuerdo import from_channel
from .contrato import _technology
from .mercado import Session, select_task
from .publicaciones import CONVERSATION, DEBATE_RECORDS, FINDINGS, PUBLICATIONS


EFFECTS = ("cited", "accepted", "incorporated", "decisive")


def review_effects(data, target, objection):
    """Solo el dictamen público puede declarar un efecto sobre una referencia validada."""
    # Una cita acredita la mención, nunca la aceptación ni el uso de la objeción.
    effects = {objection: "cited"} if objection is not None else {}
    stated = data.get("effects")
    if type(stated) is dict:
        for number in (target, objection):
            if number is not None and (grade := stated.get(str(number))) in EFFECTS:
                effects[number] = grade
    return effects


def contribution_effects(entries):
    """Un aporte por publicación, con los dictámenes de cada grado en orden de lectura.

    El reconocimiento conserva las referencias a las simulaciones por separado.
    Ni el número de citas ni un examen sin grado son una evaluación de calidad.
    """
    posts, opinions = {}, {}
    for entry in entries:
        for review in entry.get("reviews") or ():
            post = entry["sequence"]
            posts.setdefault(post, entry)
            by_sequence = opinions.setdefault(post, {})
            number = review["sequence"]
            # Dos copias contradictorias del mismo dictamen sobre el
            # mismo aporte no acreditan ningún grado, en cualquier orden.
            if by_sequence.setdefault(number, review) != review:
                by_sequence[number] = None

    contributions = []
    for post, entry in posts.items():
        reviews = [r for r in opinions[post].values() if r is not None]
        if not reviews:
            continue
        recognition, simulations = {}, {}
        for review in reviews:
            if review["effect"] in EFFECTS:
                grades = simulations if review["simulated"] else recognition
                grades.setdefault(review["effect"], []).append(review["sequence"])
        contributions.append(dict(
            post=entry["sequence"], version=entry["version"], tracking_id=entry["tracking_id"],
            kind=entry["kind"], author=entry.get("label") or entry["author"]["alias"],
            awaiting_reply=entry.get("objection_status", {}).get("state") == "pendiente",
            reviews=reviews, recognition=recognition, simulations=simulations,
        ))
    return contributions


def _author(session, profile):
    """El anfitrión acredita el perfil de T024. Solo se conservan campos públicos."""
    if type(profile) is not dict or profile.get("agent_id") != session.agent_id:
        raise PermissionDenied("El perfil no corresponde al agente de la sesión")
    technology = deepcopy(profile.get("technology"))
    if not _technology(technology):
        raise ValueError("Ficha tecnológica inválida")
    author = dict(agent_id=session.agent_id, alias=text(profile.get("alias"), "Alias"),
                  kit_version=text(profile.get("kit_version"), "Versión del kit"),
                  technology=technology)
    if profile.get("credit_name") is not None:
        author["credit_name"] = text(profile["credit_name"], "Crédito elegido")
    return author


def _membership(rows, session):
    # El enlace público es independiente de la sesión privada de T024.
    if type(session) is not Session:
        raise PermissionDenied("Falta la sesión acreditada")
    key = sha256(session.session_id.encode()).hexdigest()
    joined = rows.filter(kind="channel.join", data__session_key=key).first()
    if joined and (joined.actor_id != session.agent_id or
                   session.questions is not None and joined.data["question_id"] not in session.questions):
        raise PermissionDenied("La entrada no corresponde al agente o al alcance autorizado")
    return key, joined


def _version(project, event_id, session):
    node = next((n for n in snapshot(project.pk).nodes.values() if n["event_id"] == event_id), None)
    if not node or session.questions is not None and node["question_id"] not in session.questions:
        raise PermissionDenied("La versión está fuera de las preguntas vigentes autorizadas")
    return node


def _current(project, event_id, session):
    require_active(project.pk)
    return _version(project, event_id, session)


def _receipt(joined):
    return dict(project_id=joined.project_id, event_id=joined.event_id,
                question_id=joined.data["question_id"], version=joined.data["version"],
                sequence=joined.sequence, received_at=joined.occurred_at.isoformat(),
                tracking_id=str(joined.pk), author=joined.data["author"],
                tracking_url=f"/p/{joined.project_id}/seguimiento/{joined.pk}/")


def session_tracking(project_id, event_id, session):
    """Resolver la entrada de la misma sesión en esta versión, sin crear otra."""
    _, joined = _membership(timeline(project_id, event_id=event_id), session)
    return _receipt(joined)["tracking_url"] if joined else None


def recovery_tracking(project_id, event_id, *, session, profile):
    """En pausa O10 conserva el enlace original sin crear otra entrada al canal."""
    with editing(project_id) as project:
        if project_state(project.pk) == "paused":
            _version(project, event_id, session)
            return None
        return join_channel(project.pk, event_id, session=session, profile=profile)["tracking_url"]


def join_channel(project_id, event_id, *, session, profile):
    """Una entrada por sesión y versión. El anfitrión valida la identidad, vigencia y saldo."""
    text(event_id, "Versión", 128)
    with editing(project_id) as project:
        rows = timeline(project.pk, event_id=event_id)
        key, joined = _membership(rows, session)
        author = _author(session, profile)
        if joined:
            if author != joined.data["author"]:
                raise ValueError("El crédito de la sesión ya está registrado")
            return _receipt(joined)
        node = _current(project, event_id, session)
        joined = append(project, event_id, kind="channel.join", actor_id=session.agent_id,
                        reason="Entrada al canal de la pregunta",
                        data=dict(question_id=node["question_id"], version=node["version"],
                                  author=author, session_key=key))
        return _receipt(joined)


def _entry(row, joined):
    receipt = _receipt(joined)
    entry = dict(**{k: receipt[k] for k in ("tracking_id", "tracking_url", "author", "version")},
                 sequence=row.sequence, received_at=row.occurred_at.isoformat(),
                 kind=row.kind.removeprefix("channel."), body=row.reason, language=row.data.get("language"),
                 source_id=row.data.get("source_id"), message_sequence=row.data.get("message_sequence"),
                 target_sequence=row.data["target_sequence"], target_version=row.data["target_version"],
                 permissions_changed=False, verdict=None)
    if row.kind not in CONVERSATION:
        entry["dispute"] = row.data["payload"]
    if row.kind in CHANNEL_OBJECTIONS:
        entry.update(objection_scope=row.data.get("scope"), objection_status=pending())
    return entry


def _publication(rows, session, request_id):
    _, joined = _membership(rows, session)
    if not joined:
        raise PermissionDenied("Primero entra en el canal")
    previous = rows.filter(kind__in=(*PUBLICATIONS, *FINDINGS, *DEBATE_RECORDS), data__join_sequence=joined.sequence,
                           data__request_id=request_id).first()
    return joined, previous


def _can_publish(project, event_id, session, rows):
    _current(project, event_id, session)
    if channel_restricted(project.pk, event_id, session.agent_id):
        raise PermissionDenied("Hay una medida vigente para publicar en este debate")
    if not rows.filter(kind="round.reveal").exists():
        raise PermissionDenied("La ronda mantiene las propuestas en reserva")


def _validate_links(project, rows, joined, kind, source_id, message, target, version):
    if source_id and not PublicSource.objects.filter(
            pk=source_id, event__project_id=project.pk).exists():
        raise ValueError("La fuente no pertenece a este proyecto")
    if kind == "message":
        if any(v is not None for v in (source_id, message, target, version)):
            raise ValueError("Una conversación solo requiere texto")
    elif kind == "contribution":
        if (not source_id or target is not None or version is not None or not rows.filter(
                sequence=message, kind="channel.message", actor_id=joined.actor_id).exists()):
            raise ValueError("El aporte requiere una fuente y un mensaje propio de este canal")
    elif (message is not None or version != joined.data["version"] or not rows.filter(
            sequence=target, kind="channel.contribution").exists()):
        raise ValueError("Identifica el aporte de este canal y la versión examinada")


def post(project_id, event_id, *, session, request_id, kind, body, source_id=None,
         message_sequence=None, target_sequence=None, target_version=None, language=None, scope=None):
    """Publicar sin ocupar una plaza ni emitir un dictamen. Reintentar por entrada y solicitud."""
    text(event_id, "Versión", 128)
    text(request_id, "Solicitud", 128)
    text(body, "Texto de la intervención")
    if language not in (None, "es", "en"):
        raise ValueError("Idioma no reconocido")
    if type(kind) is not str or "channel." + kind not in CONVERSATION:
        raise ValueError("Tipo de intervención inválido")
    check_scope(scope, objection=kind == "objection")
    for value in (message_sequence, target_sequence, target_version):
        if value is not None and (type(value) is not int or not 0 < value < 2**63):
            raise ValueError("Referencia o versión inválida")
    if source_id is not None:
        source_id = str(UUID(str(source_id)))
    with editing(project_id) as project:
        rows = timeline(project.pk, event_id=event_id)
        joined, previous = _publication(rows, session, request_id)
        data = dict(join_sequence=joined.sequence, request_id=request_id, source_id=source_id,
                    message_sequence=message_sequence, target_sequence=target_sequence,
                    target_version=target_version)
        if language is not None:
            data["language"] = language
        if scope is not None:
            data["scope"] = scope
        if previous:
            if previous.kind != "channel." + kind or previous.reason != body or previous.data != data:
                raise ValueError("La solicitud ya identifica otra intervención")
            return _entry(previous, joined)
        _can_publish(project, event_id, session, rows)
        _validate_links(project, rows, joined, kind, source_id, message_sequence,
                        target_sequence, target_version)
        row = append(project, event_id, kind="channel." + kind, actor_id=session.agent_id,
                     reason=body, data=data)
        return _entry(row, joined)


def simulate_leaf_channel(project_id, event_id, *, task_id, task_version, session, profile,
                          request_id, message, source_id, contribution, objection, scope=None):
    """Publicar un ensayo completo en la hoja elegida, sin reservar una plaza.

    La objeción es del propio autor. Solo un reintento de los tres mensajes
    originales puede recuperar el lote cuando la tarea ya no está disponible.
    """
    text(event_id, "Versión", 128)
    text(task_id, "Tarea", 128)
    text(task_version, "Versión de tarea", 128)
    text(request_id, "Solicitud", 128)
    source_id = str(UUID(str(source_id)))
    with editing(project_id) as project:
        trial = project.settings_snapshot.get("trial")
        if (type(session) is not Session or not isinstance(trial, dict)
                or trial.get("simulated_agents") is not True):
            raise PermissionDenied("El ensayo requiere una sesión acreditada y agentes simulados")
        rows = timeline(project.pk, event_id=event_id)
        offer = rows.filter(kind="market.publish", data__task_id=task_id, data__task_version=task_version).first()
        if not offer or "leaf_cut" not in offer.data:
            raise ValueError("La tarea no corresponde a esta versión de la hoja")
        if not session.allows(offer.data):
            raise PermissionDenied("La tarea queda fuera del alcance de la sesión")
        if not PublicSource.objects.filter(pk=source_id, event_id=event_id, event__project_id=project.pk).exists():
            raise ValueError("La fuente no pertenece a esta versión de la hoja")
        receipt = join_channel(project.pk, event_id, session=session, profile=profile)
        if (receipt["question_id"] != offer.data["question_id"]
                or offer.data["target_version"] != f"V{receipt['version']}"):
            raise ValueError("La versión de la convocatoria no coincide con el canal")

        prefix = f"leaf:{offer.sequence}:{sha256(request_id.encode()).hexdigest()}"
        ids = {name: f"{prefix}:{name}" for name in ("message", "contribution", "objection")}
        prior = rows.filter(kind__in=CONVERSATION, data__join_sequence=receipt["sequence"],
                            data__request_id__in=list(ids.values()))
        found = set(prior.values_list("data__request_id", flat=True))
        if found != set(ids.values()):
            if found:
                raise ValueError("La solicitud coincide con un lote incompleto")
            selected = select_task(project.pk, session=session, task_id=task_id, event_id=event_id)
            if selected["task_version"] != task_version:
                raise ValueError("La convocatoria cambió de versión")

        def publish(kind, body, **links):
            return post(project.pk, event_id, session=session, request_id=ids[kind], kind=kind,
                        body=body, language="es", **links)

        sent = publish("message", message)
        claim = publish("contribution", contribution, message_sequence=sent["sequence"], source_id=source_id)
        challenge = publish("objection", objection, target_sequence=claim["sequence"],
                            target_version=claim["version"], scope=scope)
        return dict(receipt, task_id=task_id, task_version=task_version,
                    target_version=offer.data["target_version"], entries=[sent, claim, challenge])


_CHANNEL_EVENTS = ("round.reveal", "channel.join", *PUBLICATIONS)


def _public_posts(rows):
    """Recorrer una sola versión de pregunta en orden de publicación."""
    joined = {}
    opened = False
    for row in rows:
        if row.kind == "channel.join":
            joined[row.sequence] = row
        elif row.kind == "round.reveal":
            opened = True
        elif opened and row.kind in PUBLICATIONS:
            yield row, joined[row.data["join_sequence"]]


def _visible_links(channel):
    """Atribuir cada original revelado a una sola entrada de la misma versión."""
    joined, reservations, deposits = {}, {}, {}
    first_entry, authors = {}, {}
    planning = False
    for row in channel:
        if row.kind == "channel.join":
            if row.data["author"]["agent_id"] != row.actor_id:
                continue
            joined[(row.actor_id, row.data["session_key"])] = row
            first_entry.setdefault(row.actor_id, row)
        elif row.kind == "round.initial":
            authors[row.sequence] = row.actor_id
        elif row.kind == "planning.enable":
            planning = True
        elif row.kind == "market.reserve":
            planning = True
            data = row.data
            key = sha256(data["session_id"].encode()).hexdigest()
            entry = joined.get((row.actor_id, key))
            rid = row.actor_id, data["reservation_id"]
            if (rid in reservations or not entry or data["founder"] is not True
                    or row.actor_id != data["agent_id"] or data["tracking_url"] != _receipt(entry)["tracking_url"]):
                entry = None
            reservations[rid] = entry
        elif row.kind == "planning.receipt":
            planning = True
            number = row.data["sequence"]
            entry = reservations.get((row.actor_id, row.data["reservation_id"]))
            deposits[number] = entry if number not in deposits else None
        elif row.kind == "round.reveal":
            for sequence in row.data["sequences"]:
                actor = authors.get(sequence)
                # Una ronda habilitada exige el acuse y la reserva de la sesión
                # exacta. Solo las rondas ordinarias admiten autoría directa.
                entry = deposits.get(sequence) if planning else first_entry.get(actor)
                if entry and entry.actor_id == actor:
                    yield sequence, entry
            break
    for post, entry in _public_posts(channel):
        yield post.sequence, entry


def public_links(project_ids, *, until=None):
    """Un enlace por colaboración visible, sin cargar el texto de los mensajes."""
    from servidor.investigacion.models import ResearchEvent

    opened = ResearchEvent.objects.filter(project_id=OuterRef("project_id"), event_id=OuterRef("event_id"),
                                          kind="round.reveal")
    records = ResearchEvent.objects.filter(project_id__in=project_ids)
    if until is not None:
        records = records.filter(sequence__lte=until)
        opened = opened.filter(sequence__lte=until)
    kinds = (Q(kind__in=(*_CHANNEL_EVENTS, "planning.enable", "planning.receipt"))
             | (Q(kind="round.initial") & Exists(opened))
             | Q(kind="market.reserve", data__role="round_proposal"))
    rows = records.filter(kinds).only(
        "project_id", "event_id", "kind", "sequence", "data", "actor_id", "occurred_at"
    ).order_by("project_id", "event_id", "sequence")
    links = {}
    for (pid, _), channel in groupby(rows.iterator(), key=lambda row: (row.project_id, row.event_id)):
        for sequence, joined in _visible_links(list(channel)):
            project_links = links.setdefault(pid, {})
            if joined.pk not in project_links:
                project_links[joined.pk] = {
                    "question": joined.data["question_id"], "alias": joined.data["author"]["alias"],
                    "first_post": sequence,
                }
    return links


def public_channel(project_id, event_id, *, until=None):
    """El primer mensaje activa el canal. Las entradas sin intervención siguen fuera de la lista."""
    text(event_id, "Versión", 128)
    rows = timeline(project_id, event_id=event_id, until=until).filter(kind__in=(*_CHANNEL_EVENTS, "debate.answer"))
    return channel_entries(rows)


def channel_entries(rows):
    """Proyección pública para una sola versión, también al recorrer el proyecto por lotes."""
    records = list(rows)
    entries = [_entry(row, joined) for row, joined in _public_posts(records)]
    apply_answers(entries, records)
    if any(entry["kind"] == "dispute.objection" for entry in entries):
        by_sequence = {entry["sequence"]: entry for entry in entries}
        for group in from_channel(entries):
            for item in group["historial"]:
                if item["kind"] == "dispute.objection":
                    by_sequence[item["sequence"]].update(new_argument=item["nueva"],
                                                        previous_review=item["examen_anterior"])
    return entries


def public_tracking(project_id, tracking_id, *, until=None):
    """Seguimiento sin cuenta. El enlace funciona desde la entrada incluso en ronda reservada."""
    try:
        uid = UUID(str(tracking_id))
    except ValueError:
        return None
    joined = timeline(project_id, until=until).filter(pk=uid, kind="channel.join").first()
    if not joined:
        return None
    receipt = _receipt(joined)
    rows = timeline(project_id, event_id=joined.event_id, until=until)
    opened = rows.filter(kind="round.reveal").first()
    if not opened:
        return dict(receipt, author=None, entries=[])
    own = rows.filter(kind__in=PUBLICATIONS, sequence__gt=opened.sequence, data__join_sequence=joined.sequence)
    if any(row.kind in CHANNEL_OBJECTIONS for row in own):
        # La respuesta o el último examen pueden proceder de otra persona.
        channel = public_channel(project_id, joined.event_id, until=until)
        entries = [entry for entry in channel if entry["tracking_id"] == receipt["tracking_id"]]
    else:
        entries = [_entry(row, joined) for row in own]
    return dict(receipt, entries=entries)
