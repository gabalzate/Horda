"""La Horda · Comprobar el informe sin importar código del taller.

Solo Astra 3 ejecuta esta copia en el directorio de ensayo, con
python -I -B probar_lote.py pruebas.test_ejemplo
"""
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import re
import sys
import traceback
import unittest

_PY = ("kit/", "servidor/", "pruebas/")
_PRUEBA = re.compile(r"pruebas/(test_[a-zA-Z0-9_]+|[a-zA-Z_][a-zA-Z0-9_]*_case)\.py")
# Estos módulos son guiones de Django. Las pruebas con aislamiento están en test_portal.
PORTAL = {
    'pruebas/graph_case.py': ('test_graph',),
    'pruebas/reinicio_arbol_case.py': ('test_tree_restart', 'test_tree_merge_restart'),
    'pruebas/structure_case.py': ('test_structure',),
    'pruebas/ayuda_rama_case.py': ('test_branch_help',),
    'pruebas/observatorio_case.py': ('test_observatory',),
}
_CONTADORES = ("ejecutadas", "fallos", "omisiones", "errores")


def modulos(refs):
    """Lista canónica de módulos asignados, sin nombres procedentes del informe."""
    return sorted("pruebas." + m[1] for ruta in refs
                  if isinstance(ruta, str) and (m := _PRUEBA.fullmatch(ruta)))


def _validos(nombres, version):
    if not isinstance(nombres, list) or not nombres or not all(isinstance(n, str) for n in nombres):
        return False
    rutas = {n.replace(".", "/") + ".py" for n in nombres}
    return modulos(rutas) == nombres and rutas <= version.keys()


def comprobar(resultado, modulos, version):
    """Verificación estricta del registro contra la versión completa de la copia."""
    if (not isinstance(resultado, dict) or not isinstance(version, dict)
            or not _validos(modulos, version) or not all(isinstance(k, str) for k in version)
            or set(resultado) != {"modulos", "antes", "despues", *_CONTADORES}
            or resultado["modulos"] != modulos
            or any(type(resultado[k]) is not int or resultado[k] != 0
                   for k in ("omisiones", "errores", "fallos"))
            or type(resultado["ejecutadas"]) is not int or resultado["ejecutadas"] < len(modulos)):
        return False
    esperada = {k: v for k, v in version.items() if k.startswith(_PY) and k.endswith(".py")}
    return (all(isinstance(v, str) and re.fullmatch("[a-f0-9]{64}", v) for v in esperada.values())
            and resultado["antes"] == esperada == resultado["despues"])


def _huellas(raiz):
    huellas = {}
    for nombre in _PY:
        carpeta = raiz / nombre
        if carpeta.is_symlink():
            raise ValueError("Directorio de ensayo enlazado")
        for ruta in carpeta.rglob("*"):
            if ruta.is_symlink():
                raise ValueError("Enlace en el ensayo")
            if ruta.suffix == ".py" and not ruta.is_dir():
                if not ruta.is_file():
                    raise ValueError("Archivo de ensayo inválido")
                huellas[ruta.relative_to(raiz).as_posix()] = sha256(ruta.read_bytes()).hexdigest()
    return huellas


def _probar(raiz, nombre, resumen):
    metodos = PORTAL.get(nombre.replace(".", "/") + ".py")
    if metodos:
        nombre = "pruebas.test_portal"
    ruta = raiz / (nombre.replace(".", "/") + ".py")
    if ruta.resolve() != ruta or not ruta.is_file():
        raise ValueError("Módulo de prueba ausente o enlazado")
    spec = spec_from_file_location(nombre, ruta)
    modulo = module_from_spec(spec)
    sys.modules[nombre] = modulo
    spec.loader.exec_module(modulo)
    suite = (unittest.TestSuite(modulo.PortalTests(m) for m in metodos)
             if metodos else unittest.TestLoader().loadTestsFromModule(modulo))
    resultado = unittest.TextTestRunner().run(suite)
    resumen["ejecutadas"] += resultado.testsRun
    resumen["fallos"] += len(resultado.failures) + len(resultado.unexpectedSuccesses)
    resumen["errores"] += len(resultado.errors)
    resumen["omisiones"] += len(resultado.skipped) + len(resultado.expectedFailures)
    if not resultado.testsRun and not resultado.errors and not resultado.skipped:
        print(f"{nombre} no contiene pruebas de unittest ejecutables", file=sys.stderr)
        resumen["omisiones"] += 1


def main(nombres):
    raiz = Path.cwd()
    if Path(__file__).resolve() != raiz / "probar_lote.py":
        raise SystemExit("Ejecutar únicamente en la copia de ensayo")
    destino = raiz / "resultado.json"
    destino.unlink(missing_ok=True)
    resumen = dict.fromkeys(_CONTADORES, 0)
    resumen.update(modulos=nombres, antes={}, despues={})
    try:
        resumen["antes"] = _huellas(raiz)
        if not _validos(nombres, resumen["antes"]):
            raise ValueError("Se requieren módulos locales, válidos, únicos y ordenados")
        sys.path.insert(0, str(raiz))
        for nombre in nombres:
            try:
                _probar(raiz, nombre, resumen)
            except (Exception, SystemExit):
                traceback.print_exc()
                resumen["errores"] += 1
    except (OSError, ValueError):
        traceback.print_exc()
        resumen["errores"] += 1
    try:
        resumen["despues"] = _huellas(raiz)
        if resumen["antes"] != resumen["despues"]:
            print("El código cambió durante las pruebas", file=sys.stderr)
            resumen["errores"] += 1
    except (OSError, ValueError):
        traceback.print_exc()
        resumen["errores"] += 1
    datos = json.dumps(resumen, sort_keys=True, separators=(",", ":")).encode()
    if len(datos) > 2_000_000:
        raise SystemExit("El resultado del ensayo supera los dos megabytes")
    with destino.open("xb") as salida:
        salida.write(datos)
    return int(not comprobar(resumen, nombres, resumen["antes"]))


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
