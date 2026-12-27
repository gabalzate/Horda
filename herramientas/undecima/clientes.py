"""Clientes ya instalados. Los talleres de Astra 3 pertenecen a la undécima."""
from herramientas import clientes8, jornada
from herramientas.decima import clientes as anteriores
from herramientas.decima.clientes import (
    CLAUDE, EDITORS, EXECUTABLES, INTEGRATOR, LEAD, MODELS, NAN, READERS, REVIEWER,
    ROLES, available, parse, source_limit,
)


def prepare(role, prompt, work, tmp, files):
    if role == INTEGRATOR:
        if work.name == "lectura" and not files:
            # Un informe de inventario necesita la misma protección que Astra 2.
            return anteriores.prepare(REVIEWER, prompt, work, tmp, files)
        from herramientas.undecima import taller
        dest = jornada.ROOT / taller.BASE / role
        argv, env, data = clientes8.prepare("astra-3", prompt, work, tmp, files)
        if (not files or work.resolve() != work or work.parent.parent != dest
                or work.name != "copia" or argv[argv.index("--sandbox")+1] != "workspace-write"):
            raise jornada.Halt("Astra 3 necesita un taller de integración aislado")
        if work.parent.name == "Y30A":
            from herramientas.undecima import recuperar
            recuperar.validar_cliente(work, files)
        elif (not work.parent.name.startswith("U")
              or any(not taller.safe_name(f) or not f.endswith(".py") or
                     (work/f).resolve() != work/f or not (work/f).is_file() for f in files)):
            raise jornada.Halt("Rutas de consolidación ajenas al taller de Astra 3")
        argv[argv.index('model_reasoning_effort="xhigh"')] = 'model_reasoning_effort="high"'
        return argv, env, data
    argv, env, data = anteriores.prepare(role, prompt, work, tmp, files)
    if role in NAN and "--title" in argv:
        argv[argv.index("--title")+1] = "La Horda · undécima jornada · " + role
    return argv, env, data
