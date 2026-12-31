"""Vista provisional: solo originales con marca expresa, nunca una decisión."""
from kit.nucleo.propuestas import validate_original
from .acciones import timeline


MARCA = 'planning.open_proposal'


def listar(project_id, event_id, *, until):
    if (type(project_id) is not str or not project_id or type(event_id) is not str
            or not event_id or type(until) is not int or until < 1):
        return []
    rows = timeline(project_id, event_id=event_id, until=until)
    result = []
    for marker in rows.filter(kind=MARCA):
        # Original, acuse O07 y marca se añadieron consecutivamente bajo el
        # mismo cerrojo. No cargar contenido de otros originales de la ronda.
        data = marker.data
        if type(data) is not dict or data.keys() != {'request_id', 'sequence'}:
            return []
        sequence = data['sequence']
        if (type(sequence) is not int or sequence != marker.sequence - 2
                or type(data['request_id']) is not str or not data['request_id']):
            return []
        author = rows.filter(actor_id=marker.actor_id)
        ack = author.filter(kind='planning.receipt', sequence=sequence + 1).first()
        if (not ack or type(ack.data) is not dict or type(ack.data.get('sequence')) is not int
                or ack.data['sequence'] != sequence or ack.data.get('request_id') != data['request_id']):
            return []
        original = author.filter(kind='round.initial', sequence=sequence).first()
        if not original or type(original.data) is not dict or original.data.get('schema_version') != 2:
            return []
        try:
            proposal = validate_original(original.data)
        except (ValueError, TypeError):
            return []
        result.append(dict(sequence=sequence, actor=marker.actor_id, proposal=proposal))
    return result
