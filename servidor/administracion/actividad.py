"""Vistas 20 y 21. Navegación del panel administrativo y proyección de su periodo."""
from collections import namedtuple
from datetime import UTC, date, datetime, time
from functools import cache
from math import isfinite
from typing import NamedTuple
from uuid import uuid4

from django.db.models import Case, Q, When
from django.http import Http404
from django.urls import reverse
from django.utils.translation import get_language, gettext, gettext_noop, pgettext

from servidor.investigacion.acciones import timeline
from servidor.investigacion.grafo import snapshot
from servidor.investigacion.navegacion import public_cut, translate_nodes
from .proyectos import NotAuthorized, require_administrator, require_owner


MILESTONES = {
    "round.reveal": gettext_noop("Debate abierto"),
    "tree.decision": gettext_noop("Decisión de estructura"),
    "tree.requires": gettext_noop("Dependencia registrada"),
    "tree.merge": gettext_noop("Preguntas unificadas"),
    "tree.move": gettext_noop("Rama trasladada"),
    "tree.revision": gettext_noop("Pregunta reformulada"),
    "trial.review": gettext_noop("Revisión de ensayo"),
    "trial.result": gettext_noop("Resultado ilustrativo"),
    "help.request": gettext_noop("Solicitud de ayuda abierta"),
    "help.response": gettext_noop("Respuesta recibida"),
    "help.clarification": gettext_noop("Aclaración recibida"),
    "help.evidence": gettext_noop("Prueba aportada"),
    "help.review": gettext_noop("Respuesta revisada"),
    "help.use": gettext_noop("Uso autorizado"),
    "closure.verdict": gettext_noop("Dictamen registrado"),
    "correction.notice": gettext_noop("Corrección propuesta"),
    "correction.review": gettext_noop("Corrección revisada"),
    "project.pause": gettext_noop("Proyecto en pausa"),
    "project.resume": gettext_noop("Proyecto reanudado"),
    "admin.resources": gettext_noop("Lectura de infraestructura"),
}
# Movimientos cuyo visible_from aplaza también su rama en el selector.
_DEFERRED_KINDS = ("round.start", "round.initial", "round.reveal", "round.comment",
                   "market.publish", "tree.revision")


class ReversedPeriod(Http404):
    """Intervalo reconocible. Solo la consulta del panel permite corregirlo."""

    def __init__(self, query, since, until):
        super().__init__()
        self.query = query
        self.since, self.until = since, until
        self.kind = "days" if "fecha_desde" in query else "milestones"


def _day_bounds(start, end):
    return datetime.combine(start, time.min, UTC), datetime.combine(end, time.max, UTC)


def period(project, params):
    """Normalizar también antes de un POST. Las fechas incluyen ambos días UTC."""
    names = ("desde", "hasta", "fecha_desde", "fecha_hasta", "consumo", "pregunta")
    if any(len(params.getlist(name)) > 1 for name in names):
        raise Http404
    if "consumo" in params and params["consumo"] not in ("dia", "semana", "mes", "acumulado"):
        raise Http404
    result = {}
    reversed_days = False
    if "fecha_desde" in params or "fecha_hasta" in params:
        if "desde" in params or "hasta" in params:
            raise Http404
        try:
            start = date.fromisoformat(params["fecha_desde"])
            end = date.fromisoformat(params["fecha_hasta"])
            if start.isoformat() != params["fecha_desde"] or end.isoformat() != params["fecha_hasta"]:
                raise Http404
        except (KeyError, ValueError) as exc:
            raise Http404 from exc
        first, last = _day_bounds(start, end)
        # Antes del primer día representable en UTC solo existe el corte cero.
        since = 0 if start == date.min else snapshot(project.pk, at=first - datetime.resolution).cut
        until = snapshot(project.pk, at=last).cut
        result.update(fecha_desde=start.isoformat(), fecha_hasta=end.isoformat())
        reversed_days = start > end
    else:
        for key in ("desde", "hasta"):
            value = params.get(key)
            if value:
                if len(value) > 18 or not value.isascii() or not value.isdecimal():
                    raise Http404
                result[key] = int(value)
        since, until = result.get("desde", 0), result.get("hasta")
    if "consumo" in params:
        result["consumo"] = params["consumo"]
    # El selector de idioma y el regreso desde una ficha reutilizan esta
    # consulta. La rama no modifica los extremos del periodo.
    if params.get("pregunta"):
        result["pregunta"] = params["pregunta"]
    if reversed_days:
        # Dos días distintos pueden corresponder al mismo corte sin actividad.
        raise ReversedPeriod(result, since, until)
    if "desde" in result or "hasta" in result:
        last = timeline(project.pk).values_list("sequence", flat=True).last() or 0
        if since > last or (until is not None and until > last):
            raise Http404
        if until is not None and since > until:
            raise ReversedPeriod(result, since, until)
    return result, since, until


def remember_panel(request, project, query):
    """No enviar los cortes privados a la URL pública ni a su enlace para compartir."""
    # Cada pestaña puede comparar periodos distintos en el mismo corte público.
    saved = request.session.get("activity_periods", {})
    entry = [project.pk, query]
    for key, value in saved.items():
        if value == entry:
            return key
    key = uuid4().hex
    request.session["activity_periods"] = dict(list(saved.items())[-11:] + [(key, entry)])
    return key


def panel_return(request, project, context):
    """Solo la sesión administrativa que abrió la ficha conoce su periodo."""
    key = request.GET.get("panel")
    if not key or not request.user.is_superuser or not request.user.is_active:
        return
    saved = request.session.get("activity_periods", {}).get(key)
    if saved and saved[0] == project.pk:
        try:
            require_owner(request.user, project)
        except NotAuthorized:
            return
        context["position_query"] = dict(context["position_query"], panel=key)
        context["panel_url"] = reverse("control", args=[project.pk], query=saved[1], fragment="observatorio")


def milestones(project, since, cut, cases):
    """Los accesos rápidos se basan en verificaciones vigentes de solicitudes públicas."""
    marks = {0: dict(number=0, at=project.activated_at, label=gettext("Inicio del proyecto"))}
    # La comparación puede saltar a una verificación posterior al corte, pero
    # solo si su solicitud pública ya existía en el momento consultado.
    calls = {card["request"].data["request_id"]: card for card in cases
             if card["request"].data["public"] and card["request"].sequence <= cut}
    decisions = {card["accepted"].sequence: uid for uid, card in calls.items() if card["accepted"]}
    comparison = None
    highlights = {1, since, cut}
    if decisions:
        end = max(decisions)
        uid = decisions[end]
        before = calls[uid]["accepted"].data["response_sequence"] - 1
        comparison = dict(key=uid, before=before, after=end)
        highlights.update((before, end))
    planning = Q(kind="market.publish", data__planning_start__isnull=False)
    rows = timeline(project.pk).filter(Q(kind__in=MILESTONES) | Q(sequence__in=highlights) | planning)
    for n, at, kind, q, decision, uid, target, start, visible in rows.values_list(
            "sequence", "occurred_at", "kind", "event__question_id", "data__decision",
            "data__request_id", "data__target", "data__planning_start", "data__visible_from"):
        # El selector recorre todo el proyecto, también desde un corte
        # anterior. Un destino posterior se puede elegir sin adelantar qué
        # ocurrió ni en qué rama. Un lote aplazado tampoco se anuncia en su
        # posición original mientras siga cerrado en el corte consultado.
        # La convocatoria de una hija precede a la división que la publica: si
        # es un extremo del periodo, tampoco puede adelantar su rama.
        if n > cut or (kind in _DEFERRED_KINDS and visible is not None
                       and (type(visible) is not int or visible > cut)):
            marks[n] = dict(number=n, at=at, label=gettext("Movimiento"))
            continue
        label = gettext(MILESTONES[kind]) if kind in MILESTONES else gettext("Movimiento")
        if n == 1:
            label = gettext("Activación")
        elif kind == "market.publish" and start:
            label = gettext("Tarea publicada") + " · " + gettext("Propuestas independientes")
        elif kind == "tree.decision" and decision == "atomic":
            label = gettext("Pregunta atómica incorporada")
        elif n in decisions:
            label = gettext("Respuesta validada")
        ref = uid if kind.startswith("help.") and uid in calls else q
        if kind in ("tree.requires", "tree.merge", "tree.move"):
            ref = f"{q} → {target}"
        marks[n] = dict(number=n, at=at, label=label, ref=ref)
    if since not in marks or cut not in marks:
        raise Http404
    # La selección de hitos queda intacta. El otro formulario propone días en orden.
    start, end = marks[since], marks[cut]
    first, last = sorted((start["at"], end["at"]))
    return dict(marks=marks.values(), start=start, end=end, first_day=first, last_day=last, switch=comparison)


def _chart(points):
    """Coordenadas SVG no localizadas. La línea escalonada solo cambia en el movimiento exacto."""
    since, cut = points[0][0], points[-1][0]
    span = max(1, cut - since)
    peak = max(1, max(a for _, a, _ in points))
    step = (peak + 3) // 4
    top = ((peak + step - 1) // step) * step

    def y(value):
        return round(130 - 116 * value / top, 2)

    def line(index):
        path = [f"M48 {y(points[0][index])}"]
        for point in points[1:]:
            x = round(48 + 448 * (point[0] - since) / span, 2)
            path.append(f"H{x}V{y(point[index])}")
        return "".join(path) + "H496"

    return dict(atomic=line(1), confirmed=line(2), ticks=[(v, str(y(v))) for v in range(0, top + 1, step)],
                atomic_end=str(y(points[-1][1])), confirmed_end=str(y(points[-1][2])))


def _activity_window(query, first, last, report):
    """Los días elegidos pueden extenderse más allá de los movimientos registrados."""
    if "fecha_desde" in query:
        start, end = _day_bounds(date.fromisoformat(query["fecha_desde"]), date.fromisoformat(query["fecha_hasta"]))
    else:
        start, end = first["at"], last["at"]
    # Incluso si dos movimientos comparten hora, el corte de vigencia puede ser posterior.
    mismatch = report is not None and (
        report["start"] != start or report["at"] != end or report["sequence"] != last["number"])
    return dict(start=start, at=end, mismatch=mismatch)


def live_period(query):
    return "hasta" not in query and "fecha_hasta" not in query


def _amount(value):
    """Solo cantidades JSON finitas y no negativas. bool no es una cantidad."""
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and isfinite(value) and value >= 0)


def _literal(value):
    return value if isinstance(value, str) and value.strip() else None


_LIVE_LABELS = {
    "round.start": ("Ronda iniciada", "Round started"),
    "round.initial": ("Propuesta registrada", "Proposal recorded"),
    "round.comment": ("Comentario registrado", "Comment recorded"),
    "market.publish": ("Tarea publicada", "Task published"),
    "market.reserve": ("Plaza reservada", "Slot reserved"),
    "market.release": ("Plaza liberada", "Slot released"),
    "market.expire": ("Reserva vencida", "Reservation expired"),
    "market.report": ("Informe recibido", "Report received"),
    "handoff.progress": ("Avance registrado", "Progress recorded"),
}


def _visible_from(data, sequence):
    """Primer corte en que una publicación es visible. Solo se aplaza hacia delante."""
    value = data.get("visible_from")
    if isinstance(value, int) and not isinstance(value, bool) and value > sequence:
        return value
    return sequence


def _task_key(data):
    task, version = data.get("task_id"), data.get("task_version")
    if _literal(task) is None or version is None or isinstance(version, (dict, list)):
        return None
    return task, version


def _attribution_task(task):
    """Una versión incompleta no descarta una plaza privada ni acredita un papel."""
    # Evitar también que True o 1.0 coincidan con la versión 1.
    if task is not None and (type(task[1]) is int or _literal(task[1]) is not None):
        return task
    return None


# Papeles que acreditan una actividad pública antes de la apertura. Cualquier otro
# se considera desconocido y conserva el anonimato. Ampliar solo tras contrastarlo.
_PUBLIC_ROLES = ("review",)


def _declares_proposal(data):
    return data.get("role") == "round_proposal" or data.get("phase") == "proponer"


class _Lease(NamedTuple):
    """Datos del alta para contrastar referencias posteriores, incluso sin evento."""
    event_id: str | None
    task: tuple | None
    owner: str | None
    sequence: int
    question: str | None
    session_id: str | None
    slot_id: str | None


def _independent(authors):
    return len(authors) >= 2 and None not in authors and len(set(authors)) == len(authors)


class _Disclosure:
    """No atribuir una apertura antes de que estén disponibles todos los depósitos."""

    def __init__(self):
        self.pending = {}
        self.openings = {}
        self.authors = {}
        self.starts = {}

    def restarts(self, event, kind):
        # Una apertura descartada también separa rondas. De otro modo
        # la siguiente apertura podría atribuir los depósitos anteriores.
        return kind == "round.initial" and bool(self.openings.get(event))

    def accept(self, event, kind, number, visible, actor=None):
        if kind in ("round.start", "tree.revision"):
            # La convocatoria separa rondas desde que se registra, aunque
            # sea parte de un lote que aún no se puede mostrar.
            self.starts.pop(event, None)
            if visible is not None and (type(visible) is not int or visible > number):
                self.starts[event] = visible if type(visible) is int else float("inf")
            self.pending.pop(event, None)
            self.openings.pop(event, None)
            self.authors.pop(event, None)
        elif kind == "round.initial":
            self.openings.pop(event, None)
            # Una fecha de publicación ambigua nunca adelanta la apertura.
            end = number if visible is None else visible
            self.authors.setdefault(event, []).append(_literal(actor))
            if type(end) is not int:
                end = float("inf")
            self.pending[event] = max(end, self.pending.get(event, 0))
        elif kind == "round.reveal":
            # El flujo y los hitos son acumulativos. No insertar en un
            # prefijo confirmado un hito que solo se conoció más tarde.
            if event in self.openings:
                return False
            authors = self.authors.pop(event, ())
            # El ensayo histórico puede registrar solo la apertura. Si hay
            # depósitos, la ficha y los hitos exigen la misma pareja.
            if (self.pending.pop(event, 0) > number or self.starts.get(event, 0) > number
                    or (visible is not None and type(visible) is not int)
                    or (authors and not _independent(authors))):
                self.openings[event] = float("inf")
                return False
            if visible is not None and visible > number:
                self.openings[event] = visible
                return False
            # Una apertura inmediata consume la ronda igual que una
            # diferida. Cero permite comentarios y conserva las plazas que
            # se reserven para el próximo depósito antes de round.start.
            if authors:
                self.openings[event] = 0
        elif kind == "round.comment":
            # Un depósito visible sigue cerrado hasta la apertura conjunta.
            # Un comentario prematuro tampoco acredita al autor en los hitos.
            return (event not in self.pending and self.starts.get(event, 0) < number
                    and self.openings.get(event, 0) < number
                    and (visible is None or type(visible) is int and visible <= number))
        return True


class _Visibility:
    """Reglas de visibilidad compartidas por el feed y la lectura de fundadores.

    Una publicación aplazada con ``visible_from`` oculta también las reservas,
    liberaciones e informes de su tarea registrados antes de hacerse visible,
    de modo que ninguna proyección revele autor ni consumo antes de la apertura.

    Una reserva fundadora solo se atribuye en público con un papel reconocido
    en ``_PUBLIC_ROLES``, propio o, si no declara ninguno, de su convocatoria.
    Un papel desconocido no acredita nada. Un ``visible_from`` cumplido no
    basta: en históricos ambiguos conserva el anonimato hasta la apertura de
    su propia ronda.

    Una ronda pendiente sella las plazas de su evento sin evidencia pública.
    Una tarea independiente con papel reconocido conserva su atribución, salvo
    que una restricción explícita de propuesta o de visibilidad lo impida.
    Un depósito sin abrir de una tarea compatible prevalece sobre el papel de
    cualquier plaza, fundadora o externa.

    Una apertura solo autoriza las plazas y convocatorias de su ronda. Las
    posteriores del mismo evento esperan a la siguiente apertura, aunque aún
    no conste su ``round.start``. Un movimiento que se declara de propuesta
    solo se atribuye si cita sin contradicciones una plaza abierta, también
    durante la ronda siguiente. Sin ella, puede pertenecer a esa otra ronda.
    """

    _LEASE_UPDATES = ("market.renew", "market.release", "market.expire", "market.report")

    def __init__(self):
        self.disclosure = _Disclosure()
        # Por identificador y evento, primer corte visible de cada versión.
        # None representa una versión indeterminada, nunca un papel público.
        self.opened = {}
        self.early = set()
        self.proposal_tasks = set()
        self.round_tasks = set()  # tareas con plazas selladas alguna vez, aun sin papel histórico
        self.round_events = set()  # eventos con alguna ronda, también abierta o abandonada
        # (evento, task_id o None) de propuestas sin versión fiable. Solo indican
        # ambigüedad, nunca acreditan una atribución ni se retiran al abrir.
        self.partial_tasks = set()
        self.awaiting = {}  # convocatoria pendiente -> primer corte visible
        self.public_tasks = set()
        self.pending = {}
        # Por evento, tareas con plazas que ninguna apertura puede publicar.
        # Un informe sin identificador no permite excluir esas plazas.
        self.ambiguous_tasks = {}
        self.started = set()
        self.revealed = set()
        self.sealed = set()
        self.lease_scopes = {}
        # Plazas atribuibles cuya tarea aún puede identificarse como propuesta
        # en un depósito posterior. Se indexan también si falta la versión.
        self.public_by_task = {}
        # Una plaza puede declarar la propuesta sin convocatoria previa.
        self.declared_places = set()
        # Plazas selladas alguna vez, también externas. Las que ya no figuran
        # en sealed se abrieron con su propia ronda.
        self.proposal_scopes = {}
        # Plazas externas históricas sin papel, con titular solo en el movimiento.
        self.legacy_external = set()
        # La secuencia identifica la medición y permite distinguir convocatorias
        # posteriores a la reserva. Por sí sola nunca autoriza una atribución.
        self.places = {}
        # Evento y tarea originales, incluso si la versión no es fiable o
        # una actualización omite los datos de la tarea.
        self.place_scopes = {}
        # Plazas externas sin tarea que su titular ya liberó.
        self.released = {}
        # Por evento, autores de originales cerrados que no identifican su tarea.
        self.unnamed_deposits = {}

    def _accredited(self, role, event_id, task):
        """Papel propio reconocido o, si no declara ninguno, el de su convocatoria."""
        if role in (None, ""):
            return _attribution_task(task) is not None and (event_id, task) in self.public_tasks
        return role in _PUBLIC_ROLES

    def _abandon(self, event_id):
        # Una apertura posterior no identifica la plaza de un informe
        # histórico que solo cita una tarea de la ronda abandonada.
        if leases := self.pending.pop(event_id, None):
            self.ambiguous_tasks.setdefault(event_id, set()).update(leases.values())
            self.round_events.add(event_id)

    def _remember_task(self, event_id, name, attribution):
        if attribution is None:
            self.partial_tasks.add((event_id, name))
        else:
            self.round_tasks.add((event_id, attribution))

    def _seal_place(self, rid, event_id):
        """Solo la apertura de la ronda de origen puede volver a atribuir la plaza."""
        origin, name, original = self.place_scopes[rid]
        if name in self.public_by_task:
            self.public_by_task[name].discard(rid)
        self.sealed.add(rid)
        prior = original or ((name, None) if name else None)
        if origin is None and event_id is not None:
            self.ambiguous_tasks.setdefault(None, set()).add(prior)
            return
        self.proposal_scopes[rid] = self.places[rid]
        self.pending.setdefault(origin, {})[rid] = prior

    def _seal_prior_places(self, event_id, name, attribution, *, before=None, closing_event=None):
        """Vincular las plazas compatibles a la ronda sin reescribir el prefijo."""
        if name not in self.public_by_task:
            return
        candidates = self.public_by_task[name]
        prior = attribution or (name, None)
        for rid in tuple(candidates):
            # Las posteriores ya se contrastaron al reservar, incluida la
            # revisión externa independiente de una plaza histórica.
            lease = self.lease_scopes[rid]
            if before is not None and lease.sequence >= before:
                continue
            origin, original = lease.event_id, lease.task
            # Cerrar una rama de una convocatoria general no cambia las demás.
            if event_id is None and closing_event is not None and origin != closing_event:
                continue
            if event_id is not None and origin not in (None, event_id):
                continue
            if not self._compatible_task(prior, name, original):
                continue
            self._seal_place(rid, event_id)

    def _deposited_tasks(self, data, rid, actor):
        """Resolver el alcance del depósito sin usar contradicciones para abrir plazas."""
        name = _literal(data.get("task_id"))
        attribution = _attribution_task(_task_key(data))
        if rid is not None:
            _, task_name, original = self.place_scopes[rid]
            owner = self.places[rid].owner
            same_owner = owner is not None and actor == owner == data.get("agent_id", actor)
            if task_name and name and name != task_name:
                # El depósito señala dos tareas. Proteger también las demás
                # plazas de la reserva citada sin trasladar su versión.
                yield task_name, original if same_owner else None
                attribution = None
            elif task_name:
                version = data.get("task_version")
                if not same_owner:
                    # Una referencia ajena no descarta otras versiones de la
                    # tarea. Mantenerlas protegidas hasta la apertura.
                    attribution = None
                elif version is None or (isinstance(version, str) and not version.strip()):
                    attribution = original
                elif name is None:
                    declared = _attribution_task((task_name, version))
                    attribution = original if declared == original else None
                elif original is not None and attribution != original:
                    # Ni siquiera una versión bien formada resuelve el
                    # desacuerdo con la plaza de la misma tarea.
                    attribution = None
                name = task_name
        if name is not None:
            yield name, attribution

    def _deposit(self, event_id, sequence, data, actor):
        # El depósito y el informe pueden citar solo la reserva. El vínculo
        # restringe la plaza desde este corte, incluso sin versión de tarea.
        # Nunca incorporar una plaza ya abierta o abandonada a otra ronda.
        rid = _literal(data.get("reservation_id"))
        known = False
        if rid in self.places:
            origin = self.place_scopes[rid][0]
            # Una plaza general sellada, o de una ronda anterior, también
            # acredita la versión omitida. Citarla no cambia su apertura.
            known = origin == event_id or self._other_scope(event_id, origin)
            if known and rid not in self.sealed and rid not in self.proposal_scopes:
                self._seal_place(rid, event_id)
        named = False
        for name, attribution in self._deposited_tasks(data, rid if known else None, actor):
            named = True
            self._remember_task(event_id, name, attribution)
            self.pending[event_id][sequence, name] = attribution or (name, None)
            self._seal_prior_places(event_id, name, attribution)
        if not named:
            self.unnamed_deposits.setdefault(event_id, set()).add(_literal(actor))

    def round_event(self, kind, event_id, sequence, data=None, *, actor=None):
        restart = self.disclosure.restarts(event_id, kind) or (kind == "round.start" and event_id in self.started)
        if not self.disclosure.accept(event_id, kind, sequence, (data or {}).get("visible_from"), actor):
            return False
        if kind in ("round.start", "round.initial", "round.reveal"):
            self.round_events.add(event_id)
        if kind in ("tree.revision", "round.reveal") or restart:
            # Una convocatoria posterior a la plaza puede ser la única que
            # identifica la tarea. Antes de abrir o abandonar, fijar el vínculo
            # que private_place aplica mientras la convocatoria está pendiente.
            # Si aún no es visible, corresponde a una ronda posterior.
            for (origin, prior), start in self.awaiting.items():
                if origin in (None, event_id) and start <= sequence:
                    self._seal_prior_places(origin, prior[0], _attribution_task(prior),
                                            before=start, closing_event=event_id)
        # Un corte ya entregado no puede depender de movimientos futuros.
        # Si se reinicia la ronda, los originales abandonados siguen sellados.
        if kind == "tree.revision":
            self._abandon(event_id)
            self.started.discard(event_id)
            self.revealed.discard(event_id)
        elif kind in ("round.start", "round.initial"):
            # Una plaza puede preceder al primer inicio. Solo otro inicio
            # o un depósito anterior acreditan que se abandona una ronda.
            if restart:
                self._abandon(event_id)
            self.pending.setdefault(event_id, {})
            # Si solo el depósito identifica la tarea, un informe general
            # también puede pertenecerle. La secuencia no acredita una plaza.
            if kind == "round.initial":
                self._deposit(event_id, sequence, data or {}, actor)
            self.started.add(event_id)
            self.revealed.discard(event_id)
        elif kind == "round.reveal":
            leases = self.pending.pop(event_id, {})
            self.unnamed_deposits.pop(event_id, None)
            self.sealed.difference_update(leases)
            # Una convocatoria aplazada más allá de esta apertura es de otra ronda.
            self.awaiting = {scope: start for scope, start in self.awaiting.items()
                             if scope[0] != event_id or start > sequence}
            self.started.discard(event_id)
            self.revealed.add(event_id)
        return True

    def publish(self, task, data, sequence, event_id):
        position = _visible_from(data, sequence)
        name = _literal(data.get("task_id"))
        attribution = _attribution_task(task)
        if name is not None:
            # Republicar la misma versión no levanta un aplazamiento vigente.
            # Aplicar el mismo corte al anuncio y a sus movimientos posteriores.
            versions = self.opened.setdefault(name, {}).setdefault(event_id, {})
            position = max(position, versions.get(attribution, 0))
            versions[attribution] = position
        proposal = _declares_proposal(data) or data.get("planning_start")
        scope = (event_id, attribution or (name, None))
        # Una republicación aplazada sigue pendiente aunque falte la
        # versión y haya una apertura antes de su nuevo corte visible.
        if proposal or (name is not None and scope in self.awaiting):
            self.awaiting[scope] = max(position, self.awaiting.get(scope, 0))
        # Una convocatoria histórica puede anunciar propuestas sin conservar
        # la versión de tarea. Sigue siendo un antecedente de este evento.
        if proposal:
            self.round_events.add(event_id)
            if attribution is None:
                self.partial_tasks.add((event_id, name))
            else:
                self.proposal_tasks.add(scope)
        if attribution is not None:
            # El papel solo pertenece a esta versión de la pregunta y tarea.
            self.public_tasks.discard(scope)
            if not proposal and _literal(data.get("role")) in _PUBLIC_ROLES and event_id is not None:
                # El nuevo papel puede acreditar revisiones tras la apertura.
                # Republicar la misma versión no abre una convocatoria pendiente.
                self.proposal_tasks.discard(scope)
                self.public_tasks.add(scope)
        return position

    def _delayed(self, sequence, event_id, name, attribution):
        """Un evento o una versión sin identificar no descartan el aplazamiento.

        Un movimiento general puede pertenecer a cualquier rama. Una
        convocatoria general también alcanza a los movimientos con evento.
        """
        events = self.opened.get(name, {})
        if event_id is None:
            calls = events.values()
        else:
            calls = (events[key] for key in (event_id, None) if key in events)
        for versions in calls:
            starts = versions.values() if attribution is None else (
                versions.get(attribution, 0), versions.get(None, 0))
            if any(sequence < start for start in starts):
                return True
        return False

    def _follow_up(self, event_id, data):
        return event_id in self.revealed and data.get("phase") in ("criticar", "decidir")

    @staticmethod
    def _other_scope(event_id, other):
        return event_id != other and (event_id is None or other is None)

    def _unidentified_round(self, event_id):
        """Ronda compatible que todavía no permite distinguir tareas por versión."""
        if any(prior[0] is None and (event_id is None or origin in (None, event_id))
               for origin, prior in self.awaiting):
            return True
        if event_id is not None and None not in self.pending:
            return False
        for event, leases in self.pending.items():
            if not self._other_scope(event_id, event):
                continue
            # round.start puede preceder a la primera convocatoria, plaza o
            # propuesta. Una clave completa en el movimiento no basta por sí
            # sola para separarlo de esa ronda. Si ya hay tareas identificadas,
            # se aplican las comparaciones de tarea y versión habituales.
            if None in leases.values():
                return True
            if not leases and not any(origin == event for origin, _ in self.awaiting):
                return True
        return False

    @staticmethod
    def _compatible_task(prior, name, attribution):
        """Una versión ausente en la convocatoria o el movimiento no distingue tareas."""
        return ((name is None or prior[0] == name)
                and (attribution is None or prior[1] is None or prior == attribution))

    def _separate_review(self, event_id, name, attribution, start, review):
        """Revisión externa de una plaza histórica ya identificada por separado."""
        if event_id in self.started or name is None:
            return False
        # Solo una plaza sin papel puede acompañar a la revisión explícita.
        # Una revisión sellada nunca sirve de antecedente para la siguiente.
        candidates = [key for key in self.pending.get(event_id, ())
                      if key in self.place_scopes and self.place_scopes[key][1] == name]
        if len(candidates) != 1:
            return False
        key, = candidates
        if key not in self.legacy_external or self.place_scopes[key][2] != attribution:
            return False
        lease = self.places[key]
        if (lease.sequence <= start or lease.owner == review.owner
                or lease.question != review.question):
            return False
        # Sin versión, limitar el papel de revisión al par de altas
        # consecutivas de titulares distintos. Si hay movimientos intermedios
        # solo una versión completa común permite separar ambas plazas.
        return attribution is not None or review.sequence == lease.sequence + 1

    def _pending_call(self, event_id, name, attribution, *, reviewer=None, after=0):
        for (event, prior), start in self.awaiting.items():
            if start <= after:
                continue
            if event_id is not None and event not in (None, event_id):
                continue
            if not self._compatible_task(prior, name, attribution):
                continue
            if (reviewer is not None and event is not None and event == event_id
                    and prior[1] is None
                    and self._separate_review(event, name, attribution, start, reviewer)):
                continue
            return True
        return False

    def _pending_task(self, event_id, name, attribution, *, include_local_places):
        """Depósito o plaza sin abrir que identifica una tarea compatible.

        Los depósitos y las plazas que declaran una propuesta alcanzan
        también a las revisiones externas del mismo evento. Las demás
        plazas locales solo restringen a fundadores y fases posteriores.
        Una plaza sin versión conserva su tarea en place_scopes.
        """
        for event, leases in self.pending.items():
            local = event_id is not None and event == event_id
            if not (event_id is None or event is None or local):
                continue
            for key, prior in leases.items():
                # Solo las plazas constan en place_scopes, también sin reserva.
                if (local and not include_local_places and key in self.place_scopes
                        and key not in self.declared_places):
                    continue
                if prior is None:
                    known = self.place_scopes.get(key, (None, None, None))[1]
                    if known is None:
                        continue
                    prior = known, None
                if self._compatible_task(prior, name, attribution):
                    return True
        return False

    def _foreign_proposal(self, event_id, task, data, *, reviewer=None):
        """Propuesta sin tarea o de otro ámbito que la plaza no permite descartar.

        Una plaza general puede pertenecer a cualquier rama, y una convocatoria
        general alcanza a las plazas con evento. Dos eventos distintos y bien
        identificados nunca se mezclan, ni dos versiones identificadas.
        """
        name, attribution = _literal(data.get("task_id")), _attribution_task(task)

        def elsewhere(event):
            return self._other_scope(event_id, event)

        # Las críticas y decisiones sin tarea corresponden a la ronda abierta.
        # Si citan una tarea, primero descartar una nueva convocatoria compatible.
        follow_up = self._follow_up(event_id, data)
        if follow_up and name is None:
            return False
        # La convocatoria local y el depósito se contrastan también para las
        # plazas externas. Una versión incompleta impide usar solo la igualdad
        # de claves de reserve. Otra plaza local tiene un alcance más limitado.
        local_places = follow_up or data.get("founder") is True
        if name is not None and (
                self._pending_call(event_id, name, attribution, reviewer=reviewer)
                or self._pending_task(event_id, name, attribution, include_local_places=local_places)):
            return True
        if self._accredited(data.get("role"), event_id, task):
            return False
        if self._unidentified_round(event_id):
            return True
        if follow_up:
            # Las tareas de rondas ya abiertas no afectan a esta fase.
            return False
        if name is None and any(map(elsewhere, self.round_events)):
            return True
        if any(elsewhere(event) and (prior == name or (prior is None and attribution is None))
               for event, prior in self.partial_tasks):
            return True
        return any(elsewhere(event) and (prior == attribution or (
                       attribution is None and (name is None or prior[0] == name)))
                   for scopes in (self.proposal_tasks, self.round_tasks) for event, prior in scopes)

    def reserve(self, task, sequence, reservation, event_id, data, actor, *, question=None):
        # Una segunda alta no puede sustituir al titular de la plaza original,
        # aunque la primera quedara oculta o pertenezca a otra rama.
        if reservation is not None and (reservation in self.places or reservation in self.early):
            raise ValueError("Reserva duplicada")
        name = _literal(data.get("task_id"))
        attribution = _attribution_task(task)
        scope = (event_id, attribution)
        if self._delayed(sequence, event_id, name, attribution):
            # visible_from habilita la convocatoria, nunca las plazas previas.
            # Conservar también el ámbito para actualizaciones sin reservation_id.
            # Si solo falta la versión, una tarea con otro identificador
            # sigue siendo distinguible en los cortes siguientes.
            self.ambiguous_tasks.setdefault(event_id, set()).add(attribution or (name, None))
            if _declares_proposal(data):
                self._remember_task(event_id, name, attribution)
            if reservation:
                self.early.add(reservation)
            return False
        role = data.get("role")
        public = self._accredited(role, event_id, task)
        founder = data.get("founder") is True
        declared = _declares_proposal(data)
        # En históricos sin convocatoria la propia plaza puede identificar la tarea.
        if declared and attribution is not None and scope not in self.public_tasks:
            self.proposal_tasks.add(scope)
        proposal_task = scope in self.proposal_tasks
        proposal = declared or scope in self.awaiting or (proposal_task and event_id not in self.revealed)
        # La apertura anterior acredita las plazas de aquella ronda. Una nueva
        # plaza de la misma tarea, incluso externa y anterior a round.start,
        # necesita un papel público o una fase posterior a la apertura.
        follow_up = self._follow_up(event_id, data)
        # Si la propuesta anterior omitió su versión, cualquier versión de la
        # misma tarea puede ser la suya, también si ahora consta completa.
        partial = ((event_id, name) in self.partial_tasks
                   or (event_id, (None, None)) in self.awaiting)
        reused = partial or proposal_task or scope in self.round_tasks
        if attribution is None:
            # Una versión ausente o inválida no prueba que sea otra tarea. Sin
            # identificador, cualquier propuesta del evento impide descartarlo,
            # aunque las plazas de aquella ronda tampoco declararan su tarea.
            partial = partial or (event_id, None) in self.partial_tasks
            reused = partial or (name is None and event_id in self.round_events) or any(
                event == event_id and (name is None or (prior is not None and prior[0] == name))
                for scopes in (self.proposal_tasks, self.round_tasks)
                for event, prior in scopes)
        ambiguous = (founder or reused) and not public and not follow_up
        # La ronda pendiente no alcanza a otra tarea pública del mismo evento.
        # Las restricciones explícitas de propuesta sí prevalecen sobre el papel.
        waiting = event_id in self.pending and not public
        # En históricos sin agent_id queda el actor del movimiento original.
        # Si se contradicen, la plaza no acredita al autor de ningún informe.
        owner = _literal(actor) if data.get("agent_id", actor) == actor else None
        lease = _Lease(event_id, attribution, owner, sequence, question,
                       _literal(data.get("session_id")), _literal(data.get("slot_id")))
        if reservation:
            self.places[reservation] = lease
        # La misma clave que en pending, también en históricos sin reserva.
        self.place_scopes[reservation or sequence] = event_id, name, attribution
        sealed = proposal or waiting or ambiguous
        # Solo en históricos sin agente ni fase se identifica al titular
        # por el propio movimiento. Una versión mal formada no acredita nada.
        unversioned = (data.get("task_version", "") == "" and "session_id" not in data
                       and "slot_id" not in data)
        historical = (reservation is not None and owner is not None and data.get("founder") is False
                      and "agent_id" not in data and "phase" not in data
                      and (attribution is not None or unversioned))
        legacy = historical and (event_id, (name, None)) in self.awaiting
        reviewer = lease if legacy and role == "review" else None
        foreign = not sealed and self._foreign_proposal(event_id, task, data, reviewer=reviewer)
        if foreign and event_id is None:
            # La apertura de una rama no acredita una plaza general. Sellarla sin
            # crear una ronda general, que ocultaría también otras tareas.
            self.ambiguous_tasks.setdefault(None, set()).add(attribution or (name and (name, None)))
            if reservation:
                self.sealed.add(reservation)
        elif sealed or foreign:
            if reservation:
                self.sealed.add(reservation)
                self.proposal_scopes[reservation] = lease
                if legacy and not public and role in (None, ""):
                    self.legacy_external.add(reservation)
            # Si falta la clave en el histórico, la secuencia (entera) solo
            # distingue plazas pendientes. Nunca acredita un informe.
            key = reservation or sequence
            self.pending.setdefault(event_id, {})[key] = attribution
            if declared:
                self.declared_places.add(key)
                self._seal_prior_places(event_id, name, attribution)
            # Registrar la tarea al sellar la plaza. Si la ronda se abandona
            # sin apertura, también queda el antecedente para la siguiente.
            self._remember_task(event_id, name, attribution)
            self.revealed.discard(event_id)
        # Una plaza fundadora sigue siendo atribuible tras su propia apertura,
        # incluso si llega un informe durante la ronda siguiente. Mientras esté
        # sellada (también al abandonarla), private impide usar este vínculo.
        if reservation and (founder or public):
            self.lease_scopes[reservation] = lease
            if name is not None and reservation not in self.sealed:
                self.public_by_task.setdefault(name, set()).add(reservation)
        return True

    def private_place(self, reservation):
        if reservation in self.sealed:
            return True
        if reservation not in self.lease_scopes or reservation in self.proposal_scopes:
            return False
        # La plaza ya se contrastó con las convocatorias de su corte. Una
        # posterior puede estar aplazada más allá de la próxima apertura.
        event, name, attribution = self.place_scopes[reservation]
        sequence = self.places[reservation].sequence
        return name is not None and self._pending_call(event, name, attribution, after=sequence)

    def _ambiguous_update(self, event_id, task, name):
        """Sin plaza, descartar toda atribución compatible con una reserva privada."""
        attribution = _attribution_task(task)

        def candidates(groups):
            # Los movimientos generales llegan a todas las ramas. Si falta el
            # evento en uno de los dos lados, solo la tarea puede desambiguar.
            if event_id is None:
                return groups.values()
            return (groups[key] for key in (event_id, None) if key in groups)

        def matches(tasks):
            return bool(tasks) and (attribution is None or None in tasks
                                    or attribution in tasks or (name, None) in tasks)

        # Antes incluso de la primera plaza, un informe sin versión fiable
        # puede pertenecer a una convocatoria de propuestas aún sin abrir.
        if self._pending_call(event_id, name, attribution):
            return True
        return (any(matches(tasks) for tasks in candidates(self.ambiguous_tasks))
                or any(matches(leases.values()) for leases in candidates(self.pending)))

    @staticmethod
    def _contradicts(lease, kind, event_id, task, data, actor):
        """El movimiento cita la plaza con otro evento, titular o versión de tarea."""
        owner = lease.owner
        if lease.event_id != event_id:
            return True
        if kind == "market.expire":
            # El sistema registra el vencimiento. Si cita al titular, debe
            # coincidir con el de la reserva, aunque el actor sea distinto.
            if "agent_id" in data and (owner is None or data["agent_id"] != owner):
                return True
        elif owner is None or owner != actor or data.get("agent_id", actor) != owner:
            # Una renovación puede citar solo la plaza, sin repetir su papel.
            return True
        # La plaza basta si se omite la tarea. Una referencia contradictoria
        # o incompleta no puede tomar prestada la apertura de otra versión.
        return (("task_id" in data or "task_version" in data)
                and (lease.task is None or lease.task != _attribution_task(task)))

    def conflicting_close(self, kind, event_id, reservation, task, data, actor, question):
        """Contrastar la baja con el alta incluso si la plaza sigue sellada."""
        lease = self.places.get(reservation)
        if lease is None:
            return False
        # Dos eventos ausentes no identifican la misma rama. Las bajas
        # históricas pueden omitir sesión y plaza, pero no contradecirlas.
        return (lease.question != question
                or (lease.session_id is not None and data.get("session_id", lease.session_id) != lease.session_id)
                or (lease.slot_id is not None and data.get("slot_id", lease.slot_id) != lease.slot_id)
                or self._contradicts(lease, kind, event_id, task, data, actor))

    def reported_place(self, event_id, reservation, task, data, actor):
        """Tarea y alias público de la plaza que el informe cita sin contradicciones."""
        lease = self.places.get(reservation)
        if lease is None or self._contradicts(lease, "market.report", event_id, task, data, actor):
            return None, None
        return lease.task, f"plaza-{lease.sequence}"

    def release(self, reservation):
        """Recordar una baja ya contrastada. Nunca abre ni atribuye la plaza."""
        place = self.places.get(reservation)
        if (place is not None and place.owner is not None and self.place_scopes[reservation][1] is None
                and reservation not in self.lease_scopes and reservation not in self.declared_places):
            self.released[reservation] = place

    def released_reading(self, event_id, task, data, actor):
        """Cantidad publicable sin autor tras liberar una plaza externa sin tarea.

        Una ronda en el evento basta para sellar esa plaza y, con ella, el
        informe posterior. Si el informe identifica una tarea ajena a toda
        propuesta, su cantidad no revela el consumo de los originales de otros
        autores. Se mantiene reservada si el propio informante, o un autor
        desconocido, depositó un original cerrado sin identificar su tarea o
        conserva otra plaza compatible.
        """
        attribution = _attribution_task(task)
        if (event_id is None or attribution is None or _literal(actor) is None
                or any(key in data for key in ("reservation_id", "agent_id", "role", "phase", "founder"))
                or not self.unnamed_deposits.get(event_id, set()).isdisjoint((None, actor))):
            return False
        own = {rid for rid, place in self.released.items()
               if place.event_id == event_id and place.owner == actor}
        name = attribution[0]
        if (not own or self._unidentified_round(event_id)
                or self._pending_call(event_id, name, attribution)
                or self._pending_task(event_id, name, attribution, include_local_places=True)
                or any(prior is not None and prior[0] == name
                       for scopes in (self.proposal_tasks, self.round_tasks) for _, prior in scopes)
                or any(prior == name for _, prior in self.partial_tasks)):
            return False
        # Una plaza sin tarea solo se descarta si la liberó este titular o si
        # consta que pertenece a otro.
        for rid, prior in self.pending.get(event_id, {}).items():
            if (prior is None or prior[0] is None) and rid not in own:
                place = self.places.get(rid)
                if place is None or place.owner in (None, actor):
                    return False
        return not any(prior is None or prior[0] is None or self._compatible_task(prior, name, attribution)
                       for scope in (event_id, None) for prior in self.ambiguous_tasks.get(scope, ()))

    def private(self, kind, event_id, reservation, task, data, actor):
        if kind.startswith("real.") or kind in ("round.start", "round.initial", "usage.founder", "usage.received"):
            return True
        if self.private_place(reservation):
            return True
        if not kind.startswith("market."):
            return False
        # Sin clave no consta en sealed. Repetir la comprobación de la reserva.
        if kind == "market.reserve" and not reservation and self._foreign_proposal(event_id, task, data):
            return True
        lease = self.lease_scopes.get(reservation)
        opened = self.proposal_scopes.get(reservation)
        if kind in self._LEASE_UPDATES:
            # Una clave desconocida en este corte no descarta una plaza
            # privada. Validar también las propuestas externas ya abiertas.
            linked = lease or opened
            if linked is None:
                place = self.places.get(reservation)
                # Sin plaza conocida tampoco hay evidencia para atribuir un
                # informe general anterior a la primera reserva de la ronda.
                needs_place = (self._unidentified_round(event_id)
                               and not self._accredited(data.get("role"), event_id, task))
                if needs_place and place is None:
                    return True
                # También las plazas externas sin papel tienen titular.
                if place and self._contradicts(place, kind, event_id, task, data, actor):
                    return True
                # Si el informe omite la tarea, su propia plaza externa puede
                # distinguir otra versión. Una referencia ajena no basta.
                reference = task
                name = _literal(data.get("task_id"))
                if kind == "market.report" and reservation and name is None:
                    reference, _ = self.reported_place(event_id, reservation, task, data, actor)
                    if reference is not None:
                        name = reference[0]
                if self._ambiguous_update(event_id, reference, name):
                    return True
            elif self._contradicts(linked, kind, event_id, task, data, actor):
                return True
            # Las plazas selladas ya se descartaron: si consta aquí, esta se
            # abrió con su ronda. Su titular conserva la atribución aunque ya
            # haya empezado otra ronda o se convoque de nuevo la misma tarea.
            if opened is not None and actor is not None and opened.owner == actor:
                return False
        if (event_id, _attribution_task(task)) in self.awaiting:
            return True
        if _declares_proposal(data) or (kind == "market.publish" and data.get("planning_start")):
            # Solo el vínculo comprobado arriba acredita una propuesta.
            # La apertura del evento por sí sola puede ser de otra ronda.
            return True
        if event_id in self.revealed:
            return False
        if lease and (kind == "market.reserve" or kind in self._LEASE_UPDATES):
            return False
        if (event_id, task) in self.proposal_tasks:
            return True
        # Sin plaza, solo vale el papel del movimiento o el de su convocatoria.
        public = not reservation and self._accredited(data.get("role"), event_id, task)
        return event_id in self.pending and not public

    def hidden(self, kind, task, sequence, reservation, event_id, name=None):
        """Aplicar la fecha de la tarea declarada y también la de la plaza citada."""
        if kind not in self._LEASE_UPDATES:
            return False
        if reservation in self.early:
            return True
        attribution = _attribution_task(task)
        if self._delayed(sequence, event_id, name, attribution):
            return True
        place = self.place_scopes.get(reservation)
        if place is None:
            return False
        # Una referencia completa a otra tarea de una plaza controlada ya
        # queda anónima y sin medición en private. Conservar ese movimiento.
        if attribution is not None and (reservation in self.lease_scopes or reservation in self.proposal_scopes):
            return False
        return self._delayed(sequence, *place)


def _measurement_key(sequence, reference, task, place, known):
    """Clave pública de una medida. Depende solo de movimientos anteriores.

    El navegador sustituye las lecturas con la misma clave. Dos plazas de una
    tarea y dos informes sin referencia común no pueden compartirla.
    """
    leased, alias = place
    task = task or leased
    if alias is None:
        # Un informe sin plaza acreditada no puede sustituir la medición de
        # una plaza por citar la misma tarea. Vincular solo sus propias
        # revisiones, sin publicar la referencia privada.
        alias = f"informe-{sequence}"
        if task is not None or reference[-1]:
            alias = known.setdefault((reference, task), alias)
    if task is None:
        return alias
    key = f"{task[0]}:{task[1]}"
    # Mantener la clave histórica de la primera lectura. Los identificadores
    # opacos pueden contener el separador, incluso en la clave con sufijo.
    for candidate in (key, f"{key}:{alias}"):
        if known.setdefault(candidate, alias) == alias:
            return candidate
    return alias


def feed(project, cut, branch=None):
    """Eventos locales del panel vivo. Solo movimientos del proyecto hasta el corte.

    Admite el proyecto o su clave primaria. Cada valor cumple el contrato de
    actividad.js para que la instantánea inicial no falle en el navegador.

    Igual que el seguimiento operativo, una publicación con ``visible_from``
    posterior permanece oculta hasta ese corte. Al hacerse visible se entrega
    en el orden ``visible_from``, nunca en su secuencia original, para que cada
    corte siga siendo un prefijo del siguiente y el navegador pueda continuar o
    recuperar sin contradicciones. Las reservas, liberaciones e informes de esa
    tarea anteriores a la visibilidad no se muestran nunca.
    """
    from django.utils.translation import override

    pk = getattr(project, "pk", project)
    key = str(pk)
    phases = {
        "round.start": ("propuestas", "proposals"), "round.initial": ("propuestas", "proposals"),
        "round.reveal": ("debate", "debate"), "round.comment": ("debate", "debate"),
        "tree.decision": ("estructura", "structure"),
        "market.publish": ("convocatoria", "call"), "market.reserve": ("convocatoria", "call"),
        "handoff.progress": ("ensayo", "trial"), "project.pause": ("pausa", "paused"),
        "project.resume": ("activo", "active"),
    }
    labels = {kind: dict(es=es, en=en) for kind, (es, en) in _LIVE_LABELS.items()}
    rows = timeline(pk).filter(sequence__lte=cut).order_by("sequence").values_list(
        "sequence", "kind", "actor_id", "occurred_at", "event__question_id", "event_id", "data")
    moments = {}
    visibility = _Visibility()
    # La secuencia de alta ya es pública en el panel. Permite retirar la misma
    # plaza en cualquier corte o rama sin entregar la clave privada al navegador.
    aliases = {}
    owners = {}
    measured = {}    # claves públicas de las medidas ya entregadas
    slots = {}      # orden -> [(propio, evento)]
    for n, kind, actor, at, question, event_id, data in rows:
        data = data or {}
        moments[n] = at
        task = _task_key(data)
        reservation = _literal(data.get("reservation_id"))
        position = n
        # Una apertura o un comentario sin acreditar conserva su posición, como
        # en el selector de hitos, sin anunciar qué se intentó ni quién lo hizo.
        accredited = visibility.round_event(kind, event_id, n, data, actor=actor)
        # La visibilidad se decide con todas las ramas, antes de filtrar.
        if kind == "market.publish":
            position = visibility.publish(task, data, n, event_id)
            if position > cut:
                continue
        elif kind == "market.reserve":
            if not visibility.reserve(task, n, reservation, event_id, data, actor, question=question):
                continue
        elif visibility.hidden(kind, task, n, reservation, event_id, _literal(data.get("task_id"))):
            continue
        if branch and _literal(question) and question != branch:
            continue
        if kind not in labels:
            source = MILESTONES.get(kind)
            with override("es"):
                es = gettext(source) if source else "Movimiento"
            with override("en"):
                en = gettext(source) if source else "Movement"
            labels[kind] = dict(es=es, en=en)
        label = labels[kind] if accredited else dict(es="Movimiento", en="Movement")
        phase = phases.get(kind if accredited else None, ("movimiento", "movement"))
        # Los acuses solo enlazan con el libro privado. La plaza y sus
        # renovaciones tampoco deben identificar al autor de un original.
        # Una baja legítima puede ser anónima. Una referencia contradictoria
        # conserva el movimiento sin atribuirlo ni modificar el saldo.
        closing = kind in ("market.release", "market.expire")
        conflict = closing and visibility.conflicting_close(kind, event_id, reservation, task, data, actor, question)
        private = (not accredited or conflict
                   or visibility.private(kind, event_id, reservation, task, data, actor))
        if kind == "market.release" and not conflict:
            visibility.release(reservation)
        event = dict(proyecto=key, orden=position, ultimaActividad=label,
                     actor=None if private else _literal(actor), momento=at.isoformat(),
                     fase=dict(es=phase[0], en=phase[1]))
        if _literal(question):
            event["pregunta"] = question
            # El bloqueo pertenece a la pregunta del movimiento. actividad.js
            # lo conserva por pregunta y proyecta el de la pregunta vigente.
            # Sin pregunta no puede atribuirse sin arriesgar otra rama.
            if kind == "tree.requires" and _literal(data.get("target")):
                event["bloqueo"] = data["target"]
            elif kind in ("tree.decision", "tree.merge", "tree.move", "tree.revision"):
                event["bloqueo"] = None
        apuntes = []
        if kind == "market.publish" and _amount(data.get("estimated_tokens")):
            apuntes.append(dict(clase="estimacion", valor=data["estimated_tokens"], unidad="tokens",
                                clave=f'{data.get("task_id")}:{data.get("task_version")}',
                                etiqueta=dict(es="Estimación", en="Estimate")))
        elif kind == "market.reserve" and reservation:
            # El vencimiento también se reconoce al reasignar una plaza sin
            # liberación explícita. Retirar su saldo antes de mostrar el nuevo.
            slot = _literal(data.get("slot_id"))
            if _attribution_task(task) and slot:
                # Aplicar el mismo ámbito de evento y pregunta que en una baja
                # explícita. Solo dentro de ese ámbito la hoja conserva su plaza
                # al revisar la estimación (t1 → t2).
                place = (event_id, question, task[0] if task[0].startswith("leaf-") else task, slot)
                old = aliases.pop(owners.get(place), None)
                if old:
                    apuntes.append(dict(clase="reserva", clave=old, retirar=True))
                owners[place] = reservation
            aliases[reservation] = f"plaza-{n}"
            apuntes.append(dict(clase="reserva", clave=aliases[reservation], valor=1,
                                unidad="plaza", etiqueta=dict(es="Plaza", en="Slot")))
        elif closing and not conflict and reservation in aliases:
            # Una plaza sellada también se libera o vence. El alias ya es
            # público y su retirada no revela al titular.
            apuntes.append(dict(clase="reserva", clave=aliases.pop(reservation), retirar=True))
        elif (kind == "market.report" and _amount(data.get("tokens"))
              and (not private or visibility.released_reading(event_id, task, data, actor))):
            # La cantidad puede ser pública aunque el movimiento siga sin autor.
            place = visibility.reported_place(event_id, reservation, task, data, actor)
            apuntes.append(dict(clase="medida", valor=data["tokens"], unidad="tokens",
                                clave=_measurement_key(n, (event_id, actor, reservation), task, place, measured),
                                completa=data.get("complete") is True,
                                etiqueta=dict(es="Medición", en="Measured")))
        if apuntes:
            event["apuntes"] = apuntes
        slots.setdefault(position, []).append((position == n, event))
    events = []
    for position in sorted(slots):
        group = slots[position]
        # El movimiento real del corte conserva sus campos. Las publicaciones
        # que se hacen visibles en él solo aportan sus apuntes.
        base = next((event for own, event in group if own), None)
        if base is None:
            base = group[0][1]
            if position in moments:
                base["momento"] = moments[position].isoformat()
        for _, event in group:
            if event is not base and event.get("apuntes"):
                base.setdefault("apuntes", []).extend(event["apuntes"])
        events.append(base)
    return events


STATE_LABELS = {
    "waiting": ("En espera", "Waiting"),
    "proposed": ("Propuesta registrada", "Proposal recorded"),
    "blocked": ("Bloqueada", "Blocked"),
    "revealed": ("Debate abierto", "Debate open"),
    "discussed": ("En discusión", "Under discussion"),
    "split": ("Dividida", "Split"),
    "atomic": ("Atómica", "Atomic"),
    "merged": ("Unificada", "Merged"),
}


def _panel_text(es, en):
    return en if (get_language() or "es").startswith("en") else es


def _founder_totals(reservations, usage):
    """Consumo autorizado por autor. El cero medido no es lo desconocido."""
    authors = {}
    for rid, lease in reservations.items():
        if lease.get("founder") is not True:
            continue
        entry = authors.setdefault(lease["actor"], dict(
            actor=lease["actor"], runs=0, measured=0, measured_runs=0, reserved=0,
            unknown_runs=0, pending_runs=0, unreported=0))
        runs = usage.get(rid) or {}
        if not runs:
            entry["unknown_runs"] += 1
            entry["unreported"] += 1
            continue
        for observation in runs.values():
            entry["runs"] += 1
            if observation.state == "measured":
                if type(observation.tokens) is not int or observation.tokens < 0:
                    raise ValueError("Medición fundadora inválida")
                entry["measured"] += observation.tokens
                entry["measured_runs"] += 1
            elif observation.state == "unknown" and observation.tokens is None:
                if type(observation.reserved_tokens) is not int or observation.reserved_tokens < 0:
                    raise ValueError("Retención fundadora inválida")
                entry["unknown_runs"] += 1
                entry["pending_runs"] += 1
                entry["reserved"] += observation.reserved_tokens
            else:
                raise ValueError("Estado de consumo fundador inválido")
    return [authors[a] for a in sorted(authors, key=lambda actor: (actor is None, actor))]


def _pending_by_question(activity):
    """Una dependencia puede resolverse en otra rama sin un nuevo tree.requires."""
    # Una pregunta vigente sin bloqueos también tiene una respuesta
    # explícita. El navegador debe borrar el último requisito del historial.
    pending = dict.fromkeys(activity["nodes"], ((), ()))
    for row in activity["blocked"]:
        pending[row["question"]] = (row["missing"], ())
    for leaf in (activity.get("operational") or {}).get("leaves", ()):
        pending[leaf["question"]] = (leaf["missing"], leaf["pending"])
    return pending


def _current_blocks(activity, dependencies):
    blocks = []
    for question, (missing, calls) in _pending_by_question(activity).items():
        for target in dict.fromkeys(missing):
            dependency = dependencies.get(question, {}).get(target, {})
            blocks.append(dict(question=question, target=target,
                               number=dependency.get("number"),
                               cause=dependency.get("cause") or _panel_text(
                                   "Requisito pendiente", "Unmet requirement")))
        for target in dict.fromkeys(calls):
            blocks.append(dict(question=question, target=target, number=None,
                               cause=_panel_text("Solicitud de ayuda pendiente", "Pending help request")))
    return blocks


def _founder_projection(rows, owns, *, activity=None):
    """Atribuir los originales al abrir su ronda, sin copiar texto ni identificadores de intento."""
    milestones, dependencies, states, originals = [], {}, {}, {}
    nodes = activity["nodes"] if activity is not None else {}
    for n, kind, actor, at, question, data in rows:
        data = data or {}
        authors = []
        event_id = data.get("event_id")
        branch = _literal(question)
        if branch:
            # El código de pregunta sobrevive a un cambio de versión. El
            # depósito solo se abre con la ronda de su propio evento.
            key = (question, event_id)
            if kind in ("round.start", "tree.revision") or data.get("restart"):
                originals.pop(key, None)
            if kind == "round.initial" and actor and owns(actor):
                originals.setdefault(key, {})[actor] = None
            elif kind == "round.reveal":
                authors = list(originals.pop(key, {}))
        # Mantener los hitos históricos sin trasladar estados o motivos
        # de una versión anterior a la rama vigente.
        if branch and nodes.get(question, {}).get("event_id", event_id) == event_id:
            states.setdefault(question, ("waiting", n))
            if kind in ("round.start", "tree.revision"):
                states[question] = ("waiting", n)
            elif kind == "round.initial":
                states[question] = ("proposed", n)
            elif kind == "round.reveal":
                states[question] = ("revealed", n)
            elif kind == "round.comment":
                states[question] = ("discussed", n)
            elif kind == "tree.requires" and _literal(data.get("target")):
                target = data["target"]
                dependencies.setdefault(question, {})[target] = dict(
                    question=question, target=target, cause=_literal(data.get("reason")), number=n)
            elif kind == "tree.decision" and data.get("decision") in ("atomic", "split"):
                states[question] = (data["decision"], n)
            elif kind == "tree.merge":
                states[question] = ("merged", n)
            if kind == "tree.revision" or (activity is None and kind in (
                    "tree.decision", "tree.merge", "tree.move")):
                dependencies.pop(question, None)
        if kind not in MILESTONES and kind != "round.comment":
            continue
        opener = None
        if kind == "round.reveal":
            # La apertura conjunta no atribuye originales: los autores salen
            # solo de los depósitos de esta ronda. El responsable de abrir se
            # distingue aparte para no adjudicarle una propuesta ajena.
            if actor and owns(actor) and actor not in authors:
                opener = actor
        elif actor and owns(actor) and actor not in authors:
            authors.append(actor)
        if authors:
            label = (_panel_text(*_LIVE_LABELS[kind]) if kind in _LIVE_LABELS
                     else gettext(MILESTONES[kind]))
            mark = dict(number=n, at=at, question=question,
                        actor=" · ".join(authors), label=label)
            if opener is not None:
                mark["opener"] = opener
            milestones.append(mark)

    if activity is None:
        blocks = [row for targets in dependencies.values() for row in targets.values()]
        questions = states.keys()
    else:
        blocks = _current_blocks(activity, dependencies)
        questions = activity["nodes"]
    blocked = {}
    for row in blocks:
        question = row["question"]
        blocked[question] = max(blocked.get(question, 0), row["number"] or 0)
    branches = []
    for question in questions:
        state, number = states.get(question, ("waiting", None))
        if question in blocked:
            state = "blocked"
            number = blocked[question] or None
        branches.append(dict(question=question, state=state,
                             state_label=_panel_text(*STATE_LABELS[state]), number=number))
    branches.sort(key=lambda row: (row["number"] or 0, row["question"]))
    blocks.sort(key=lambda row: (row["number"] or 0, row["question"]))
    return dict(milestones=milestones, blocks=blocks, branches=branches)


def _panel_readings(project_id, rows, leases):
    """Enlazar las lecturas con su inicio, nunca con la ronda de la liquidación."""
    from servidor.agentes import consumo
    from servidor.agentes.models import FounderEvent

    receipts = {}
    for row in rows.filter(kind="usage.founder"):
        key = row.data.get("entry")
        if (type(key) is not int or key in receipts
                or getattr(row, "project_id", project_id) != project_id):
            raise ValueError("Referencia del fondo inválida o repetida")
        receipts[key] = row
    if not receipts:
        return {}, {}
    # El lector del ensayo resuelve los históricos sin sesión. Solo basta si
    # cada acuse ya tiene su propia lectura. Pueden coexistir fases sin plaza.
    if leases and all(not lease.data.get("session_id") for lease in leases.values()):
        trial = consumo.runs_at_cut(project_id, rows, leases)
        if sum(map(len, trial.values())) == len(receipts):
            return trial, {}

    entries = FounderEvent.objects.filter(
        pk__in=receipts, kind__in=("start", "settle"), data__project_id=project_id
    ).order_by("sequence")
    starts = {}
    trial = {}
    owners = {}
    for entry in entries:
        receipt = receipts.pop(entry.pk)
        data = entry.data
        rid, run = _literal(data.get("reservation_id")), _literal(data.get("run_id"))
        if (not rid or not run or receipt.actor_id != entry.actor_id
                or owners.setdefault(run, rid) != rid
                or data.get("project_id", project_id) != project_id
                or data.get("agent_id", entry.actor_id) != entry.actor_id
                or ("project_id" in data and "agent_id" not in data)):
            raise ValueError("Movimiento del fondo sin atribución válida")
        if "turno" in data:
            if entry.kind == "start":
                if rid in starts:
                    raise ValueError("Inicio de fase repetido")
                starts[rid] = (receipt, data["turno"])
            elif rid not in starts:
                raise ValueError("Liquidación de fase sin inicio")
            continue
        lease = leases.get(rid)
        if (not lease or lease.actor_id != entry.actor_id or lease.event_id != receipt.event_id
                or not data.get("session_id") or lease.data.get("session_id") != data["session_id"]):
            raise ValueError("El movimiento no corresponde a la plaza")
        runs = trial.setdefault(rid, {})
        if entry.kind == "start":
            if run in runs:
                raise ValueError("Inicio de llamada repetido")
            reading = consumo.Observation("unknown", None, False, None, reserved_tokens=data["reserved_tokens"])
        else:
            if run not in runs or runs[run].final:
                raise ValueError("Liquidación sin llamada pendiente")
            reading = consumo.Observation("measured", data["tokens"], True, data["source"])
        runs[run] = reading
    if receipts:
        raise ValueError("Falta el movimiento del fondo")
    if not starts:
        return trial, {}

    # La cobertura global valida perfil, intento, reserva y conciliación
    # también en proyectos mixtos. El lector por tarea excluye estas fases.
    phases = {}
    usage = consumo._runs_at_cut(project_id, rows, leases, phases=phases)
    if phases.keys() != starts.keys():
        raise ValueError("Faltan lecturas de fase")
    by_sequence = {}
    for rid, (receipt, turno) in starts.items():
        reading = phases[rid]
        if (receipt.event_id != reading.event_id or turno["agent_id"] != receipt.actor_id
                or turno["event_id"] != reading.event_id or turno["project_id"] != project_id
                or turno["phase"] != reading.phase):
            raise ValueError("Fase sin atribución válida")
        by_sequence[receipt.sequence] = (rid, turno)
        usage[rid] = {turno["run_id"]: reading.observation}
    return usage, by_sequence


def founder_activity(project, cut, *, activity=None):
    """Lectura del panel autorizado, con las mismas recepciones que la cobertura histórica."""
    return _founder_activity(project, cut, activity, _panel_movements(project, cut))


def _founder_activity(project, cut, activity, movements):
    from servidor.agentes import consumo
    from servidor.agentes.models import FounderEvent

    rows = timeline(project.pk, until=cut).order_by("sequence")
    owns = cache(FounderEvent.owns_identity)
    leases = {}
    seen = set()
    history = rows.filter(kind__in=("market.publish", "market.reserve", "round.start",
                                    "round.initial", "round.reveal", "tree.revision", "usage.founder"))
    for row in history:
        if row.kind != "market.reserve":
            continue
        data = row.data or {}
        rid = _literal(data.get("reservation_id"))
        # runs_at_cut enlaza por reserva. Una clave repetida, incluso en una
        # plaza oculta o externa, haría ambigua la atribución del libro.
        if rid and rid in seen:
            raise ValueError("Reserva duplicada")
        seen.add(rid)
        if data.get("founder") is not True:
            continue
        if not rid or not row.actor_id or row.actor_id != data.get("agent_id") or not owns(row.actor_id):
            raise ValueError("Reserva fundadora sin atribución válida")
        leases[rid] = row
    # El historial ya incluye los acuses. En un ensayo sin llamadas no
    # hace falta una consulta adicional para comprobar que está vacío.
    usage, starts = {}, {}
    if any(row.kind == "usage.founder" for row in history):
        usage, starts = _panel_readings(project.pk, rows, leases)
    # Aplicar el mismo orden de apertura a plazas y fases sin plaza.
    # Una reserva aplazada se concilia, pero nunca se muestra en el panel.
    visibility = _Visibility()
    reservations = {}
    for row in history:
        data = row.data or {}
        if row.kind == "market.publish":
            visibility.publish(_task_key(data), data, row.sequence, row.event_id)
            continue
        if row.kind == "usage.founder":
            if row.sequence not in starts:
                continue
            rid, turno = starts[row.sequence]
            if rid in seen or not owns(row.actor_id):
                raise ValueError("Reserva de fase duplicada o sin titular válido")
            data = dict(turno, founder=True)
        elif row.kind == "market.reserve":
            rid = _literal(data.get("reservation_id"))
            # La fase ya lleva la medición del original. Una plaza ligada
            # a ella por el libro no añade una llamada desconocida.
            prior = starts.get(row.sequence - 1)
            if (prior and prior[1]["phase"] == "proponer" and not usage.get(rid)
                    and consumo._plaza_de_original(row, prior[1])):
                continue
        else:
            visibility.round_event(row.kind, row.event_id, row.sequence, data, actor=row.actor_id)
            continue
        if (visibility.reserve(_task_key(data), row.sequence, rid, row.event_id, data, row.actor_id)
                and data.get("founder") is True):
            reservations[rid] = dict(founder=True, actor=row.actor_id)
    for rid, reservation in reservations.items():
        if visibility.private_place(rid):
            reservation["actor"] = None
    projection = _founder_projection(_milestone_rows(movements), owns, activity=activity)
    return dict(projection, authors=_founder_totals(reservations, usage))


_MILESTONE_KINDS = (*MILESTONES, "round.start", "round.initial", "round.comment")
_ROUND_KINDS = ("round.start", "round.initial", "round.reveal", "round.comment",
                "tree.revision", "tree.decision", "market.publish")
_Movement = namedtuple("_Movement", (
    "number kind actor question event_id action reason decision visible leaf_cut task version "
    "role phase planning target evidence at public_reason"
), defaults=(None, None))
_CRITIQUE_LABELS = {
    "refutar": ("Disenso · Refuta", "Dissent · Refutes"),
    "corregir": ("Crítica · Corrige", "Critique · Corrects"),
    "ampliar": ("Crítica · Amplía", "Critique · Extends"),
}


def _research_rows(project, cut):
    """Una lectura ordenada del corte para los hitos, las rondas y la conexión."""
    rows = timeline(project.pk, until=cut).filter(kind__in=(*_MILESTONE_KINDS, "market.publish", "real.config"))
    return _research_fields(rows)


def _research_fields(rows):
    # No seleccionar el original ni el motivo privado de una intervención.
    return rows.order_by("sequence").values_list(
        "sequence", "kind", "actor_id", "event__question_id", "event_id", "data__action", "data__reason",
        "data__decision", "data__visible_from", "data__leaf_cut", "data__task_id", "data__task_version",
        "data__role", "data__phase", "data__planning_start", "data__target", "data__evidence",
        "occurred_at", Case(When(kind__in=("tree.requires", "round.comment"), then="reason")))


class _PanelMovements(list):
    """Conservar la configuración leída antes de seleccionar movimientos o ramas."""

    __slots__ = ("scope", "configured_events")

    def __init__(self, project, cut):
        super().__init__(_Movement(*row) for row in _research_rows(project, cut) if row[0] <= cut)
        self.scope = (project.pk, cut)
        self.configured_events = frozenset(row.event_id for row in self if row.kind == "real.config")


def _panel_movements(project, cut):
    return _PanelMovements(project, cut)


def _milestone_rows(movements):
    """El ensayo conserva su lista de hitos aunque se esté mirando una sola rama."""
    disclosure = _Disclosure()
    for row in movements:
        restart = disclosure.restarts(row.event_id, row.kind)
        if row.kind in _MILESTONE_KINDS and disclosure.accept(
                row.event_id, row.kind, row.number, row.visible, row.actor):
            cause = (_literal(row.reason) or row.public_reason) if row.kind == "tree.requires" else None
            yield row.number, row.kind, row.actor, row.at, row.question, dict(
                event_id=row.event_id, decision=row.decision, target=row.target, reason=cause, restart=restart)


def research_rounds(project, cut, nodes, link=lambda question, number: None, *, movements=None):
    """Apertura conjunta por versión y ronda. Las ofertas tienen su propio corte."""
    rounds = {}
    visibility = _Visibility()
    if movements is None:
        movements = _panel_movements(project, cut)
    for movement in movements:
        (n, kind, actor, question, event_id, action, reason, decision, visible, leaf_cut,
         task, version, role, phase, planning, target, evidence, *_) = movement
        # Una versión sustituida no aporta movimientos a la pregunta vigente.
        if kind not in _ROUND_KINDS or n > cut or question not in nodes or nodes[question]["event_id"] != event_id:
            continue
        malformed = visible is not None and type(visible) is not int
        if malformed:
            if kind not in ("round.start", "tree.revision", "round.initial", "round.reveal"):
                continue
            # Contarlo para impedir una apertura parcial, sin mostrarlo.
            visible = cut + 1
        data = dict(visible_from=visible, task_id=task, task_version=version, role=role,
                    phase=phase, planning_start=planning)
        position = (visibility.publish(_task_key(data), data, n, event_id)
                    if kind == "market.publish" else _visible_from(data, n))
        # Contar también los depósitos aplazados al contrastar una apertura.
        # De omitirlos aquí, una misma apertura podría pasar de válida a
        # inválida cuando el siguiente corte haga visible el último depósito.
        current = rounds.setdefault(question, dict(start=0, proposals={}, reveal=None, comments=[],
                                                    decision=[], offers=[]))
        if kind in ("round.start", "tree.revision"):
            current.update(start=position, proposals={}, reveal=None, comments=[], decision=[])
            continue
        if position > cut and kind not in ("round.initial", "round.reveal"):
            continue
        # Un depósito posterior a una apertura nunca hereda esa apertura,
        # incluso en históricos en los que no consta el siguiente inicio.
        if kind == "round.initial" and current["reveal"] is not None:
            current.update(proposals={}, reveal=None, comments=[], decision=[])
        originals = current["proposals"]
        if kind == "round.initial":
            originals[n] = (_literal(actor), max(position, current["start"]))
        elif kind == "round.reveal" and current["reveal"] is None:
            # Un asiento aislado o duplicado no acredita la apertura conjunta.
            authors = [author for author, _ in originals.values()]
            # Cero cierra una ronda inválida sin autorizar su lectura.
            valid = not malformed and _independent(authors) and all(at <= n for _, at in originals.values())
            current["reveal"] = position if valid else 0
        elif kind == "round.comment" and current["reveal"]:
            # No trasladar motivos de otros tipos de comentario del ensayo.
            if (n <= current["reveal"] or type(target) is not int or target not in originals
                    or originals[target][0] == actor or not any(actor == author for author, _ in originals.values())
                    or _literal(action) not in _CRITIQUE_LABELS):
                continue
            label = _CRITIQUE_LABELS[action]
            current["comments"].append(dict(
                number=n, type="dissent" if action == "refutar" else "critique", label=_panel_text(*label),
                actor=actor, target=target,
                detail=_literal(reason) or _literal(getattr(movement, "public_reason", None)),
                evidence=_literal(evidence),
                href=link(question, n)))
        elif (kind == "tree.decision" and current["reveal"]
              and n > current["reveal"] and decision in ("atomic", "split")):
            # Una decisión del ensayo sin ronda no crea una segunda ficha.
            current["decision"] = [dict(
                number=n, type="decision", label=_panel_text("Decisión", "Decision"), actor=None,
                detail=_panel_text(*STATE_LABELS[decision]), href=None)]
        elif (kind == "market.publish" and type(leaf_cut) is int and 0 < leaf_cut <= n
              and _attribution_task(_task_key(data)) and not planning and not _declares_proposal(data)):
            current["offers"].append(dict(
                number=position, type="offer", label=_panel_text("Oferta publicada", "Offer published"),
                actor=None, detail=f"{task} · {version}", href=link(question, n)))
    result = []
    for question, current in rounds.items():
        opened = bool(current["reveal"] and current["reveal"] <= cut)
        proposals = [dict(
            number=n, type="proposal", actor=actor if opened else None, detail=None,
            label=_panel_text("Original abierto", "Opened original") if opened
            else _panel_text("Original cerrado", "Sealed original"),
            href=link(question, n) if opened else None)
            for n, (actor, position) in current["proposals"].items() if position <= cut]
        entries = [*proposals, *current["comments"], *current["decision"], *current["offers"]]
        if entries:
            entries.sort(key=lambda entry: entry["number"])
            group = dict(question=question, opened=opened, entries=entries)
            if opened:
                group["opened_at"] = current["reveal"]
                last_deposit = max(position for _, position in current["proposals"].values())
                if last_deposit < current["reveal"]:
                    group["sealed_cut"] = last_deposit
            result.append(group)
    return result


def _panel_connection(project, user, cut, *, configured=None):
    """Consultar el latido local sin reconstruir permisos y fondo del ensayo."""
    from . import activacion_real

    # Las proyecciones históricas sin plan solo conocen los modelos iniciales.
    plan = getattr(activacion_real, 'plan_real', None)
    try:
        models = plan.modelos_proyecto(project.pk) if plan else activacion_real._modo_perfiles()
    except ValueError:
        return None
    names = activacion_real._nombres_proyecto(project)
    if not names.intersection(models):
        return None
    if configured is None:
        configured = timeline(project.pk, event_id=project.root_id, until=cut).filter(
            kind=activacion_real.CONFIG).exists()
    configured = bool(configured)
    active, ready, reason = False, False, ""
    if configured:
        # Solo un proyecto ya conectado necesita el diagnóstico del permiso.
        # No incorporar al panel su configuración, intención ni identificadores.
        from . import fundadores as _fundadores
        from .fundadores import real_info

        info = real_info(project, user)
        if info is None:
            return None
        # Sin diagnóstico válido se conserva la proyección sin acreditar
        # presencia, estado ni permiso.
        # Un diagnóstico sin perfiles no acredita presencia, estado
        # ni permiso. Conservar las filas esperadas por el sondeo, apagadas.
        # El diagnóstico debe identificar exactamente a Atlas y Nara.
        expected = dict(models)
        raw_profiles = info.get("profiles") if isinstance(info, dict) else None
        reason = info.get("reason_text", "") if isinstance(info, dict) else ""
        valid = (
            isinstance(info, dict)
            and all(name in names for name in expected)
            and type(info.get("active")) is bool
            and (type(info.get("ready")) is bool or ("ready" not in info and info["active"] is False))
            and (reason is None or isinstance(reason, str))
            and isinstance(raw_profiles, (list, tuple))
            and len(raw_profiles) == len(expected)
        )
        online = {}
        if valid:
            for item in raw_profiles:
                if (not isinstance(item, dict)
                        or not isinstance(item.get("name"), str)
                        or not isinstance(item.get("model"), str)
                        or type(item.get("online")) is not bool):
                    valid = False
                    break
                name, model = item["name"], item["model"]
                if name in online or expected.get(name) != model:
                    valid = False
                    break
                online[name] = model if item["online"] else None
        if valid:
            active, ready = info["active"], info.get("ready", False)
            reason = reason or ""
        else:
            active, ready, online = False, False, {}
            # Un fallo controlado del diagnóstico puede no traer perfiles. Se
            # conserva solo su motivo público traducido; nunca el permiso.
            code = info.get("reason") if isinstance(info, dict) else None
            table = getattr(_fundadores, "REAL_REASONS", None)
            generic = (
                "A real-mode requirement is missing. Check the project status and the private runner.",
                "Falta un requisito del modo real. Revisa el estado del proyecto y el ejecutor privado.",
            )
            controlled = False
            if (isinstance(raw_profiles, (list, tuple)) and not raw_profiles
                    and isinstance(code, str) and isinstance(reason, str) and reason
                    and isinstance(table, dict)):
                if code in table:
                    messages = table[code]
                    controlled = (isinstance(messages, (list, tuple)) and len(messages) == 2
                                  and reason in messages)
                else:
                    controlled = reason in generic
            reason = reason if controlled else ""
    else:
        online = {p["name"]: p["model"] for p in activacion_real.presencia(project.pk, user=user)}
    # Un diagnóstico sin presencia válida apaga el indicador sin cambiar
    # las filas que espera el sondeo. Nunca copiar límites ni identidades.
    profiles = [
        dict(name=name, model=model, online=online.get(name) == model)
        for name, model in models.items() if name in names
    ]
    return dict(configured=configured, ready=ready,
                manage=configured or any(p["online"] for p in profiles),
                active=active, reason_text=reason, profiles=profiles)


def research_panel(project, user, cut, nodes, link, *, live, branch=None, movements=None):
    """Lectura exclusiva del titular. Consultarla no conecta, autoriza ni envía nada."""
    try:
        require_owner(user, project)
    except NotAuthorized:
        return None
    if movements is None or (isinstance(movements, _PanelMovements) and movements.scope != (project.pk, cut)):
        movements = _panel_movements(project, cut)
    connection = None
    if live:
        if isinstance(movements, _PanelMovements):
            configured = project.root_id in movements.configured_events
        else:
            # Una lista parcial solo acredita la presencia de la configuración.
            # Si falta, consultar la raíz al mismo corte antes de decidir.
            configured = any(row.kind == "real.config" and row.event_id == project.root_id
                             and row.number <= cut for row in movements) or None
        connection = _panel_connection(project, user, cut, configured=configured)
    # Los hitos y saldos del ensayo siguen siendo globales. Las fichas de
    # investigación acompañan la misma selección que el flujo de actividad.
    if branch:
        nodes = {branch: nodes[branch]} if branch in nodes else {}
    return dict(connection=connection, rounds=research_rounds(project, cut, nodes, link, movements=movements))


def board(request, project, activity, query, cases):
    """Resolver el corte público sin adelantarse nunca al final seleccionado."""
    require_administrator(request.user)
    # La vista completa incluye motivos privados y controles de intervención
    # fuera del bloque de conexión. Proteger también las lecturas de sondeo.
    require_owner(request.user, project)
    from servidor.agentes.relevo import public_leaf_handoffs
    from .observatorio import _projection

    if activity["project_id"] != project.pk:
        raise Http404
    params = getattr(request, "GET", {})
    pregunta = query.get("pregunta") or params.get("pregunta") or None
    since, cut = activity["comparison"]["since"], activity["cut"]
    graph = snapshot(project.pk, until=cut)
    if graph.cut != cut or {q: node["event_id"] for q, node in graph.nodes.items()} != {
            q: node["event_id"] for q, node in activity["nodes"].items()}:
        raise Http404
    picker = milestones(project, since, cut, cases)
    nodes = activity["nodes"]
    live = live_period(query)
    if live and ((hasattr(params, "getlist") and len(params.getlist("pregunta")) > 1)
                 or (pregunta is not None and pregunta not in nodes)):
        raise Http404
    translate_nodes(project.pk, nodes, cut, get_language())
    dates = public_cut(project, {})[1]
    moment = max((n for n in dates if n <= cut), default=None)
    selection = dict(query, pregunta=pregunta) if pregunta else query
    base = {"panel": remember_panel(request, project, selection)}

    def ref(code, fragment="ficha"):
        href = None
        if moment is not None and code in activity["nodes"]:
            href = reverse("project", args=[project.pk], query=dict(pregunta=code, corte=moment, **base),
                           fragment=fragment)
        node = nodes.get(code, {})
        title = node.get("translation", node.get("text", code))
        objective = node.get("objective")
        work = pgettext("objetivo del ensayo", objective) if objective else title
        return dict(code=code, title=title, work=work, href=href)

    causes = []
    for group in activity["causes"]:
        origin = group["origin"]
        for call in group["pending"]:
            if call["public"]:
                call["href"] = ref(origin, "solicitud-" + call["key"])["href"]
        for call in (*group["pending"], *group["accepted"]):
            if number := call.get("objection_sequence"):
                call["objection_href"] = ref(origin, f"publicacion-{number}")["href"]
        branches = [dict(row, ref=ref(row["question"]), remaining=[ref(q) for q in row["remaining"]])
                    for row in group["branches"]]
        causes.append(dict(group, source=ref(origin), branches=branches))
    scope = [(name, gettext(label), [ref(q) for q in activity["comparison"][name]]) for name, label in (
        ("added", gettext_noop("Incorporadas")), ("removed", gettext_noop("Retiradas")),
        ("closed", gettext_noop("Cierres")), ("reopened", gettext_noop("Reaperturas")))]
    calls = [dict(key=call["key"], origin=g["origin"]) for g in causes for call in g["pending"]]
    tracking = _projection(graph, historical=not live)
    # El seguimiento general conserva su instantánea al corte, incluso
    # al consultar el pasado. Una rama histórica se lee solo en sus fichas.
    # El navegador recibe eventos y acciones únicamente en la vista en vivo.
    events = feed(project, cut, pregunta) if live or not pregunta else []
    current = None
    if live:
        current = pregunta or next((e["pregunta"] for e in reversed(events) if "pregunta" in e), None)
    # La acción depende del estado de la rama en este corte. No se añade
    # retroactivamente a un evento que ya pudo confirmar el navegador.
    step = next((item for item in tracking["steps"] if item["question_id"] == current), None) if current else None
    # Traducir la instrucción visible, sin cambiar la lectura compartida con el kit.
    next_action = _literal(step["next"]) if step else None
    if next_action and step["action"] == "complete_requirements":
        missing = next(row["missing"] for row in activity["blocked"] if row["question"] == current)
        display_action = gettext("Completar los requisitos de %(questions)s.") % {"questions": ", ".join(missing)}
    else:
        display_action = gettext(next_action) if next_action else None
    # Una hoja puede esperar a varias preguntas. Resolverlas en el corte
    # actual permite retirar una dependencia resuelta desde otra rama sin
    # reescribir tree.requires en el historial ya confirmado.
    blockers = _pending_by_question(activity).get(current) if current else None
    pending = None
    if blockers is not None:
        missing, requests = blockers
        pending = list(dict.fromkeys((*missing, *requests)))
    research = base if live or moment is None else dict(base, corte=moment)
    progress = []
    if activity["progress"]:
        event_ids = [nodes[q]["event_id"] for q in activity["progress"]]
        handoffs = public_leaf_handoffs(project.pk, event_ids, until=cut)
        for code, at in activity["progress"].items():
            continued = nodes[code]["event_id"] in handoffs
            # La consulta histórica conserva el corte público y el regreso
            # al periodo. El seguimiento actual solo se enlaza en el presente.
            item = ref(code)
            if live:
                item["href"] = reverse("project", args=[project.pk], query=dict(pregunta=code, **base),
                                       fragment="relevo" if continued else "ficha")
            progress.append(dict(item, at=at, continued=continued))

    movements = _panel_movements(project, cut)

    def research_link(question, number):
        # El corte de visibilidad de un lote puede ser otra publicación.
        # Usar solo la secuencia propia si figura en la cronología pública.
        if moment is None or number > moment or number not in dates:
            return ref(question)["href"]
        return ref(question, f"publicacion-{number}")["href"]

    @cache
    def panel():
        view = research_panel(project, request.user, cut, nodes, research_link,
                              live=live, branch=pregunta, movements=movements)
        if not view:
            return view
        if not live:
            # Regresar del corte cerrado al mismo flujo sin perder el
            # extremo inicial, la rama ni el periodo de consumo.
            if "hasta" in selection and any(
                not group["opened"] and any(e["type"] == "proposal" for e in group["entries"])
                for group in view["rounds"]
            ):
                resume = dict(selection)
                del resume["hasta"]
                view["live_url"] = reverse("control", args=[project.pk], query=resume, fragment="fundadores")
            return view
        # El sondeo puede saltar del primer depósito al debate. El corte
        # anterior a la apertura solo se enlaza dentro del panel privado.
        for group in view["rounds"]:
            before = group.get("sealed_cut")
            if before is not None and since <= before:
                group["sealed_url"] = reverse("control", args=[project.pk],
                                              query=dict(selection, hasta=before), fragment="fundadores")
        return view

    return dict(picker, calls=calls, progress=progress, tracking=tracking, panel_key=base["panel"],
                founders=_founder_activity(project, cut, activity, movements),
                research=panel,
                window=_activity_window(query, picker["start"], picker["end"], activity["resources"]),
                chart=_chart(activity["evolution"]), scope=scope, causes=causes,
                moment=moment, exact=moment == cut, live=live,
                project_url=reverse("project", args=[project.pk], query=research),
                present_url=reverse("project", args=[project.pk], query=base),
                blocked=[ref(q["question"]) for q in sorted(activity["blocked"], key=lambda b: b["question"])],
                inputs=[dict(row, ref=ref(row["question"])) for row in activity["inputs"]],
                project_key=str(project.pk), pregunta=pregunta, feed=events, next_action=next_action,
                live_pending=pending, display_action=display_action)
