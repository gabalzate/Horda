"""Mostrar recorridos comunicados por el integrador junto con el alcance de su evidencia."""
import re
from pathlib import Path

from herramientas import jornada
from herramientas.undecima import taller

STEPS = {
    "configurar": "Editar la plantilla y preparar perfiles y límites sin gasto",
    "activar": "Iniciar desde P1 con una sola convocatoria",
    "proponer": "Dos fundadores envían propuestas propias desde el kit",
    "deliberar": "Comparar propuestas y consultar la decisión en el portal",
    "arbol": "Ver una división y una tarea atómica disponible",
    "relevo": "Primer avance fundador y relevo en el kit sin cuenta",
    "reanudar": "Volver tras un reinicio sin duplicar trabajo ni consumo",
    "observar": "Consultar avance, bloqueos y cobertura de tokens",
}
PROTOCOL = """
Al comprobar un recorrido integrado, registra en docs/tareas/evidencias/ronda-11-uso-CLAVE.md
los pasos, la versión, los datos, el resultado observado y lo que no se verificó.
Termina el informe con una línea USO CLAVE LOCAL ruta.py ruta.py por recorrido comprobado.
Escribe rutas reales de los archivos de producto y pruebas que determinan su vigencia.
Usa USO CLAVE BLOQUEADO con las rutas relevantes cuando haya evidencia de un bloqueo.
No marques el recorrido LOCAL por compilar o por probar solo un componente. Distingue
la operación con datos locales de una ejecución con proveedores reales. No invoques modelos.
""" + "\n".join(f"{k} · {v}" for k, v in STEPS.items())


def path(key):
    return Path("docs/tareas/evidencias") / f"ronda-11-uso-{key}.md"


def record(root, meta, job, answer):
    for line in answer.splitlines():
        match = re.fullmatch(r"USO (\w+) (LOCAL|BLOQUEADO) (.+)", line)
        if not match:
            continue
        key, state, names = match.groups()
        if key not in STEPS:
            continue
        refs = names.split()
        evidence = root / path(key)
        if (not refs or not all(taller.safe_name(n) and meta["published"].get(n) not in (None, taller.ABSENT) for n in refs)
                or not evidence.is_file() or evidence.is_symlink()):
            continue
        if state == "LOCAL" and not (any(n.startswith("pruebas/") for n in refs)
                                     and any(n.startswith(("kit/","servidor/")) for n in refs)):
            continue
        raw = taller.read_bytes(evidence)
        if raw.strip():
            meta.setdefault("usage_steps", {})[key] = dict(
                state=state, job=job, digest=taller.digest(raw),
                refs={n: meta["published"][n] for n in refs})


def report(root, meta):
    observed = meta.get("usage_steps", {})
    lines = []
    count = 0
    for key, text in STEPS.items():
        item = observed.get(key)
        state = "Pendiente"
        if item:
            if meta["done"].get(item["job"], {}).get("role") != taller.LEAD:
                raise jornada.Halt("Recorrido sin entrega de Astra 1")
            evidence = root / path(key)
            if (not evidence.is_file() or evidence.is_symlink()
                    or taller.digest(taller.read_bytes(evidence)) != item["digest"]
                    or taller.ABSENT in item["refs"].values()
                    or not item["refs"].items() <= meta["published"].items()):
                state = "Revisar versión"
            elif item["state"] == "LOCAL":
                state = "Probado en local"
                count += 1
            else:
                state = "Bloqueado"
        lines.append(f"  {state:<17} · {text}")
    return [f"Uso de La Horda · {count}/{len(STEPS)} recorridos locales con evidencia de Astra 1", *lines]
