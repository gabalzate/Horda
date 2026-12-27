"""Agrupar objetivos por taller y conservar cada respuesta verificada entre turnos."""
from collections import defaultdict
import re

from herramientas import jornada, ronda
from herramientas.ampliacion10 import datos, metricas
from herramientas.clientes_tercera import Retry


def agrupar(prefijo, objetivos):
    grupos = defaultdict(list)
    conocidos = set()
    for i, (codigo, texto, rutas) in enumerate(objetivos, 13):
        tareas, _, meta = texto.partition(' · ')
        if (codigo != f'{prefijo}{i:02d}' or not re.fullmatch(r'T[0-9]{3}( T[0-9]{3})*', tareas)
                or not meta.strip() or meta in conocidos):
            raise jornada.Halt('Objetivo de ampliación inválido o repetido')
        conocidos.add(meta)
        grupos[rutas].append((tareas, meta))
    lotes = []
    for i, (rutas, objetivos) in enumerate(grupos.items(), 13):
        if not 1 <= len(objetivos) <= 8:
            raise jornada.Halt('Demasiadas etapas para un solo parche')
        job = f'{prefijo}{i:02d}'
        fichas = ' '.join(dict.fromkeys(f for tareas, _ in objetivos for f in tareas.split()))
        pasos = tuple(m for _, m in objetivos)
        PASOS[job] = pasos
        lotes.append((job, fichas + ' · ' + ' '.join(pasos), rutas))
    return lotes


PASOS = {}
LOTES = {'deepseek-datos': agrupar('D', datos.JOBS), 'qwen4-max': agrupar('M', metricas.JOBS)}


def objetivo(ticket):
    job = ticket['job']
    if job not in PASOS:
        return ticket['goal']
    indice = len(ticket.get('etapas', ()))
    metas = PASOS[job]
    return (f'Etapa {indice+1}/{len(metas)} · {metas[indice]}\n'
            'Conserva los cambios previos del taller. Limita las ediciones a este objetivo. '
            'Verifica la premisa en el código. Si ya está cubierto, cita la prueba concreta. '
            'Evita cambios cosméticos o duplicados y documenta los límites de lo comprobado.')


def reconstruir(root, role, job, refs, etapas):
    """Reproducir los parches de texto desde la base fija, sin importar código propuesto."""
    from herramientas.decima import taller
    taller._check(role, job, refs)
    cuerpos = taller._sources(root, role, refs)
    informe = []
    if job not in PASOS or len(etapas) > len(PASOS[job]):
        raise jornada.Halt('Secuencia de trabajo fuera del encargo')
    for i, paso in enumerate(etapas):
        texto = taller.blob(root, paso['respuesta']).decode()
        try:
            resumen, cuerpos = taller._edits(texto, cuerpos)
        except Retry as exc:
            raise jornada.Halt('No se pudo reconstruir una etapa guardada') from exc
        informe.append(f"## Etapa {i+1} · {PASOS[job][i]}\n\n{resumen}")
    return cuerpos, informe


def paso(root, role, ticket, answer, usage):
    """Comprobar reemplazos y sintaxis antes de confirmar un avance inmutable."""
    from herramientas.decima import clientes, taller
    job = ticket['job']
    etapas = ticket.get('etapas', [])
    if len(etapas) >= len(PASOS[job]):
        raise jornada.Halt('El taller ya completó sus etapas')
    cuerpos, _ = reconstruir(root, role, job, ticket['refs'], etapas)
    _, nuevos = taller._edits(answer, cuerpos)
    clave = taller.digest(answer.encode())
    ruta = root/taller.BASE/'objetos'/clave
    if not ruta.exists():
        try:
            ronda.publish(ruta, answer)
        except FileExistsError:
            pass
    if taller.blob(root, clave) != answer.encode():
        raise jornada.Halt('Cambió la respuesta del taller')
    motivo = ''
    if sum(len(texto.encode()) for texto in nuevos.values()) > clientes.source_limit(role):
        motivo = 'El avance ya supera el límite de entrada del siguiente turno'
    return dict(respuesta=clave, usage=usage), motivo


def consumo(etapas):
    usos = [p['usage'] for p in etapas]
    return {k: sum(u[k] for u in usos) for k in usos[0]
            if all(type(u.get(k)) is int for u in usos)}


def resultado(root, role, job, refs, etapas, motivo):
    cuerpos, informes = reconstruir(root, role, job, refs, etapas)
    if not etapas:
        raise jornada.Halt('Falta el avance de la entrega')
    pendientes = PASOS[job][len(etapas):]
    if pendientes:
        if not motivo:
            raise jornada.Halt('Entrega incompleta sin justificación')
        informes.insert(0, f'Entrega parcial · {motivo}\n\nPendientes\n\n' +
                        '\n'.join('- ' + texto for texto in pendientes))
    return cuerpos, '\n\n'.join(informes)


def entregar(root, role, ticket, motivo):
    from herramientas.decima import taller
    job, refs, etapas = ticket['job'], ticket['refs'], ticket['etapas']
    cuerpos, texto = resultado(root, role, job, refs, etapas, motivo)
    registro = taller.entregar_ediciones(root, role, job, texto, consumo(etapas), refs, cuerpos)
    registro['etapas'] = etapas
    if len(etapas) < len(PASOS[job]):
        registro['parcial'] = motivo
    return registro


def verificar(root, job, entrada):
    from herramientas.decima import taller
    role, refs, etapas = entrada['role'], entrada['refs'], entrada['etapas']
    cuerpos, texto = resultado(root, role, job, refs, etapas, entrada.get('parcial'))
    work = taller._inventory(root/taller.BASE/role/job, refs)
    if (consumo(etapas) != entrada['usage']
            or taller.digest((texto.strip()+'\n').encode()) != entrada['hashes']['informe.md']
            or any(taller.read_bytes(work/n) != t.encode() for n,t in cuerpos.items())):
        raise jornada.Halt('Las etapas no corresponden al parche, al informe o al consumo')


def avance(meta, role):
    total = sum(len(PASOS[k]) for k, *_ in LOTES[role])
    guardados = meta['done'] | meta.get('diferidas', {})
    pasos = sum(len(v.get('etapas', ())) for v in guardados.values() if v['role'] == role)
    pasos += len(meta['queue'].get(role, {}).get('etapas', ()))
    return f'{pasos}/{total} etapas guardadas'


def indice(root, meta):
    """Vista derivada del registro. Solo el supervisor escribe bajo el bloqueo común."""
    from herramientas.decima import taller
    lineas = ['# La Horda · Entregas para la siguiente jornada', '',
              'Cada entrega conserva su base, sus cambios y su informe. Antes de integrar,',
              'comprueba el registro con `./decima --verificar` y revisa la versión vigente.',
              'El campo `diferidas` de `registro.json` contiene las huellas y el consumo.', '']
    for job, data in meta['diferidas'].items():
        role = data['role']
        taller._check(role, job, data['refs'])
        destino = f'{role}/{job}'
        estado = 'parcial' if data.get('parcial') else 'por revisar'
        lineas.append(f"- [{job}]({destino}/informe.md) · {role} · {jornada.stamp(data['time'])} · {estado}"
                      f" · [base]({destino}/base.json) · [parche]({destino}/cambios.diff)")
    jornada.save(root/taller.BASE/'SIGUIENTE.md', '\n'.join(lineas)+'\n')
