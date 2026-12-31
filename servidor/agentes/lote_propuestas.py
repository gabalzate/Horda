"""Coordinación efímera de dos originales; nunca se reconstruye tras reiniciar."""
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from dataclasses import dataclass, field
from threading import Event


def solapar(primero, segundo):
    aviso = Event()
    with ThreadPoolExecutor(max_workers=1) as worker:
        respuesta = worker.submit(copy_context().run, primero, aviso)
        respuesta.add_done_callback(lambda _: aviso.set())  # Fallo antes del envío.
        aviso.wait()
        if not respuesta.done():
            try:
                segundo()
            except Exception:
                # La medición del primero nunca depende del resultado del segundo.
                pass
        return respuesta.result()


@dataclass
class _Pareja:
    primero: object
    rid: str
    plaza: dict
    movimientos: list = field(default_factory=list)
    activo: bool = False
    segundo: tuple | None = None

    def pendiente_del_lote(self, inciertos):
        """Solo para el depósito del primero; no habilita otro envío."""
        paso, rid, _ = self.segundo
        t = paso.turn
        filtros = dict(run_id=t['run_id'], holder_id=t['agent_id'], execution_id=t['execution_id'],
                       reservation_id=rid, request_id=t['request_id'], task_id=t['task_id'],
                       task_version=t['task_version'], state='incierto', usage__isnull=True)
        if not inciertos.filter(**filtros).exists():
            raise PermissionError('No consta el intento incierto del lote.')
        return inciertos.exclude(**filtros)

    def acreditar(self, book):
        from .ejecucion import coincide_plaza_real
        if not self.segundo or len(self.movimientos) < 2:
            raise PermissionError('Lote incompleto.')
        paso, rid, plaza = self.segundo
        t = paso.turn
        uid = t['run_id']
        inicio = book.phase_run(uid)
        fin = book.settlement(uid)
        indices = [(row[4], row[5]) for row in self.movimientos]
        if (not self.misma_ronda(paso.scope) or t['phase'] != 'proponer'
                or t['agent_id'] == self.primero.turn['agent_id'] or not inicio
                or inicio.get('turno') != t or inicio.get('reservation_id') != rid
                or not coincide_plaza_real(plaza, t, plaza['reservation_id'])
                or indices[:2] != [('usage.founder', dict(entry=book._phase_entries['start', uid], at=inicio['at'])),
                                   ('market.reserve', plaza)]
                or (fin is None and len(indices) != 2)
                or (fin is not None and indices[-1] != (
                    'usage.founder', dict(entry=book._phase_entries['settle', uid], at=fin['at'])))):
            raise PermissionError('Los asientos del segundo original no coinciden.')

    def misma_ronda(self, scope):
        return self.primero.scope == scope and scope.get('session_budget') is True

    @staticmethod
    def leer(pid, corte):
        from servidor.investigacion.acciones import timeline
        return list(timeline(pid).filter(sequence__gt=corte).values_list(
            'pk', 'sequence', 'actor_id', 'event_id', 'kind', 'data'))

    def registrar(self, project, corte):
        from django.db import transaction
        nuevos = self.leer(project.pk, corte)
        transaction.on_commit(lambda: self.movimientos.extend(nuevos))
