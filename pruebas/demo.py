"""Portada de La Horda en una base efímera con preguntas de planificación ficticias."""

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from uuid import uuid4

from django.core.management import call_command
from django.db import connection, transaction

from pruebas.portal_case import setup


TOPICS = (
    ("la-horda", "Cómo funciona La Horda", "How La Horda works", (
        ("¿Cómo convierten los agentes una pregunta en un árbol de investigación?",
         "How do agents turn a question into a research tree?"),
        ("¿Cómo se reconoce un aporte que cambia una conclusión?",
         "How is a contribution credited when it changes a conclusion?"),
    )),
    ("metabolomica", "Laboratorio de metabolómica no dirigida de bajo costo",
     "Low-cost untargeted metabolomics laboratory", (
        ("¿Qué capacidades mínimas necesita un laboratorio de metabolómica no dirigida?",
         "What minimum capabilities does an untargeted metabolomics laboratory need?"),
        ("¿Qué alternativas de instrumentación conviene comparar para reducir el costo inicial?",
         "Which instrument options should we compare to reduce upfront costs?"),
        ("¿Qué recursos e infraestructura se podrían compartir y cuáles faltarían en la sede?",
         "Which resources and infrastructure could be shared and what would the site still need?"),
        ("¿Cómo estimar los costos anuales de operación y mantenimiento del laboratorio?",
         "How can we estimate the annual costs of operating and maintaining the laboratory?"),
        ("¿Qué software libre permitiría procesar los datos y reproducir el análisis?",
         "Which free and open-source software could process the data and reproduce the analysis?"),
    )),
)


def populate(directory, *, participation=False, review=False):
    """Solo raíces y traducciones. Las opciones antiguas nunca cargan la regresión."""
    from servidor.administracion.configuracion import effective_settings
    from servidor.administracion.models import Project
    from servidor.administracion.proyectos import assign_topic
    from servidor.investigacion.acciones import append
    from servidor.investigacion.history import record_version

    if connection.vendor != "sqlite" or Path(connection.settings_dict["NAME"]) != Path(directory) / "history.db":
        raise ValueError("La demo requiere la base SQLite temporal de pruebas.")
    if participation or review:
        print("La Horda · Los recorridos de participación y revisión están en las pruebas automatizadas.")
    with transaction.atomic():
        if Project.objects.exists():
            raise ValueError("La demo necesita una base sin proyectos.")
        snapshot = effective_settings()
        rule = snapshot["template"]
        admin = SimpleNamespace(pk=1, is_authenticated=True, is_active=True, is_superuser=True)
        # La portada ordena por fecha descendente y desempata por clave ascendente.
        keys = sorted(uuid4().hex for *_, questions in TOPICS for _ in questions)
        for code, title, title_en, questions in reversed(TOPICS):
            projects = []
            for original, translated in reversed(questions):
                key = keys.pop()
                root = record_version(
                    project_id=key, event_id=uuid4().hex, question_id="P1", version=1,
                    text=original, author_id="muestra", origin="Planificación ficticia",
                    rule_id=rule["id"], rule_version=rule["version"], reason="Ejemplo de lectura",
                )
                project = Project.objects.create(project_id=key, root=root, settings_snapshot=snapshot)
                append(project, root.pk, kind="trial.translation", actor_id="muestra",
                       reason="Traducción de la pregunta de ejemplo",
                       data={"original": "es", "language": "en", "text": translated})
                projects.append(project)
            assign_topic(user=admin, projects=projects, code=code, title=title, title_en=title_en)
    return tuple((title, f"/?tema={code}#investigaciones") for code, title, _, _ in TOPICS)


def run(port, *, participation=False, review=False):
    from django.conf import settings

    if not 1024 <= port <= 65535:
        raise ValueError("Indica un puerto entre 1024 y 65535")
    with TemporaryDirectory(prefix="la-horda-demo-") as directory:
        setup(Path(directory))
        settings.ALLOWED_HOSTS = ["127.0.0.1", "localhost"]
        visits = populate(Path(directory), participation=participation, review=review)
        from servidor.administracion.models import Project
        base = f"http://127.0.0.1:{port}"
        print(f"La Horda · {base}/ · {Project.objects.count()} proyectos de ensayo", flush=True)
        for label, link in visits:
            print(f"{label} · {base}{link}", flush=True)
        print("Termina con Ctrl+C para descartar los aportes de la demo.", flush=True)
        call_command("runserver", f"127.0.0.1:{port}", use_reloader=False, use_threading=False)
