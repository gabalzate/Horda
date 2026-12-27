"""T037 de La Horda. Proyección interna por versión de pregunta, sin persistencia.

El anfitrión filtra el proyecto y evento, acredita las identidades y el papel
de revisión y decide cuándo revelar los textos. Asigna identificadores comunes
a argumentos equivalentes y pruebas originales. La proyección no los deduce
por similitud, no evalúa independencia y nunca cierra una pregunta.
"""
from copy import deepcopy


_CLAVE = ("claim_id", "version", "assumption_id")
_CAMPOS = {
    "dispute.hypothesis": {"statement", "assumption", "would_change_if", "sources"},
    "dispute.objection": {"argument_id", "evidence_ids", "sources", "counterexample", "decisive"},
    "dispute.review": {"addresses", "outcome", "pending_test"},
    "dispute.position": {"review_sequence", "decision", "statement"},
}
DISPUTES = tuple(_CAMPOS)


def misma_hipotesis(a, b):
    return all(a.get(k) == b.get(k) for k in _CLAVE)


def comparar_ofertas(horas_por_dia):
    """Escenarios ficticios de §19.3. A mantiene la tarifa y B cobra un turno por día."""
    if (type(horas_por_dia) not in (tuple, list)
            or any(type(n) is not int or n <= 0 for n in horas_por_dia)
            or sum(horas_por_dia) != 4):
        raise ValueError("Se requieren cuatro horas repartidas en días de uso")
    a = 80 * sum(horas_por_dia)
    b = 240 * len(horas_por_dia)
    return dict(horas_por_dia=list(horas_por_dia), a_eur=a, b_eur=b,
                conviene="B" if b < a else "A", hipotetico=True)


def _texto(valor):
    if type(valor) is not str or not valor.strip() or "\0" in valor:
        raise ValueError("Falta el texto o identificador del registro")
    return valor


def _referencias(valores):
    if type(valores) is not list or len({_texto(v) for v in valores}) != len(valores):
        raise ValueError("Se requieren referencias distintas")


def _grupo(clave, filas):
    inicial = filas[0]
    if inicial["kind"] != "dispute.hypothesis":
        raise ValueError("Falta la hipótesis de esta versión y supuesto")
    propuesta = inicial["data"]
    for campo in ("statement", "assumption", "would_change_if"):
        _texto(propuesta[campo])
    _referencias(propuesta["sources"])
    conocidos, autores = set(), {inicial["actor_id"]}
    pendientes, historial = [], [inicial]
    examen = None
    pendientes_por_argumento, examenes = {}, {}
    argumentos, nuevas_pruebas, requisitos = {}, {}, {}
    decisivas = set()
    marcas, pruebas, ejemplos = {}, {}, {}
    cambio_bloqueo = 0
    postura = propuesta["statement"]
    for fila in filas[1:]:
        tipo, autor, datos = fila["kind"], fila["actor_id"], fila["data"]
        if tipo == "dispute.objection":
            _referencias(datos["sources"])
            _referencias(datos["evidence_ids"])
            if datos["counterexample"] is not None:
                _texto(datos["counterexample"])
            if type(datos["decisive"]) is not bool:
                raise ValueError("Falta precisar si la objeción puede cambiar la respuesta")
            # El autor, la redacción y las copias de una fuente no crean pruebas nuevas.
            argumento = _texto(datos["argument_id"])
            pruebas.setdefault(argumento, set()).update(datos["evidence_ids"])
            if datos["counterexample"] is not None:
                # La fuente corresponde a esta objeción, incluso si se repite
                # el argumento o si otro autor señala el mismo ejemplo.
                ejemplos.setdefault(argumento, []).append(dict(
                    objecion=fila["sequence"], contraejemplo=datos["counterexample"],
                    fuentes=list(datos["sources"])))
            # Una fuente común puede aportar una prueba relevante para dos motivos.
            motivos = {("argument", argumento)}
            motivos.update(("evidence", (argumento, uid)) for uid in datos["evidence_ids"])
            autores.add(autor)
            nuevos = motivos - conocidos
            fila.update(nueva=bool(nuevos), examen_anterior=examenes.get(argumento))
            if nuevos:
                conocidos.update(nuevos)
                numero = fila["sequence"]
                argumentos[numero] = argumento
                nuevas_pruebas[numero] = {uid for kind, uid in nuevos if kind == "evidence"}
                pendientes_por_argumento[argumento] = numero
                pendientes.append(numero)
            referencia = pendientes_por_argumento.get(argumento)
            if datos["decisive"] and referencia:
                marcas.setdefault(referencia, []).append(fila["sequence"])
                if referencia not in decisivas:
                    cambio_bloqueo = fila["sequence"]
                    decisivas.add(referencia)
        elif tipo == "dispute.review":
            cubre = datos["addresses"]
            if (not pendientes or type(cubre) is not list or any(type(s) is not int for s in cubre)
                    or sorted(set(cubre)) != cubre or not set(pendientes) <= set(cubre)):
                raise ValueError("El examen requiere todos los motivos nuevos pendientes")
            anteriores = set(cubre) - set(pendientes)
            for numero in anteriores:
                if numero not in requisitos or not any(
                        argumentos[n] == argumentos[numero] and nuevas_pruebas[n] for n in pendientes):
                    raise ValueError("Para resolver un examen anterior hace falta una prueba nueva vinculada")
            if autor in autores:
                raise ValueError("La autocomprobación no sustituye el examen por otro revisor")
            resultado = datos["outcome"]
            if resultado not in ("scope", "error", "missing", "upheld"):
                raise ValueError("Falta el resultado del examen")
            prueba = datos["pending_test"]
            if resultado in ("error", "missing"):
                _texto(prueba)
            elif prueba is not None:
                raise ValueError("El dictamen debe indicar si queda una prueba pendiente")
            # Una prueba exigida por primera vez también impide cerrar la rama.
            if decisivas or anteriores or prueba is not None:
                cambio_bloqueo = fila["sequence"]
            examen = fila["sequence"]
            for numero in cubre:
                examenes[argumentos[numero]] = examen
                if prueba is None:
                    requisitos.pop(numero, None)
                else:
                    # Un nuevo examen inconcluso no resuelve las exigencias anteriores.
                    requisitos.setdefault(numero, prueba)
            pendientes_por_argumento.clear()
            decisivas.clear()
            pendientes = []
        elif tipo == "dispute.position":
            if (autor != inicial["actor_id"] or pendientes or type(datos["review_sequence"]) is not int
                    or datos["review_sequence"] != examen):
                raise ValueError("La postura debe enlazar el último examen de su propia hipótesis")
            actual = _texto(datos["statement"])
            if datos["decision"] != ("keep" if actual == postura else "change"):
                raise ValueError("La decisión contradice la postura declarada")
            postura = actual
        else:
            raise ValueError("La hipótesis inicial ya existe para esta versión y supuesto")
        historial.append(fila)
    # Conservar la referencia original también tras un examen inconcluso.
    vinculos = []
    for numero, referencias in marcas.items():
        if numero in decisivas or numero in requisitos:
            argumento = argumentos[numero]
            citas = ejemplos.get(argumento, [])
            vinculos.append(dict(objecion=numero, argumento=argumento, senalada_por=referencias,
                                 afirmacion=clave[0], version=clave[1], citas=citas,
                                 pruebas=sorted(pruebas[argumento]),
                                 contraejemplos=sorted({c["contraejemplo"] for c in citas}),
                                 cambiaria_si=propuesta["would_change_if"], prueba_requerida=requisitos.get(numero)))
    return dict(zip(_CLAVE, clave), postura=postura, pendientes=pendientes, ultimo_examen=examen,
                evidencia_decisiva=vinculos,
                decisivas_pendientes=sorted(decisivas), ultimo_cambio_bloqueo=cambio_bloqueo,
                prueba_pendiente=next(iter(requisitos.values()), None),
                pruebas_pendientes=[dict(objecion=n, prueba=valor) for n, valor in requisitos.items()],
                bloquea_cierre=bool(decisivas or requisitos), historial=historial)


def proyectar(eventos, *, hasta=None):
    """Aceptar las cuatro columnas de evento y su secuencia en orden histórico.

    Cada examen enumera las secuencias de objeciones con argumentos o pruebas
    nuevos desde el anterior. La ausencia de una posición explícita no es un voto.
    """
    if hasta is not None and (type(hasta) is not int or hasta < 0):
        raise ValueError("Corte inválido")
    grupos = {}
    anterior = 0
    for evento in eventos:
        if (type(evento) is not dict or evento.keys() != {"sequence", "kind", "actor_id", "reason", "data"}
                or type(evento["sequence"]) is not int or evento["sequence"] <= anterior):
            raise ValueError("Se requieren eventos en orden creciente")
        anterior = evento["sequence"]
        if hasta is not None and anterior > hasta:
            break
        datos = evento["data"]
        campos = _CAMPOS.get(_texto(evento["kind"]))
        if not campos or type(datos) is not dict or datos.keys() != campos.union(_CLAVE):
            raise ValueError("Campos ajenos al registro de desacuerdo")
        _texto(evento["actor_id"])
        _texto(evento["reason"])
        clave = tuple(_texto(datos[k]) for k in _CLAVE)
        grupos.setdefault(clave, []).append(deepcopy(evento))
    return [_grupo(clave, filas) for clave, filas in grupos.items()]


def from_channel(entries):
    """Proyectar únicamente las entradas visibles en el corte público solicitado."""
    return proyectar(dict(sequence=item["sequence"], kind=item["kind"], reason=item["body"],
                          actor_id=item["author"]["agent_id"], data=item["dispute"])
                     for item in entries if item["kind"] in DISPUTES)
