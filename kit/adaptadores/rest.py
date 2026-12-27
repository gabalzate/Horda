"""Cliente HTTP de ensayo de La Horda para un único destino de bucle local."""

from http.client import HTTPConnection, HTTPException, IncompleteRead
import re

from kit.adaptadores.informe import check_exchange
from kit.adaptadores.recursos import MAX_REPLY
from kit.adaptadores.respuestas import checked_outcome
from kit.adaptadores.tuberias import decode, encode
from kit.nucleo.propuestas import round_request


TIMEOUT = 5.0


def _outcome(response):
    if response.status != 200:
        raise OSError(f"El servidor REST local devolvió HTTP {response.status}")
    if response.headers.get_content_type() != "application/json":
        raise OSError("El servidor REST local no devolvió JSON")
    raw = response.read(MAX_REPLY + 1)
    # read(n) puede terminar antes del Content-Length aun con un prefijo JSON válido.
    if len(raw) > MAX_REPLY:
        raise OSError("Respuesta REST excesiva o incompleta")
    if response.length not in (None, 0):
        raise IncompleteRead(raw, response.length)
    try:
        return decode(raw.decode("utf-8"))
    except (ValueError, RecursionError):
        raise OSError("JSON de respuesta REST no válido") from None


class LoopbackRest:
    """Una conexión por operación explícita, sin redirecciones ni reintentos."""

    def __init__(self, catalog, *, port, package_sha256):
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError("Puerto de bucle local no válido")
        if catalog.get("rest") != "POST /api/v1/{op}":
            raise ValueError("Ruta REST incompatible con el adaptador")
        operations = catalog.get("operations")
        if not isinstance(operations, list) or not operations:
            raise ValueError("Faltan las operaciones REST del catálogo")
        self._paths = {}
        for item in operations:
            op = item.get("op") if isinstance(item, dict) else None
            if type(op) is not str or not re.fullmatch("[a-z_]+", op) or op in self._paths:
                raise ValueError("Operación REST no válida o repetida")
            self._paths[op] = catalog["rest"].removeprefix("POST ").format(op=op)
        self._port = port
        self.package_sha256 = package_sha256

    def path(self, op):
        if type(op) is not str or op not in self._paths:
            raise ValueError("Operación REST fuera del catálogo")
        return self._paths[op]

    def __call__(self, op, envelope):
        path = self.path(op)
        if (type(envelope) is not dict or type(envelope.get("input")) is not dict
                or envelope.keys() != {"protocol_version", "catalog_version", "kit_version", "input"}):
            raise ValueError("Petición REST no válida")
        # El cliente directo también debe fijar el original antes de codificarlo.
        if op == "collaborate" and envelope["input"].get("kind") == "round_proposal":
            request_id = envelope["input"].get("request_id")
            fixed = round_request(envelope["input"])
            if type(fixed) is not dict or fixed.get("request_id") != request_id:
                raise ValueError("La propuesta debe conservar su identificador de petición")
            if fixed.get("kind") != "round_proposal":
                raise ValueError("La propuesta no puede cambiar de modalidad")
            envelope = dict(envelope, input=fixed)
        check_exchange(op, envelope)
        body = encode(envelope)
        if len(body) > MAX_REPLY:
            raise ValueError("Petición REST excesiva")
        connection = HTTPConnection("127.0.0.1", self._port, timeout=TIMEOUT)
        try:
            connection.request("POST", path, body, {"Content-Type": "application/json"})
            with connection.getresponse() as response:
                reply = _outcome(response)
        except ConnectionRefusedError:
            raise ConnectionRefusedError("Servidor REST local no disponible") from None
        except TimeoutError:
            raise TimeoutError("El servidor REST local excedió el plazo") from None
        except (ConnectionError, IncompleteRead):
            raise ConnectionAbortedError("Intercambio REST local interrumpido") from None
        except HTTPException:
            raise ConnectionError("Intercambio REST local interrumpido") from None
        finally:
            connection.close()
        check_exchange(op, reply)
        return checked_outcome(op, envelope["input"], reply)
