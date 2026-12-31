import unittest
from datetime import datetime, timezone

from servidor.agentes import presupuesto_real as fondo


class Seleccion(unittest.TestCase):
    def test_ficha_sesion(self):
        modelos = dict(fondo.PERFILES, Vega=fondo.PERFILES['Atlas'])
        fecha = datetime.now(timezone.utc)
        ficha = dict(period_start=1, period_end=2, included_only=True, included_micros=1,
                     individual=dict.fromkeys(modelos, 3), versions=dict.fromkeys(modelos.values(), 'v'),
                     solicitud_sesion_id=fecha)
        copia = fondo.copiar_campos_fondo(ficha, models=modelos)
        self.assertEqual(copia['solicitud_sesion_id'], fecha)
        self.assertEqual(copia['individual'], ficha['individual'])

    def test_reconexion_y_repeticion(self):
        import subprocess
        import sys
        subprocess.run([sys.executable, '-B', '-W', 'error', '-m', 'pruebas.test_reserva_multiagente', '--libro'], check=True)

    def test_dos_historicos(self):
        self.assertEqual(fondo.perfiles(), fondo.PERFILES)
        with self.assertRaises(ValueError):
            fondo.perfiles({'Atlas': fondo.PERFILES['Atlas']})


def _reconexion():
    from contextlib import ExitStack, nullcontext
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from types import SimpleNamespace
    from unittest.mock import Mock, patch
    from pruebas.test_portal_investigacion import _configurar
    with TemporaryDirectory() as tmp, ExitStack() as ctx:
        _configurar(Path(tmp))
        from servidor.agentes import fundadores as f
        from servidor.administracion.models import WebLaunchRequest
        fecha = datetime.now(timezone.utc)
        inicio = int(fecha.timestamp()) - 10
        fin = inicio + 3600
        names = ('Atlas', 'Nara', 'Vega', 'Lira', 'Iris')
        seleccion = dict(fondo.PERFILES, **dict.fromkeys(names[2:], fondo.PERFILES['Atlas']))
        ids = {n: 'id-' + n for n in names}
        limits = dict.fromkeys(names, 50)
        rates = {m: dict(version='prueba-tokens-v1:p', input=2, cache=1, output=3) for m in seleccion.values()}
        old = dict(project_id='p', period_start=inicio, models=dict(fondo.PERFILES), rates=rates)
        config = dict(identities=ids, individual={ids[n]: 100_000_000 for n in fondo.PERFILES},
                      daily_tokens='individual', included_only=True, included_micros=900, rates={},
                      models=seleccion, period_start=inicio, period_end=fin)
        book = SimpleNamespace(config=config, now=inicio+10, project_profiles={'p': old}, record=Mock())
        project = SimpleNamespace(pk='p', root=SimpleNamespace(project_id='p', author_id='titular'))
        for obj, attr, value in ((f, 'require_administrator', 'titular'), (f, '_titular', None),
                                 (f.catalogo, 'profiles', seleccion), (f.catalogo, 'contrastar_presupuesto', None),
                                 (f, '_connecting', nullcontext((book, project)))):
            ctx.enter_context(patch.object(obj, attr, return_value=value))
        query = ctx.enter_context(patch.object(WebLaunchRequest.objects, 'select_for_update'))
        query.return_value.filter.return_value.first.return_value = SimpleNamespace(models=seleccion, individual=limits)
        args = dict(user='u', identities=ids, daily_tokens='individual', period_start=inicio, period_end=fin,
                    included_micros=900, rates=rates, included_only=True, reason='prueba', project_id='p',
                    require_verified=True, models=seleccion, individual={ids[n]: limits[n] for n in names},
                    solicitud_sesion_id=fecha)
        assert f.connect(**args)
        kind, _, _, binding = book.record.call_args.args
        assert kind == 'project_profiles' and binding['session_budget'] is True
        assert binding['individual'] == args['individual'] and binding['models'] == seleccion
        assert config['individual'] == {ids[n]: 100_000_000 for n in fondo.PERFILES}
        book.project_profiles['p'] = binding
        assert not f.connect(**args)
        book.record.assert_called_once()
        saldo = dict(suspended=False, available_tokens=0, available_micros=900)
        book.balance = lambda: (saldo, {ids['Atlas']: 100_000_000}, {}, set())
        book.runs, book.settled = {}, {}
        caso = unittest.TestCase()
        def estimar(asociacion):
            return f._estimate(book, 'Atlas', 10, session_cap=10, project_id='p', binding=asociacion)
        with caso.assertRaises(f.Rejected):
            estimar(old)
        caso.assertEqual(estimar(binding)[2], 30)
        saldo['available_micros'] = 29
        with caso.assertRaises(f.Rejected) as fallo:
            estimar(binding)
        caso.assertEqual(fallo.exception.error['code'], 'credit_limit')
        saldo['available_micros'] = 900
        book.runs['anterior'] = dict(project_id='p', model=seleccion['Atlas'], reserved_tokens=100_000_000)
        # El consumo histórico del modelo no agota la nueva sesión.
        caso.assertEqual(estimar(binding)[2], 30)
        caso.assertNotIn('model_caps', binding)
        with caso.assertRaises(f.Rejected) as fallo:
            f._estimate(book, 'Atlas', 10, session_cap=9, project_id='p', binding=binding)
        caso.assertEqual(fallo.exception.error['code'], 'token_limit')
        query.return_value.filter.assert_called_with(owner='u', project_id='p', requested_at=fecha,
                state__in=('checking', 'ready'), session_budget=True, token_test=True,
                observed_period_start=inicio, observed_period_end=fin)


if __name__ == '__main__':
    _reconexion()
