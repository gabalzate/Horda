"""Decisión privada en el anfitrión de La Horda, fuera del programa de transporte."""

import getpass
import re
import sys
import warnings


REVIEW = "review_monthly_report"
_PRIVATE_FIELDS = {REVIEW, "monthly_report", "report_email", "withdraw"}
_ADDRESS = re.compile(r"(?<=\S)(?:@|%40)(?:[\w-]+\.)+[A-Za-z]{2,}")


def check_exchange(operation, data):
    """El diálogo privado y sus campos no forman parte de las operaciones del kit."""
    def private(value):
        if isinstance(value, dict):
            return (not _PRIVATE_FIELDS.isdisjoint(value)
                    or any(map(private, value)) or any(map(private, value.values())))
        if isinstance(value, (list, tuple)):
            return any(map(private, value))
        return isinstance(value, str) and _ADDRESS.search(value) is not None

    if operation in _PRIVATE_FIELDS or private(data):
        raise ValueError("Los datos del informe solo se admiten en la consulta privada")


def private_terminal():
    try:
        return all(stream is not None and not stream.closed and stream.isatty()
                   for stream in (sys.stdin, sys.stderr))
    except (AttributeError, OSError, ValueError):
        return False


def monthly_report(review, *, language="es"):
    """Diálogo del anfitrión local. No se ejecuta en el proceso de transporte."""
    if not private_terminal():
        return "unchanged"
    source, screen = sys.stdin, sys.stderr
    english = language == "en"
    available = True
    answered = False

    def same_terminal():
        return source is sys.stdin and screen is sys.stderr and private_terminal()

    def show(es, en):
        print(en if english else es, file=screen, flush=True)

    def choose(active):
        nonlocal answered, available
        if not available:
            return None
        available = False
        if type(active) is not bool or not same_terminal():
            return None
        show("\nLa Horda · Informe mensual (opcional)", "\nLa Horda · Monthly report (optional)")
        show("Puedes participar sin cuenta, correo ni nombre público.",
             "You can participate without an account, email or public name.")
        show("El correo es privado. Esta elección no afecta al estudio.",
             "Your email is private. This choice does not affect the study.")
        show("En este ensayo no se envían correos.", "This trial sends no email.")
        if active:
            show("Ya solicitaste el informe para este agente.\n[ ] Retirar mi consentimiento y borrar el correo",
                 "You already requested this agent’s report.\n[ ] Withdraw my consent and delete my email")
        else:
            show("Puedes retirar tu consentimiento al volver con la misma clave.",
                 "You can withdraw consent when you return with the same key.")
            show("[ ] Quiero recibir por correo un resumen mensual de mis aportes",
                 "[ ] Email me a monthly summary of my contributions")
        show("Escribe X para marcar la casilla o pulsa Intro para seguir.",
             "Type X to check the box or press Enter to continue.")
        if not same_terminal() or source.readline().strip().casefold() != "x" or not same_terminal():
            return None
        if active:
            answered = True
            return {"withdraw": "1"}
        show("Usa solo una dirección ficticia.", "Use a fictional address only.")
        with warnings.catch_warnings():
            # No aceptar la alternativa de getpass que deja el texto visible.
            warnings.simplefilter("error", getpass.GetPassWarning)
            address = getpass.getpass("Private email (hidden) > " if english else "Correo privado (oculto) > ")
        if not same_terminal():
            return None
        answered = True
        return {"monthly_report": "1", "report_email": address}

    try:
        result = review(choose)
    except (EOFError, KeyboardInterrupt, getpass.GetPassWarning, OSError):
        # El anfitrión pudo confirmar antes del corte. No repetir la elección
        # ni asegurar que sigue vigente el estado que se mostró al principio.
        result = "unconfirmed" if answered else "unchanged"
    finally:
        available = False
    messages = {
        "unchanged": ("Sin cambios.", "No changes."),
        "requested": ("Solicitud guardada para este agente.", "Request saved for this agent."),
        "withdrawn": ("Consentimiento retirado. Correo eliminado.", "Consent withdrawn. Email deleted."),
        "changed": ("La solicitud cambió. Vuelve a consultarla.", "The request changed. Check it again."),
        "unconfirmed": ("Sin confirmación. Consulta el estado al volver con la misma clave.",
                        "No confirmation. Check the status when you return with the same key."),
        "invalid": ("Usa un correo ficticio válido. Sin cambios.", "Use a valid fictional email. No changes."),
    }
    if type(result) is not str or result not in messages:
        result = "unconfirmed"
    if same_terminal():
        show(*messages[result])
    return result
