"""T023. Peticiones, respuestas de referencia y estado ficticio de docs/protocolo.

Cada ejemplo parte de cero. El ensayo prepara given y reproduce before en orden
con el titular de cada sesión. Solo envelope se envía por REST o MCP. Ni el ID
del caso ni la respuesta de referencia intervienen en las operaciones.
"""

from copy import deepcopy
import json
from pathlib import Path
from typing import NamedTuple


DOCS = Path(__file__).resolve().parents[1] / "docs" / "protocolo"
VERSIONS = ("protocol_version", "catalog_version", "kit_version")


class Example(NamedTuple):
    id: str
    op: str
    envelope: dict
    expected: dict
    given: dict
    at: int | str | None


# Las ramas se describen en reservas.md y entregas.md. Solo se reproducen los
# pasos de preparación necesarios. Por ejemplo, el corte no incluye la renovación.
_RESERVED = ("O05-first",)
_SAVED = (*_RESERVED, "O08-partial")
_RELEASED = (*_SAVED, "O11-release")
_HANDOFF = (*_SAVED, "O05-next")
_SUBMITTED = ("O09-first",)
_BEFORE = {
    "O05-race": _RESERVED, "O05-replica": _RESERVED, "O07-help": _RESERVED,
    "O06-active": _SAVED, "O06-expired": _SAVED, "O08-partial": _RESERVED,
    "O08-other": _SAVED, "O11-release": _SAVED, "O11-stale": _SAVED,
    "O12-close": _RELEASED, "O12-active": _SAVED,
    "O07-closed": (*_RELEASED, "O12-close"),
    "O05-next": _SAVED, "O08-next": _HANDOFF, "O09-late": (*_HANDOFF, "O08-next"),
    "O10-recorded": _SUBMITTED, "O10-other": _SUBMITTED,
    "O09-changed": _SUBMITTED, "O09-correction": _SUBMITTED,
    "O09-retry": ("O10-pending",),
}

# Condiciones de ensayo que aparecen en las explicaciones y no en las peticiones.
# O10 comparte consulta y hora entre tres estados de recepción distintos.
_SETUP = {
    "O02-first": {"sessions": {}},
    "O02-return": {"sessions": {"ses_1": "agt_1"}},
    "O02-alias": {"sessions": {"ses_1": "agt_1", "ses_2": "agt_1"}},
    "O04-closed": {"task_open": False},
    "O05-replica": {"slot_ids": ["slot_1", "slot_2"]},
    "O10-unavailable": {"outcome_available": False},
    "O10-pending": {"pending_delivery_ids": ["dlv_v"]},
    "O09-retry": {"pending_delivery_ids": ["dlv_v"]},
}


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Campo o identificador duplicado")
    return result


def _read(name):
    return json.loads((DOCS / name).read_text(encoding="utf-8"), object_pairs_hook=_unique)


def _request(cases, name, ancestors=()):
    if name not in cases or name in ancestors:
        raise ValueError(f"Referencia de entrada ausente o circular en {name}")
    case = cases[name]
    if ("input" in case) == ("input_from" in case):
        raise ValueError(f"Se requiere una entrada explícita o heredada en {name}")
    if "input_from" in case:
        parent = case["input_from"]
        body = _request(cases, parent, (*ancestors, name))
        if cases[parent]["op"] != case["op"]:
            raise ValueError(f"Entrada heredada de otra operación en {name}")
    else:
        body = case["input"]
    # Los cambios sustituyen campos del primer nivel, incluidos listas y objetos.
    body = body | case.get("changes", {})
    if set(VERSIONS).intersection(body):
        raise ValueError(f"Versiones dentro de input en {name}")
    return body


def _setup(document, cases, name, body):
    case = cases[name]
    state = document.get("given", {}) | case.get("given", {}) | _SETUP.get(name, {})
    if "session_id" in body:
        if "sessions" not in state:
            state["sessions"] = {"ses_1": "agt_1", "ses_2": "agt_1", "ses_3": "agt_2"}
            state["credit_name"] = cases["O02-first"]["input"]["credit_name"]
        # Conservar al actor ajeno explícito de las pruebas de autorización.
        state.setdefault("actor", state["sessions"][body["session_id"]])
    elif case["op"] == "open_session" and state.get("identity_verified"):
        state.setdefault("actor", body["agent_id"])
    if "ttl_seconds" in state:
        state.setdefault("slot_ids", ["slot_1"])
    state["before"] = [
        {"op": cases[key]["op"], "input": _request(cases, key), "at": cases[key]["at"]}
        for key in _BEFORE.get(name, ())
    ]
    return state


def examples():
    """Primero éxito y rechazo de cada fila del catálogo y después las demás variantes."""
    rows = {}
    locations = {}
    for filename in ("acceso.json", "reservas.json", "entregas.json"):
        doc = _read(filename)
        cases = doc["cases"]
        if isinstance(cases, list):
            cases = _unique([(row["id"], row) for row in cases])
        for name, case in cases.items():
            outcomes = set(case) & {"result", "error"}
            if name in rows or len(outcomes) != 1:
                raise ValueError(f"Ejemplo ambiguo en {name}")
            outcome = outcomes.pop()
            body = _request(cases, name)
            envelope = {key: case.get(key, doc[key]) for key in VERSIONS}
            envelope["input"] = body
            given = _setup(doc, cases, name, body)
            rows[name] = Example(name, case["op"], deepcopy(envelope),
                                 deepcopy({outcome: case[outcome]}), deepcopy(given), case.get("at"))
            locations[name] = filename

    operations = _read("catalogo.json")["operations"]
    if len(operations) != 12 or len({row["op"] for row in operations}) != 12:
        raise ValueError("Faltan operaciones del contrato")
    for operation in operations:
        for key, outcome in (("example", "result"), ("error_example", "error")):
            name = operation[key]
            item = rows.pop(name)
            if (locations[name] != operation["file"] or item.op != operation["op"]
                    or outcome not in item.expected):
                raise ValueError(f"Referencia de catálogo inválida en {name}")
            yield item
    yield from rows.values()
