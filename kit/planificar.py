"""La Horda · Perfiles y depósitos manuales sobre la base local de ./piloto iniciar."""

import argparse
from dataclasses import asdict
import json
import os
from pathlib import Path
import stat
import sys
from tempfile import TemporaryDirectory

from kit import cliente, ensayo
from kit.adaptadores.recursos import MAX_REPLY
from kit.nucleo import instalar

_LEAF = ("vista-hoja", "trabajar", "recuperar")
_ACTIONS = ("instalar", "encargo", "proponer", "acuse", "avance", "hojas", "observar", "voluntario", *_LEAF)


def distribution(root):
    """Crear una distribución ficticia una vez. Conservar solo el PEM público del editor."""
    directory = root / "distribucion"
    if not directory.exists():
        with TemporaryDirectory(dir=root) as tmp:
            work = Path(tmp)
            folder, trust = ensayo.publish(work, ensayo.artifacts())
            ready = instalar.private(work / "paquete")
            (ready / "editor.pem").write_bytes(trust)
            folder.rename(ready / "servicio")
            ready.rename(directory)
    instalar.private(directory)
    return _client(directory)


def _client(directory):
    if not directory.is_dir():
        raise ValueError("Falta instalar la distribución local")
    path = instalar.private(directory) / "editor.pem"
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 256:
        raise ValueError("Falta la clave pública del editor local")
    return cliente.TrialClient(instalar.MANUAL, resources=directory / "servicio", trust=path.read_bytes())


def install(directory):
    from servidor.administracion.configuracion import effective_settings
    root = instalar.private(directory)
    client = distribution(root)
    profiles = effective_settings()["founders"]["profiles"]
    return {name: client.open_profile(root / "kit", name.lower()).agent_id
            for name in (profile["name"] for profile in profiles)}


def open_runner(directory, agent, identity, *, web_key, capacity, model, **options):
    """Reabrir con el cliente una identidad instalada. Todavía falta el reto del titular."""
    from kit.ejecutor import Ejecutor
    if type(identity) is not str or not identity.strip():
        raise ValueError("Se requiere la huella del perfil existente")
    root = instalar.private(directory)
    client = _client(root / "distribucion")
    local = client.open_profile(root / "kit", agent, expected_agent_id=identity)
    return Ejecutor(root / "kit", local, web_key=web_key, capacity=capacity, model=model, **options)


def model_proposal(connection, provider, claim, *, project_id, event_id, read, permission, request_id):
    """Consultar el encargo antes de reservar una sesión.

    El anfitrión ligado al perfil inicia y reclama el intento dentro de
    claim. Al volver de claim ya debe estar confirmada la transacción.
    El depósito y la conciliación corresponden al anfitrión.
    """
    if type(request_id) is not str or not request_id.strip() or len(request_id) > 128 or "\0" in request_id:
        raise ValueError("Solicitud no válida")
    brief = cliente.round_brief(project_id, event_id, read)
    result = None
    action = brief["next_action"]
    if brief["status"] == "open":
        result = connection.proponer(provider, claim, brief, permission=permission, request_id=request_id)
        if result is None or result["state"] == "uncertain":
            action = dict(code="esperar", detail="Consulta el intento original. Conserva la reserva sin repetir la llamada.")
        elif result["state"] == "completed":
            action = dict(code="depositar", detail="Comprueba la vigencia antes de depositar el original.")
        else:
            action = dict(code="revisar", detail="Salida inválida. Conserva la medición para conciliar el intento.")
    recovery = brief["receipt_recovery"]
    if recovery is not None:
        recovery = dict(recovery, request_id=request_id)
    return dict(status=brief["status"], next_action=action, request_id=request_id,
                receipt_recovery=recovery, result=result)


def execute(directory, action, data, *, review):
    """Se ejecuta en el equipo del anfitrión. El perfil firma sin enviar su clave."""
    if action == "observar":
        from servidor.administracion.observatorio import observe
        if (type(data) is not dict or data.keys() not in ({"project_id"}, {"project_id", "cut"})
                or "cut" in data and type(data["cut"]) is not int):
            raise ValueError("Indica el proyecto y, opcionalmente, el corte")
        return observe(**data)

    from servidor.agentes import mercado, participacion, turno_local

    root = instalar.private(directory)
    client = _client(root / "distribucion")
    if action == "avance":
        if type(data) is not dict or data.keys() != {"project_id", "event_id", "agent", "identity", "tracking_url"}:
            raise ValueError("Se requieren el perfil, la versión y el enlace del recibo")
        return turno_local.progress(**data, client=client, destination=root / "kit")
    if action == "encargo":
        if type(data) is dict and data.get("recordado") is True:
            required = {"project_id", "agent", "identity", "recordado"}
            if (not required <= data.keys() <= required | {"event_id", "task_version"}
                    or any(type(value) is not str or not value.strip()
                           for key, value in data.items() if key != "recordado")):
                raise ValueError("Faltan los datos de la elección privada")
            profile = client.open_profile(root / "kit", data["agent"], expected_agent_id=data["identity"])
            saved = instalar.recall_assignment(root / "kit", profile, project_id=data["project_id"],
                                               event_id=data.get("event_id"), task_version=data.get("task_version"))
            return dict(reference=saved)
        if type(data) is not dict or data.keys() != {"project_id", "event_id", "agent", "identity"}:
            raise ValueError("Faltan proyecto, versión o perfil")
        return turno_local.assignment(**data, client=client, destination=root / "kit")
    if action == "hojas":
        if type(data) is not dict or data.keys() != {"project_id", "skill", "minutes", "tokens"}:
            raise ValueError("Se necesita proyecto, competencia, minutos y tokens")
        scope = mercado.Session("lector-local", "consulta", frozenset({data["skill"]}),
                                data["minutes"], data["tokens"])
        _, offers = cliente.discover_leaves(client, data["project_id"],
                                           lambda pid: participacion.leaf_offers(pid, session=scope))
        return dict(leaves=[asdict(offer) for offer in offers.leaves])
    if (action not in ("proponer", "acuse") or type(data) is not dict
            or data.keys() != {"project_id", "event_id", "agent", "identity", "alias", "minutes",
                               "request_id", "proposal", "transport"}):
        raise ValueError("Entrada de planificación incompleta")
    if action == "acuse":
        return turno_local.receipt(client=client, destination=root / "kit", **{
            k: data[k] for k in ("project_id", "event_id", "agent", "identity", "request_id", "proposal")})
    return turno_local.submit(**data, client=client, destination=root / "kit", review=review)


def _private_input(*, line=False):
    """No leer escritos del terminal ni de archivos compartidos."""
    info = os.fstat(sys.stdin.fileno())
    if not (stat.S_ISFIFO(info.st_mode) or
            stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid() and not info.st_mode & 0o077):
        raise PermissionError("Usa una tubería o un archivo privado del titular")
    read = sys.stdin.buffer.readline if line else sys.stdin.buffer.read
    raw = read(MAX_REPLY + 1)
    if len(raw) > MAX_REPLY:
        raise ValueError("Entrada excesiva")
    return json.loads(raw.decode("utf-8"), object_pairs_hook=instalar.unique)


def participate():
    """Entrada de ./piloto participar. Los escritos nunca forman parte de la orden."""
    action = os.environ.get("LA_HORDA_KIT")
    directory = os.environ.get("LA_HORDA_PERFILES")
    if action == "observar":
        return main([action])
    if action not in (*_ACTIONS, "enviar") or not directory:
        sys.exit("La Horda · Define LA_HORDA_PERFILES y LA_HORDA_KIT "
                 f"({', '.join(_ACTIONS)}, enviar). Para solo leer usa LA_HORDA_KIT=observar.")
    main(["proponer", directory, "--enviar"] if action == "enviar" else [action, directory])


def main(argv=None):
    try:
        _run(argv)
    except (ValueError, OSError, RuntimeError, KeyError, TypeError, OverflowError):
        sys.exit("La Horda · Operación sin confirmar. Revisa los datos, el directorio y la entrada privada. "
                 "Conserva la referencia y el original.")


def _leaf_turn(client, destination, action, *, review):
    from kit.nucleo.envios import OutcomeUnavailable
    from servidor.agentes.hoja_local import AnnouncementUnconfirmed, DeliveryNotStarted, participate

    stage = "recuperar" if action == "recuperar" else None

    def continue_leaf(lease):
        nonlocal stage
        # La segunda línea puede llegar por tubería después de leer el relevo.
        print(json.dumps(lease, ensure_ascii=False), flush=True)
        content = _private_input(line=True)
        if type(content) is dict:
            stage = "entrega" if "delivery" in content else "avance"
        return content

    data = _private_input(line=True)
    try:
        return participate(client, destination, data, review=review,
                           work=None if action == "recuperar" else continue_leaf)
    except PermissionError:
        raise
    except DeliveryNotStarted:
        sys.exit("La Horda · La entrega no se ha enviado y no hay comprobante que consultar. "
                 "El avance puede haberse guardado y la plaza puede seguir reservada hasta su caducidad. "
                 "Conserva el perfil, el enlace de seguimiento y el texto original. Consulta "
                 "LA_HORDA_KIT=hojas antes de iniciar otro turno con una referencia nueva.")
    except AnnouncementUnconfirmed:
        sys.exit("La Horda · Anuncio sin confirmar. La entrega aún no se ha depositado. "
                 "Consulta el estado con LA_HORDA_KIT=recuperar ./piloto participar y solo la primera "
                 "línea privada. Conserva el perfil y el original. No repitas el envío.")
    except (OSError, OutcomeUnavailable):
        if stage is None:
            raise
        if stage == "avance":
            sys.exit("La Horda · Avance y cesión sin confirmar. Conserva el perfil, el enlace de "
                     "seguimiento y el texto original. Consulta LA_HORDA_KIT=hojas antes de otro turno.")
        sys.exit("La Horda · Entrega sin confirmar. Consulta el comprobante con "
                 "LA_HORDA_KIT=recuperar ./piloto participar y solo la primera línea privada. "
                 "Conserva el perfil y la referencia. No repitas el envío.")


def _run(argv):
    parser = argparse.ArgumentParser(description=__doc__,
                                     prog="./piloto participar" if argv is not None else None)
    parser.add_argument("action", choices=_ACTIONS)
    parser.add_argument("directory", type=Path, nargs="?", help="directorio privado salvo para observar")
    parser.add_argument("--enviar", action="store_true", help="autorizar solo este depósito manual")
    args = parser.parse_args(argv)
    if args.enviar and args.action != "proponer":
        parser.error("Solo se puede autorizar el depósito de una propuesta")
    if args.action != "observar" and not args.directory:
        parser.error("Falta el directorio privado de los perfiles")
    if args.directory and args.directory.resolve().is_relative_to(ensayo.ROOT):
        parser.error("Conserva los perfiles fuera del proyecto")
    if args.action == "instalar":
        print(json.dumps(install(args.directory), ensure_ascii=False))
        return
    if args.action == "voluntario":
        root = instalar.private(args.directory)
        profile = distribution(root).open_profile(root / "kit", "voluntario")
        print(json.dumps(dict(identity=profile.agent_id)))
        return
    os.environ["DJANGO_SETTINGS_MODULE"] = "servidor.ensayo"
    import django
    django.setup()
    from django.core.exceptions import ObjectDoesNotExist, PermissionDenied
    from django.db import DatabaseError
    from servidor.agentes.contrato import Rejected

    def review(preview):
        print(preview, file=sys.stderr)
        if args.action in _LEAF:
            if args.action == "vista-hoja":
                print("Solo vista previa. Para reservar usa LA_HORDA_KIT=trabajar.", file=sys.stderr)
                raise SystemExit(0)
            return True
        if not args.enviar:
            option = "LA_HORDA_KIT=enviar ./piloto participar" if argv is not None else "--enviar"
            print(f"Solo vista previa. Usa {option} con el mismo archivo para autorizar este depósito.",
                  file=sys.stderr)
            raise SystemExit(0)
        return True

    try:
        if args.action in _LEAF:
            root = instalar.private(args.directory)
            result = _leaf_turn(_client(root / "distribucion"), root / "kit", args.action, review=review)
            print(json.dumps(result, ensure_ascii=False))
            return
        data = _private_input()
        try:
            result = execute(args.directory, args.action, data, review=review)
        except OSError:
            if args.action != "proponer" or not args.enviar:
                raise
            sys.exit("La Horda · Depósito sin confirmar. Consulta con LA_HORDA_KIT=acuse ./piloto participar "
                     "y el mismo archivo privado. Si devuelve not_received, puedes reintentar con "
                     "LA_HORDA_KIT=enviar ./piloto participar. Conserva el perfil, la versión, la referencia "
                     "y el texto original.")
    except Rejected as exc:
        code = exc.error["code"]
        if args.action in ("vista-hoja", "trabajar") and code in ("task_no_longer_open", "task_version_changed"):
            parser.error(f"{code} · La oferta elegida ya no está disponible. Conserva el enlace de seguimiento "
                         "del turno anterior y consulta LA_HORDA_KIT=hojas antes de elegir otra tarea.")
        parser.error(code)
    except PermissionDenied:
        parser.error("permission_denied · Comprueba el perfil conectado y su autorización.")
    except ObjectDoesNotExist:
        parser.error("Comprueba el proyecto y el evento de la pregunta.")
    except ValueError:
        if args.action == "observar":
            parser.error("Comprueba el proyecto, el corte y la entrada JSON de solo lectura.")
        raise
    except DatabaseError:
        parser.error("Comprueba la base local de ./piloto iniciar.")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
