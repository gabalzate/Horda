"""Proyección de solo lectura; nunca incorpora respuestas ni identificadores."""
_ESTADOS = {'reservado': ('Reservado', 'Reserved'), 'enviando': ('Enviando', 'Sending'),
            'incierto': ('Resultado incierto', 'Uncertain outcome'),
            'completado': ('Completado', 'Completed')}


_ETAPAS = {
    'adaptador': ('Adaptador', 'Adapter'), 'transporte': ('Transporte', 'Transport'),
    'reserva': ('Reserva', 'Reservation'), 'interpretacion': ('Interpretación', 'Interpretation'),
    'relectura': ('Comprobación del turno', 'Turn check'), 'deposito': ('Registro del aporte', 'Submission'),
    'acuse': ('Acuse de recibo', 'Acknowledgement'), 'vigencia': ('Vigencia del permiso', 'Permission check'),
}
_MOTIVOS = {
    'sin_respuesta': ('Sin respuesta', 'No response'), 'fuera_de_reserva': ('Fuera de la reserva', 'Outside reservation'),
    'aporte_invalido': ('Aporte no válido', 'Invalid submission'), 'turno_no_vigente': ('Turno no vigente', 'Turn no longer active'),
    'deposito_rechazado': ('Registro rechazado', 'Submission rejected'), 'acuse_invalido': ('Acuse no válido', 'Invalid acknowledgement'),
    'permiso_vencido': ('Permiso vencido', 'Permission expired'), 'texto_invalido': ('Texto no válido', 'Invalid text'),
    'json_invalido': ('JSON no válido', 'Invalid JSON'), 'truncada': ('Respuesta truncada', 'Truncated response'),
    'incompleta': ('Respuesta incompleta', 'Incomplete response'),
}
_RELECTURA = {'sin_contenido': ('Sin contenido para revisar', 'No content to review'),
              'aceptado': ('Aceptado en la revisión', 'Accepted on replay'),
              'rechazado': ('Rechazado en la revisión', 'Rejected on replay')}


def proyectar(rows, names, diagnostico, en, selected=('Atlas', 'Nara')):
    recent, latest, total = [], {}, 0
    for row in rows:
        usage = row['usage'] or {}
        counts = [usage.get(key) for key in ('input_tokens', 'cache_tokens', 'output_tokens')]
        tokens = sum(counts) if all(type(n) is int and n >= 0 for n in counts) else None
        total += tokens or 0
        name = names.get(row['holder_id'])
        status = _ESTADOS.get(row['state'], ('Sin comprobar', 'Unchecked'))[bool(en)]
        if name:
            latest.setdefault(name, status)
        if len(recent) >= 12:
            continue
        info = diagnostico(row['run_id'])
        diagnostic = 'No diagnostics' if en else 'Sin diagnóstico'
        if info:
            labels = ('Stage', 'Reason', 'Replay') if en else ('Etapa', 'Motivo', 'Revisión')
            parts = []
            for label, key, translations in zip(labels, ('stage', 'code', 'replay'), (_ETAPAS, _MOTIVOS, _RELECTURA)):
                value = info.get(key)
                if isinstance(value, str) and value in translations:
                    parts.append(f'{label}: {translations[value][bool(en)]}')
            diagnostic = ' · '.join(parts) or diagnostic
        recent.append(dict(name=name or ('Founder' if en else 'Fundador'), status=status,
                           accepted=row.get('accepted', False), start=row['created_at'],
                           end=row['reconciled_at'], tokens=tokens, diagnostic=diagnostic))
    unknown = 'No identified attempt' if en else 'Sin intento identificado'
    return dict(total=total, recent=recent, latest={name: latest.get(name, unknown) for name in selected})
