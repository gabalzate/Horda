"""Una continuación aislada por entrega revisada. No equivale a aceptarla."""
from herramientas import jornada, ronda, turnos8
from herramientas.decima import integrar, revisar, taller


def esperando(meta):
    """No presentar un trabajo derivado antes de decidir sobre su base."""
    return {k for k in turnos8.backlog(meta)
            if (p := meta['done'][k].get('anterior')) and p not in meta['decisions']}


def opciones(meta, role):
    """Se permite continuar un único original propio sobre el consolidado exacto."""
    bloqueos = {}
    vigentes = integrar.current(meta)
    revisados = revisar.current(meta)
    derivados = {v['anterior'] for v in meta['done'].values() if 'anterior' in v}
    for key in turnos8.backlog(meta):
        entry = meta['done'][key]
        if meta['seen'].get(key) and key not in derivados:
            continue
        lote = vigentes.get(key)
        apto = (entry['role'] == role and not entry.get('heredada') and key in revisados
                and lote and key not in derivados and 'anterior' not in entry
                and meta.get('dictamenes', {}).get('C'+lote[1:], {}).get('dictamen') != 'ESCALAR')
        for name in entry['changed']:
            solo = apto and name in meta['integrations'][lote]['changed'] and all(
                name not in meta['done'][otro]['changed']
                for otro in meta['integrations'][lote]['merge_ids'] if otro != key)
            bloqueos[name] = (key, lote) if solo and name not in bloqueos else None
    return bloqueos


def base(root, meta, t, *, grabar=False):
    """Verificar la procedencia incluso cuando la publicación ya cambió."""
    key, u = t['anterior'], t['consolidado']
    original = meta['done'][key]
    lote = meta['integrations'][u]
    if (key not in lote['merge_ids'] or 'anterior' in original or original.get('heredada')
            or t['role'] != original['role'] or not t['refs'].keys() & original['changed'].keys()):
        raise jornada.Halt('Continuación sin original propio')
    if integrar.verify(root, meta, u, lote) and grabar:
        raise jornada.Halt('La base de la continuación perdió vigencia')
    v = t['lectura']
    review = meta['reviews'][v]
    if review['review_basis'].get(key) != lote['merge_basis'][key]:
        raise jornada.Halt('La revisión no corresponde a la continuación')
    revisar.verify(root, v, review)
    for name in t['refs'].keys() & original['changed'].keys():
        if (name not in lote['changed'] or any(name in meta['done'][k]['changed']
                for k in lote['merge_ids'] if k != key)):
            raise jornada.Halt('Archivo de continuación compartido o ausente')
        raw = taller.read_bytes(root / taller.BASE / integrar.ROLE / u / 'copia' / name)
        version = taller.digest(raw)
        if grabar:
            store = root / taller.BASE / 'objetos' / version
            if not store.exists():
                ronda.publish(store, raw.decode())
            t['refs'][name] = version
        if t['refs'][name] != version or taller.blob(root, version) != raw:
            raise jornada.Halt('Contenido de continuación distinto del consolidado')
