"""Información mínima del registro de uso que se comparte con La Horda."""
import re


def execution_id(value):
    if type(value) is not str or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", value):
        raise ValueError("Identificador de ejecución no válido")


def validate(state, tokens, source, revision):
    if type(revision) is not int or not 0 < revision < 2**31:
        raise ValueError("Revisión de consumo no válida")
    if state == "unknown" and tokens is None and source is None:
        return
    if (state not in ("estimated", "measured") or type(tokens) is not int
            or not 0 <= tokens < 2**63 or source not in ("agent", "kit", "adapter", "environment")):
        raise ValueError("Se requiere una procedencia declarable y un acumulado")


def counters(entry):
    # El identificador de sesión, los límites, el motivo libre y el delta son locales.
    data = {key: entry[key] for key in ("run_id", "revision", "state", "tokens", "source", "final")}
    execution_id(data["run_id"])
    validate(data["state"], data["tokens"], data["source"], data["revision"])
    if type(data["final"]) is not bool:
        raise ValueError("Se requiere declarar el cierre")
    data["corrected"] = bool(entry["reason"].strip())
    return data
