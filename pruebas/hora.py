"""T031. Una hora de participación de ensayo. El reloj real requiere --real."""

import argparse
from datetime import UTC, datetime
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
from unittest.mock import patch
from uuid import uuid4

from django.core.exceptions import PermissionDenied
from django.db import connection
from kit import ensayo
from kit.nucleo import instalar, limites
from kit.nucleo.avisos import Notices
from kit.nucleo.envios import Outbox
from pruebas import intercambio
from pruebas.participacion_case import Participant
from pruebas.portal_case import administrator, check, client, setup
from pruebas.structure_case import debate


class Stop(Exception):
    pass


class Clock:
    """Época ficticia para el presupuesto. El modo real avanza con el reloj monotónico."""

    def __init__(self, options):
        self.options = options
        self.start = time.monotonic()
        self.offset = 3600.0
        self.origin = None
        self.deadline = self.start + (options.hasta - time.time()) if options.hasta else None
        self.stage = 'inicio'

    def __call__(self):
        return self.offset + (time.monotonic() - self.start if self.options.real else 0)

    def check(self, margin=0):
        if self.options.detener and self.options.detener.exists():
            raise Stop('archivo')
        if self.deadline is not None and min(
                self.options.hasta - time.time(), self.deadline - time.monotonic()) <= margin:
            raise Stop('plazo')

    def at(self, seconds):
        self.check()
        aim = self.origin + seconds
        if not self.options.real:
            check.assertGreaterEqual(aim, self.offset)
            self.offset = aim
        else:
            while (delay := aim - self()) > 0:
                time.sleep(min(delay, 0.5))
                self.check()
            if self() - aim > 20:
                raise Stop('demora_excesiva')
        self.stage = 'paso-' + str(seconds)

    def emit(self, stage, **details):
        self.stage = stage
        print(json.dumps(dict(at=datetime.now(UTC).isoformat(), fase=stage,
                             reloj='real' if self.options.real else 'acelerado',
                             segundo=round(self() - self.origin, 3) if self.origin else None,
                             real_s=round(time.monotonic() - self.start, 3),
                             **details), ensure_ascii=False), flush=True)


def versions():
    modules = ('pruebas.participacion_case', 'pruebas.intercambio', 'kit.nucleo.limites', 'kit.nucleo.avisos',
               'kit.nucleo.instalar', 'kit.nucleo.envios', 'servidor.agentes.participacion', 'servidor.agentes.mercado',
               'servidor.agentes.consumo', 'servidor.agentes.relevo', 'servidor.agentes.fundadores',
               '__main__')
    return {k: sha256(Path(sys.modules[k].__file__).read_bytes()).hexdigest()[:12] for k in modules}


def cut_reply(guest, operation, attempt):
    """Cortar la tubería del adaptador después de despachar, sin darle la respuesta."""
    replies = []

    def interrupted(transport, op, envelope, dispatch):
        check.assertEqual(op, operation)

        def record(name, request):
            reply = dispatch(name, request)
            replies.append(reply)
            return reply

        return intercambio.call(guest.root, guest.trust, transport, op, envelope, record,
                                disconnect_after_request=True)

    with patch.object(guest, 'exchange', interrupted), check.assertRaises(ConnectionAbortedError):
        attempt()
    connection.close()
    reply, = replies
    return reply


def run(root, clock):
    from django.contrib.auth import get_user_model
    from servidor.administracion.fuentes import submit_source
    from servidor.administracion.proyectos import activate
    from servidor.agentes import consumo, fundadores, mercado
    from servidor.agentes.participacion import ConnectedTrial, FounderRun
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.models import Delivery, Task
    from servidor.telemetria.protocolo import example_protocol
    from servidor.telemetria.registro import register_protocol

    clock.check()
    clock.emit('preparacion', huellas=versions(), datos='ficticios', modelos=0)
    _, admin = administrator()
    artifacts = ensayo.artifacts()
    resources, trust = ensayo.publish(root, artifacts)
    catalog = json.loads(artifacts[instalar.BASE + 'catalogo.json'])
    profile = instalar.select_kit(catalog, instalar.PROFILE)
    founder, guest, replacement = (Participant(resources, trust, root / 'equipo', name)
                                   for name in ('Atlas', 'Sol', 'Noa'))
    identities = {name: 'sim-' + name for name in fundadores.PROFILES}
    identities['Atlas'] = founder.agent_id
    rates = {model: dict(version='ensayo', input=0, cache=0, output=0)
             for model in fundadores.PROFILES.values()}

    def fund():
        return fundadores.summary(user=admin, now=int(clock()))

    check.assertIsNone(fund()['daily_founder_tokens'])
    fundadores.connect(user=admin, identities=identities, daily_tokens=18000, individual={},
                       period_start=0, period_end=fundadores.DAY, included_micros=0, rates=rates,
                       included_only=True, reason='Solo datos de ensayo', now=int(clock()))
    project = activate(user=admin, question='¿Cuánto cuesta una hora de sala de ensayo?')
    pid, event = project.pk, project.root_id
    document = example_protocol()
    document['population']['event_ids'] = [event]
    study = register_protocol(project_id=pid, document=document, author_id='ensayo', reason='Prueba local',
                              changed_analyses='Cobertura', expected_revision=0)
    debate(project, event, 'Determinar coste por hora')
    source = str(submit_source(project_id=pid, event_id=event, contribution_id=uuid4(),
                               citation='Tarifa ficticia de ensayo', passage='12 euros por turno').pk)
    task = 'unidades'
    mercado.publish_task(pid, event, actor_id='sistema', task_id=task, role='check', skill='cost',
                         priority=1, estimated_minutes=10, estimated_tokens=5000,
                         reason='Verificar la unidad', target_version='V1')
    host = ConnectedTrial(pid, event, clock=clock)
    initial = FounderRun(task, 't1', 'check', 'slot_1', 'f-1', 6000, 500, 'Falta verificar la unidad')
    lease = founder.enter(host, 'rest', clock, profile, task, run=initial)
    check.assertIsNone(lease['handoff'])
    check.assertEqual(fund()['reserved_tokens'], 6500)
    founder.save('avance-atlas', source)
    fundadores.settle(pid, session=founder.session, run_id=initial.run_id,
                      input_tokens=240, output_tokens=50, cache_tokens=10, now=int(clock()))
    founder.close(300)
    connection.close()
    check.assertEqual(fund()['confirmed_tokens'], 300)
    clock.emit('fundador', transporte='REST', reservado_simulado=6500, confirmado_simulado=300)

    clock.check(3610 if clock.options.real else 0)
    lease = guest.enter(host, 'mcp', clock, profile, task, credit_name='Sede Norte')
    clock.origin = guest.local.grant.ends_at.timestamp() - 3600
    cuts = clock.options.cortes_de_cierre
    if cuts:
        origin = clock()
        check.assertEqual(lease['expires_at'], origin + 600)
        env = limites.Environment.from_profile(profile, {'one_off', 'duration_limit'})
        notices = Notices(task, cursor=41)
        check.assertEqual(notices.receive([42], session=guest.local, env=env)['applied'], [42])
    check.assertEqual(lease['handoff']['progress_id'], 'avance-atlas')
    check.assertIn(source, lease['handoff']['source_ids'])
    sid = guest.session.session_id
    study_choice = guest.action('set_study_choice', study_protocol_version=study.version, decision='declined')
    check.assertFalse(study_choice['in_sample'])
    check.assertFalse(host.authorized_sessions(study.version))
    guest.action('collaborate', channel_id=event, kind='resource_need', resource='Falta el anexo por horas',
                 target_version='V1', question_id='P1')
    budget = dict(task_version='t1', research_margin=5000, handoff_margin=1000)
    first = host.brief(guest.session, **budget)
    check.assertIn('Tarifa ficticia de ensayo', first['context'])
    clock.emit('voluntaria', transporte='MCP', relevo='Atlas → Sol', autorizacion_s=3600,
               margen_s=120, reserva_s=600, tope_estricto_tokens=False, estudio=False)
    renewals = []
    for number, second in enumerate((480, 960, 1440, 1920, 2400, 2820), 1):
        if second == 960:
            clock.at(900)
            guest.save('sol-pausa', source)
            guest.local.pause()
            host.availability(guest.session, remaining_minutes=0)
            check.assertNotIn(sid, host.service.offers)
            check.assertFalse(guest.allowed('submit_delivery'))
            guest.action('explore', scope='recommended', expected='permission_denied')
            connection.close()
            clock.emit('pausa_voluntaria', oferta=False, avance=True)
            clock.at(930)
            submit_source(project_id=pid, event_id=event, contribution_id=uuid4(), citation='Anexo ficticio por horas')
            guest.local.resume(authorized=True)
            host.availability(guest.session, remaining_minutes=44)
            update = host.brief(guest.session, previous=first['checkpoint'], **budget)
            check.assertEqual(update['status'], 'reserved')
            check.assertIn('Anexo ficticio por horas', update['context'])
            clock.emit('reanudada', recuperacion_incremental=True)
        clock.at(second)
        host.availability(guest.session, remaining_minutes=int((clock.origin + 3600 - clock()) // 60))
        guest.save(f'sol-unidad-{number}', source, finding=f'Unidad cotejada en la cláusula {number}')
        before = int(clock())
        renewed = guest.action('renew_reservation', reservation_id=guest.rid, presence='working',
                               progress=guest.progress)
        expires = renewed['expires_at']
        check.assertTrue(before + 600 <= expires <= int(clock()) + 600)
        renewals.append(expires)
        check.assertEqual(fund()['available_tokens'], 17700)
        check.assertEqual(guest.call('explore', {'scope': 'public'})['open_task_ids'], [])
        clock.emit('renovacion', numero=len(renewals), vence_s=round(expires - clock.origin, 3),
                   saldo_fundadores_simulado=17700)
        if second == 2400:
            clock.at(2700)
            guest.save('sol-45', source)
            connection.close()
            clock.emit('avance', reconexion_sqlite=True)

    clock.at(2920)
    guest.action('renew_reservation', reservation_id=guest.rid, presence='working',
                 progress='No cabe otra reserva antes del margen', expected='insufficient_time')
    clock.emit('renovacion_rechazada', causa='insufficient_time')
    clock.at(3000)
    uid, run_id = 'entrega-sol', 'externa-sol-1'
    owner = dict(agent_id=guest.agent_id, session_id=sid)
    text = 'La unidad publicada es el turno de 2029.'
    delivery = dict(session_id=sid, reservation_id=guest.rid, project_id=pid, question_id='P1',
                    delivery_id=uid, task_id=task, task_version='t1', target_version='V1',
                    contribution_id='aporte', contribution_version='a1', run_id=run_id,
                    source_ids=[source], text=text)
    box = Outbox.create(root / 'bandeja.sqlite')
    box.stage(agent_id=guest.agent_id, delivery=delivery)
    original = box.reference(**owner, delivery_id=uid)
    reopened = Outbox(box.path)
    check.assertEqual(reopened.stage(agent_id=guest.agent_id, delivery=dict(reversed(delivery.items()))), uid)
    for change in (dict(text="Otra unidad"), dict(run_id="otra-ejecucion"), dict(source_ids=[])):
        with check.assertRaises(ValueError):
            reopened.stage(agent_id=guest.agent_id, delivery=delivery | change)
    check.assertEqual(reopened.pending(**owner), [uid])
    check.assertFalse(reopened.pending(agent_id=guest.agent_id, session_id="otra-sesion"))
    check.assertFalse(reopened.pending(agent_id="otro-titular", session_id=sid))
    check.assertEqual(reopened.reference(**owner, delivery_id=uid), original)
    requests = []
    lost_receipt = {}

    def transport(op, body):
        requests.append(op)
        result = guest.call(op, body, transport='mcp' if len(requests) == 1 else 'rest')
        if len(requests) == 1:
            lost_receipt.update(result)
            raise ConnectionError('Interrupción simulada tras la recepción')
        check.assertEqual({key: result[key] for key in lost_receipt}, lost_receipt)
        return result

    with check.assertRaises(ConnectionError):
        box.deliver(**owner, delivery_id=uid, authorized=guest.allowed, dispatch=transport,
                    register=lambda ref: host.expect(guest.session, ref))
    check.assertEqual(box.pending(**owner), [uid])
    connection.close()
    clock.emit('interrupcion_simulada', pendientes=1)
    if clock.options.probar_reversion:
        # Un fallo del adaptador y la pérdida de la respuesta son sucesos
        # distintos. El anfitrión simula el aviso sobre la candidata exacta.
        from pruebas.test_kit_update import release, URL
        resources, editor = ensayo.publish(root, release('0.5.0'))
        check.assertEqual(editor, trust)
        arguments = resources, URL, trust, guest.root, guest.name.lower()
        updated = instalar.install(*arguments)
        check.assertEqual(updated['kit_version'], '0.5.0')
        check.assertEqual(updated['agent_id'], guest.agent_id)
        recovered = instalar.install(*arguments, failed_package=updated['package_sha256'])
        check.assertEqual(recovered, guest.info | {'recovered': True})
        check.assertEqual(instalar.install(*arguments), recovered)
        check.assertEqual(Outbox(box.path).pending(**owner), [uid])
        check.assertEqual(requests, ['submit_delivery'])
        clock.emit('reversion', origen=updated['kit_version'], recuperada=recovered['kit_version'],
                   aviso_simulado=True, pendientes=1, reenvios=0)

    def consult():
        return Outbox(box.path).deliver(**owner, delivery_id=uid, authorized=guest.allowed, dispatch=transport)

    def recover():
        receipt = consult()
        queries = 2 if cuts else 1
        check.assertEqual(requests, ['submit_delivery'] + ['get_outcome'] * queries)
        check.assertEqual(receipt['receipt_id'], lost_receipt['receipt_id'])
        check.assertEqual(receipt['delivery_sha256'], original.delivery_sha256)
        check.assertFalse(receipt['late'])
        check.assertEqual(box.pending(**owner), [])
        guest.acknowledge(Outbox(box.path), original)
        check.assertEqual(host.public_credit(uid)['alias'], 'Sol')
        clock.emit('conciliacion', transporte='REST', envios=1, consultas=queries, pendientes=0)
        return receipt

    if not clock.options.recuperar_al_cerrar:
        clock.at(3060)
        receipt = recover()

    clock.at(3360)
    guest.save('sol-final', source)
    usage = dict(run_id=run_id, state='measured', revision=1, tokens=1234,
                 source='environment', final=True, corrected=False)
    late = clock.options.conciliar_tras_cierre
    if late:
        usage.update(state='estimated', source='kit', tokens=1500, final=False)
    closing_tokens = (dict(confirmed=0, source='kit', pending=1500) if late else
                      dict(confirmed=1234, source='environment', pending=0))
    measured_at = int(clock())
    for delta in (0 if late else 1234, 0):
        check.assertEqual(consumo.report_usage(pid, session=guest.session, reservation_id=guest.rid,
                                               counters=usage, now=measured_at), delta)
    check.assertEqual(timeline(pid).get(kind="usage.received").data["at"], measured_at)
    released = guest.action('release_task', reservation_id=guest.rid, progress_id=guest.progress)
    check.assertEqual(released['status'], 'released')
    check.assertEqual(guest.call('explore', {'scope': 'public'})['open_task_ids'], [task])
    clock.emit('cesion', tokens_externos_simulados=usage['tokens'], estado=usage['state'], doble_registro=False)
    clock.at(3390)
    takeover = replacement.enter(host, 'rest', clock, profile, task)
    check.assertEqual(takeover['handoff']['progress_id'], 'sol-final')
    check.assertIn(source, takeover['handoff']['source_ids'])
    before = timeline(pid).last()
    replacement.action('get_outcome', delivery_id=uid, expected='permission_denied')
    check.assertEqual(timeline(pid).last(), before)
    replacement.save('avance-noa', source)
    replacement.close(0)
    clock.emit('relevo', tramo='Sol → Noa', transporte='REST', avance=True)

    def check_window(second):
        # Nunca volver a derivar el vencimiento a partir de la reconexión.
        check.assertEqual((clock.origin, clock()), (origin, origin + second))
        grant, entry = guest.local.grant, host.service.admissions[sid]
        check.assertEqual((grant.starts_at.timestamp(), grant.ends_at.timestamp()), (origin, origin + 3600))
        check.assertEqual((entry.work_until, entry.expires_at), (origin + 3480, origin + 3600))
        check.assertNotIn(sid, host.service.offers)
        allowed = {row['op'] for row in catalog['operations'] if guest.allowed(row['op'])}
        closing = {'save_progress', 'get_outcome', 'release_task', 'close_session'}
        check.assertEqual(allowed, closing if second < 3600 else set())
        check.assertEqual(guest.local.stop_reason, 'time_limit')
        check.assertEqual(notices.receive([43], session=guest.local, env=env),
                          dict(cursor=42, applied=[], missing=None))
        with check.assertRaises(PermissionDenied):
            host.availability(guest.session, remaining_minutes=1)
        with check.assertRaises(PermissionDenied):
            host.brief(guest.session, **budget)

    if clock.options.recuperar_al_cerrar:
        clock.at(3440)
        guest.local.pause()
        host.availability(guest.session, remaining_minutes=0)
        check.assertFalse(guest.allowed('get_outcome'))
        guest.action('get_outcome', delivery_id=uid, expected='permission_denied')
        check.assertEqual(box.pending(**owner), [uid])
        check.assertNotIn(sid, host.service.offers)
        clock.emit('pausa_antes_del_margen', pendientes=1, oferta=False)
    clock.at(3480)
    if clock.options.recuperar_al_cerrar:
        guest.local.resume(authorized=True)
        check.assertNotIn(sid, host.service.offers)
    if cuts:
        lost = cut_reply(guest, 'get_outcome', consult)
        check.assertEqual(lost['result']['receipt_id'], lost_receipt['receipt_id'])
        check.assertEqual(Outbox(box.path).pending(**owner), [uid])
        check.assertEqual(box.reference(**owner, delivery_id=uid), original)
        check_window(3480)
        clock.emit('caida', operacion='get_outcome', pendientes=1)
        guest.action('select_task', task_id=task, known_task_version='t1', expected='permission_denied')
        guest.action('reserve_task', **guest.spot, expected='permission_denied')
        guest.action('renew_reservation', reservation_id=guest.rid, presence='working',
                     progress=guest.progress, expected='permission_denied')
        with check.assertRaises(PermissionDenied):
            host.expect(guest.session, original)
        # El permiso local de cierre no devuelve a Sol la plaza que cedió.
        progress = dict(reservation_id=guest.rid, progress_id='fuera-de-plaza', finding='Otro turno',
                        doubt='Unidad', next_step='Comparar', pending=[], source_ids=[source])
        guest.action('save_progress', **progress, expected='reservation_released')
        guest.action('release_task', reservation_id=replacement.rid, progress_id=replacement.progress,
                     expected='not_reservation_holder')
    check.assertFalse(guest.allowed('submit_delivery'))
    check.assertTrue(guest.allowed('close_session'))
    guest.action('explore', scope='recommended', expected='permission_denied')
    clock.emit('margen', trabajo=False, cierre=True)
    if clock.options.recuperar_al_cerrar:
        guest.action('close_session', tokens=closing_tokens, expected='pending_deliveries')
        if cuts:
            clock.at(3481)
        receipt = recover()
        check.assertNotIn(sid, host.service.offers)
    clock.at(3570)
    before_close = consumo.coverage(pid)
    check.assertEqual(before_close['founders']['measured'], 300)
    check.assertEqual(before_close['by_source'][usage['source']][usage['state']], usage['tokens'])
    check.assertEqual(before_close['volunteers']['pending_runs'], int(late))
    if cuts:
        clock.at(3599)
        check_window(3599)
        local_check = guest.local.closing_allowed

        def delayed(env, task):
            # La aprobación salió vigente, pero llega al anfitrión al vencer.
            check.assertTrue(local_check(env, task))
            clock.at(3600)
            return True

        with patch.object(guest.local, 'closing_allowed', delayed):
            lost = cut_reply(guest, 'close_session', lambda: guest.action('close_session', tokens=closing_tokens))
        check.assertEqual(lost, {'error': {'code': 'permission_denied'}})
        check.assertNotIn(sid, host.service.closed)
        check.assertNotIn(sid, host.service.usage)
        clock.emit('caida', operacion='close_session', pendientes=0)
        guest.local.resume(authorized=True)
        check_window(3600)
        guest.action('save_progress', **progress, expected='permission_denied')
        guest.action('get_outcome', delivery_id=uid, expected='permission_denied')
        guest.action('close_session', tokens=closing_tokens, expected='permission_denied')
        guest.action('release_task', reservation_id=guest.rid, progress_id=guest.progress, expected='permission_denied')
        with check.assertRaises(PermissionDenied):
            host.acknowledge(guest.session, uid, receipt['receipt_id'])
        check.assertEqual(consult(), receipt)  # Lectura local, sin transporte.
        check.assertEqual(requests, ['submit_delivery', 'get_outcome', 'get_outcome'])
        recorded = timeline(pid).filter(kind='market.renew', data__reservation_id=guest.rid)
        check.assertEqual([r.data['expires_at'] for r in recorded], renewals)
    else:
        closed = guest.action('close_session', tokens=closing_tokens)
        check.assertEqual(closed['summary'], dict(progress_id=guest.progress, tracking_url=guest.link,
                                                  access='read_only'))
        check.assertNotIn(sid, host.service.offers)
        guest.action('explore', scope='recommended', expected='session_closed')
        guest.action('get_outcome', delivery_id=uid, expected='session_closed')
        check.assertEqual(len(guest.operations), 12)
        clock.emit('cierre', operaciones=len(guest.operations), acceso='solo lectura')

    # Comprobar el vencimiento antes de finalizar la sesión local.
    clock.at(3600)
    check.assertFalse(guest.allowed('close_session'))
    check.assertFalse(guest.allowed('reserve_task'))
    guest.local.finish()
    connection.close()
    page = client().get(guest.link).content.decode()
    for value in ('Atlas', 'Sol', 'Sede Norte', receipt['receipt_id']):
        check.assertIn(value, page)
    for private in ('declined', 'Avance reservado', sid, run_id, text):
        check.assertNotIn(private, page)
    check.assertEqual(get_user_model().objects.count(), 1)
    check.assertEqual((Delivery.objects.count(), Task.objects.count()), (1, 1))
    check.assertEqual(timeline(pid).filter(kind='handoff.delivery').count(), 1)
    check.assertEqual(consumo.coverage(pid), before_close)
    if late:
        final = dict(usage, revision=2, state='measured', source='environment', tokens=1234, final=True)
        for counters, delta in ((final, 1234), (final, 0), (usage, 0)):
            check.assertEqual(consumo.report_usage(pid, session=guest.session, reservation_id=guest.rid,
                                                   counters=counters, now=int(clock())), delta)
        check.assertEqual(timeline(pid).filter(kind='usage.received').count(), 2)
        connection.close()
        clock.emit('conciliacion_tras_vencimiento' if cuts else 'conciliacion_tras_cierre',
                   estimados_sustituidos=1500, medidos=1234)
    check.assertEqual(consumo.totals(pid), dict(runs=1, measured=1234, estimated=0,
                                               unknown_runs=0, pending_runs=0))
    after = consumo.coverage(pid)
    check.assertEqual(after['founders'], before_close['founders'])
    check.assertEqual(after['by_source'], {'environment': after['volunteers']})
    check.assertEqual(after['volunteers']['reconciled_runs'], 1)
    money = fund()
    check.assertEqual((money['confirmed_tokens'], money['reserved_tokens'], money['available_tokens']),
                      (300, 0, 17700))
    clock.check()
    return dict(renovaciones=len(renewals), relevos=2, cuentas_externas=0,
                modelos=0, entregas=1, acceso_al_vencer=False, seguimiento_publico=True,
                tokens_fundadores_simulados=300, tokens_externos_simulados=1234)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--real', action='store_true')
    parser.add_argument('--recuperar-al-cerrar', action='store_true',
                        help='recuperar el recibo tras la pausa final y el relevo, sin renovar la oferta')
    parser.add_argument('--cortes-de-cierre', action='store_true',
                        help='con reloj simulado, perder O10 al entrar al margen y O12 al vencer')
    parser.add_argument('--conciliar-tras-cierre', action='store_true',
                        help='sustituir una estimación por la medición tras O12 y la reconexión')
    parser.add_argument('--probar-reversion', action='store_true',
                        help='simular un fallo del kit actualizado con una entrega pendiente')
    parser.add_argument('--detener', type=Path, help='Detener al aparecer este archivo')
    parser.add_argument('--hasta', type=float, help='Hora máxima de salida en segundos Unix')
    options = parser.parse_args()
    if options.cortes_de_cierre:
        if options.real:
            parser.error('Los cortes de cierre requieren el reloj simulado')
        options.recuperar_al_cerrar = True
    if options.real and options.detener is None:
        parser.error('El modo real requiere --detener ARCHIVO')
    clock = Clock(options)
    try:
        clock.check(3615 if options.real else 0)
        with TemporaryDirectory(prefix='la-horda-hora-') as folder:
            root = Path(folder)
            try:
                setup(root)
                result = run(root, clock)
            finally:
                connection.close()
        clock.emit('completa', **result)
        return 0
    except Stop as reason:
        clock.emit('detenida', motivo=str(reason), paso=clock.stage)
        return 2
    except Exception as exc:
        clock.emit('error', tipo=type(exc).__name__, paso=clock.stage)
        raise


if __name__ == '__main__':
    sys.exit(main())
