"""Activación administrativa y lectura de proyectos ficticios."""

import json
import re
from hashlib import sha256
from uuid import UUID, uuid4, uuid5

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils.text import slugify
from django.utils.translation import gettext_noop

from servidor.investigacion.history import record_version
from servidor.investigacion.rondas import begin_round, simulate_proposals, simulate_reveal
from .configuracion import applied_settings, effective_settings, reuse_variant, variant_differences
from .models import Project, ProjectTopic, ResearchTopic

INITIAL_CRITERIA = gettext_noop("Proponer un objetivo general, objetivos específicos, supuestos y fuentes.")
TOPIC_CODE = re.compile("[a-z0-9][a-z0-9-]{0,63}")
NEW_TOPIC = "+"  # Fuera del alfabeto de códigos del directorio.
TOPIC_UNAVAILABLE = gettext_noop("El tema elegido ya no está disponible. Elige otra opción.")


class ActivationError(ValueError):
    def __init__(self, field, message):
        super().__init__(message)
        self.field = field


def require_administrator(user):
    if not (getattr(user, "is_authenticated", False) and getattr(user, "is_active", False)
            and getattr(user, "is_superuser", False) and getattr(user, "pk", None) is not None):
        raise PermissionDenied("Se requiere el administrador del ensayo")
    return f"admin-{user.pk}"


class NotAuthorized(PermissionDenied, PermissionError):
    """Rechazo de autorización reconocible por Django (403) y por el contrato 13C."""


def require_owner(user, project):
    """Solo el titular que dio de alta el proyecto. Otra cuenta administradora no basta."""
    try:
        actor = require_administrator(user)
    except PermissionDenied:
        raise NotAuthorized("Se requiere el titular del proyecto") from None
    if project.root.project_id != project.pk or actor != project.root.author_id:
        raise NotAuthorized("Se requiere el titular del proyecto")
    return actor


def control_access(user, project):
    """Alcance del portal. El relevo se concede por cuenta, función y proyecto."""
    actor = require_administrator(user)
    if project.root.project_id != project.pk:
        raise NotAuthorized("Proyecto incoherente")
    if actor == project.root.author_id:
        return frozenset({"titular", "ayuda", "pausas"})
    # Un superusuario tiene todos los permisos genéricos. Exigir pertenencia
    # explícita, leída en cada petición, sin reutilizar la sesión como permiso.
    groups = {f"lahorda:{project.pk}:{scope}": scope for scope in ("ayuda", "pausas")}
    return frozenset(groups[name] for name in user.groups.filter(name__in=groups).values_list("name", flat=True))


def _topic_labels(title, title_en):
    for field, value in (("topic_title", title), ("topic_title_en", title_en)):
        if not isinstance(value, str) or len(value) > 160 or "\0" in value:
            raise ActivationError(field, gettext_noop("El nombre del tema admite hasta 160 caracteres."))
    if not title.strip():
        raise ActivationError("topic_title", gettext_noop("Escribe el nombre del tema nuevo."))
    return dict(title=title.strip(), title_en=title_en.strip())


def _existing_topic(code, *, lock=False):
    topics = ResearchTopic.objects.select_for_update() if lock else ResearchTopic.objects
    topic = topics.filter(pk=code).first()
    if topic is None:
        raise ActivationError("topic", TOPIC_UNAVAILABLE)
    return topic


def _check_labels(topic, labels):
    if topic.title != labels["title"] or topic.title_en != labels["title_en"]:
        raise ActivationError("topic_title", gettext_noop(
            "El nombre coincide con otro tema. Elígelo en la lista o cambia el nombre."))


def _activation_content(*, question, context, topic, topic_title="", topic_title_en=""):
    """Identificar el envío original aunque se haya corregido el directorio."""
    if not isinstance(question, str) or not question.strip() or len(question) > 2000:
        raise ActivationError("question", gettext_noop("Escribe una pregunta de entre 1 y 2000 caracteres."))
    if isinstance(context, str) and len(context) > 16000:
        raise ActivationError("context", gettext_noop("El contexto admite hasta 16.000 caracteres."))
    if not isinstance(context, str) or "\0" in question or "\0" in context:
        raise ActivationError("question" if "\0" in question else "context",
                              gettext_noop("Revisa el texto de la pregunta y el contexto."))
    if topic == "":
        return None
    if topic != NEW_TOPIC:
        if not isinstance(topic, str) or not TOPIC_CODE.fullmatch(topic):
            raise ActivationError("topic", TOPIC_UNAVAILABLE)
        return None
    labels = _topic_labels(topic_title, topic_title_en)
    name = labels["title"]
    code = slugify(name).replace("_", "-").strip("-")
    # Un título sin transliteración ASCII también puede tener un filtro estable.
    if not code or len(code) > 64:
        code = (code[:47] or "tema") + "-" + sha256(name.encode()).hexdigest()[:16]
    return dict(code=code, **labels)


def _check_directory(topic, new_topic):
    if new_topic:
        existing = ResearchTopic.objects.filter(pk=new_topic["code"]).first()
        if existing is not None:
            _check_labels(existing, new_topic)
    elif topic:
        _existing_topic(topic)


def check_activation(*, question, context="", topic="", **titles):
    """Validar el borrador de un alta nueva sin publicarlo."""
    new_topic = _activation_content(question=question, context=context, topic=topic, **titles)
    _check_directory(topic, new_topic)
    return new_topic


def _form_attempt(form_id):
    """Leer solo el localizador. No acredita el envío ni autoriza un alta."""
    if not isinstance(form_id, str) or len(form_id) > 128:
        return None
    value, _, signature = form_id.partition(":")
    if signature and re.fullmatch("[0-9a-f]{32}", value):
        return UUID(hex=value)
    return None


def _project_key(attempt, author):
    return uuid5(attempt, "project:" + author).hex


def _submission(question, context, topic, new_topic, overrides):
    # Mantener intacta la representación de los formularios previos sin ajustes.
    values = [question.strip(), context.strip(), topic, new_topic]
    if overrides:
        values.append(overrides)
    return values


def _activation_keys(attempt, author, question, context, topic, new_topic, overrides):
    if attempt is None:
        return uuid4().hex, uuid4().hex
    # El formulario determina el proyecto. La raíz inmutable identifica
    # los datos originales, incluso si después cambia la clasificación.
    payload = json.dumps([author, *_submission(question, context, topic, new_topic, overrides)],
                         sort_keys=True, separators=(",", ":"))
    return _project_key(attempt, author), uuid5(attempt, payload).hex


def _digest(values):
    return sha256(json.dumps(values, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _form_receipt(form_id, author, question, context, topic, new_topic, overrides=None, snapshot=None):
    """Vincular solo formularios confirmados. No guardar la firma ni una clave de Django.

    Con ajustes, el acuse registra también la versión de la plantilla, la variante y
    los ajustes aplicados. Sin ajustes conserva la forma previa y la raíz P1 los identifica.
    """
    receipt = dict(reference=_digest([author, form_id]),
                   content=_digest(_submission(question, context, topic, new_topic, overrides)))
    if overrides and snapshot is not None:
        receipt["settings"] = applied_settings(snapshot)
    return receipt


def _confirmed_start(author, form_id):
    """Localizador e inicio confirmado de este formulario y autor. Solo lectura."""
    from servidor.investigacion.models import ResearchEvent

    attempt = _form_attempt(form_id)
    if attempt is None:
        return None, None
    # La clave web puede haber cambiado. Exigir la huella del formulario
    # firmado completo en el inicio del proyecto de este intento y autor.
    project_id = _project_key(attempt, author)
    reference = _digest([author, form_id])
    saved = ResearchEvent.objects.filter(project_id=project_id, event__project_id=project_id,
                                         kind="round.start", sequence=1, event__author_id=author,
                                         data__activation__reference=reference).first()
    return attempt, saved


def completed_activation(*, user, form_id, question, context, topic, overrides=None, **titles):
    """Tras reiniciar Django, consultar exclusivamente un envío previo del mismo administrador."""
    author = require_administrator(user)
    attempt, saved = _confirmed_start(author, form_id)
    if not saved:
        return None
    new_topic = _activation_content(question=question, context=context, topic=topic, **titles)
    project = Project.objects.get(pk=saved.project_id, root_id=saved.event_id)
    receipt = saved.data["activation"]
    # Los acuses anteriores ya vinculan los ajustes mediante content. Para los
    # nuevos reconstruir la variante con la versión de P1, incluso tras actualizar.
    snapshot = project.settings_snapshot if "settings" in receipt else None
    expected = _form_receipt(form_id, author, question, context, topic, new_topic, overrides,
                             snapshot=snapshot)
    if _digest(receipt) != _digest(expected):
        raise ActivationError("activation_id", gettext_noop(
            "El envío ya se registró con otro contenido. Abre un formulario nuevo."))
    _, root_id = _activation_keys(attempt, author, question, context, topic, new_topic, overrides)
    _check_retry(project, root_id)
    return project


def contrast_activation(*, user, form_id, question, context="", topic="", overrides=None, **titles):
    """Comparar sin escritura y solo con el acuse del mismo formulario y administrador."""
    author = require_administrator(user)
    draft = effective_settings(overrides)
    new_topic = _activation_content(question=question, context=context, topic=topic, **titles)
    attempt, saved = _confirmed_start(author, form_id)
    if not saved:
        return None
    project = Project.objects.get(pk=saved.project_id, root_id=saved.event_id)
    receipt = saved.data["activation"]
    confirmed = applied_settings(project.settings_snapshot)
    if "settings" in receipt and _digest(receipt["settings"]) != _digest(confirmed):
        return None
    _, root_id = _activation_keys(attempt, author, question, context, topic, new_topic, overrides)
    content = _digest(_submission(question, context, topic, new_topic, overrides))
    return dict(project_id=project.pk, confirmed=confirmed, draft=applied_settings(draft),
                differences=variant_differences(project.settings_snapshot, overrides),
                same_submission=root_id == project.root_id and content == receipt.get("content"))


def _check_retry(project, root_id):
    if project.root_id != root_id:
        raise ActivationError("activation_id", gettext_noop(
            "El envío ya se registró con otro contenido. Abre un formulario nuevo."))


def check_activation_draft(*, user, attempt: UUID, question, context="", topic="", overrides=None, **titles):
    """Recalcular el aviso del formulario sin iniciar una investigación."""
    author = require_administrator(user)
    new_topic = _activation_content(question=question, context=context, topic=topic, **titles)
    project_id, root_id = _activation_keys(attempt, author, question, context, topic, new_topic, overrides)
    previous = Project.objects.filter(pk=project_id).only("root_id").first()
    if previous:
        _check_retry(previous, root_id)
    else:
        _check_directory(topic, new_topic)


def activate(*, user, question, context="", topic="", topic_title="", topic_title_en="", attempt: UUID | None = None,
             form_id=None, overrides=None):
    """La activación ordinaria inicia la ronda vacía. No encarga trabajo a los agentes."""
    author = require_administrator(user)
    if form_id is not None and (attempt is None or _form_attempt(form_id) != attempt):
        raise ActivationError("activation_id", gettext_noop("Identificador de envío no válido."))
    new_topic = _activation_content(question=question, context=context, topic=topic,
                                    topic_title=topic_title, topic_title_en=topic_title_en)
    snapshot = effective_settings(overrides)
    overrides = snapshot["overrides"]
    project_id, root_id = _activation_keys(attempt, author, question, context, topic, new_topic, overrides)

    def create_root():
        return record_version(
            project_id=project_id, event_id=root_id, question_id="P1", version=1,
            text=question.strip(), author_id=author, origin="Activación administrativa",
            rule_id=snapshot["template"]["id"], rule_version=snapshot["template"]["version"],
            reason="Inicio del proyecto de ensayo",
        )

    with transaction.atomic():
        # Django evalúa la raíz solo al insertar y la revierte junto con
        # el proyecto si otra conexión ganó la carrera.
        project, created = Project.objects.get_or_create(
            project_id=project_id, defaults=dict(root=create_root, settings_snapshot=snapshot, context=context.strip()))
        if not created:
            _check_retry(project, root_id)
            return project
        # Solo un alta nueva depende del estado actual del directorio.
        _check_directory(topic, new_topic)
        receipt = _form_receipt(form_id, author, question, context, topic, new_topic, overrides,
                                snapshot) if form_id else None
        begin_round(project, project.root_id, actor_id="sistema", reason="Activación del proyecto",
                    criteria=INITIAL_CRITERIA, background=project.context, activation=receipt)
        if new_topic:
            assign_topic(user=user, projects=[project], **new_topic)
        elif topic:
            # Volver a leer bajo bloqueo. Si se retiró, se revierte también la ronda.
            ProjectTopic.objects.create(project=project, topic=_existing_topic(topic, lock=True))
        return project


def reusable_settings(project_id, *, user):
    """Ajustes de un proyecto previo para prellenar un alta nueva.

    Devuelve una copia validada. No modifica ni vincula el proyecto de origen, y el
    alta nueva sigue siendo un envío independiente con su propio acuse.
    """
    require_administrator(user)
    project = Project.objects.only("settings_snapshot").get(pk=project_id)
    return reuse_variant(project.settings_snapshot)


def start_trial_round(project_id, *, user):
    """Depositar los originales de ensayo en la ronda creada al activar, sin abrir el debate."""
    require_administrator(user)
    # La raíz y su versión son inmutables. El servicio vuelve a comprobar
    # la vigencia, la pausa y la configuración bajo el bloqueo del proyecto.
    project = Project.objects.select_related("root").get(pk=project_id)
    return simulate_proposals(project.pk, project.root_id, version=project.root.version)


def open_trial_debate(project_id, *, user):
    """Paso explícito del anfitrión. Ni el alta ni su reenvío revelan los originales."""
    require_administrator(user)
    project = Project.objects.select_related("root").get(pk=project_id)
    return simulate_reveal(project.pk, project.root_id, version=project.root.version)


@transaction.atomic
def activate_trial(*, user, attempt: UUID, question, **fields):
    """Alta explícita del anfitrión de ensayo. Conservar el intento para repetir el arranque."""
    if not isinstance(attempt, UUID):
        raise ValueError("El ensayo necesita un identificador de activación")
    project = activate(user=user, question=question, attempt=attempt, **fields)
    return project, start_trial_round(project.pk, user=user)


def assign_topic(*, user, projects, code, title, title_en=""):
    """Agrupar proyectos en la portada sin duplicar ni unir sus árboles."""
    require_administrator(user)
    if not isinstance(code, str) or not TOPIC_CODE.fullmatch(code):
        raise ValueError("Indica un código de tema válido.")
    labels = _topic_labels(title, title_en)
    with transaction.atomic():
        topic, _ = ResearchTopic.objects.get_or_create(code=code, defaults=labels)
        _check_labels(topic, labels)
        for project in projects:
            assignment, _ = ProjectTopic.objects.get_or_create(project=project, defaults={"topic": topic})
            if assignment.topic_id != topic.pk:
                raise ValueError("El proyecto ya pertenece a otro tema.")
    return topic
