"""Ensayos de reanudación y límites de la ampliación sin red ni clientes de modelos."""
from contextlib import chdir
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from unittest import TestCase
from unittest.mock import patch

from herramientas import jornada, ronda
from herramientas.ampliacion10 import paquetes, plazo
from herramientas.clientes_tercera import Retry
from herramientas.decima import bloques, clientes, supervisor as s, taller, turnos


def registro():
    return dict(start=0, end=turnos.DURATION, omitted={'M10': 'Repartir fuentes · 117397 bytes superan 115000',
                'K09': 'otra'}, queue={}, done={}, attempts={'M10': 1}, decisions={}, seen={},
                retry_at={}, cooldown=0, peak={})


class PlazoTests(TestCase):
    def test_plazo_fijo_por_cola(self):
        meta = registro()
        otro = plazo.ampliar(meta, 10800)
        self.assertEqual(meta, registro())
        self.assertEqual(otro['omitted'], {'K09': 'otra'})
        self.assertEqual(otro['ampliacion']['omision_m10'], meta['omitted']['M10'])
        self.assertEqual(otro['attempts'], meta['attempts'])
        self.assertEqual(otro['end'], meta['end'])
        for role in clientes.ROLES:
            esperado = 43200 if role in (*plazo.TALLERES,clientes.LEAD) else 36000
            self.assertEqual(plazo.limite(otro, role), esperado)
            if role not in (*plazo.TALLERES,clientes.LEAD):
                self.assertIsNone(turnos.choose(otro, role, 36000, set())[0])
            if role != clientes.LEAD:
                self.assertIsNone(turnos.choose(otro, role, 43200, set())[0])
        self.assertEqual(turnos.choose(otro, clientes.LEAD, 36000, set())[0]['job'], 'Z01')
        turnos.check_time(otro, (0,43200,43200))
        for alterado in (dict(otro, end=50401), dict(otro, start=1),
                         dict(otro, ampliacion=dict(otro['ampliacion'], inicio=10801))):
            with self.assertRaises(jornada.Halt):
                turnos.check_time(alterado, None)
        with self.assertRaises(jornada.Halt):
            turnos.check_time(otro, (0,43200,44000))
        for original, hora in ((otro,11000), (meta,36000), (meta,2000), (meta,float('nan'))):
            with self.assertRaises(jornada.Halt):
                plazo.ampliar(original, hora)

    def test_omision_independiente(self):
        meta = registro()
        for cambios in ({'done': {'M10': {}}}, {'omitted': {'M10': 'otro problema'}},
                        {'queue': {'qwen4-max': {'job':'M10'}}}):
            actual = meta | cambios
            self.assertEqual(plazo.ampliar(actual, 14000)['omitted'], actual['omitted'])

    def test_cartera(self):
        usados = set()
        for role, numero, etapas in [('deepseek-datos',25,5), ('qwen4-max',24,6)]:
            lotes = paquetes.LOTES[role]
            self.assertEqual(len(lotes), numero)
            self.assertEqual(bloques.JOBS[role][12:], lotes)
            propios = set()
            for job, _, refs in lotes:
                self.assertEqual(len(paquetes.PASOS[job]), etapas)
                self.assertTrue(any(n.startswith('pruebas/') for n in refs))
                self.assertTrue(usados.isdisjoint(refs))
                propios.update(refs)
            usados.update(propios)
        self.assertEqual(clientes.source_limit('qwen4-max'),150000)
        self.assertEqual(clientes.source_limit('max-integridad'),115000)

    def test_limite_pendientes(self):
        meta = plazo.ampliar(registro(), 10800)
        role = 'deepseek-datos'
        meta['done'] = {f'D{i:02d}': dict(time=100, role=role, changed={}, refs={}) for i in range(1,13)}
        self.assertFalse(plazo.pendientes(meta, role, meta['done']))
        for i in range(13,19):
            meta['done'][f'D{i}'] = dict(time=10800,role=role,changed={},refs={})
        self.assertIn('seis', turnos.choose(meta,role,12000,set())[1])
        for i in range(19,25):
            meta['done'][f'D{i}'] = dict(time=10800,role=role,changed={},refs={})
        self.assertIn('doce', turnos.choose(meta,role,12000,set())[1])


class EtapasTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(chdir(self.root))
        self.enterContext(patch.object(s, 'ROOT', self.root))
        self.enterContext(patch.object(s, 'PERIOD', None))
        self.role = 'deepseek-datos'
        self.job, objetivo, rutas = paquetes.LOTES[self.role][0]
        self.ruta = rutas[0]
        for name in (*rutas, 'PLAN.txt', 'AGENTS.md', 'README.md', 'piloto', 'decima',
                     'docs/equipo/decima.md', taller.ACUERDOS):
            path = self.root/name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('valor = 1\n')
        self.meta = registro() | dict(published=taller.snapshot(self.root))
        self.meta['start'] = time.time()-14000
        self.meta['end'] = self.meta['start']+turnos.DURATION
        self.meta = plazo.ampliar(self.meta, time.time())
        self.refs = {p:self.meta['published'][p] for p in rutas}
        self.ticket = dict(job=self.job,goal=objetivo,refs=self.refs,busy=True,tries=1,until=time.time()+100)
        self.meta['queue'][self.role] = self.ticket
        self.work = taller.workshop(self.root,self.role,self.job,self.meta['published'],self.refs)
        self.sample = dict(scope_peak=1,disk_free=2,tmp_free=3,peak=4,used_pct=5)
        self.enterContext(patch.object(s, 'clean_tmp', return_value=self.root/'temporal'))
        self.enterContext(patch.object(s.recursos8,'sample',return_value=dict(scope='prueba')))
        self.enterContext(patch.object(s, 'note'))
        self.client = self.enterContext(patch.object(s, 'run_client'))

    def cambio(self, n):
        return json.dumps(dict(resumen=f'Avance {n}', ediciones=[dict(
            archivo=self.ruta, antes=f'valor = {n}', despues=f'valor = {n+1}')]))

    def avanzar(self, n):
        self.ticket.update(busy=True,tries=1)
        self.client.return_value = self.cambio(n), {'total_tokens':n}
        ronda.save(s.META,self.meta)
        s.execute(self.role,self.ticket,self.meta,())
        self.assertIn(f'valor = {n}', self.client.call_args.args[1])
        self.assertIn(f'Etapa {n}/5', self.client.call_args.args[1])
        self.meta = ronda.read(s.META)
        self.ticket = self.meta['queue'][self.role]
        self.assertFalse(self.ticket['busy'])
        self.assertEqual(self.ticket['tries'],0)
        self.assertEqual(len(self.ticket['etapas']),n)

    def test_etapas_reanudadas_una_entrega(self):
        for n in range(1,6):
            self.avanzar(n)
            s.entregar_avance(self.role,self.sample)
            if n<5:
                self.assertFalse(ronda.read(s.META)['done'])
        s.entregar_avance(self.role,self.sample)
        final = ronda.read(s.META)
        self.assertFalse(final['queue'])
        reg = final['done'][self.job]
        self.assertEqual(reg['usage']['total_tokens'],15)
        self.assertEqual((self.work/self.ruta).read_text(),'valor = 6\n')
        self.assertEqual(Path(self.ruta).read_text(),'valor = 1\n')
        self.assertFalse(taller.verify(self.root,self.job,reg))
        paquetes.verificar(self.root,self.job,reg)
        reg['etapas'][0]['respuesta'] = '0'*64
        with self.assertRaises((jornada.Halt, FileNotFoundError)):
            paquetes.verificar(self.root,self.job,reg)

    def test_reintento_y_entrega_parcial(self):
        self.avanzar(1)
        with self.assertRaises(Retry):
            paquetes.paso(self.root,self.role,self.ticket,self.cambio(1),{})
        self.ticket.update(tries=5,busy=True)
        ronda.save(s.META,self.meta)
        self.assertEqual(s.release(self.role,'Límite temporal del proveedor',True),600)
        s.entregar_avance(self.role,self.sample)
        final = ronda.read(s.META)
        self.assertGreater(final['cooldown'],time.time())
        self.assertNotIn(self.job,final['omitted'])
        reg = final['done'][self.job]
        self.assertIn('Reintentos',reg['parcial'])
        paquetes.verificar(self.root,self.job,reg)
        self.assertEqual((self.work/self.ruta).read_text(),'valor = 2\n')

    def test_fin_de_tramo(self):
        self.avanzar(1)
        with patch.object(s.time,'time',return_value=self.meta['ampliacion']['fin']-27):
            s.entregar_avance(self.role,self.sample)
        final = ronda.read(s.META)
        self.assertNotIn(self.job,final['done'])
        reg = final['diferidas'][self.job]
        self.assertIn('Fin de la ventana',reg['parcial'])
        paquetes.verificar(self.root,self.job,reg)

    def test_uso_incompleto(self):
        datos = [{'usage':{'total_tokens':100}}, {'usage':{}}]
        self.assertNotIn('total_tokens',paquetes.consumo(datos))

    def test_entrega_interrumpida_por_cierre_y_proximo_turno(self):
        self.avanzar(1)
        end = self.meta['end']
        self.meta['done']['Z03'] = dict(role=clientes.LEAD,time=end-1)
        self.assertFalse(plazo.disponible(self.meta, 'astra-1', end+10))
        self.assertTrue(plazo.disponible(self.meta, self.role, end+10))
        old, _ = turnos.choose(self.meta,self.role,end+10,set())
        self.assertEqual(old['etapas'],self.ticket['etapas'])
        for n in range(2,6):
            self.avanzar(n)
        with patch.object(s.time,'time',return_value=end+100):
            s.entregar_avance(self.role,self.sample)
        meta = ronda.read(s.META)
        self.assertEqual(set(meta['done']),{'Z03'})
        self.assertEqual(set(meta['diferidas']),{self.job})
        self.assertIn(f'{self.job}/informe.md',(s.BASE/'SIGUIENTE.md').read_text())
        self.assertEqual(turnos.turnos8.backlog(meta),[])
        self.assertNotIn(self.job, turnos.batch(self.root,meta,cierre=True)[0])
        entrada = meta['diferidas'][self.job]
        paquetes.verificar(self.root,self.job,entrada)
        self.assertFalse(taller.verify(self.root,self.job,entrada))
        with patch.dict(bloques.JOBS, {self.role:[(self.job,'previo',tuple(self.refs)),
                                                  ('D14','siguiente',tuple(self.refs))]}):
            siguiente,_ = turnos.choose(meta,self.role,end+120,set())
            self.assertEqual(siguiente['job'],'D14')
            self.assertIsNone(turnos.choose(meta,self.role,meta['ampliacion']['fin'],set())[0])

    def test_reserva_entre_etapas_sobrevive_a_una_caida(self):
        self.avanzar(1)
        with patch.dict(bloques.JOBS, {'kimi':[('G16','otra',tuple(self.refs))]}):
            tarea, motivo = turnos.choose(self.meta,'kimi',time.time(),{'kimi'})
            self.assertIsNone(tarea)
            self.assertIn('liberación',motivo)

    def test_admision_sin_astra_tras_su_cierre(self):
        from herramientas.decima.test_supervisor import sample
        self.avanzar(1)
        self.meta['done']['Z03'] = dict(role=clientes.LEAD)
        self.meta.update(next_start=0,last={})
        ronda.save(s.META,self.meta)
        datos = dict(self.sample, **sample(), scope='prueba')
        with (patch.object(s.time,'time',return_value=self.meta['end']+60),
              patch.object(s,'health',return_value=datos), patch.object(s,'active',return_value={self.role})):
            asignada, motivo, _ = s.reserve(self.role,datos)
        self.assertTrue(asignada,motivo)
        self.assertGreater(asignada[0]['until'],self.meta['end'])
        self.assertLessEqual(asignada[0]['until'],self.meta['ampliacion']['fin'])


class ReinicioSinAstraTests(TestCase):
    def test_dos_terminales_tras_z03(self):
        """Arrancar y reabrir los clientes ficticios sin iniciar un proceso de Astra."""
        import subprocess
        import sys
        from herramientas.decima.test_supervisor import LauncherTests

        demo = LauncherTests()
        self.addCleanup(demo.doCleanups)
        demo.setUp()
        base = demo.root/'herramientas/decima/bloques.py'
        with base.open('a') as archivo:
            for role, job in zip(plazo.TALLERES, ('D13','M13')):
                archivo.write(f"JOBS[{role!r}]=[({job!r},'Programar',JOBS[{role!r}][0][2])]\n")
        for cliente in ('pi','opencode'):
            programa = demo.h.root/'bin'/cliente
            texto = programa.read_text().replace(
                "answer=json.dumps({'resumen':'Ensayo'", """import re
        n = int(re.search('Etapa ([0-9]+)/',msg)[1])
        assert f'valor = {n}' in msg
        if n == 2 and not (calls/(role+'-interrumpido')).exists():
            (calls/(role+'-interrumpido')).touch()
            time.sleep(30)
        answer=json.dumps({'resumen':'Ensayo'""").replace(
                "'antes':'valor = 1','despues':'valor = 2'",
                "'antes':f'valor = {n}','despues':f'valor = {n+1}'")
            programa.write_text(texto)
        crear = """
import time
from herramientas.decima import supervisor as s, taller, turnos
from herramientas.ampliacion10 import plazo
from herramientas import ronda
now = time.time()
meta = plazo.ampliar(turnos.create(s.ROOT,now-13*3600),now-8*3600)
meta['done']['Z03'] = dict(taller.complete(s.ROOT,'astra-1','Z03','Cierre ficticio',{},{}),
                          time=now-3700, goal="Cierre", batch_ids=[], published_changes=[])
meta['attempts']['Z03']=1
ronda.save(s.META,meta)
"""
        subprocess.run([sys.executable,'-B','-c',crear],cwd=demo.root,env=demo.h.env,check=True,timeout=10)
        procesos = {r:demo.launch(r) for r in plazo.TALLERES}
        demo.wait_for(lambda m: all((demo.h.calls/(r+'-interrumpido')).exists() for r in procesos))
        for role, proc in procesos.items():
            demo.cmd(role,'--detener')
            proc.communicate(timeout=10)
        anterior = ronda.read(demo.meta)
        for r in procesos:
            self.assertEqual(len(anterior['queue'][r]['etapas']),1)
            procesos[r] = demo.launch(r)
        demo.wait_for(lambda m: set(m['diferidas']) == {'D13','M13'})
        for proc in procesos.values():
            salida, _ = proc.communicate(timeout=10)
            self.assertEqual(proc.returncode, 0, salida)
        estado = demo.cmd('--verificar')
        self.assertIn('2 entregas verificadas para la siguiente jornada',estado)
        self.assertFalse((demo.h.calls/'astra-1').exists())
        final = ronda.read(demo.meta)
        self.assertEqual(set(final['done']),{'Z03'})
        self.assertEqual(anterior['ampliacion'],final['ampliacion'])
        self.assertEqual(len(final['diferidas']['D13']['etapas']),5)
        self.assertEqual(len(final['diferidas']['M13']['etapas']),6)
        self.assertEqual(final['diferidas']['M13']['usage']['total_tokens'],72)
        self.assertTrue((demo.data/'SIGUIENTE.md').exists())
