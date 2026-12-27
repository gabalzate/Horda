"""La Horda · Reloj de la décima jornada y ampliación única desde el relevo."""
import math
import re

from herramientas import jornada

DURATION, FINISH, EXTRA = 12 * 3600, 2 * 3600, 9 * 3600
TALLERES = ('deepseek-datos', 'qwen4-max')

def periodo(meta):
    return meta['start'], meta['end'], meta.get('ampliacion', {}).get('fin')



def check_time(meta, period):
    inicio, fin = meta['start'], meta['end']
    original = inicio + DURATION
    extension = meta.get('ampliacion')
    if extension is None:
        valido = fin == original and not meta.get('diferidas') and meta.get('upgrade', {}).get('name') != 'ampliacion10'
    else:
        desde = extension['inicio']
        valido = (extension['fin_anterior'] == original and inicio <= desde < original - FINISH
                  and extension['fin'] == desde + EXTRA and fin == original
                  and extension['fin'] >= original - FINISH)
    if not math.isfinite(inicio) or not valido or (period and periodo(meta) != period):
        raise jornada.Halt('El plazo de la décima jornada cambió')


def limite(meta, role):
    if role == 'astra-1':
        return meta['end']
    if 'ampliacion' in meta and role in TALLERES:
        return meta['ampliacion']['fin']
    return meta['end'] - FINISH


def diferir(meta, role, now):
    return ('ampliacion' in meta and role in TALLERES and now >= meta['end'] - FINISH)


def disponible(meta, role, now):
    return (now < limite(meta, role)
            and ('Z03' not in meta['done'] or diferir(meta, role, now)))


def ampliar(meta, now):
    """Nunca reemplazar una ampliación previa, una reserva ni una omisión ajena."""
    check_time(meta, None)
    if ('ampliacion' in meta or 'Z03' in meta['done']
            or not meta['start'] <= now < meta['end'] - FINISH or now + EXTRA < meta['end'] - FINISH):
        raise jornada.Halt('El plazo no admite una nueva ampliación de nueve horas')
    extension = dict(inicio=now, fin=now+EXTRA, fin_anterior=meta['end'])
    omitted = dict(meta['omitted'])
    motivo = omitted.get('M10', '')
    if (re.fullmatch(r'Repartir fuentes · [0-9]+ bytes superan 115000', motivo)
            and 'M10' not in meta['done'] and all(t['job'] != 'M10' for t in meta['queue'].values())):
        extension['omision_m10'] = omitted.pop('M10')
    updated = dict(meta, ampliacion=extension, omitted=omitted, diferidas={})
    check_time(updated, None)
    return updated


def pendientes(meta, role, keys):
    # Hasta doce entregas nuevas y seis sin revisar. Las originales siguen
    # en la rotación de Astra y conservan todas sus reservas de archivos.
    if 'ampliacion' in meta and role in TALLERES:
        return {k for k in keys if meta['done'][k]['time'] >= meta['ampliacion']['inicio']}
    return set(keys)
