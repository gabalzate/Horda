"""La Horda · continuidad y publicación de un incremento ficticio con cuatro procesos."""
from copy import deepcopy
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from herramientas import jornada
from herramientas.decima import bloques, clientes, integrar, taller, test_supervisor, turnos
from herramientas.publicacion10 import continuidad, test_dictamen, publicar


class ContinuidadTests(unittest.TestCase):
    def setUp(self):
        caso = test_dictamen.DictamenTests()
        self.addCleanup(caso.doCleanups)
        caso.setUp()
        self.root, self.meta = caso.root, caso.meta
        self.meta.update(end=turnos.DURATION, omitted={}, attempts={})
        self.path = caso.h.paths['O00']
        bloques.JOBS['opus'].extend([(k, 'Caso', (self.path,)) for k in ('O07','O08')])

    def elegir(self):
        return turnos.choose(self.meta, 'opus', 1, set(clientes.ROLES))[0]

    def test_una_generacion_aislada_y_trazable(self):
        t = self.elegir()
        self.assertEqual((t['job'], t['anterior']), ('O07','O00'))
        continuidad.base(self.root, self.meta, t, grabar=True)
        continuidad.base(self.root, self.meta, t)
        refs = t['refs']
        self.assertNotEqual(refs[self.path], self.meta['published'][self.path])
        work = taller.workshop(self.root, 'opus', t['job'], self.meta['published'] | refs, refs)
        self.assertEqual((work/self.path).read_text(), 'valor = 123\n')
        self.assertEqual((self.root/self.path).read_text(), 'valor = 0\n')
        (work/self.path).write_text('valor = 125\n')
        record = taller.complete(self.root, 'opus', 'O07', 'Incremento', {}, refs)
        self.meta['done']['O07'] = dict(record, time=8, anterior=t['anterior'],
                                        lectura=t['lectura'], consolidado=t['consolidado'])
        self.assertIsNone(self.elegir())
        self.assertEqual(continuidad.esperando(self.meta), {'O07'})
        self.assertNotIn('O07', turnos.batch(self.root, self.meta)[0])
        self.meta['decisions']['O00'] = {'state':'DESCARTO'}
        self.assertNotIn('O07', (integrar.choose(self.meta)[0] or {}).get('merge_ids', ()))
        lote, texto = turnos.batch(self.root, self.meta)
        self.assertIn('O07', lote)
        self.assertIn('DESCARTO', texto)
        self.assertFalse(continuidad.esperando(self.meta))
        for cambio in (dict(role='kimi'),dict(refs={self.path:'0'*64}),dict(anterior='O01')):
            with self.assertRaises(jornada.Halt):
                continuidad.base(self.root, self.meta, t|cambio)

    def test_sin_autor_unico_revision_o_consolidado_no_se_pasa(self):
        for clave in ('reviews','integrations'):
            with patch.dict(self.meta, {clave:{}}):
                self.assertIsNone(self.elegir())
        with patch.dict(self.meta, {'dictamenes':{'C0001':{'dictamen':'ESCALAR'}}}):
            self.assertIsNone(self.elegir())
        self.meta['decisions'].pop('O06')
        self.assertIsNone(self.elegir())

    def test_respeto_a_entregas_antiguas_y_archivos_sensibles(self):
        for cambio in (dict(goal="T025 · Reservas"),dict(changed={'servidor/agentes/contrato.py':'x'}),
                       dict(heredada=True),dict(anterior='O00')):
            with patch.dict(self.meta['done']['O00'], cambio):
                self.assertFalse(publicar.ordinario(self.meta,'U0001'))

    def test_la_reserva_no_se_reparte_al_reintentar(self):
        meta = deepcopy(self.meta)
        meta['decisions'].clear()
        ids = ['O04','O03','O02','O05','O06']
        meta['queue'][clientes.LEAD] = dict(batch_ids=ids)
        self.assertEqual(turnos.batch(self.root, meta)[0], ids)


class PruebaDeProcesos(unittest.TestCase):
    def test_publicacion_con_cliente_aislado_y_prueba_local(self):
        h = test_supervisor.LauncherTests()
        self.addCleanup(h.doCleanups)
        h.setUp()
        path = 'pruebas/test_lote.py'
        (h.root/path).write_text('import unittest\n\nvalor = 1\nclass T(unittest.TestCase):\n'
                                 '    def test_valor(self):\n        self.assertEqual(valor, 2)\n')
        with (h.root/'herramientas/decima/bloques.py').open('a') as f:
            f.write(f"JOBS['opus'] = [('O01','Prueba local',({path!r},))]\n")
        for cli in ('codex', 'claude'):
            script = h.h.root/'bin'/cli
            header = script.read_text().split("answer='Entrega ficticia'")[0]
            script.write_text(header + r"""
file = Path('pruebas/test_lote.py')
if tool == 'claude':
    file.write_text(file.read_text().replace('valor = 1','valor = 2'))
    print(json.dumps(dict(subtype='success',modelUsage={'claude-opus-test':{}},result='Entrega inicial')))
elif 'Astra 2 · revisión técnica' in msg:
    obj = json.loads(msg.splitlines()[-1])
    print(json.dumps({k:dict(archivo=str(file),motivo='Se comprueba el valor de prueba.',
        comprobacion='Repetir la comprobación ficticia.') for k in obj}))
elif 'Astra 2 · segunda lectura' in msg:
    obj = json.loads(msg.splitlines()[-1])
    print(json.dumps(dict(huella=obj['huella'], originales={k:dict(dictamen='PUBLICAR',
        motivo='La versión corresponde al cambio esperado.',prueba='Validar con la prueba del módulo.')
        for k in obj['originales']})))
elif 'Astra 3 · consolidación' in msg:
    file.write_text(file.read_text().replace('valor = 1','valor = 2'))
    print('Parche consolidado')
elif 'Astra 3 · publicación' in msg:
    import subprocess
    assert (calls/'termino-lider').exists() and not Path('PLAN.txt').exists()
    subprocess.run([sys.executable,'-I','-B','probar_lote.py','pruebas.test_lote'],check=True)
    print('PUBLICAR U0001')
else:
    for _ in range(300):
        if (calls/'entregar').exists(): break
        time.sleep(.05)
    (calls/'termino-lider').touch()
    print('Turno del líder completo')
""")
        h.launch('astra-1')
        h.wait_for(lambda m: m['queue'].get('astra-1',{}).get('busy'))
        for role in ('astra-2','astra-3','opus'):
            h.launch(role)
        h.wait_for(lambda m: 'C0001' in m.get('dictamenes',{}))
        self.assertIn('valor = 1', (h.root/path).read_text())
        (h.h.calls/'entregar').touch()
        h.wait_for(lambda m: 'P0001' in m.get('publicaciones',{}))
        meta = json.loads(h.meta.read_text())
        self.assertEqual(meta['decisions']['O01']['job'], 'P0001')
        self.assertIn('valor = 2', (h.root/path).read_text())
        self.assertIn('1 lotes publicados', h.cmd('--verificar'))
        h.cmd('--detener')
        for proc in h.h.procs:
            proc.communicate(timeout=10)
