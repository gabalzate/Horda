"""Presentación de las evidencias, las tarifas y la vigencia en las ediciones y el borrador."""

from django.http import Http404
from django.utils.translation import gettext

from .fuentes import document_url


def room(project, *, edition=None, until):
    """El resultado simulado de P1 tiene una cita propia y carece de comparación de tarifas."""
    from servidor.conocimiento.publicacion import published_room

    try:
        return published_room(project, edition=edition, until=until)
    except ValueError as error:
        raise Http404 from error


def provisional_legend(record, version):
    """Explicar la marca de lectura solo en los archivos que la conservan."""
    from servidor.conocimiento.descargas import presentation

    if presentation(record):
        return ""
    return gettext("En los archivos de la edición %(version)s, «[P]» significa «%(label)s».") % {
        "version": version, "label": gettext("Resultado provisional"),
    }


def evidence(project, base, revised=None):
    from servidor.conocimiento.publicacion import edition_evidence

    try:
        evidence = edition_evidence(project, base, revised=revised)
    except ValueError as error:
        raise Http404 from error
    names = {
        "E123": gettext("Tarifa por hora de A"),
        "E124": gettext("Cobro por turno completo de B"),
        "E125": gettext("Precio revisado del turno de B"),
        "TAB": gettext("Tabla de tarifas de A y B"),
        "OUT": gettext("Coste efectivo de B por hora utilizada"),
    }
    for item in evidence:
        item["title"] = names.get(item["code"])
        if item["source"]:
            item["document"] = document_url(item["source"].citation)
    return evidence


def display_prices(values):
    """La tabla y el borrador necesitan el cálculo completo de una misma tarifa."""
    if (isinstance(values, dict) and values.get("choice") in ("A", "B")
            and all(type(values.get(key)) is int for key in ("a", "b", "four_hours", "two_hours"))):
        return values
    return None


def comparison(original, change):
    """Costes y ahorros de una única reserva de cuatro horas en cada edición."""
    change = display_prices(change)
    context = dict(original=original, change=change, hourly_a=original["a"] // 4,
                   original_saving=abs(original["a"] - original["b"]))
    if change:
        context["change_saving"] = abs(change["a"] - change["b"])
    return context


def history(project, base, revised, *, until):
    from servidor.conocimiento.publicacion import edition_history

    try:
        history = edition_history(project, base, revised, until=until)
    except ValueError as error:
        raise Http404 from error
    if history["confirmed"] is None:
        history["status"] = gettext("No se pudo comprobar la vigencia de P30.")
    elif history["open_question"]:
        history["status"] = gettext("P30 vuelve a estar abierta.")
    elif not history["confirmed"]:
        history["status"] = gettext("P30 requiere otro dictamen.")
    elif history["same_verdict"]:
        history["status"] = gettext("P30 conserva el dictamen para un turno.")
    else:
        history["status"] = gettext("P30 tiene un dictamen posterior.")
    return history
