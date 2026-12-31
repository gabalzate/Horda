"""Comprobaciones del relevo dentro de la misma sesión ficticia."""
import json

from servidor.agentes import fundadores, politica_turno
from servidor.agentes.models import FounderAttempt
from servidor.agentes.presupuesto_sesion import resumen
from servidor.investigacion.acciones import timeline


def tras_originales(c, proyecto, grant, envios, modelos, recuperacion=None):
    filas = timeline(proyecto.pk)
    intentos = FounderAttempt.objects.filter(project_id=proyecto.pk).order_by('pk')
    cambio = None

    def originales():
        return list(filas.filter(kind__in=('round.initial', 'planning.receipt')).order_by('sequence').values())

    def comprobar():
        nonlocal cambio
        actual = resumen(proyecto, user=c.owner)
        ejecucion = actual['ejecucion']
        if cambio is None:
            c.assertCountEqual([e['model'] for e in envios], modelos.values())
            c.assertEqual(len(set(filas.filter(kind='round.initial').values_list('actor_id', flat=True))), 5)
            c.assertEqual(filas.filter(kind='planning.receipt').count(), 5)
            for agente in actual['agentes'].values():
                c.assertEqual((agente['consumido'], agente['reservado']), (71, 0))
            permiso = grant()
            anteriores = list(intentos.values())
            previos = originales()
            politica_turno.configurar(proyecto, user=c.owner, ejecucion=ejecucion,
                                      revision=actual['revision'], modo='automatico')
            c.assertEqual(resumen(proyecto, user=c.owner), dict(actual, revision=actual['revision'] + 1))
            cambio = ejecucion, permiso, anteriores, previos
            return False
        anterior, permiso, registros, previos = cambio
        c.assertEqual(ejecucion, anterior)
        c.assertEqual(grant(), permiso)
        c.assertEqual(originales(), previos)
        ids = [r['id'] for r in registros]
        c.assertEqual(list(intentos.filter(pk__in=ids).values()), registros)
        nuevos = list(intentos.exclude(pk__in=ids))
        if not nuevos:
            return False
        libro = fundadores._Book(None)
        c.assertEqual(len(envios), 5 + len(nuevos))
        c.assertEqual(nuevos[0].task_version, 'criticar')
        if recuperacion is not None:
            recuperacion.comprobar(nuevos, actual, filas)
        for indice, (turno, envio) in enumerate(zip(nuevos, envios[5:], strict=True)):
            c.assertEqual(turno.execution_id, ejecucion)
            fase = turno.task_version
            if recuperacion is not None and indice == 1:
                c.assertEqual(turno.task_version, 'criticar-recuperada')
                fase = 'criticar'
            c.assertIn(fase, ('criticar', 'decidir'))
            c.assertIsNotNone(turno.reconciled_at)
            c.assertEqual(turno.usage['state'], 'measured')
            reserva = libro.runs[turno.run_id]['reserved_tokens']
            c.assertGreater(reserva, 0)
            c.assertNotEqual(reserva, 32000, 'La crítica conserva la reserva fija manual')
            entrada = len(json.dumps(envio['messages'], ensure_ascii=True).encode())
            salida = 8192 if envio.get('reasoning_effort') not in (None, 'none') else 4096
            prevision = entrada + salida
            c.assertEqual(reserva, prevision + (prevision + 9) // 10)
            acuses = filas.filter(kind='planning.action', data__request_id=turno.request_id,
                                  data__phase=fase, data__run_id=turno.run_id,
                                  data__execution_id=ejecucion)
            if recuperacion is not None and indice == 0:
                c.assertFalse(acuses.exists())
                continue
            c.assertEqual(acuses.count(), 1, 'Falta el acuse de ' + turno.task_version)
            resultado = acuses.get().data['result']
            asiento = filas.get(sequence=resultado['sequence'])
            if fase == 'criticar':
                c.assertEqual(asiento.kind, 'round.comment')
            else:
                c.assertEqual((asiento.kind, resultado['decision']), ('tree.decision', 'split'))
                c.assertEqual(len({h['event_id'] for h in asiento.data['children']}), 2)
        return nuevos[-1].task_version == 'decidir'

    return comprobar
