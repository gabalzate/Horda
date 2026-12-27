"""T035 de La Horda. Contrastes locales de P30 y de la transcripción documental.

El anfitrión entrega el documento de T032 y solo los bytes ya comprobados de
esa versión. El contraste no acredita origen, reproducción ni validez científica.
"""
import csv
from fractions import Fraction
from io import StringIO
import json
import re

from kit.nucleo.paquetes import validate_document, validate_source_reference
from .recepcion import checked_inputs


_RUTAS = {"/baseEvaluation/validationBpb", "/final/baseValidationBpb", "/final/sftValidationBpb"}


class _Pendiente(ValueError):
    pass


def _numero(texto):
    # Solo decimales no negativos de las muestras. Sin conversión a coma flotante.
    if type(texto) is not str or not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", texto):
        raise _Pendiente("Se requiere una cifra decimal sin expresión ni exponente.")
    return Fraction(texto)


def _tarifa(texto, localizador):
    if localizador != "B/importe,B/horas":
        raise _Pendiente("Se requieren el importe y las horas de la misma oferta B.")
    filas = csv.reader(StringIO(texto, newline=""), strict=True)
    if next(filas, None) != ["oferta", "importe", "horas", "unidad"]:
        raise _Pendiente("La cabecera de tarifas no identifica los cuatro campos esperados.")
    oferta = None
    for fila in filas:
        if len(fila) != 4:
            raise _Pendiente("Hay una fila con un número de campos incorrecto.")
        if fila[0] == "B":
            if oferta is not None:
                raise _Pendiente("La oferta B está repetida.")
            oferta = fila
    if oferta is None or oferta[3] != "EUR":
        raise _Pendiente("Falta la oferta B expresada en EUR.")
    importe, horas = map(_numero, oferta[1:3])
    if not horas:
        raise _Pendiente("La duración debe ser positiva.")
    return importe / horas


def _cita(texto, localizador):
    if localizador != "cláusula 2":
        raise _Pendiente("Solo se admite la cláusula 2 del documento de la oferta B.")
    prefijo = "Cláusula 2. "
    citas = [linea[len(prefijo):] for linea in texto.splitlines() if linea.startswith(prefijo)]
    if len(citas) != 1 or not citas[0].strip():
        raise _Pendiente("Falta una cláusula 2 única con texto.")
    return citas[0]


def _unicos(pares):
    datos = dict(pares)
    if len(datos) != len(pares):
        raise _Pendiente("El extracto contiene campos repetidos.")
    return datos


def _metrica(texto, localizador, entrada):
    if localizador not in _RUTAS:
        raise _Pendiente("La ruta no pertenece a las tres métricas BPB del ensayo.")
    datos = json.loads(texto, object_pairs_hook=_unicos)
    if (type(datos) is not dict or datos.keys() != {"source", "consulted_at", "values"}
            or type(datos["values"]) is not dict):
        raise _Pendiente("El formato del extracto documental es incorrecto.")
    if datos["source"] != entrada["reference"] or datos["consulted_at"] != entrada["version"]:
        raise _Pendiente("El origen o la fecha del extracto difieren de la entrada citada.")
    if localizador not in datos["values"]:
        raise _Pendiente("La ruta citada no aparece en el extracto.")
    return datos["values"][localizador]


# Cada ficha enlaza tipo, operación y redondeo con las unidades de entrada y salida.
_REGLAS = {
    "TAB": ("number", "divide", "exact", "EUR, horas", "EUR/h"),
    "E124": ("passage", "quote", "none", "EUR por turno", "texto"),
    "extracto": ("number", "lookup", "none", "BPB", "BPB"),
}


def _contrastar(afirmacion, entrada, datos, clave):
    regla = _REGLAS.get(clave)
    if regla is None or tuple(afirmacion[k] for k in ("kind", "operation", "rounding")) != regla[:3]:
        raise _Pendiente("Tipo, operación o redondeo fuera del ensayo.")
    if entrada["units"] != regla[3]:
        raise _Pendiente("Unidad de entrada incompatible con la operación.")
    if afirmacion["unit"] != regla[4]:
        return "discrepante", "La unidad de la afirmación difiere de la unidad resultante.", None
    texto = datos.decode("utf-8")
    localizador, valor = afirmacion["locator"], afirmacion["value"]
    if clave == "TAB":
        obtenido = _tarifa(texto, localizador)
        coincide = obtenido == _numero(valor)
        motivo = "Cociente exacto del importe en EUR entre las horas de la fila B."
    elif clave == "E124":
        obtenido = _cita(texto, localizador)
        coincide = obtenido == valor
        motivo = "Cita literal de la cláusula 2."
    else:
        obtenido = _metrica(texto, localizador, entrada)
        coincide = _numero(obtenido) == _numero(valor)
        motivo = "Coincidencia con el valor transcrito en BPB."
    if coincide:
        return "respaldada", motivo, str(obtenido)
    return "discrepante", "El valor o pasaje difiere del obtenido en la ubicación citada.", str(obtenido)


def _entrada(entradas, clave):
    candidatas = [fila for fila in entradas if fila["artifact_id"] == clave]
    return candidatas[0] if len(candidatas) == 1 else None


def _indice_entradas(entradas):
    """Resolver todo el lote en una pasada. Cualquier repetición deja la clave ambigua."""
    indice = {}
    for fila in entradas:
        clave = fila["artifact_id"]
        indice[clave] = None if clave in indice else fila
    return indice


def _evaluar(afirmacion, entrada, archivos, regla):
    clave = afirmacion["artifact_id"]
    try:
        if entrada is None:
            raise _Pendiente("La afirmación requiere una única entrada identificada.")
        if clave not in archivos:
            raise _Pendiente("Faltan bytes comprobados para esta entrada.")
        estado, motivo, obtenido = _contrastar(afirmacion, entrada, archivos[clave], regla)
    except _Pendiente as error:
        estado, motivo, obtenido = "no_evaluable", str(error), None
    except (ValueError, csv.Error, RecursionError):
        estado, motivo, obtenido = "no_evaluable", "Formato de archivo o de cifra no admitido.", None
    return dict(afirmacion, version=entrada["version"] if entrada else None,
                estado=estado, motivo=motivo, obtenido=obtenido)


def comprobar(document: dict, archivos: dict[str, bytes]) -> list[dict]:
    """Un resultado por afirmación en el orden registrado. Sin abrir rutas ni direcciones."""
    validate_document(document)
    if type(archivos) is not dict or any(type(k) is not str or type(v) is not bytes
                                        for k, v in archivos.items()):
        raise ValueError("Se requieren identificadores de artefacto y bytes comprobados.")
    indice = _indice_entradas(document["inputs"])
    resultados = []
    for claim in document["claims"]:
        clave = claim["artifact_id"]
        resultados.append(_evaluar(claim, indice.get(clave), archivos, clave))
    return resultados


def review_packet(raw: bytes, *, expected_target, confirmed_sha256, as_of, observations=()):
    """Usar solo las lecturas íntegras más recientes del manifiesto confirmado.

    Se cotejan cifras y pasajes en el mismo proceso, sin reenviar el contenido.
    La omisión de una prueba esencial sigue abierta aun si otra cifra coincide.
    """
    receipt, checked = checked_inputs(raw, expected_target=expected_target,
                                      confirmed_sha256=confirmed_sha256, as_of=as_of,
                                      observations=observations)
    doc = json.loads(receipt.manifest)["document"]
    return receipt, comprobar(doc, checked)


def review_tariff_citation(raw: bytes, *, reference, expected_target, confirmed_sha256, as_of, observations=()):
    """Contraste privado de la tabla de §16.5 citada en un comprobante O10.

    El anfitrión aporta la referencia registrada y, por separado, el
    destino y la confirmación de T032. El identificador de la fuente
    sustituye a TAB únicamente para esta cita. El contraste mantiene
    separados los pendientes del archivo y los de las afirmaciones.
    """
    validate_source_reference(reference)
    if reference["manifest_sha256"] != confirmed_sha256:
        raise PermissionError("La cita no corresponde al manifiesto confirmado")
    receipt, checked = checked_inputs(raw, expected_target=expected_target, confirmed_sha256=confirmed_sha256,
                                      as_of=as_of, observations=observations)
    manifest = json.loads(receipt.manifest)
    doc = manifest["document"]
    target = doc["target"]
    if any(reference[key] != target[key] for key in ("project_id", "question_id", "event_id")):
        raise PermissionError("La cita no corresponde a esta versión del aporte")

    uid = reference["source_id"]
    item = next((row for row in manifest["inventory"] if row["artifact_id"] == uid), None)
    entry = _entrada(doc["inputs"], uid)
    if (not entry or not item or item["role"] != "input" or item["version"] != reference["version"]
            or item["sha256"] != reference["sha256"]):
        raise PermissionError("La tabla citada no corresponde a la entrada autorizada")
    claims = [_evaluar(claim, entry, checked, "TAB") for claim in doc["claims"] if claim["artifact_id"] == uid]
    if not claims:
        raise ValueError("Falta una afirmación vinculada a la tabla citada")
    return dict(receipt=receipt, source_id=uid, label=item["label"], input_units=entry["units"],
                claims=claims, pending_claims=[c["claim_id"] for c in claims if c["estado"] != "respaldada"])
