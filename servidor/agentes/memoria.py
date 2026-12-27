"""T030. Novedades de una tarea en una sesión acreditada por el anfitrión.

El kit conserva el último punto procesado. Solo context se destina a lectura
por el modelo. Las marcas de continuidad y los saldos son de control local.
La consulta no reserva trabajo, no cambia el dictamen y no activa al agente.
"""

from collections import defaultdict, deque
from dataclasses import dataclass
from graphlib import TopologicalSorter
from hashlib import sha256
import json
import re

from django.core.exceptions import PermissionDenied
from django.db.models import Q

from servidor.administracion.estado import project_state
from servidor.administracion.fuentes import CLARIFICATION_LABELS, NOTICE, STATES
from servidor.administracion.models import PublicSource, SourceReview
from servidor.investigacion.acciones import text, timeline
from servidor.investigacion.asignacion_aportes import source_versions
from servidor.investigacion.ayuda import requests, response_document, work_context
from servidor.investigacion.estructura import open_leaves
from servidor.investigacion.grafo import snapshot
from servidor.investigacion.objeciones import OPEN_STATES
from .canales import public_channel
from .contrato import Rejected
from .mercado import Session, _incompatible_roles, _role_conflict, _slots, _state


def _json(value):
    # Un registro por línea incluso en lectores que reconocen separadores Unicode.
    line = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return line.replace("\u0085", "\\u0085").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


def _digest(value):
    return sha256(_json(value).encode()).hexdigest()


@dataclass(frozen=True)
class Checkpoint:
    owner: str
    task_version: str
    cut: int
    # Pregunta, huella del resumen, número de registros completos y posición en el texto.
    progress: tuple[tuple[str, str, int, int], ...]
    # Huellas de los registros completos por pregunta, en el orden guardado por el kit.
    completed: tuple[tuple[str, tuple[str, ...]], ...] = ()

    def to_json(self):
        """Guardar la continuidad local entre procesos sin incluir el texto de las fuentes."""
        return _json(dict(owner=self.owner, task_version=self.task_version, cut=self.cut,
                          progress=self.progress, completed=self.completed))

    @classmethod
    def from_json(cls, data):
        """Recuperar el punto tras reiniciar. Los límites se vuelven a comprobar en session_brief."""
        def invalid():
            return ValueError("Punto de lectura ajeno o inválido")

        def unique(pairs):
            fields = dict(pairs)
            if len(fields) != len(pairs):
                raise invalid()
            return fields

        if type(data) is not str:
            raise invalid()
        try:
            raw = json.loads(data, object_pairs_hook=unique)
        except (ValueError, RecursionError):
            raise invalid() from None
        if type(raw) is not dict or raw.keys() != {"owner", "task_version", "cut", "progress", "completed"}:
            raise invalid()
        return cls._validated(raw, list)

    @classmethod
    def _validated(cls, raw, container):
        """El punto en memoria y el guardado deben respetar las mismas restricciones."""
        def fingerprint(value):
            return type(value) is str and re.fullmatch(r"[0-9a-f]{64}", value) is not None

        def invalid():
            return ValueError("Punto de lectura ajeno o inválido")

        def position_error():
            return invalid() if container is list else ValueError("Posición de lectura inválida")

        if (not fingerprint(raw["owner"]) or type(raw["task_version"]) is not str
                or not raw["task_version"].strip() or len(raw["task_version"]) > 128
                or type(raw["cut"]) is not int or raw["cut"] < 0 or type(raw["progress"]) is not container
                or type(raw["completed"]) is not container):
            raise invalid()
        progress = []
        for row in raw["progress"]:
            if (type(row) is not container or len(row) != 4 or type(row[0]) is not str or not row[0]
                    or not fingerprint(row[1])
                    or any(type(v) is not int or v < 0 for v in row[2:])):
                raise position_error()
            progress.append(tuple(row))
        completed = []
        for row in raw["completed"]:
            if (type(row) is not container or len(row) != 2 or type(row[0]) is not str
                    or type(row[1]) is not container or any(not fingerprint(d) for d in row[1])):
                raise position_error()
            completed.append((row[0], tuple(row[1])))
        counts = {q: count for q, _, count, _ in progress}
        if (len(counts) != len(progress)
                or completed and (len(completed) != len(counts)
                                  or {q: len(ds) for q, ds in completed} != counts)):
            raise position_error()
        return cls(raw["owner"], raw["task_version"], raw["cut"], tuple(progress), tuple(completed))


def _scope(graph, start, questions=None):
    links = {}
    queue = [start]
    while queue:
        qid = queue.pop()
        if qid in links:
            continue
        related = set(graph.requirements[qid]) | set(graph.children[qid])
        if questions is not None:
            related.intersection_update(questions)
        links[qid] = sorted(related)
        queue.extend(reversed(links[qid]))
    return links


def _ordinary(task):
    # §13.2 asigna una plaza a cada réplica. Varias plazas por sí solas no
    # demuestran independencia. Como en T029, solo identificamos inequívocamente
    # como ordinaria la comprobación de una plaza. Los demás roles siguen §16.4.
    return task["role"] == "check" and task["slots"] == 1


def _protected_questions(graph, tasks, reservations, agent_id, instant):
    """El mismo agente puede tener otra sesión con acceso a una síntesis relacionada."""
    protected = set()
    for row in reservations.values():
        if row["agent_id"] != agent_id or row["released"] or instant >= row["expires_at"]:
            continue
        task = tasks[row["task_id"]]
        qid = task["question_id"]
        if (not _ordinary(task) and row["task_version"] == task["task_version"]
                and graph.nodes.get(qid, {}).get("event_id") == row["event_id"]):
            protected.update(_scope(graph, qid))
    if protected:
        # Una síntesis puede citar el resultado incluso si la sesión solo
        # ve el destino. Calcular el cierre antes de aplicar sus permisos.
        upstream = {q: set(graph.requirements[q]) | set(graph.children[q]) for q in graph.nodes}
        for q in TopologicalSorter(upstream).static_order():
            if not protected.isdisjoint(upstream[q]):
                protected.add(q)
    return protected


def _sources(events, external):
    """El seguimiento editorial tiene su propia revisión, fuera de ResearchEvent."""
    rows = PublicSource.objects.filter(event_id__in=events).order_by("pk")
    sources = {str(row.pk): row for row in rows}
    extra = PublicSource.objects.filter(pk__in=external).order_by("pk")
    sources.update((str(row.pk), row) for row in extra)
    return sources, _source_reviews(sources)


def _source_reviews(sources):
    # Los avisos durante una intervención humana no cambian la disponibilidad de la fuente.
    reviews = SourceReview.objects.filter(source_id__in=sources).exclude(status=NOTICE).order_by("revision")
    latest, requested = {}, {}
    for review in reviews:
        uid = str(review.source_id)
        if review.status == STATES["unavailable"]:
            requested[uid] = review.pk
        latest[uid] = (review.revision, review.status, requested.get(uid))
    return latest


def _readable_events(graph, session, protected, *, exclude=()):
    """Las citas requieren versión vigente, debate abierto y permiso de lectura."""
    allowed = [node["event_id"] for q, node in graph.nodes.items()
               if q not in exclude and q not in protected
               and (session.questions is None or q in session.questions)]
    return timeline(graph.project_id, until=graph.cut).filter(
        event_id__in=allowed, kind="round.reveal").values("event_id")


def source_revisions(ids, *, available_only=False):
    """Última revisión editorial por fuente, sin los avisos de ayuda."""
    return _revisions(ids, _source_reviews(ids), available_only)


def _revisions(ids, reviews, available_only):
    return {uid: reviews[uid][0] if uid in reviews else 0 for uid in ids
            if not available_only or uid not in reviews or reviews[uid][1] != STATES["unavailable"]}


def handoff_sources(graph, session, protected, ids, *, event_id, ordinary):
    """Revisiones editoriales y cortes de aclaración de las fuentes legibles."""
    if not ids:
        return {}, {}
    # En ronda reservada o réplica solo se trasladan insumos de la propia versión.
    events = _readable_events(graph, session, protected) if ordinary else [event_id]
    linked = PublicSource.objects.filter(event_id__in=events, pk__in=ids)
    sources = {str(row.pk): row for row in linked.only("pk", "event_id", "citation")}
    reviews = _source_reviews(sources)
    available = _revisions(sources, reviews, available_only=True)
    # Una revisión nueva no responde por sí sola a la petición de documento.
    documents, clarified = _corrections(graph, sources, reviews)
    for uid, links in documents.items():
        if not links:
            available.pop(uid, None)
    return available, {uid: notice["sequence"] for uid, notice in clarified.items() if uid in available}


def _corrections(graph, sources, reviews):
    """Un enlace por respuesta vigente. Una lista vacía retira el enlace anterior."""
    changes, clarified = {}, {}
    rows = timeline(graph.project_id, until=graph.cut)
    asked = {uid: request for uid, (_, _, request) in reviews.items() if request}
    if asked:
        records = rows.filter(data__source_id__in=asked)
        linked = set(records.filter(kind="help.response").values_list("data__source_id", flat=True))
        for uid, source in source_versions(records).items():
            if uid in linked:
                continue
            changes[uid] = []
            if latest := source.corrections.get(asked[uid]):
                clarified[uid] = dict(sequence=latest.sequence, status=CLARIFICATION_LABELS["pending"])
                changes[uid].append(dict(clarified[uid], text=latest.data["document"]))

    documents, notices = _help_sources(graph, sources)
    changes.update(documents)
    clarified.update(notices)
    return changes, clarified


def _help_sources(graph, sources):
    """Enlaces vigentes y última aclaración pública, aunque no cambie el enlace."""
    changes, clarified = {}, {}
    rows = timeline(graph.project_id, until=graph.cut)
    # Solo la proyección de ayuda comprueba que la aclaración responde a esa
    # petición. El enlace público no autoriza a utilizar el resultado en otra rama.
    if not rows.filter(kind="help.review", data__source_id__in=sources).exists():
        return changes, clarified
    for request_id, case in requests(graph.project_id, until=graph.cut).items():
        if case["request"].data.get("public") is not True:
            continue
        for seq, answer in case["responses"].items():
            uid = answer.data.get("source_id")
            if uid not in sources or sources[uid].event_id != answer.event_id:
                continue
            update = case["clarifications"].get(seq)
            accepted = case["accepted"]
            closed = accepted and accepted.data["response_sequence"] != seq
            if update and (uid not in clarified or update.sequence > clarified[uid]["sequence"]):
                status = "closed" if closed else "validated" if accepted else "pending"
                clarified[uid] = dict(sequence=update.sequence, status=CLARIFICATION_LABELS[status])
            review = case["reviews"].get(seq)
            waiting = review and review.data.get("pending_fields") == ["document"]
            if not waiting and not case["documents"].get(seq):
                continue
            changes.setdefault(uid, [])
            if waiting or closed:
                continue
            link = response_document(case, answer, sources[uid])
            if link:
                changes[uid].append(dict(request_id=request_id, response_sequence=seq,
                                         sequence=case["clarifications"][seq].sequence,
                                         status=CLARIFICATION_LABELS["validated" if accepted else "pending"],
                                         text=link))
    return changes, clarified


def _documents(graph, sources, reviews):
    corrections, clarified = _corrections(graph, sources, reviews)
    usable, items = set(), {}
    for uid, source in sources.items():
        revision, status, _ = reviews.get(uid, (0, "Recibida", None))
        versions = corrections.get(uid)
        if versions:
            # Solo la memoria necesita el pasaje. El relevo filtra referencias.
            versions = [dict(item, text=item["text"] + "\n" + source.passage) for item in versions]
        elif versions is None and status != STATES["unavailable"]:
            # Una corrección de vigencia también invalida la copia en caché.
            # El contenido del formulario queda reservado a la revisión asignada.
            notice = clarified.get(uid, {"status": status})
            versions = [dict(notice, text=source.citation + "\n" + source.passage)]
        if not versions:
            items[uid] = [dict(kind="source_unavailable", revision=revision)]
            continue
        usable.add(uid)
        items[uid] = [dict(kind="source", source_id=uid, revision=revision,
                           source_event=source.event_id, **version) for version in versions]
    return usable, items


def _sections(graph, links, session, ready, protected, help_links):
    """Componer bajo demanda desde las proyecciones públicas, sin copiar conversaciones."""
    events = {graph.nodes[q]["event_id"]: q for q in links}
    rows = timeline(graph.project_id, until=graph.cut).filter(event_id__in=events)
    opened = set(rows.filter(kind="round.reveal").values_list("event_id", flat=True))
    results = {r.event_id: (r.sequence, r.data["state"]) for r in rows.filter(kind="trial.result")}
    channels = {
        events[e]: [r for r in public_channel(graph.project_id, e, until=graph.cut)
                    if "objection_status" not in r or r["objection_status"]["state"] in OPEN_STATES]
        for e in opened
    }
    referenced = {r["source_id"] for records in channels.values() for r in records if r["source_id"]}
    # Una cita explícita de otra rama incorpora esa fuente, no todo su debate.
    external_events = _readable_events(graph, session, protected, exclude=links)
    linked = PublicSource.objects.filter(pk__in=referenced, event_id__in=external_events)
    external = {str(uid) for uid in linked.values_list("pk", flat=True)}
    sources, reviews = _sources(opened, external)
    usable, items = _documents(graph, sources, reviews)
    groups = {}
    awaiting_help = set()

    for event_id, qid in events.items():
        node = graph.nodes[qid]
        header = dict(kind="question", event_id=event_id, dependencies=links[qid],
                      ready=ready[qid]["ready"])
        missing = [q for q in ready[qid]["missing"] if q in links[qid]]
        if missing:
            header["missing"] = missing
        if event_id not in opened:
            groups[qid] = [dict(header, phase="independent_round")]
            continue
        header["text"] = node["text"]
        if event_id in results:
            header["sequence"], header["state"] = results[event_id]
        posts = channels[qid]
        visible = {row["sequence"] for row in posts if row["kind"] == "contribution"
                   and row["source_id"] in usable}
        objections, arguments, contributions = [], [], []
        cited = set()
        for row in posts:
            if row["kind"] == "message":
                continue
            if row["kind"] == "objection" and row["target_sequence"] not in visible:
                continue
            item = dict(kind=row["kind"], sequence=row["sequence"], text=row["body"])
            if "objection_status" in row:
                status = row["objection_status"]
                item["state"] = status["state"]
                item["tracking_id"] = row["tracking_id"]
                if status["sequence"] is not None:
                    item["answer_sequence"] = status["sequence"]
                if row["objection_scope"]:
                    item["scope"] = row["objection_scope"]
                link = help_links.get(event_id, {}).get(row["sequence"])
                if link and link["help_requests"]:
                    item["help_requests"] = link["help_requests"]
            if "dispute" in row:
                # Los identificadores del argumento son referencias declaradas.
                # No autorizan cargar archivos. El texto largo se pagina como los demás.
                item.update(text=_json(dict(reason=row["body"], payload=row["dispute"])),
                            target_sequence=row["target_sequence"], target_version=row["target_version"])
                arguments.append(item)
                continue
            if row["source_id"]:
                cited.add(row["source_id"])
                if row["source_id"] not in usable:
                    continue
                item["source_id"] = row["source_id"]
            if row["kind"] == "objection":
                objections.append(dict(item, target_sequence=row["target_sequence"],
                                       target_version=row["target_version"]))
            else:
                contributions.append(item)
        # Las objeciones preceden al detalle de las fuentes y los aportes.
        documents = [item for uid, versions in items.items()
                     if sources[uid].event_id == event_id or uid in cited for item in versions]
        if any(item.get("help_requests") for item in (*objections, *arguments)):
            awaiting_help.add(qid)
        groups[qid] = [header, *objections, *arguments, *documents, *contributions]
    # Una pregunta puede seguir bloqueada por el mismo requisito aunque ahora
    # haya una solicitud. Solo la objeción visible identifica la solicitud.
    for records in groups.values():
        header = records[0]
        if not awaiting_help.isdisjoint(header.get("missing", ())):
            header["help_pending"] = True
    return groups, opened, external, (tuple(sources), reviews)


def _fragment(record, offset, remaining):
    """Una línea JSON completa. Una cita extensa se puede continuar sin truncarla."""
    body = record.get("text", "")

    def line(end):
        if not offset and end == len(body):
            return _json(record) + "\n"
        return _json(dict(record, text=body[offset:end], offset=offset, more=end < len(body))) + "\n"

    complete = line(len(body))
    if len(complete.encode()) <= remaining:
        return complete, 0
    low, high = offset, len(body)
    while high - low > 1:
        middle = (low + high) // 2
        if len(line(middle).encode()) <= remaining:
            low = middle
        else:
            high = middle
    return (line(low), low) if low > offset else ("", offset)


def _unread(records, version, completed):
    """Retener solo registros completos todavía visibles, aunque cambie su posición."""
    positions = defaultdict(deque)
    for idx, digest in enumerate(completed):
        positions[digest].append(idx)
    kept, unread = [], []
    for record in records:
        digest = _digest((version, record))
        # Dos retiradas pueden producir avisos sin identificador e idénticos.
        if matches := positions.get(digest):
            kept.append(matches.popleft())
        else:
            unread.append((digest, record))
    return sorted(kept), unread


def _read(graph, links, groups, known, budget, completed):
    fingerprints = {}
    for qid in TopologicalSorter(links).static_order():
        fingerprints[qid] = _digest((groups[qid], [fingerprints[k] for k in links[qid]]))
    chunks, changed, pending, progress = [], [], [], []
    retained, saved = {}, []
    for qid, records in groups.items():
        version = graph.nodes[qid]["version"]
        fingerprint = fingerprints[qid]
        old, index, offset = known.get(qid, ("", 0, 0))
        prior = completed.get(qid, ())
        if fingerprint != old:
            changed.append(qid)
            offset = 0
        elif qid not in completed:
            # Los puntos anteriores a la lectura por registro solo conocen el prefijo.
            prior = tuple(_digest((version, row)) for row in records[:index])
        kept, unread = _unread(records, version, prior)
        if fingerprint == old:
            length = len(unread[0][1].get("text", "")) if unread else 0
            if len(kept) != index or (offset and offset >= length):
                raise ValueError("Posición de lectura inválida")
        if fingerprint != old and kept:
            retained[qid] = kept
        done = [prior[i] for i in kept]
        for digest, record in unread:
            item = dict(record, question_id=qid, version=version)
            piece, offset = _fragment(item, offset, budget)
            if not piece:
                break
            chunks.append(piece)
            budget -= len(piece.encode())
            if offset:
                break
            done.append(digest)
        if len(done) < len(records):
            pending.append(qid)
        progress.append((qid, fingerprint, len(done), offset))
        saved.append((qid, tuple(done)))
    return "".join(chunks), changed, pending, tuple(progress), tuple(saved), retained


def _input_notices(graph, links, questions, known, since):
    notices = []
    # El grafo ya contiene los cambios publicados en este corte. Una
    # fusión posterior puede tener un origen distinto del primer aviso.
    revisions = {row.sequence: row for row in graph.changes if row.kind in ("tree.revision", "tree.merge")}
    for (consumer, prerequisite), change in graph.invalidated.items():
        if prerequisite not in links.get(consumer, ()):
            continue
        # Una fusión puede traer una versión de una rama ajena al alcance.
        if questions is not None and change.origin not in questions:
            continue
        if consumer in known and prerequisite in known and change.changed <= since:
            continue
        revision = revisions[change.changed]
        if questions is not None and revision.question_id not in questions:
            continue
        notices.append(dict(question_id=consumer, prerequisite=prerequisite, since=change.since,
                            previous_event=change.previous_event, event_id=graph.nodes[prerequisite]["event_id"],
                            reason=revision.reason))
    return sorted(notices, key=lambda row: (row["since"], row["question_id"], row["prerequisite"]))


def session_brief(project_id, *, session, task_id, task_version, research_margin, handoff_margin,
                  shared_tokens=None, previous=None, now=None, event_id=None):
    """El anfitrión suministra el saldo disponible y los márgenes para esta consulta.

    En el ensayo se estima un token por byte UTF-8 de contexto. El adaptador sigue
    obligado a comprobar el tope real antes de invocar un modelo (T022 y T025).
    El kit descarta las secciones removed. En cada sección changed conserva solo
    los registros completos indicados por retained (índices desde cero en el orden
    guardado por el kit antes de la actualización). Descarta el fragmento
    incompleto de esa sección. Luego añade los fragmentos nuevos y guarda
    el resumen junto con el checkpoint, incluso si el saldo fue cero.
    Si se interrumpe el guardado, reintenta desde el último registro
    completo. Consultar el resumen no adelanta por sí solo el corte local.

    since indica el corte anterior. En lecturas incrementales, added marca la entrada de
    preguntas en el alcance aunque aún no quepan en context. Consultar pending
    hasta completar la lectura. Al iniciar o cambiar de versión, changed indica
    las secciones que se leen desde cero y added queda vacío.
    El punto pertenece al agente, proyecto y tarea. Cada nueva sesión determina
    otra vez qué preguntas puede leer y qué márgenes necesita.

    invalidated indica los requisitos sustituidos dentro del alcance de lectura.
    Una nueva revisión actualiza el aviso y conserva el primer corte afectado.
    Una réplica protegida no recibe estos datos.
    """
    if type(session) is not Session:
        raise PermissionDenied("Se requiere una sesión acreditada")
    text(task_id, "Tarea", 128)
    text(task_version, "Versión de tarea", 128)
    if (any(type(n) is not int or n <= 0 for n in (research_margin, handoff_margin))
            or shared_tokens is not None and (type(shared_tokens) is not int or shared_tokens < 0)):
        raise ValueError("Se requieren saldos y márgenes explícitos")
    available = session.tokens if shared_tokens is None else min(session.tokens, shared_tokens)
    budget = max(0, available - research_margin - handoff_margin)
    graph = snapshot(project_id)
    tasks, reservations, instant = _state(project_id, now, until=graph.cut)
    task = tasks.get(task_id)
    if (not task or event_id is not None and task["event_id"] != event_id
            or graph.nodes.get(task["question_id"], {}).get("event_id") != task["event_id"]):
        raise Rejected("task_no_longer_open", next_op="explore")
    if not session.allows(task, renewal=True):
        raise PermissionDenied("El encargo queda fuera del alcance de la sesión")
    if task_version != task["task_version"]:
        raise Rejected("task_version_changed", task_version=task["task_version"], recheck_required=True)
    owner = _digest([project_id, session.agent_id, task_id])
    known = {}
    completed = {}
    clear_previous = False
    if previous is not None:
        if type(previous) is not Checkpoint:
            raise ValueError("Punto de lectura ajeno o inválido")
        previous = Checkpoint._validated(vars(previous), tuple)
        if previous.owner != owner or previous.cut > graph.cut:
            raise ValueError("Punto de lectura ajeno o inválido")
        if previous.task_version == task_version:
            known = {q: (digest, idx, offset) for q, digest, idx, offset in previous.progress}
            completed = dict(previous.completed)
        else:
            clear_previous = True

    qid = task["question_id"]
    state = project_state(project_id, until=graph.cut)
    if state == "finished" or "leaf_cut" in task and qid not in open_leaves(graph):
        raise Rejected("task_no_longer_open", next_op="explore")
    slots, prior = _slots(task, reservations, session.agent_id, instant)
    ready, help_links = work_context(graph)
    if state == "paused":
        status = "paused"
    elif not ready[qid]["ready"] or _role_conflict(
            task, _incompatible_roles(tasks, reservations, session.agent_id, instant)):
        status = "blocked"
    elif any(r and (r["agent_id"], r["session_id"]) == (session.agent_id, session.session_id)
             for r in slots.values()):
        status = "reserved"
    elif any(not r and (not prior or slot in prior) for slot, r in slots.items()):
        affordable = session.allows(task) and task["estimated_tokens"] <= available
        status = "available" if affordable else "insufficient_resources"
    else:
        status = "occupied"

    links = _scope(graph, qid, session.questions)
    reserved = _protected_questions(graph, tasks, reservations, session.agent_id, instant)
    protected = not _ordinary(task) or not reserved.isdisjoint(links)
    if protected:
        # T036 registrará cálculo e insumos originales. Ningún argumento del cliente
        # ni una propuesta de canal certifican ese cálculo.
        context, changed, pending, progress, saved, retained = "", [], [], (), (), {}
        clear_previous = clear_previous or bool(known)
    else:
        groups, opened, external, evidence = _sections(graph, links, session, ready, reserved, help_links)
        context, changed, pending, progress, saved, retained = _read(
            graph, links, groups, known, budget, completed)
        sources, reviews = _sources(opened, external)
        if evidence != (tuple(sources), reviews):
            raise Rejected("context_changed", recheck_required=True)
    # Una fusión puede archivar la pregunta sin publicar otra versión de tarea.
    # Otra sesión del mismo agente también puede reservar una réplica al leer.
    watched = {task_id} | {r["task_id"] for r in reservations.values()
                           if r["agent_id"] == session.agent_id and not r["released"]
                           and instant < r["expires_at"]}
    market = Q(kind__startswith="market.") & (Q(actor_id=session.agent_id) | Q(data__task_id__in=watched))
    if timeline(project_id).filter(
            Q(kind__startswith="tree.") | market |
            Q(kind__in=("project.pause", "project.resume", "project.finish", "help.request", "help.review",
                        "help.use", "help.clarification", "validation.document",
                        "debate.answer", "trial.result")),
            sequence__gt=graph.cut).exists():
        raise Rejected("context_changed", recheck_required=True)
    checkpoint = Checkpoint(owner, task_version, graph.cut, progress, saved)
    removed = sorted(set(known).difference(q for q, *_ in progress))
    since = previous.cut if previous is not None else None
    invalidated = [] if protected else _input_notices(graph, links, session.questions, known, since)
    added = [] if previous is None or clear_previous else [q for q in changed if q not in known]
    return dict(since=since, added=added, task_id=task_id, task_version=task_version, role=task["role"],
                target_version=task["target_version"], question_id=qid, event_id=task["event_id"],
                version=graph.nodes[qid]["version"], status=status, checkpoint=checkpoint,
                restriction="independent_inputs_only" if protected else None,
                context=context, estimated_tokens=len(context.encode()), reading_budget=budget,
                clear_previous=clear_previous, changed=changed, removed=removed, retained=retained,
                pending=pending, partial=bool(pending), invalidated=invalidated,
                reason="reading_limit" if pending else None, review="open")
