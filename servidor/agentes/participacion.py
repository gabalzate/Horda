"""T031. Un canal de ensayo por versión, con permisos del anfitrión y datos persistentes.

La sesión y los retos se conservan en el anfitrión durante el ensayo. Desconectar
el transporte no lo reinicia. No se montan estas rutas en el portal público.
"""
from collections.abc import Callable, Mapping
from contextlib import ExitStack, contextmanager, nullcontext
from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
import time
from types import MappingProxyType
from uuid import UUID

from django.core.exceptions import PermissionDenied
from django.db import DatabaseError, transaction
from django.views.decorators.debug import sensitive_variables

from kit.nucleo.envios import DeliveryRef, DeliveryScope
from servidor.administracion.fuentes import SourceInputError, report_address
from servidor.administracion.models import Project, PublicSource
from servidor.administracion.moderacion import channel_restricted
from servidor.administracion.proyectos import require_administrator
from servidor.conocimiento import hallazgos
from servidor.investigacion.acciones import append, editing, text, timeline
from servidor.investigacion.grafo import snapshot
from servidor.investigacion.rondas import planning_permit
from servidor.telemetria.registro import first_expiry
from . import canales, consumo, fundadores, memoria, mercado, relevo
from .acreditacion import AccreditedTrial, _encode
from .almacen_pendientes import DatabasePendingStore
from .contrato import Rejected, TrialService, _text
from .models import AgentReportConsent, AgentReportPrompt, FounderEvent
from .pendientes import PendingStore


def leaf_offers(project_id, *, session, until=None, now=None):
    """Lectura local previa a la admisión. El anfitrión fija el perfil de consulta.

    No enviar al cliente las plazas, los identificadores de reserva ni los
    datos del participante. O01 sigue consultando un solo evento del proyecto.
    Al pedir un corte sin inyectar hora, conservar el reloj registrado de las plazas.
    """
    graph = snapshot(project_id, until=until)
    if until is not None and graph.cut != until:
        raise ValueError("Corte de ensayo desconocido")
    return leaf_offers_at(graph, session=session, now=now, recorded=until is not None and now is None)


def leaf_offers_at(graph, *, session, now=None, recorded=False):
    """Proyectar solo los campos públicos de las ofertas del grafo leído por el anfitrión."""
    offers = mercado.recommendations_at(graph, session=session, now=now, recorded=recorded)
    fields = ("question_id", "event_id", "leaf_cut", "task_id", "task_version", "target_version",
              "skill", "role", "estimated_minutes", "estimated_tokens")
    return dict(project_id=graph.project_id, leaves=[
        {key: offer[key] for key in fields} for offer in offers if "leaf_cut" in offer
    ])


@dataclass(frozen=True)
class FounderRun:
    """Una llamada de ensayo aprobada fuera del transporte para una plaza exacta."""
    task_id: str
    task_version: str
    role: str
    slot_id: str
    run_id: str
    maximum_tokens: int
    margin: int
    reason: str


@dataclass(frozen=True)
class Admission:
    session: mercado.Session
    tracking_url: str | None
    task_id: str
    authorize: Callable[..., bool]
    founder: FounderRun | None
    work_until: float
    expires_at: float
    leaf: Mapping | None = None
    recovery_ref: DeliveryRef | None = None

    def check_leaf(self, task):
        """Una nueva versión de la misma tarea requiere otra elección del participante."""
        if self.leaf is not None and ("planning_start" in task
                                      or any(task.get(k) != v for k, v in self.leaf.items())):
            raise Rejected("permission_denied")


class ConnectedTrial(AccreditedTrial):
    """O02 identifica. El anfitrión admite por separado una tarea y su alcance local."""

    def __init__(self, project_id, event_id, *, clock=time.time, kit_versions=("0.4.0",),
                 pending_store: PendingStore | None = None, approved_evidence=()):
        super().__init__(project_id, event_id, clock=clock)
        store = DatabasePendingStore() if pending_store is None else pending_store
        self.service = _ProjectService(self, self.service.context["question_id"], kit_versions, store)
        # El anfitrión confirma las entradas de T032 antes de recibir las solicitudes.
        self.service.context["approved_evidence"] = deepcopy(tuple(approved_evidence))

    def founder_progress(self, identity, tracking_id, *, proof):
        """Releer solo el avance propio de una entrada, sin admitir una sesión."""
        signed = dict(tracking_id=tracking_id)
        if (not self.verify_read("founder_progress", signed, proof=proof, identity=identity)
                or not FounderEvent.owns_identity(identity)
                or channel_restricted(self.project_id, self.event_id, identity)):
            raise PermissionDenied
        rows = timeline(self.project_id, event_id=self.event_id).filter(actor_id=identity)
        joined = rows.filter(kind="channel.join", pk=tracking_id).first()
        if not joined or joined.data["author"]["agent_id"] != identity:
            raise PermissionDenied
        link = canales._receipt(joined)["tracking_url"]
        leases = rows.filter(kind="market.reserve", sequence__gt=joined.sequence,
                             data__tracking_url=link, data__founder=True, data__agent_id=identity)
        lease = leases.last()
        if not lease or sha256(lease.data["session_id"].encode()).hexdigest() != joined.data["session_key"]:
            raise PermissionDenied
        rid = lease.data["reservation_id"]
        progress = rows.filter(kind="handoff.progress", sequence__gt=lease.sequence,
                               data__join_sequence=joined.sequence, data__input__reservation_id=rid,
                               data__input__session_id=lease.data["session_id"]).last()
        proposal = None
        if lease.data["role"] == "round_proposal":
            from .planificacion import receipts_match
            if not receipts_match(rows):
                raise Rejected("proposal_conflict")
            binding = rows.filter(kind="planning.receipt", data__reservation_id=rid).first()
            if binding:
                proposal = binding.data["sequence"]
        return dict(tracking_url=link, access="read_only", proposal_sequence=proposal,
                    progress_id=progress.data["input"]["progress_id"] if progress else None)

    def _report_owner(self, sid, actor):
        entry = self.service.admissions.get(sid)
        if (self.service.sessions.get(sid) != actor or sid not in self._profiles
                or sid in self.service.closed or entry and self._clock() >= entry.expires_at
                or FounderEvent.owns_identity(actor)):
            raise PermissionDenied("Se requiere una sesión vigente del agente externo")

    @sensitive_variables()
    def review_report(self, session_id, *, proof, choose):
        """Acceso privado del anfitrión tras O02. No se publica como operación del agente.

        La firma habilita una consulta a la persona. Solo su respuesta en el
        equipo de confianza decide el alta o la baja. Nunca se devuelve el correo.
        """
        with ExitStack() as cleanup:
            with self.service._lock:
                verified = self._prove("review_monthly_report", {"session_id": session_id}, proof)
                if (not verified or verified[1:] != (None, None) or type(session_id) is not str
                        or not callable(choose)):
                    raise PermissionDenied("Falta la acreditación privada para el informe")
                actor = verified[0]
                self._report_owner(session_id, actor)
                contacts = AgentReportConsent.objects.filter(agent_id=actor)
                current = contacts.values_list("pk", flat=True).first()
                pending = None
                if current is None:
                    # Una ausencia no distingue entre «sin solicitud» y «alta y
                    # baja mientras esperaba». Registrar el diálogo antes de
                    # mostrar el estado definitivo, también para otros procesos.
                    marker = AgentReportPrompt.objects.create(agent_id=actor)
                    pending = AgentReportPrompt.objects.filter(agent_id=actor, pk=marker.pk)
                    cleanup.callback(pending.delete)
                    current = contacts.values_list("pk", flat=True).first()

            # No mantener el cerrojo ni una transacción mientras responde la persona.
            choice = choose(current is not None)
            if choice is None:
                return "unchanged"
            if type(choice) is not dict:
                return "invalid"
            with self.service._lock, transaction.atomic():
                self._report_owner(session_id, actor)
                if choice == {"withdraw": "1"}:
                    # La baja invalida también las altas aún en pantalla. Una
                    # solicitud posterior a la mostrada conserva su propia fila.
                    if current is not None:
                        contacts.filter(pk=current).delete()
                    AgentReportPrompt.objects.filter(agent_id=actor).delete()
                    return "changed" if contacts.exists() else "withdrawn"
                if (choice.keys() != {"monthly_report", "report_email"} or choice["monthly_report"] != "1"
                        or type(choice["report_email"]) is not str):
                    return "invalid"
                try:
                    address = report_address(choice, {}, {})
                except SourceInputError:
                    return "invalid"
                if current is not None:
                    return "unchanged" if contacts.filter(pk=current).exists() else "changed"
                # Consumir la marca en la misma transacción que el alta.
                if pending is None or not pending.delete()[0]:
                    return "changed"
                _, created = AgentReportConsent.objects.get_or_create(agent_id=actor, defaults={"email": address})
                return "requested" if created else "changed"

    def _first_session(self, now, registered):
        # O02 y O03 comparten el orden del proyecto con las reservas y entregas.
        # El inicio no depende de una decisión individual de participar en el estudio.
        with editing(self.project_id) as project:
            anchor = timeline(project.pk).filter(kind="study.start").first()
            if not anchor:
                # Serializar con el registro de versiones. No habilitar un registro tardío.
                if registered is not None and self._protocol().pk != registered.pk:
                    registered = None
                anchor = append(project, project.root_id, kind="study.start", actor_id="anfitrión",
                                reason="Primera sesión del ensayo",
                                data=dict(at=int(now), version=registered.version if registered else None))
        self._start_sequence = anchor.sequence
        self._started = anchor.data["at"]
        self._initial_version = anchor.data["version"]

    def _within_period(self, now, deadline, population):
        events = timeline(self.project_id).filter(sequence__gt=self._start_sequence, event_id__in=population)
        if now >= deadline:
            # Una solicitud denegada tampoco puede reabrir el plazo si el reloj retrocede.
            # Guardar solo el límite observado, sin identificar a quien pidió la entrada.
            with editing(self.project_id) as project:
                if first_expiry(events, deadline) is None:
                    append(project, self.event_id, kind="study.expiry", actor_id="anfitrión",
                           reason="Vencimiento del periodo de observación", data=dict(at=deadline))
            return False
        return self._started <= now and first_expiry(events, deadline) is None

    def _record_decision(self, actor, session_id, version, decision, now):
        with editing(self.project_id) as project:
            append(project, self.event_id, kind="study.decision", actor_id=actor,
                   reason="Decisión privada sobre la participación en el ensayo",
                   data=dict(session_key=sha256(session_id.encode()).hexdigest(),
                             founder=FounderEvent.owns_identity(actor), version=version,
                             decision=decision, at=int(now)))
        super()._record_decision(actor, session_id, version, decision, now)

    def accredit_specialty(self, session, *, user, specialty, evaluation):
        """El administrador avala una evaluación local, aparte de la oferta de O02."""
        issuer = require_administrator(user)
        with self.service._lock:
            self.session_profile(session.session_id, session.agent_id)
            entry = self.service.admissions.get(session.session_id)
            if not entry or entry.session != session or self._clock() >= entry.expires_at:
                raise PermissionDenied("Falta la admisión vigente del titular")
            with editing(self.project_id) as project:
                append(project, self.event_id, kind="study.specialty", actor_id=session.agent_id,
                       reason="Especialidad acreditada por el administrador del ensayo",
                       data=dict(session_key=sha256(session.session_id.encode()).hexdigest(),
                                 specialty=text(specialty, "Especialidad", 128).strip().casefold(),
                                 evaluation=text(evaluation, "Evaluación", 128), issuer=issuer,
                                 at=int(self._clock())))

    def admit(self, session, *, task_id, authorize, founder=None, closing_seconds=0, recovery_only=False,
              leaf=None, recovery_ref=None):
        """Fijar la oferta externa del kit. En O05 el permiso incluye el esfuerzo estimado."""
        if (type(session) is not mercado.Session or not callable(authorize)
                or type(recovery_only) is not bool
                or recovery_ref is not None and (not recovery_only or type(recovery_ref) is not DeliveryRef)
                or leaf is not None and (
                    type(leaf) is not dict or founder is not None or recovery_only
                    or leaf.get("event_id") != self.event_id or leaf.get("task_id") != task_id)
                or recovery_only and (session.tokens or founder is not None)
                or type(closing_seconds) is not int or not 0 <= closing_seconds < session.minutes * 60
                or type(task_id) is not str or not task_id.strip()
                or session.questions != frozenset({self.service.question})
                or founder is not None and (type(founder) is not FounderRun or founder.task_id != task_id)):
            raise PermissionDenied("Falta la autorización local de la tarea y pregunta")
        # La oferta y la entrada al canal comparten el bloqueo de la publicación.
        with self.service._lock, (editing(self.project_id) if leaf is not None else nullcontext()):
            sid = session.session_id
            profile = self.session_profile(sid, session.agent_id)
            if sid in self.service.admissions:
                raise PermissionDenied("El alcance ya se fijó al admitir la sesión")
            now = self._clock()
            until = self.service._offer_expiry(sid, now)
            if until is None:
                raise PermissionDenied("La oferta de apertura ya no está vigente")
            offer = self.service.offers[sid]["offer"]
            expires = min(until, now + session.minutes * 60)
            if leaf is not None:
                # El kit añade el proyecto al serializar la fila del catálogo.
                chosen = leaf.copy()
                if chosen.pop("project_id", self.project_id) != self.project_id:
                    raise PermissionDenied("La hoja pertenece a otro proyecto")
                current = leaf_offers(self.project_id, session=session, now=int(now))["leaves"]
                match = next((row for row in current if row == chosen
                              and all(type(chosen[k]) is type(v) for k, v in row.items())), None)
                if match is None:
                    raise PermissionDenied("La hoja elegida ya no está disponible")
                leaf = MappingProxyType(match)
            if (session.skills != frozenset({offer["specialty"]})
                    or session.minutes > offer.get("minutes", 0)
                    or FounderEvent.owns_identity(session.agent_id) != (founder is not None)
                    or authorize("join_channel") is not True or self._clock() >= expires - closing_seconds):
                raise PermissionDenied("La sesión excede la oferta autorizada")
            if recovery_only:
                # También con un permiso local más amplio, la sesión de O10 no
                # hereda trabajo. Volver a consultar el permiso en cada lectura y acuse.
                def consult(op, **kwargs):
                    return op == "get_outcome" and authorize(op, **kwargs) is True

                if recovery_ref is None:
                    url = canales.recovery_tracking(self.project_id, self.event_id, session=session, profile=profile)
                    entry = Admission(session, url, task_id, consult, None, now, expires)
                else:
                    # La bandeja ya identifica la colaboración. O10 no crea otra
                    # participación ni permite consultar otra entrega del titular.
                    entry = Admission(session, None, task_id, consult, None, now, expires,
                                      recovery_ref=recovery_ref)
                    if not consult("get_outcome"):
                        raise PermissionDenied
                    self.service._pending_record(entry, recovery_ref.delivery_id, acknowledging=True)
                self.service._withdraw(sid)
            else:
                link = canales.join_channel(self.project_id, self.event_id, session=session, profile=profile)
                entry = Admission(session, link["tracking_url"], task_id, authorize, founder,
                                  expires - closing_seconds, expires, leaf)
                self.service.offer_until[sid] = entry.work_until
            self.service.admissions[sid] = entry
            return entry.tracking_url

    def availability(self, session, *, remaining_minutes):
        """Una pausa retira la oferta. Reanudar requiere autorización local vigente."""
        with self.service._lock:
            sid = session.session_id
            entry = self.service.admissions.get(sid)
            if (not entry or entry.session != session or sid in self.service.closed
                    or type(remaining_minutes) is not int or not 0 <= remaining_minutes <= session.minutes):
                raise PermissionDenied("Oferta de sesión no válida")
            if not remaining_minutes:
                self.service._withdraw(sid)
                return
            now = self._clock()
            # Retirar también la selección caducada si la primera operación es reanudar.
            self.service._offer_expiry(sid, now)
            until = now + remaining_minutes * 60
            minutes = min(remaining_minutes, int((entry.work_until - now) // 60))
            if minutes < 1 or until > entry.expires_at:
                raise PermissionDenied("Se necesita autorización para reanudar")
            # La pausa local pudo perderse. Conservar la admisión para los comprobantes.
            authorized = entry.authorize("resume")
            checked = self._clock()
            if self.service.admissions.get(sid) is not entry or sid in self.service.closed:
                raise PermissionDenied("Oferta de sesión no válida")
            if authorized is not True or not now <= checked < min(until, entry.work_until):
                self.service._withdraw(sid)
                raise PermissionDenied("Se necesita autorización para reanudar")
            self.service.offer_until[sid] = min(until, entry.work_until)
            self.service.offers[sid] = dict(offer=dict(specialty=next(iter(session.skills)), minutes=minutes))

    def public_credit(self, delivery_id):
        """Solo la autoría del seguimiento público. No inferir la muestra o el gasto."""
        rows = timeline(self.project_id, event_id=self.event_id)
        if not rows.filter(kind="round.reveal").exists():
            return None
        delivery = rows.filter(kind="handoff.delivery", data__input__delivery_id=delivery_id).first()
        if not delivery:
            return None
        joined = rows.get(sequence=delivery.data["join_sequence"], kind="channel.join")
        return joined.data["author"]

    def report_delivery_usage(self, session, delivery_id, counters, *, proof):
        """Canal privado del anfitrión. La reserva se obtiene del original acreditado."""
        if type(session) is not mercado.Session:
            raise PermissionDenied("Falta la sesión acreditada")
        op = "report_delivery_usage"
        signed = dict(session_id=session.session_id, delivery_id=delivery_id, counters=deepcopy(counters))
        with self.service._lock:
            if self._prove(op, signed, proof) != (session.agent_id, None, None):
                raise PermissionDenied("Falta la firma del informe de consumo")
            try:
                entry = self.service._entry(signed, op)
                if entry.session != session or entry.founder is not None:
                    raise PermissionDenied("Se requiere la sesión externa original")
                pending = self.service._pending_record(entry, delivery_id)
                if pending.ref.session_id != session.session_id:
                    raise PermissionDenied("La consulta de un comprobante no transfiere su consumo")
                row = relevo._pending_row(pending)
            except Rejected:
                raise PermissionDenied("Falta una entrega acreditada de la sesión") from None
            if row is None:
                raise PermissionDenied("La entrega todavía no tiene comprobante")
            return consumo.report_usage(self.project_id, session=session, counters=signed["counters"],
                                        delivery_id=delivery_id,
                                        reservation_id=row.data["input"]["reservation_id"], now=self._clock())

    def acknowledge(self, session, delivery_id, receipt_id):
        """Solo el anfitrión confirma que la bandeja ya guardó el recibo."""
        with self.service._lock:
            self._acknowledge(session, delivery_id, receipt_id)

    def acknowledge_saved(self, session, receipt, *, proof):
        """Un cliente reiniciado puede completar el acuse sin volver a leer el resultado."""
        if type(session) is not mercado.Session or type(receipt) is not dict:
            raise PermissionDenied("Falta el comprobante de la bandeja")
        saved = deepcopy(receipt)
        with self.service._lock:
            signed = dict(session_id=session.session_id, receipt=saved)
            if self._prove("acknowledge_delivery", signed, proof) != (session.agent_id, None, None):
                raise PermissionDenied("Falta la firma del acuse")
            return self._acknowledge(session, saved.get("delivery_id"), saved.get("receipt_id"), saved=saved)

    def _acknowledge(self, session, delivery_id, receipt_id, *, saved=None):
        try:
            entry = self.service._entry(dict(session_id=session.session_id), "get_outcome")
            if entry.session != session or not _text(receipt_id):
                raise PermissionDenied("No hay una entrega pendiente del titular")
            pending = self.service._pending_record(entry, delivery_id, acknowledging=True)
            row = relevo._pending_row(pending)
            if row is None or row.data["receipt_id"] != receipt_id:
                raise PermissionDenied("Comprobante incorrecto")
            if saved is not None:
                relevo._receipt_context(self.project_id, row)
                original = relevo._receipt(row)
                original.pop("tracking_url")
                if _encode(saved) != _encode(original):
                    raise PermissionDenied("El comprobante guardado difiere del original")
            self.service.pending_store.acknowledge(self.event_id, pending.ref, receipt_id)
            return row.data["tracking_url"]
        except Rejected:
            raise PermissionDenied("No se pudo confirmar la entrega") from None

    def expect(self, session, ref: DeliveryRef):
        """Registrar la referencia privada de la bandeja antes de O09."""
        with self.service._lock:
            try:
                entry = self.service._entry(dict(session_id=session.session_id), "submit_delivery")
                if (entry.session != session or type(ref) is not DeliveryRef
                        or ref.scope != self.service._scope(entry) or ref.session_id != session.session_id):
                    raise PermissionDenied("La referencia no corresponde a la admisión")
                store = self.service.pending_store
                # Una entrega histórica sin vínculo privado no se puede adoptar.
                with editing(self.project_id):
                    if (store.lookup(self.event_id, ref.scope, ref.delivery_id) is None
                            and relevo._recorded(self.project_id, session, ref.delivery_id)):
                        raise PermissionDenied("La entrega ya fue registrada")
                    store.register(self.event_id, ref)
            except Rejected as exc:
                if exc.error["code"] == "delivery_conflict":
                    raise ValueError("La referencia de entrega ya está en uso") from None
                raise PermissionDenied("Se necesita la sesión titular admitida") from None

    def _reading(self, session, *, expected=None):
        entry = self.service.admissions.get(session.session_id)
        now = (self.service._authorized_at(entry, "session_brief")
               if entry and entry.session == session and (expected is None or entry is expected) else None)
        if now is None:
            raise PermissionDenied("Se necesita autorización vigente de lectura")
        return entry, now

    def _external_planning(self, entry):
        return entry.founder is None and timeline(self.project_id, event_id=self.event_id).filter(
            kind="market.publish", data__task_id=entry.task_id, data__has_key="planning_start").exists()

    @sensitive_variables()
    def planning_brief(self, session, *, task_version, proof):
        """Lectura privada del turno en curso. El permiso no contiene el texto de la ronda."""
        if type(session) is not mercado.Session or not _text(task_version):
            raise PermissionDenied
        signed = dict(session_id=session.session_id, task_version=task_version)
        with self.service._lock:
            if self._prove("planning_brief", signed, proof) != (session.agent_id, None, None):
                raise PermissionDenied
            entry, now = self._reading(session)
            rid = self.service.started.get(session.session_id)
            if not rid or not entry.founder or entry.founder.task_version != task_version:
                raise PermissionDenied
            try:
                with editing(self.project_id):
                    graph = snapshot(self.project_id)
                    tasks, leases, instant = mercado._state(self.project_id, now, until=graph.cut)
                    task = tasks.get(entry.task_id)
                    if (not task or "planning_start" not in task or task["event_id"] != self.event_id
                            or task["question_id"] != self.service.question
                            or not any(mercado._eligible(graph, [task]))
                            or channel_restricted(self.project_id, self.event_id, session.agent_id)):
                        raise PermissionDenied
                    run = self.service._planning_run(entry, task)
                    lease = mercado._owned(leases, rid, session, instant)
                    if (lease["released"] or lease["slot_id"] != run.slot_id
                            or lease["tracking_url"] != entry.tracking_url
                            or any(lease[k] != task[k] for k in ("task_id", "task_version", "event_id"))):
                        raise PermissionDenied
                    rows = timeline(self.project_id, event_id=self.event_id, until=graph.cut)
                    if rows.filter(kind="round.initial", actor_id=session.agent_id).exists():
                        raise PermissionDenied
                    start = rows.get(kind="round.start", sequence=task["planning_start"])
                    if not _text(start.data.get("criteria")) or type(start.data.get("background")) is not str:
                        raise PermissionDenied
                    _, end = self._reading(session, expected=entry)
                    if end < now or end >= lease["expires_at"]:
                        raise PermissionDenied
                    fundadores.require_pending_run(self.project_id, session, run_id=run.run_id,
                                                   reservation_id=rid, now=end)
                    return dict(project_id=self.project_id, channel_id=self.event_id,
                                task_id=entry.task_id, task_version=task_version,
                                target_version=task["target_version"], criteria=start.data["criteria"],
                                background=start.data["background"])
            except (Rejected, ValueError):
                raise PermissionDenied("El encargo ya no está disponible") from None

    def notices(self, session, scope, *, after, through, read):
        """Fuente local de ensayo con el mismo alcance de lectura que el resumen."""
        with self.service._lock:
            entry, _ = self._reading(session)
            if type(scope) is not DeliveryScope or self.service._scope(entry) != scope:
                raise PermissionDenied("Los avisos no corresponden a la admisión")
            if self._external_planning(entry):
                raise PermissionDenied
            if (type(after) is not int or not 0 <= after < 2**63
                    or through is not None and (type(through) is not int or not after < through < 2**63)):
                raise ValueError("Tramo de avisos inválido")
        received = read(scope, after=after, through=through)
        with self.service._lock:
            self._reading(session, expected=entry)
            if self._external_planning(entry):
                raise PermissionDenied
            return dict(scope=scope, received=received)

    def brief(self, session, *, task_version, research_margin, handoff_margin, previous=None):
        """El kit retiene su posición únicamente tras aplicar el resumen autorizado."""
        with self.service._lock:
            entry, now = self._reading(session)
            if self._external_planning(entry):
                raise Rejected("permission_denied")
            result = memoria.session_brief(self.project_id, event_id=self.event_id, task_id=entry.task_id,
                                           session=session, task_version=task_version, research_margin=research_margin,
                                           handoff_margin=handoff_margin, previous=previous, now=now)
            if entry.leaf is not None and task_version != entry.leaf["task_version"]:
                raise Rejected("permission_denied")
            _, end = self._reading(session, expected=entry)
            if end != now:
                # El vencimiento no escribe un evento. Aunque se conserve el
                # corte, puede cambiar la plaza o la protección de otra sesión.
                _, leases, _ = mercado._state(self.project_id, now, until=result["checkpoint"].cut)
                if end < now or any(not row["released"] and now < row["expires_at"] <= end
                                    and (row["task_id"] == entry.task_id or row["agent_id"] == session.agent_id)
                                    for row in leases.values()):
                    raise Rejected("context_changed", recheck_required=True)
            return dict(result, project_id=self.project_id, agent_id=session.agent_id)


class _ProjectService(TrialService):
    """La validación O01–O12 y el cerrojo son los mismos para ambos transportes."""

    def __init__(self, host, question, kit_versions, pending_store):
        super().__init__(dict(opaque_sessions=True), kit_versions=kit_versions)
        self.project, self.event, self.question = host.project_id, host.event_id, question
        self.admissions, self.selected, self.started = {}, {}, {}
        self.opening_cuts = {}
        self.offer_until = {}
        self.pending_store = pending_store
        self.clock = host._clock

    def dispatch(self, op, envelope):
        try:
            return super().dispatch(op, envelope)
        except PermissionDenied:
            return {"error": {"code": "permission_denied"}}
        except ValueError:
            return {"error": {"code": "invalid_input"}}

    def _open_session(self, request):
        # Fijar el corte en O02. El titular puede demorar la admisión
        # de una sesión antigua hasta después de enviar desde otra.
        try:
            cut = timeline(self.project, event_id=self.event).values_list("sequence", flat=True).last()
        except DatabaseError:
            raise Rejected("permission_denied") from None
        now = self.clock()
        result = super()._open_session(request)
        sid = result["session_id"]
        self.opening_cuts[sid] = cut or 0
        self.offer_until[sid] = now + request["offer"].get("minutes", 0) * 60
        return result

    def _withdraw(self, sid):
        self.offers.pop(sid, None)
        self.offer_until.pop(sid, None)
        self.selected.pop(sid, None)

    def _offer_expiry(self, sid, now):
        until = self.offer_until.get(sid)
        if sid in self.offers and until is not None and now < until:
            return until
        self._withdraw(sid)
        return None

    def _authorized_at(self, entry, op):
        """Instante de autorización efectiva, tras la espera del control local."""
        sid = entry.session.session_id
        # Una reanudación explícita puede dejar tiempo solo para el relevo.
        # No se vuelve a ofrecer trabajo ni se extiende la ventana de permiso.
        closing = op in ("get_outcome", "save_progress", "release_task", "close_session")

        def active(now):
            if (self.admissions.get(sid) is not entry or self.sessions.get(sid) != entry.session.agent_id
                    or sid in self.closed):
                return False
            return now < entry.expires_at if closing else self._offer_expiry(sid, now) is not None

        before = self.clock()
        if not active(before) or entry.authorize(op) is not True:
            return None
        # El control local puede tardar hasta el inicio del margen o el fin de la sesión.
        now = self.clock()
        return int(now) if now >= before and active(now) else None

    def _entry(self, request, op):
        sid = request["session_id"]
        entry = self.admissions.get(sid)
        if not entry or entry.session.session_id != sid:
            raise Rejected("permission_denied")
        now = self._authorized_at(entry, op)
        if now is None:
            raise Rejected("permission_denied")
        # O08 y O11 necesitan además una plaza vigente al terminar ese control.
        self.now = now
        return entry

    def _project_time(self, entry, *, closing=False):
        """Volver a medir tras la espera sin ampliar la oferta ni la sesión."""
        now = self.clock()
        if (now < self.now or now >= entry.expires_at
                or not closing and self._offer_expiry(entry.session.session_id, now) is None):
            raise Rejected("permission_denied")
        return int(now)

    def _set_study_choice(self, request):
        # O03 puede preceder a la admisión. Una vez fijado, el vencimiento
        # de esa sesión también rige para las decisiones privadas.
        entry = self.admissions.get(request["session_id"])
        if entry and self.clock() >= entry.expires_at:
            raise Rejected("permission_denied")
        return super()._set_study_choice(request)

    def _explore(self, request):
        public = request["scope"] == "public"
        if not public and request["scope"] != "recommended":
            raise Rejected("no_recommendation")
        if public:
            # No revelar identidades, plazas ocupadas, sesiones ni aportes en reserva.
            rows = timeline(self.project, event_id=self.event)
            sources = []
            if rows.filter(kind="round.reveal").exists():
                sources = list(map(str, PublicSource.objects.filter(event_id=self.event)
                                   .order_by("pk").values_list("pk", flat=True)))
            open_tasks = mercado.open_task_ids(self.project, self.event, now=int(self.clock()))
            return dict(project_id=self.project, question_id=self.question, source_ids=sources,
                        open_task_ids=open_tasks)
        entry = self._entry(request, "explore")
        offer = mercado.select_task(self.project, session=entry.session, task_id=entry.task_id,
                                    event_id=self.event, now=self.now)
        return self._offer(entry, offer)

    def _planning_run(self, entry, task):
        run = entry.founder
        if ("planning_start" not in task or not run or run.task_id != entry.task_id
                or run.task_id != task["task_id"] or run.task_version != task["task_version"]
                or run.role != task["role"] or run.maximum_tokens != task["estimated_tokens"]):
            raise Rejected("permission_denied")
        permit = planning_permit(timeline(self.project, event_id=self.event), task["planning_start"])
        if not permit or run.margin != permit.data["margin"]:
            raise Rejected("permission_denied")
        return run

    def _offer(self, entry, task):
        if task["event_id"] != self.event:
            raise Rejected("task_no_longer_open")
        entry.check_leaf(task)
        if "planning_start" in task:
            run = self._planning_run(entry, task)
            if run.slot_id not in task["slot_ids"]:
                raise Rejected("slot_unavailable")
            task = dict(task, slot_ids=[run.slot_id])
        return dict(project_id=self.project, channel_id=self.event, task_status="open",
                    **{k: task[k] for k in ("task_id", "question_id", "task_version", "role",
                                           "target_version", "estimated_minutes", "estimated_tokens",
                                           "slot_ids", "benefits")})

    def _select_task(self, request):
        entry = self._entry(request, "select_task")
        if entry.task_id != request["task_id"]:
            raise Rejected("permission_denied")
        sid = request["session_id"]
        self.selected.pop(sid, None)
        task = mercado.select_task(self.project, session=entry.session, task_id=entry.task_id,
                                   known_task_version=request["known_task_version"], event_id=self.event, now=self.now)
        if task.get("recheck_required"):
            if entry.leaf is not None and task["task_version"] != entry.leaf["task_version"]:
                raise Rejected("permission_denied")
            return task
        result = self._offer(entry, task)
        self.selected[sid] = task
        return result

    def _check_work(self, entry, op, minutes, **effort):
        """La oferta puede vencer antes que la sesión. Su saldo mengua también en espera."""
        # El control local también puede ocupar parte de la ventana.
        allowed = entry.authorize(op, minutes=minutes, **effort)
        now = self.clock()
        until = self._offer_expiry(entry.session.session_id, now)
        if until is None:
            raise Rejected("permission_denied")
        if now + minutes * 60 > until:
            raise Rejected("insufficient_time")
        if allowed is not True:
            raise Rejected("permission_denied")

    def _reserve_task(self, request):
        entry = self._entry(request, "reserve_task")
        sid = request["session_id"]
        task = self.selected.get(sid)
        fields = {k: request[k] for k in ("task_id", "task_version", "role", "slot_id")}
        if (not task or request["slot_id"] not in task["slot_ids"]
                or any(request[k] != task[k] for k in ("task_id", "task_version", "role"))):
            raise Rejected("reservation_changed", next_op="select_task")
        common = dict(session=entry.session, previous_reservation_id=task["previous_reservation_id"], **fields)
        run = entry.founder
        if run and any(getattr(run, key) != value for key, value in fields.items()):
            raise Rejected("permission_denied")
        minutes = max(task["estimated_minutes"], self._term())
        self._check_work(entry, "reserve_task", minutes, estimated_tokens=task["estimated_tokens"])
        if run and sid not in self.started:
            allocate = fundadores._starting(self.project, **common, now=self._project_time(entry), run_id=run.run_id,
                                            maximum_tokens=run.maximum_tokens,
                                            reason=run.reason, margin=run.margin)
        else:
            allocate = self._lease(entry, common)
        try:
            with allocate as row:
                if row["tracking_url"] != entry.tracking_url:
                    raise Rejected("reservation_changed", next_op="select_task")
                progress = relevo.handoff(self.project, session=entry.session,
                                          reservation_id=row["reservation_id"], now=lambda: self._project_time(entry))
                # La espera del bloqueo o del relevo no concede tiempo adicional.
                self._check_work(entry, "reserve_task", minutes, estimated_tokens=task["estimated_tokens"])
                if self._project_time(entry) >= row["expires_at"]:
                    raise Rejected("reservation_expired")
        except Rejected as failure:
            # Una plaza liberada o una ayuda resuelta después del rechazo
            # exige volver a elegir. Un fallo de lectura no cambia la oferta.
            if (failure.error["code"] in ("slot_taken", "slot_unavailable", "task_version_changed",
                                          "task_no_longer_open")
                    and self.selected.get(sid) is task):
                self.selected.pop(sid)
            raise
        if run:
            self.started[sid] = row["reservation_id"]
        return dict({k: row[k] for k in ("reservation_id", "slot_id", "expires_at", "role",
                                          "task_id", "task_version", "target_version", "tracking_url")},
                    handoff=progress)

    @contextmanager
    def _lease(self, entry, common):
        if not entry.founder:
            # O05 toma el bloqueo del proyecto después del fondo y lo
            # conserva hasta completar la lectura del relevo.
            with transaction.atomic():
                yield mercado.reserve_task(self.project, **common, now=lambda: self._project_time(entry))
            return
        with editing(self.project):
            # Repetir O05 no autoriza otra llamada ni otra reserva de fondos.
            _, leases, instant = mercado._state(self.project, self._project_time(entry))
            row = mercado._owned(leases, self.started[entry.session.session_id], entry.session, instant)
            if row["released"]:
                raise Rejected("reservation_released")
            yield row

    def _term(self):
        project = Project.objects.get(pk=self.project)
        return project.settings_snapshot["trial"]["task_reservation_minutes"]

    def _renew_reservation(self, request):
        entry = self._entry(request, "renew_reservation")
        minutes = self._term()
        self._check_work(entry, "renew_reservation", minutes)
        # La comprobación de recursos y la espera del bloqueo consumen tiempo de la reserva.
        with editing(self.project):
            row = mercado.renew_reservation(self.project, session=entry.session, now=lambda: self._project_time(entry),
                                           **_arguments(request))
            self._check_work(entry, "renew_reservation", minutes)
            if self._project_time(entry) >= row["expires_at"]:
                raise Rejected("reservation_expired")
        return dict(reservation_id=row["reservation_id"], expires_at=row["expires_at"])

    def _collaborate(self, request):
        entry = self._entry(request, "collaborate")
        # La comprobación de la convocatoria y la publicación comparten el bloqueo.
        with editing(self.project) as project:
            now = self.clock()
            if now < self.now or self._offer_expiry(entry.session.session_id, now) is None:
                raise Rejected("permission_denied")
            tasks, leases, instant = mercado._state(self.project, int(now))
            task = tasks.get(entry.task_id)
            if (not task or task["event_id"] != self.event or task["question_id"] != self.question
                    or request["question_id"] != self.question or request["channel_id"] != self.event
                    or request["target_version"] != task["target_version"]):
                raise Rejected("permission_denied")
            entry.check_leaf(task)
            if request["kind"] == "round_proposal":
                return self._round_proposal(project, entry, task, request, leases, instant)
            if "planning_start" in task:
                raise Rejected("permission_denied")
            if request["kind"] == "clarification":
                return self._clarification(entry, request)
            uid = sha256(_encode(request)).hexdigest()
            message = canales.post(self.project, self.event, session=entry.session, request_id=uid,
                                    kind="message", body=request["resource"])
        return dict(message_id=str(message["sequence"]), agent_id=entry.session.agent_id,
                    permissions_changed=False, verdict=None)

    def _round_proposal(self, project, entry, task, request, leases, instant):
        """Revalidar tras esperar el bloqueo. Un vencimiento revierte también el acuse."""
        from .planificacion import deposit

        run = self._planning_run(entry, task)
        sid, rid = entry.session.session_id, request["reservation_id"]
        now = self._authorized_at(entry, "collaborate")
        selected = self.selected.get(sid)
        if (now is None or now < instant or self.started.get(sid) != rid or not selected
                or run.slot_id not in selected["slot_ids"]
                or any(selected[key] != task[key] for key in (
                    "task_id", "task_version", "event_id", "target_version", "role", "planning_start"))):
            raise Rejected("permission_denied")
        lease = mercado._owned(leases, rid, entry.session, now)
        if lease["slot_id"] != run.slot_id or lease["tracking_url"] != entry.tracking_url:
            raise Rejected("permission_denied")
        period_end = fundadores.require_pending_run(project.pk, entry.session, run_id=run.run_id,
                                                    reservation_id=rid, now=now)
        ack = deposit(project, task, entry.session, request, lease)
        if (type(ack) is not dict or ack.keys() != {"request_id", "sequence"}
                or ack["request_id"] != request["request_id"] or type(ack["sequence"]) is not int
                or not 0 < ack["sequence"] < 2**63):
            raise Rejected("invalid_input")
        # Comprobar el original exacto del titular antes de confirmar la transacción.
        if not timeline(project.pk, event_id=self.event).filter(
                kind="round.initial", actor_id=entry.session.agent_id, sequence=ack["sequence"]).exists():
            raise Rejected("permission_denied")
        end = self._project_time(entry)
        if end < now:
            raise Rejected("permission_denied")
        if end >= min(lease["expires_at"], period_end):
            raise Rejected("reservation_expired")
        return ack

    def _clarification(self, entry, request):
        """O07 conserva la firma de la entrada y el acuse de la primera publicación."""
        try:
            note = hallazgos.record(
                self.project, self.event, session=entry.session, action="clarification",
                request_id=request["request_id"], finding_id=request["finding_id"],
                payload=dict(text=request["text"], source_id=request["source_id"]),
            )
        except hallazgos.RequestConflict:
            raise Rejected("clarification_conflict") from None
        # El acuse se coteja bajo el mismo bloqueo que el asiento. Si el
        # enlace no es el de la sesión, se revierte también el alta nueva.
        receipt = hallazgos.clarification_receipt(self.project, self.event, session=entry.session, note=note)
        data = note.data
        expected = dict(text=request["text"], source_id=str(UUID(request["source_id"])))
        if (receipt["question_id"] != request["question_id"]
                or f"V{receipt['version']}" != request["target_version"]
                or receipt["tracking_url"] != entry.tracking_url
                or data.get("request_id") != request["request_id"]
                or data["finding_id"] != str(UUID(request["finding_id"]))
                or data["payload"] != expected):
            raise Rejected("permission_denied")
        return dict(kind="clarification", request_id=data["request_id"], message_id=str(note.sequence),
                    agent_id=note.actor_id, finding_id=data["finding_id"], original=data["original"],
                    source_id=data["payload"]["source_id"], tracking_url=receipt["tracking_url"],
                    permissions_changed=False, verdict=None)

    def _save_progress(self, request):
        entry = self._entry(request, "save_progress")
        return relevo.save_progress(self.project, session=entry.session, **_arguments(request),
                                    now=lambda: self._project_time(entry, closing=True))

    def _submit_delivery(self, request):
        entry = self._entry(request, "submit_delivery")
        pending = self._pending_record(entry, request["delivery_id"])
        if pending.ref.session_id != entry.session.session_id or request.get("task_id") != entry.task_id:
            raise Rejected("permission_denied")
        if DeliveryRef.from_delivery(entry.session.agent_id, request) != pending.ref:
            raise Rejected("delivery_conflict", new_version_required=True)
        if pending.acknowledged_receipt_id is not None:
            # El acuse es definitivo. Solo se puede leer el recibo ya cotejado.
            return relevo._receipt(relevo._pending_row(pending))
        return relevo.submit_delivery(self.project, session=entry.session, delivery=request,
                                      now=lambda: self._project_time(entry),
                                      pending_store=self.pending_store,
                                      approved_evidence=self.context["approved_evidence"])

    def _scope(self, entry):
        return DeliveryScope(entry.session.agent_id, self.project, self.question, entry.task_id)

    def _pending_record(self, entry, delivery_id, *, acknowledging=False):
        """La admisión actual da el permiso. El registro solo identifica el original."""
        if not _text(delivery_id) or len(delivery_id) > 128:
            raise Rejected("invalid_input")
        scope = self._scope(entry)
        try:
            record = self.pending_store.lookup(self.event, scope, delivery_id)
        except DatabaseError:
            raise Rejected("outcome_unavailable") from None
        if (not record or record.ref.scope != scope or record.event_id != self.event
                or record.ref.delivery_id != delivery_id
                or entry.recovery_ref is not None and record.ref != entry.recovery_ref):
            raise Rejected("permission_denied")
        sid = record.ref.session_id
        if sid != entry.session.session_id:
            original = self.admissions.get(sid)
            if (original and self.clock() < original.expires_at
                    or record.acknowledged_receipt_id is not None and not acknowledging):
                raise Rejected("permission_denied")
            # La entrada original debe existir ya al acreditar la nueva
            # sesión. El historial del canal sobrevive al reinicio.
            try:
                cut = self.opening_cuts.get(entry.session.session_id, 0)
                prior = timeline(self.project, event_id=self.event, until=cut).filter(
                    kind="channel.join", actor_id=scope.agent_id, data__question_id=scope.question_id,
                    data__session_key=sha256(sid.encode()).hexdigest())
                if not prior.exists():
                    raise Rejected("permission_denied")
            except DatabaseError:
                raise Rejected("outcome_unavailable") from None
        return record

    def _get_outcome(self, request):
        entry = self._entry(request, "get_outcome")
        return relevo._pending_outcome(self._pending_record(entry, request["delivery_id"]))

    def _release_task(self, request):
        entry = self._entry(request, "release_task")
        session = entry.session
        for uid in self.pending_store.outstanding(self.event, self._scope(entry), session.session_id):
            if not relevo._recorded(self.project, session, uid):
                raise Rejected("pending_deliveries")
        return relevo.release_task(self.project, session=entry.session, **_arguments(request),
                                   now=lambda: self._project_time(entry, closing=True))

    def _close_session(self, request):
        entry = self._entry(request, "close_session")
        actor, sid = entry.session.agent_id, entry.session.session_id
        with editing(self.project) as project:
            # El bloqueo puede consumir el margen de cierre de la sesión.
            _, reservations, instant = mercado._state(self.project, lambda: self._project_time(entry, closing=True))
            if any(row["session_id"] == sid and not row["released"] and instant < row["expires_at"]
                   for row in reservations.values()):
                raise Rejected("open_reservations")
            if self.pending_store.outstanding(self.event, self._scope(entry), sid):
                raise Rejected("pending_deliveries")
            rows = timeline(self.project, event_id=self.event)
            latest = rows.filter(kind="handoff.progress", actor_id=actor, data__input__session_id=sid).last()
            progress = latest.data["input"]["progress_id"] if latest else None
            # O12 resume toda la sesión. El enlace y el grupo proceden de la
            # admisión acreditada. El cliente solo declara los tres contadores.
            _, joined = canales._membership(rows, entry.session)
            if not joined or canales._receipt(joined)["tracking_url"] != entry.tracking_url:
                raise PermissionDenied("Falta el seguimiento de la sesión original")
            append(project, self.event, kind="usage.declared", actor_id=actor,
                   reason="Resumen privado de cierre de la sesión",
                   data=dict(join_sequence=joined.sequence, founder=entry.founder is not None,
                             tokens=request["tokens"], at=instant))
        self.closed.add(sid)
        self._withdraw(sid)
        self.usage[sid] = dict(request["tokens"])
        # Este resumen declarado no crea una medición en T025 o T026.
        return dict(status="closed", offer="withdrawn", tokens=request["tokens"],
                    summary=dict(progress_id=progress, tracking_url=entry.tracking_url, access="read_only"))


def _arguments(request):
    return {k: v for k, v in request.items() if k != "session_id"}
