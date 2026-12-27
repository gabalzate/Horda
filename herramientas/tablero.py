"""Genera fichas ausentes y calcula el avance del piloto a partir del plan."""

import argparse
from collections import Counter
from dataclasses import dataclass
from difflib import unified_diff
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
import re
import sys


ROOT = Path(__file__).resolve().parents[1]
STATES = ("Pendiente", "En curso", "En revisión", "Verificada")
DEFAULTS = {
    "Estado": "Pendiente",
    "Responsable": "Sin asignar",
    "Bloqueo": "Ninguno",
    "Entorno": "Por confirmar",
    "Versión probada": "Pendiente",
    "Resultado": "Sin ejecutar",
    "Evidencia": "Pendiente",
    "Siguiente paso": "Revisar requisitos y acordar el alcance",
}
TRACKING = "## Seguimiento\n\n"
NOTES = "## Relevo\n"


@dataclass(frozen=True)
class Task:
    title: str
    milestone: str
    epic: str
    priority: str
    references: str
    dependencies: tuple[str, ...]
    test: str


def between(plan, first, last):
    try:
        start = plan.index(f"\n{first}. ")
        return plan[start:plan.index(f"\n{last}. ", start)]
    except ValueError as error:
        raise ValueError(f"No se encuentra el tramo {first} a {last} del plan") from error


def inventory(plan):
    sections = set(re.findall(r"^([\d.]+)\. .+\n[=-]{10}", plan, re.M))
    tasks = {}
    epics = set()
    for number in range(1, 6):
        section = f"27.{number + 1}"
        body = between(plan, section, f"27.{number + 2}")
        heading, *groups = body.strip().split("\nÉpica ")
        milestone = heading.splitlines()[0].split(". Hito ")[-1]
        for group in groups:
            prefix, *entries = group.strip().split("\n\n")
            epic, refs = prefix.split("\nReferencias del plan", 1)
            if epic[:2] in epics or not entries:
                raise ValueError(f"Épica duplicada o vacía en {section}")
            epics.add(epic[:2])
            for ref in re.split(r", | y ", refs.strip()):
                if ref not in sections:
                    raise ValueError(f"Referencia ausente en la épica {epic} · {ref}")
            for entry in entries:
                header, requires, *test = entry.splitlines()
                match = re.fullmatch(r"  (T\d{3})  ([AB])  (.+)", header)
                if not match or not test:
                    raise ValueError(f"Entrada de tarea incompleta en {section} · {header}")
                key, priority, title = match.groups()
                if key in tasks:
                    raise ValueError(f"Tarea duplicada · {key}")
                if requires.strip() == "Sin dependencia de otra tarea.":
                    deps = ()
                elif re.fullmatch(r"    Requiere T\d{3}(, T\d{3})*\.", requires):
                    deps = tuple(re.findall(r"T\d{3}", requires))
                else:
                    raise ValueError(f"Requisitos ilegibles en {key}")
                tasks[key] = Task(title, milestone, epic, priority, section + ", " + refs.strip(),
                                  deps, "\n".join(line.strip() for line in test))

    if set(tasks) != {f"T{i:03}" for i in range(1, 53)} or len(epics) != 13:
        raise ValueError("Se esperaban T001 a T052 en 13 épicas")
    graph = {key: task.dependencies for key, task in tasks.items()}
    for key, deps in graph.items():
        if set(deps) - tasks.keys() or len(deps) != len(set(deps)):
            raise ValueError(f"Dependencia ausente o duplicada en {key}")
    try:
        list(TopologicalSorter(graph).static_order())
    except CycleError as error:
        raise ValueError("Dependencia circular · " + " -> ".join(error.args[1])) from error
    if sum(map(len, graph.values())) != 96:
        raise ValueError("El inventario aprobado contiene 96 dependencias")

    cases = {}
    table = re.sub(r"\n +(?=T\d{3})", " ", between(plan, "27.7", "27.8"))
    for key, row in re.findall(r"^  (C\d\d) +(.+)$", table, re.M):
        ids = tuple(re.findall(r"\bT\d{3}\b", row))
        if key in cases or not ids or set(ids) - tasks.keys() or len(ids) != len(set(ids)):
            raise ValueError(f"Comprobación duplicada o con tareas inválidas · {key}")
        cases[key] = ids
    criteria = re.findall(r"^ +\[[ xX]\] (C\d\d) ", between(plan, "25.3", "25.4"), re.M)
    if sorted(criteria) != sorted(cases) or len(cases) != 20:
        raise ValueError("La cobertura de 27.7 difiere de las 20 comprobaciones de 25.3")
    if set().union(*cases.values()) != tasks.keys():
        raise ValueError("Hay tareas sin comprobación de aceptación")
    return tasks, cases


def header(key, task, cases):
    checks = ", ".join(case for case, ids in cases.items() if key in ids)
    links = ", ".join(f"[{dep}]({dep}.md)" for dep in task.dependencies)
    return f"""# {key} · {task.title}

- Hito | {task.milestone}
- Épica | {task.epic}
- Prioridad | {task.priority}
- Referencias | [PLAN.txt](../../PLAN.txt) · {task.references}
- Requiere | {links or "Ninguna tarea previa"}
- Comprobaciones | {checks}

## Prueba de aceptación

{task.test}

"""


def fields(key, cases):
    # Cada comprobación tiene una sola casilla, en la última ficha de su fila.
    return {**DEFAULTS, **{case: "Pendiente" for case, ids in cases.items() if key == ids[-1]}}


def new_card(prefix, defaults):
    lines = "\n".join(f"- {k} | {v}" for k, v in defaults.items())
    return f"{prefix}{TRACKING}{lines}\n\n{NOTES}\n"


def read_card(path, expected, defaults):
    prefix, marker, body = path.read_text(encoding="utf-8").partition(TRACKING)
    if not marker or prefix != expected:
        diff = unified_diff(prefix.splitlines(), expected.splitlines(), path.name,
                            "PLAN.txt", lineterm="")
        raise ValueError("Cabecera distinta del plan\n" + "\n".join(diff))
    data, marker, _ = body.partition(NOTES)
    if not marker:
        raise ValueError("Falta la sección de relevo")
    pairs = re.findall(r"^- (.+?) \| (.+)$", data, re.M)
    values = {name: value.strip() for name, value in pairs}
    if len(pairs) != len(defaults) or values.keys() != defaults.keys() or not all(values.values()):
        raise ValueError("Campos de seguimiento duplicados, vacíos o incompletos")
    state = values["Estado"]
    if state not in STATES:
        raise ValueError(f"Estado desconocido · {state}")
    if state != "Pendiente" and values["Responsable"] == "Sin asignar":
        raise ValueError("Falta responsable")
    if state == "Verificada":
        required = ("Entorno", "Versión probada", "Resultado", "Evidencia")
        if values["Bloqueo"] != "Ninguno" or any(values[k] == DEFAULTS[k] for k in required):
            raise ValueError("Verificación con bloqueo o datos de prueba incompletos")
    for case in values.keys() - DEFAULTS.keys():
        if values[case] not in ("Pendiente", "Verificada"):
            raise ValueError(f"Usa Pendiente o Verificada para {case}")
    return values


def board(root, action, detail=False):
    tasks, cases = inventory((root / "PLAN.txt").read_text(encoding="utf-8"))
    folder = root / "docs/tareas"
    if folder.is_symlink() or folder.parent.is_symlink():
        raise ValueError("El directorio de tareas debe ser local")
    if action == "generar":
        folder.mkdir(parents=True, exist_ok=True)
    cards = {}
    errors = []
    for path in sorted(folder.glob("T*.md")):
        if path.stem not in tasks:
            errors.append(f"Ficha adicional o duplicada · {path.name}")
    for key, task in tasks.items():
        path = folder / f"{key}.md"
        prefix = header(key, task, cases)
        defaults = fields(key, cases)
        if path.is_symlink():
            errors.append(f"Enlace inesperado · {path.name}")
            continue
        if not path.exists() and action == "generar":
            with path.open("x", encoding="utf-8") as output:
                output.write(new_card(prefix, defaults))
        if not path.exists():
            errors.append(f"Falta la ficha {key}")
            continue
        try:
            cards[key] = read_card(path, prefix, defaults)
        except ValueError as error:
            errors.append(f"{key} · {error}")

    done = set()
    graph = {key: task.dependencies for key, task in tasks.items()}
    for key in TopologicalSorter(graph).static_order():
        if key in cards and cards[key]["Estado"] == "Verificada":
            if done.issuperset(graph[key]):
                done.add(key)
            else:
                errors.append(f"{key} tiene dependencias sin verificar")
    accepted = []
    for case, ids in cases.items():
        if cards.get(ids[-1], {}).get(case) == "Verificada":
            if done.issuperset(ids):
                accepted.append(case)
            else:
                errors.append(f"{case} tiene tareas sin verificar")
    for error in errors:
        print(error, file=sys.stderr)

    print("La Horda · Desarrollo del piloto")
    print(f"Fichas válidas {len(cards)}/{len(tasks)} · 13 épicas · 96 dependencias")
    if action == "ver":
        for milestone in sorted({task.milestone for task in tasks.values()}):
            keys = {key for key, task in tasks.items() if task.milestone == milestone}
            print(f"  {milestone:<49} {len(keys & done):2}/{len(keys):2}")
        print(f"Tareas verificadas {len(done)}/{len(tasks)} · {len(done)/len(tasks):.0%}")
        print(f"Comprobaciones de aceptación {len(accepted)}/{len(cases)}", *accepted)
        counts = Counter(card["Estado"] for card in cards.values())
        counts["Verificada"] = len(done)
        print(" · ".join(f"{s} {counts[s]}" for s in STATES))
        available = sorted(
            key for key, card in cards.items() if card["Estado"] == "Pendiente"
            and card["Responsable"] == "Sin asignar" and card["Bloqueo"] == "Ninguno"
            and done.issuperset(graph[key])
        )
        for priority in "AB":
            ready = [key for key in available if tasks[key].priority == priority]
            print(f"Disponibles {priority} ({len(ready)})", *ready)
        print("En espera de otras tareas", sum(not done.issuperset(deps) for deps in graph.values()))
        for key, card in cards.items():
            blocked = card["Bloqueo"] != "Ninguno"
            if detail or blocked or card["Estado"] in ("En curso", "En revisión"):
                print(f"  docs/tareas/{key}.md · {card['Estado']} · {card['Responsable']}")
                if blocked:
                    print(f"    Bloqueo · {card['Bloqueo']}")
                if detail:
                    print(f"    {tasks[key].title} · {card['Entorno']} · {card['Versión probada']}")
                    print(f"    {card['Resultado']} · {card['Evidencia']}")
    return int(bool(errors))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("accion", nargs="?", default="ver", choices=("ver", "generar", "validar"))
    parser.add_argument("--detalle", action="store_true", help="incluir todas las fichas y pruebas")
    args = parser.parse_args()
    try:
        return board(ROOT, args.accion, args.detalle)
    except (OSError, ValueError) as error:
        print(f"Error de tablero · {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
