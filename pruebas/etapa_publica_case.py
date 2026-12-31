from pathlib import Path
import sys

from django.test.html import parse_html
from pruebas.paginacion_case import one
from pruebas.portal_case import administrator, check, client, setup
from pruebas.round_case import sample_admin
from pruebas.salas import sample


def verify(project, es, en, query=''):
    for lang, expected in [('es', es), ('en', en)]:
        page = client().get(f'/p/{project.pk}/{query}', HTTP_ACCEPT_LANGUAGE=lang)
        check.assertEqual(page.status_code, 200)
        panel = one(parse_html(page.content.decode()), id='etapa-publica')
        for phrase in expected:
            check.assertIn(phrase, panel)


if __name__ == '__main__':
    setup(Path(sys.argv[1]))
    from servidor.administracion.proyectos import activate, start_trial_round
    from servidor.investigacion.acciones import append, editing, timeline

    admin = sample_admin()
    project = activate(user=admin, question='¿Qué muestra la prueba de etapa?')
    start = timeline(project.pk).get(kind='round.start').sequence
    verify(project, ['En planificación'], ['In planning'])
    start_trial_round(project.pk, user=admin)
    verify(project, ['En planificación'], ['In planning'])
    with editing(project.pk) as locked:
        append(locked, project.root_id, kind='trial.result', actor_id='muestra', reason='Ensayo',
               data=dict(state='confirmed', agreement='Resultado de prueba', validation='Comprobado'))
    verify(project, ['Activa', 'Sin preguntas atómicas'], ['Active', 'No atomic questions'])
    historical = activate(user=admin, question='¿Qué muestra el cierre histórico?')
    aporte = f'/p/{historical.pk}/aportar/{historical.root_id}/'
    check.assertIn(aporte, client().get(f'/p/{historical.pk}/').content.decode())
    before = timeline(historical.pk).get(kind='round.start').sequence
    with editing(historical.pk) as locked:
        append(locked, locked.root_id, kind='project.finish', actor_id='sistema', reason='Ensayo histórico', data={})
        after = append(locked, locked.root_id, kind='trial.translation', actor_id='muestra', reason='Ensayo',
                       data=dict(original='es', language='en', text='Historical example'))
    verify(historical, ['Finalizada por el sistema'], ['Finished by the system'])
    check.assertFalse(aporte in client().get(f'/p/{historical.pk}/').content.decode())
    verify(historical, ['Finalizada por el sistema'], ['Finished by the system'], f'?corte={after.sequence}')
    with editing(historical.pk) as locked:
        append(locked, locked.root_id, kind='project.finish', actor_id='actor-reservado', reason='Ensayo', data={})
    verify(historical, ['Finalizada'], ['Finished'])
    page = client().get(f'/p/{historical.pk}/', HTTP_ACCEPT_LANGUAGE='es')
    panel = one(parse_html(page.content.decode()), id='etapa-publica')
    for hidden in ('actor-reservado', 'por el sistema'):
        check.assertNotIn(hidden, panel)
    verify(historical, ['En planificación'], ['In planning'], f'?corte={before}')
    for lang, label in [('es', 'Sin preguntas atómicas'), ('en', 'No atomic questions')]:
        home = client().get('/', HTTP_ACCEPT_LANGUAGE=lang)
        check.assertEqual(home.status_code, 200)
        from pruebas.idioma_case import elements
        for card in elements(parse_html(home.content.decode()), 'li', **{'class': 'project-entry'}):
            check.assertIn(label, card)
    verify(project, ['En planificación'], ['In planning'], f'?corte={start}')
    verify(sample(admin, waiting=False), ['En revisión', '100 %'], ['In review', '100 %'])
    verify(sample(admin, waiting=True), ['Activa', 'Con solicitudes de ayuda'], ['Active', 'With help requests'])

    from pruebas.segundo_ciclo_case import exercise
    _, owner = administrator()
    corrected, base, fixed, _, _ = exercise(owner)
    verify(corrected, ['Edición corregida ' + fixed['version']], ['Corrected edition ' + fixed['version']])
    verify(corrected, ['Activa', 'Edición 1.0', 'Pregunta confirmada en la edición: P30'],
           ['Active', 'Edition 1.0', 'Question confirmed in the edition: P30'], f"?pregunta=P30&corte={base['cited']}")

    from uuid import uuid4
    from pruebas.structure_case import debate
    from servidor.administracion.fuentes import receive_source
    from servidor.investigacion.estructura import decide
    atomic = activate(user=admin, question='¿Cuánto cuesta el turno?')
    decision, *_ = debate(atomic, atomic.root_id, 'Comprobar el coste del turno')
    leaf = decide(atomic.pk, atomic.root_id, **decision,
                  assessment=dict(bounded=True, independent_check=True, little_gain=True))
    verify(atomic, ['Activa'], ['Active'])
    receive_source(project_id=atomic.pk, event_id=atomic.root_id, contribution_id=uuid4(),
                   citation='https://example.org/turno', document_title='Tarifa ficticia',
                   passage='El turno cuesta 10 euros.', require_document=True)
    verify(atomic, ['Activa', 'Fuente pendiente de revisión editorial'], ['Active', 'Source awaiting editorial review'])
    for lang, label in [('es', 'Fuente pendiente'), ('en', 'Source awaiting')]:
        response = client().get(f'/p/{atomic.pk}/?corte={leaf.sequence}', HTTP_ACCEPT_LANGUAGE=lang)
        check.assertNotIn(label, one(parse_html(response.content.decode()), id='etapa-publica'))
