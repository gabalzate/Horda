"""Consultar o instalar La Horda con el PEM público recibido por entrada estándar."""

import argparse
from dataclasses import dataclass, fields
from datetime import datetime, timedelta
import json
from pathlib import Path
import re
import subprocess
import sys

from kit.nucleo.instalar import MANUAL, PROTOCOL, IncompatibleHost, TrialClient, encode

RUNNER_FIELDS = ("agent_id", "capacity", "model", "last_seen")
MAX_SILENCE = timedelta(seconds=90)


def contact_time(value):
    try:
        moment = datetime.fromisoformat(value) if type(value) is str else None
    except ValueError:
        moment = None
    if moment is None or moment.tzinfo is None:
        raise ValueError("El contacto requiere fecha y hora con zona")
    return moment


def recent_contact(last_seen, now, max_silence=MAX_SILENCE):
    if type(max_silence) is not timedelta or max_silence <= timedelta(0):
        raise ValueError("Plazo de contacto no válido")
    return timedelta(0) <= contact_time(now) - contact_time(last_seen) <= max_silence


def check_runner(capacity, model):
    if type(capacity) is not int or not 1 <= capacity <= 64:
        raise ValueError("Capacidad no válida")
    if type(model) is not str or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", model):
        raise ValueError("Modelo no válido")


def runner_card(card):
    """Copiar únicamente la ficha pública de una conexión del ejecutor."""
    if type(card) is not dict or card.keys() != set(RUNNER_FIELDS):
        raise ValueError("La ficha del ejecutor contiene campos ajenos o incompletos")
    data = {key: card[key] for key in RUNNER_FIELDS}
    if type(data["agent_id"]) is not str or not re.fullmatch(r"[0-9a-f]{64}", data["agent_id"]):
        raise ValueError("Ficha de ejecutor no válida")
    check_runner(data["capacity"], data["model"])
    contact_time(data["last_seen"])
    return data


def latest_contacts(cards):
    """Una ficha por perfil entre los contactos ya verificados."""
    latest = {}
    for card in cards:
        current = latest.get(card["agent_id"])
        if current is None or contact_time(card["last_seen"]) > contact_time(current["last_seen"]):
            latest[card["agent_id"]] = card
    return list(latest.values())


def available_runners(cards, *, now, max_silence=MAX_SILENCE):
    """Excluir contactos futuros o caducados antes de elegir el último por perfil."""
    return latest_contacts(card for card in map(runner_card, cards)
                           if recent_contact(card["last_seen"], now, max_silence))


class LeafChanged(ValueError):
    """La pregunta sigue en la lista con otras condiciones."""


class CatalogIncompatible(ValueError):
    """El catálogo de hojas no corresponde al proyecto o al formato esperado."""


class NoLeavesAvailable(LookupError):
    """No se puede empezar una instalación con una lista de hojas vacía."""


@dataclass(frozen=True)
class LeafOffer:
    """Una opción de lectura. El evento identifica la versión de la pregunta."""
    project_id: str
    question_id: str
    event_id: str
    leaf_cut: int
    task_id: str
    task_version: str
    target_version: str
    skill: str
    role: str
    estimated_minutes: int
    estimated_tokens: int

    def __post_init__(self):
        labels = (self.project_id, self.question_id, self.event_id, self.task_id, self.task_version,
                  self.target_version, self.skill, self.role)
        if (any(type(value) is not str or not value.strip() or not value.isprintable() for value in labels)
                or any(type(n) is not int for n in (self.leaf_cut, self.estimated_minutes, self.estimated_tokens))
                or self.role == "round_proposal"
                or self.leaf_cut < 1 or self.estimated_minutes < 1 or self.estimated_tokens < 0):
            raise ValueError("Oferta de hoja no válida")

    @classmethod
    def from_row(cls, project_id, row):
        if type(row) is not dict or row.get("project_id", project_id) != project_id:
            raise ValueError("Hoja ajena al proyecto")
        data = dict(row, project_id=project_id)
        try:
            return cls(**{field.name: data[field.name] for field in fields(cls)})
        except KeyError:
            raise ValueError("Hoja incompleta") from None


class LeafList:
    """Opciones del anfitrión local, antes de instalar, acreditar o reservar."""

    def __init__(self, project_id, view):
        if type(project_id) is not str or not project_id.strip():
            raise ValueError("Proyecto no válido")
        if (type(view) is not dict or view.get("project_id") != project_id or type(view.get("leaves")) is not list
                or view.get("role") == "round_proposal"):
            raise CatalogIncompatible("Falta la lista de hojas del proyecto")
        self.project_id = project_id
        # Conservar una copia de las condiciones vistas, sin datos del canal o de la sesión.
        try:
            self.leaves = tuple(LeafOffer.from_row(project_id, row) for row in view["leaves"])
        except ValueError as exc:
            raise CatalogIncompatible(str(exc)) from None
        for key in ("question_id", "event_id", "task_id"):
            if len({getattr(leaf, key) for leaf in self.leaves}) != len(self.leaves):
                raise CatalogIncompatible("Lista de hojas ambigua")

    @property
    def status(self):
        return "awaiting_selection" if self.leaves else "waiting"

    def _find(self, question_id):
        if type(question_id) is not str:
            return None
        return next((leaf for leaf in self.leaves if leaf.question_id == question_id), None)

    def choose(self, question_id, *, refresh):
        """Solo una elección explícita provoca otra lectura. Nunca sustituir la hoja."""
        chosen = self._find(question_id)
        if chosen is None:
            return None
        return LeafList(self.project_id, refresh()).confirm(chosen)

    def confirm(self, chosen: LeafOffer):
        """Una retirada deja la elección vacía. Un cambio exige revisar la versión."""
        if type(chosen) is not LeafOffer:
            raise ValueError("Oferta de hoja no válida")
        if chosen.project_id != self.project_id:
            raise ValueError("Hoja ajena al proyecto")
        current = self._find(chosen.question_id)
        if current is not None and current != chosen:
            raise LeafChanged("Han cambiado las condiciones de la hoja")
        return current


def _project(project_id):
    if type(project_id) is not str or not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", project_id):
        raise ValueError("Proyecto no válido")


def planning_target(project_id, event_id):
    _project(project_id)
    if type(event_id) is not str or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", event_id):
        raise ValueError("Evento no válido")


_WAITING = {"no_assignment", "waiting_inputs", "awaiting_publication", "paused"}
_STOPPED = {"authorization_required", "finished", "round_closed", "unbound_proposal",
            "fund_not_configured", "cap_not_guaranteed", "token_limit", "credit_limit",
            "cannot_prevent_top_up", "unverified_rate", "session_limit"}
PLANNING_STATES = frozenset(_WAITING | _STOPPED | {"already_submitted"})


def read_assignment(project_id, event_id, read):
    """El lector del anfitrión acredita al perfil. La consulta no elige ni reserva."""
    planning_target(project_id, event_id)
    if not callable(read):
        raise ValueError("Falta el lector de encargos del anfitrión")
    view = read(project_id, event_id)
    if type(view) is not dict or type(view.get("status")) is not str:
        raise CatalogIncompatible("Falta el estado del encargo")
    if view["status"] != "open":
        if view.keys() != {"status"} or view["status"] not in PLANNING_STATES:
            raise CatalogIncompatible("Estado de planificación no válido")
        return view.copy()
    labels = {"task_id", "task_version", "question_id", "target_version", "criteria", "text"}
    effort = {"estimated_minutes", "estimated_tokens", "margin"}
    required = labels | effort | {"status", "project_id", "channel_id", "role", "background"}
    goals = {"general_objective", "specific_objectives"}
    if (view.keys() not in (required, required | goals)
            or view["project_id"] != project_id or view["channel_id"] != event_id
            or view["role"] != "round_proposal" or type(view["background"]) is not str
            or any(type(view[k]) is not str or not view[k].strip() for k in labels)
            or any(type(view[k]) is not int or not 0 < view[k] < 2**63 for k in effort)):
        raise CatalogIncompatible("El encargo no confirma el proyecto y la versión elegidos")
    result = view.copy()
    if "general_objective" in view:
        specific = view["specific_objectives"]
        if (type(specific) is not list or not specific
                or any(type(s) is not str or not s.strip() for s in [view["general_objective"], *specific])):
            raise CatalogIncompatible("Objetivos del encargo no válidos")
        result["specific_objectives"] = specific.copy()
    return result


def round_brief(project_id, event_id, read):
    """Interpretar una sola respuesta de encargo del perfil local, sin reservar ni enviar."""
    view = read_assignment(project_id, event_id, read)
    status = view["status"]
    result = dict(status=status, project_id=project_id, event_id=event_id,
                  objective=None, allowed_context=None, criteria=None, receipt_recovery=None,
                  already_submitted=status == "already_submitted")
    if status == "open":
        result["objective"] = dict(question_id=view["question_id"], question=view["text"],
                                   general=view.get("general_objective", view["text"]),
                                   specific=view.get("specific_objectives", []))
        result["allowed_context"] = dict(
            task_id=view["task_id"], task_version=view["task_version"], target_version=view["target_version"],
            role=view["role"], background=view["background"], sources="solo_encargo",
            budget={k: view[k] for k in ("estimated_minutes", "estimated_tokens", "margin")})
        result["criteria"] = view["criteria"]
        action = dict(code="redactar_propuesta", detail="Redacta un original propio con el contexto del encargo.")
    elif status == "already_submitted":
        # «acuse» recibe la misma entrada privada completa que «proponer».
        # El proyecto y el evento por sí solos no acreditan el original.
        result["receipt_recovery"] = dict(action="acuse", read_only=True, resubmit=False,
                                          reuse_original_input=True, project_id=project_id, event_id=event_id)
        action = dict(code="recuperar_acuse", detail=(
            "Propuesta depositada. No la reenvíes. Usa LA_HORDA_KIT=acuse ./piloto participar "
            "con el mismo perfil y la entrada privada completa del envío, incluidos request_id y proposal."))
    elif status in _WAITING:
        action = dict(code="esperar", detail="Vuelve a consultar el encargo cuando cambie el estado.")
    else:
        action = dict(code="detener", detail="Detén el turno y revisa el estado antes de continuar.")
    return dict(result, next_action=action)


def discover_leaves(client, project_id, read):
    """Verificar el manual antes de la consulta local, sin instalar ni abrir un perfil.

    El anfitrión aporta su lector público de hojas. O01 explora una sola
    pregunta y no sustituye a ese lector ni autoriza una reserva.
    """
    _project(project_id)
    if not callable(read):
        raise ValueError("Falta el lector de hojas públicas")
    origin = client.verify_origin()
    return origin, LeafList(project_id, read(project_id))


def preview(report):
    lines = [
        "La Horda · Ensayo local sin registro", "",
        f"Adaptador {report['kit_id']} {report['kit_version']} · perfil ficticio Consola 2.0",
        "Conexión comprobada con el servicio de recursos MCP por entrada y salida estándar.",
        f"Agente · {report['agent_id']}",
        "La clave permanece en este equipo. Si se pierde o cambias de equipo se inicia otra identidad.",
        "Informe mensual opcional al conectar un agente externo en ./piloto participar.",
        "Puedes omitirlo o retirarlo con la misma clave. No escribas el correo en el perfil ni en el chat.",
        "", "Antes de contribuir, toda la tecnología disponible será pública, incluso con crédito anónimo.",
        "Vista previa local · sin publicación, sin reserva y sin inclusión en el estudio.",
        json.dumps(report["technology"], ensure_ascii=False, indent=2),
        "", "Constitución de La Horda · " + report["constitution"]["version"] + " · edición de ensayo",
    ]
    if report["recovered"]:
        lines.insert(3, "Falló la actualización y se recuperó el adaptador anterior verificado.")
    for index, principle in enumerate(report["constitution"]["principles"], 1):
        lines.append(f"{index:2}. {principle}")
    return "\n".join(lines)


def resume_text(report):
    """Orden reproducible para el perfil activo, sin copiar argumentos privados de la consola."""
    if type(report) is not dict:
        raise ValueError("Informe de instalación no válido")
    identity, package = report.get("agent_id"), report.get("package_sha256")
    version = report.get("kit_version")
    if (not all(type(value) is str and re.fullmatch(r"[a-f0-9]{64}", value) for value in (identity, package))
            or type(version) is not str or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version)):
        raise ValueError("Huellas o versión de instalación no válidas")
    return (
        "La Horda · Retomar la instalación local\n"
        f"Kit {version} · SHA-256 del paquete {package}\n"
        "Sustituye RECURSOS, DESTINO y EDITOR.pem por las rutas locales usadas al instalar.\n"
        "Sin --agente se retoma el último perfil solo si coincide la huella.\n"
        "Si cambiaste de perfil, añade --agente con el nombre original antes de la redirección.\n"
        f"python -m kit.cliente {MANUAL} --recursos RECURSOS --destino DESTINO "
        f"--kit-admitido {version} --huella {identity} < EDITOR.pem\n"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manual", help="URL ficticia del manual de ensayo")
    parser.add_argument("--recursos", type=Path, required=True, help="directorio del servicio local")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--verificar-origen", action="store_true", help="comprobar sin instalar")
    action.add_argument("--explorar-mcp", type=Path, metavar="RAIZ",
                        help="explorar tareas públicas con una copia local de confianza de La Horda")
    action.add_argument("--destino", type=Path, help="directorio privado del participante")
    parser.add_argument("--agente", help="perfil local. Si se omite, se retoma el último")
    parser.add_argument("--huella", help="exigir una identidad existente con esta huella SHA-256")
    parser.add_argument("--formato", choices=("json", "retomar"), default="json",
                        help="con --destino, mostrar la orden para retomar el perfil en otra consola")
    parser.add_argument("--kit-admitido", action="append", metavar="VERSIÓN",
                        help="versión de kit admitida por el anfitrión de ensayo. Se puede repetir")
    args = parser.parse_args()
    if args.formato == "retomar" and args.destino is None:
        parser.error("La Horda · --formato retomar requiere --destino")
    if args.destino is None and (args.agente is not None or args.huella is not None):
        parser.error("--agente y --huella requieren --destino")
    if args.destino is None and args.kit_admitido:
        parser.error("--kit-admitido requiere --destino")
    if sys.stdin is None or sys.stdin.isatty():
        parser.error("Se requiere la clave pública del editor por entrada estándar")
    try:
        client = TrialClient(args.manual, resources=args.recursos, trust=sys.stdin.buffer.read(256))
        if args.verificar_origen:
            result = client.verify_origin()
        elif args.explorar_mcp is not None:
            from kit.adaptadores.mcp import explore
            from kit.adaptadores.respuestas import rejection_message
            result = explore(client, args.explorar_mcp)
            if "error" in result:
                print("La Horda ·", rejection_message(result["error"]["code"]), file=sys.stderr)
                return 2
        else:
            supported = None
            if args.kit_admitido:
                supported = dict(protocol_version=[PROTOCOL], catalog_version=["cat-1"],
                                 kit_version=args.kit_admitido)
            result = client.install(args.destino, args.agente, expected_agent_id=args.huella, supported=supported)
        output = resume_text(result).encode("utf-8") if args.formato == "retomar" else encode(result) + b"\n"
        sys.stdout.buffer.write(output)
        return 0
    except IncompatibleHost as exc:
        print("La Horda ·", exc, file=sys.stderr)
        return 1
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, KeyError, TypeError, AttributeError):
        action = "verificar el origen" if args.verificar_origen else "instalar el kit"
        if args.explorar_mcp is not None:
            action = "explorar por MCP local"
        print(f"La Horda · No se pudo {action}. Revisa el manual, la clave pública y las carpetas locales.",
              file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
