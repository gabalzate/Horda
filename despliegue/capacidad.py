"""T008 de La Horda. Comparar declaraciones locales, sin comprobar ni autorizar el alojamiento.

La entrada es JSON por stdin. CPU en milésimas de núcleo y RAM en MiB por réplica.
Cada réplica ocupa un pod. Disco en MiB y PVC son incrementos totales del Space.
El coste adicional en céntimos EUR incluye todos los incrementos sobre la cuenta activa.
"""
from datetime import UTC, date, datetime
import json
import re
import sys


def _entero(valor):
    return type(valor) is int and valor >= 0


def _positivo(valor):
    return _entero(valor) and valor > 0


def _identificador(valor):
    return type(valor) is str and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", valor)


def _fecha(valor):
    if type(valor) is not str:
        return False
    try:
        dia = date.fromisoformat(valor)
    except ValueError:
        return False
    return dia.isoformat() == valor and dia <= datetime.now(UTC).date()


_RECURSOS = dict.fromkeys(("cpu_m", "ram_mib", "disco_mib", "pods", "pvc"), _entero)
_REPLICA = dict.fromkeys(("replicas", "cpu_m", "ram_mib"), _entero)
_ROLES = ("web", "tareas", "postgresql")
_LECTURA = {
    "base_privada": lambda v: type(v) is bool, "archivo_privado": lambda v: type(v) is bool,
    "evento": _identificador, "version_evento": _positivo,
    "archivo": _identificador, "version_archivo": _positivo, "bytes": _entero,
    "sha256": lambda v: type(v) is str and re.fullmatch("[a-f0-9]{64}", v),
}
_ESQUEMA = {
    "origen": lambda v: v in ("medicion", "simulacion"),
    "fecha_utc": _fecha, "basic_activo": lambda v: type(v) is bool,
    "adicional_centimos_eur": _entero, "limite": _RECURSOS, "uso": _RECURSOS,
    "demanda": {**dict.fromkeys(_ROLES, _REPLICA), "disco_mib": _entero, "pvc": _entero},
    "lecturas": {"web": _LECTURA, "tareas": _LECTURA},
}


def _validar(valor, esquema, faltan, campo=""):
    if isinstance(esquema, dict):
        if valor is None and campo:
            valor = {}
        if type(valor) is not dict or valor.keys() - esquema.keys():
            raise ValueError("Estructura del inventario no válida")
        return {k: _validar(valor.get(k), regla, faltan, f"{campo}.{k}" if campo else k)
                for k, regla in esquema.items()}
    if valor is None:
        faltan.append(campo)
    elif not esquema(valor):
        raise ValueError(f"Valor no válido en {campo}")
    return valor


def evaluar(inventario):
    """Ausencia y null indican desconocimiento. Una incompatibilidad conocida prevalece."""
    faltan, conflictos = [], []
    datos = _validar(inventario, _ESQUEMA, faltan)
    if datos["basic_activo"] is False:
        conflictos.append("basic_activo")
    if datos["adicional_centimos_eur"] not in (0, None):
        conflictos.append("adicional_centimos_eur")

    demanda = datos["demanda"]
    partes = {"disco_mib": [demanda["disco_mib"]], "pvc": [demanda["pvc"]],
              "pods": [], "cpu_m": [], "ram_mib": []}
    # Mínimos deducibles de los roles si falta el número exacto de réplicas
    # o su tamaño. Nunca sustituyen a una demanda medida.
    adicional = dict.fromkeys(partes, 0)
    for rol in _ROLES:
        ficha = demanda[rol]
        n = ficha["replicas"]
        # Un PostgreSQL ya contabilizado o externo se expresa con tres ceros.
        obligatorio = rol != "postgresql"
        if n == 0 and obligatorio:
            conflictos.append(f"demanda.{rol}.replicas")
        partes["pods"].append(n)
        minimo_n = n
        if n is None:
            minimo_n = int(obligatorio or any(ficha[r] for r in ("cpu_m", "ram_mib")))
            adicional["pods"] += minimo_n
        for recurso in ("cpu_m", "ram_mib"):
            valor = ficha[recurso]
            if valor == 0 and minimo_n or n == 0 and valor:
                conflictos.append(f"demanda.{rol}.{recurso}")
            if None in (n, valor):
                partes[recurso].append(None)
                adicional[recurso] += minimo_n * (1 if valor is None else valor)
                continue
            partes[recurso].append(n * valor)

    saldo = {}
    for recurso, cantidades in partes.items():
        limite, uso = datos["limite"][recurso], datos["uso"][recurso]
        libre = None if None in (limite, uso) else limite - uso
        minimo = sum(c for c in cantidades if c is not None) + adicional[recurso]
        total = sum(cantidades) if None not in cantidades else None
        saldo[recurso] = {"libre": libre, "demanda": total}
        if limite is not None and (uso or 0) + minimo > limite:
            conflictos.append(recurso)

    web, tareas = datos["lecturas"]["web"], datos["lecturas"]["tareas"]
    for campo in _LECTURA:
        par = web[campo], tareas[campo]
        if campo in ("base_privada", "archivo_privado"):
            if False in par:
                conflictos.append(f"lecturas.{campo}")
        elif None not in par and web[campo] != tareas[campo]:
            conflictos.append(f"lecturas.{campo}")

    estado = "compatible_segun_declaracion"
    if conflictos:
        estado = "incompatible"
    elif faltan:
        estado = "desconocida"
    return {"estado": estado, "origen": datos["origen"], "fecha_utc": datos["fecha_utc"],
            "saldo": saldo, "faltan": faltan, "conflictos": conflictos,
            "autoriza_despliegue": False}


def _unicos(pares):
    resultado = dict(pares)
    if len(resultado) != len(pares):
        raise ValueError("Campo duplicado")
    return resultado


def main():
    try:
        informe = evaluar(json.load(sys.stdin, object_pairs_hook=_unicos))
        salida = json.dumps(informe, sort_keys=True)
    except (ValueError, RecursionError):
        # Nunca devolver campos libres, valores de entrada o detalles del lector.
        print(json.dumps({"error": "inventario_invalido", "autoriza_despliegue": False}))
        return 2
    print(salida)
    return 0


if __name__ == "__main__":
    sys.exit(main())
