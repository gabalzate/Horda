"""Política de la undécima. Sin proveedores ni acceso al piloto del administrador."""
import unittest

from herramientas import jornada, recursos8
from herramientas.undecima import bloques, clientes, plazo, prioridad, publicar, taller, turnos


class ControlTests(unittest.TestCase):
    def setUp(self):
        self.meta = dict(start=100, end=100+plazo.DURATION, done={}, decisions={}, reviews={},
                         integrations={}, seen={}, omitted={}, queue={}, peak={}, cooldown=0,
                         last={}, next_start=0, retry_at={}, published={
                             n: 'a'*64 for jobs in bloques.JOBS.values() for _,_,names in jobs for n in names})

    def elegir(self, role, now=1000):
        return turnos.choose(self.meta, role, now, set(clientes.ROLES))[0]

    def test_primera_entrega_y_dependencias(self):
        self.assertEqual(self.elegir('astra-1')['job'],'J04')
        self.assertEqual(self.elegir('astra-2')['job'],'J13')
        self.assertEqual(self.elegir('astra-3')['job'],'J05')
        self.assertEqual(self.elegir('claude-kit')['job'],'J07')
        self.meta["done"].update(J04=dict(role="astra-1"),J07=dict(role="claude-kit",changed={}))
        parcial = self.elegir('claude-kit')
        self.assertEqual(parcial['job'], 'F18A')
        self.assertNotIn("kit/ejecutor.py", parcial['refs'])
        self.meta["decisions"]["J07"]=dict(state="ACEPTO")
        self.assertEqual(self.elegir('claude-kit')['job'],'J18')

    def test_rescate_acotado_y_no_autoaprobacion(self):
        self.meta['omitted']={'J04':'Corte','J37':'Error del revisor'}
        t=self.elegir('astra-1')
        self.assertEqual(t['rescate'],'J04')
        self.meta['rescates']={'J04':t['job']}
        self.assertIsNone(self.elegir('astra-1'))
        turnos.sustituciones(self.meta,t['job'],'CUBIERTO J04 prueba local verificada\nCUBIERTO J37 sin revisar',[], 'J04')
        self.assertNotIn("J04",turnos.incompletos(self.meta))
        self.assertIn("J37",turnos.incompletos(self.meta))

    def test_limites_y_pausa(self):
        for left,key in ((7200,'Z01'),(3600,'Z02'),(1200,'Z03')):
            now=self.meta['end']-left
            self.assertEqual(self.elegir('astra-1',now)['job'],key)
            for name in clientes.ROLES[1:]:
                self.assertIsNone(self.elegir(name,now))
        self.assertIsNone(self.elegir('astra-1',self.meta['end']))
        prev=plazo.periodo(self.meta)
        with self.assertRaises(jornada.Halt):
            plazo.check_time(dict(self.meta,ampliacion={}),prev)
        with self.assertRaises(jornada.Halt):
            plazo.check_time(dict(self.meta,start=110,end=self.meta["end"]+10),prev)

    def test_recursos(self):
        gib=recursos8.GiB
        sample=dict(used_pct=42, total=16*gib, available=10*gib, pressure=0,
                    group_pressure=0, current=0, high=4*gib,max=5*gib,
                    tmp_free=5*gib,disk_free=30*gib,tmp_inodes=50000,disk_inodes=50000,
                    reason='',calm=True,action="run")
        for value,action in ((80,'wait'),(85,'reduce'),(90,'stop'),(95,'stop')):
            self.assertEqual(recursos8.action(dict(sample,used_pct=value)),action)
        for prop,minimum in (('tmp_free',2*gib),('disk_free',20*gib)):
            self.assertEqual(recursos8.action(dict(sample,**{prop:minimum-1})), 'stop')
        a,*others=clientes.NAN
        def result(role,live):
            self.meta['queue']={r:{} for r in live}
            return turnos.admit(self.meta,role,100,{r:{} for r in live},sample,tick=100)
        self.assertIn('Cinco',result(a,others))
        self.assertIn('Seis',result('opus',others+['astra-1']))
        self.assertFalse(result('astra-1',others))
        sample['current']=sample['high']-recursos8.MiB
        self.assertIn('memoria',result('astra-1',[]))

    def test_reintentos(self):
        self.meta["queue"]={"kimi":dict(tries=1,job="J12")}
        self.assertEqual(turnos.retry(self.meta,"kimi",100,"Fallo temporal del proveedor"),20)
        self.assertEqual(self.meta["cooldown"],120)
        self.meta["queue"]["kimi"]["tries"]=5
        turnos.retry(self.meta,"kimi",120,"Interrupción")
        self.assertIn("J12",self.meta["omitted"])
        self.assertFalse(self.meta["queue"])

    def test_heredadas_y_dependencia(self):
        arch={j:files for jobs in bloques.JOBS.values() for j,_,files in jobs}
        for i,key in enumerate(('J06','J07','J11','J12')):
            self.meta['done'][str(i)]=dict(role='opus',heredada=True,changed={arch[key][0]:'a'},time=i)
        self.meta["done"]["otro"]=dict(role='opus',heredada=True,changed={},time=-100)
        self.meta["done"]["derivada"]=dict(role='opus',heredada=True,changed={},time=-101,depende_de='0')
        self.assertIn('derivada',turnos.held(self.meta))
        asignadas=set()
        for _ in range(2):
            libres=self.meta["done"].keys()-turnos.held(self.meta)-asignadas
            ini=prioridad.seleccionar(self.meta,{k:[k] for k in libres},{},{})
            self.meta["decisions"].update(dict.fromkeys(ini,{'state':'DESCARTO'}))
            asignadas.update(ini)
        self.assertTrue(set('0123')<=asignadas)
        self.assertFalse(turnos.held(self.meta))

    def test_reserva_ordinaria(self):
        name="pruebas/test_piloto.py"
        entry=dict(goal='T006 · test',role='opus',time=10,refs={name:'a'*64},changed={name:'a'*64})
        self.assertTrue(publicar.apto(entry))
        self.assertFalse(publicar.apto(dict(entry,heredada=True)))
        self.assertFalse(publicar.apto(dict(entry,refs={name:taller.ABSENT})))
        self.assertFalse(publicar.apto(dict(entry,goal='T025 · presupuesto')))
        self.meta["done"]["J06"]=entry
        active=set(clientes.ROLES)
        self.assertIn("J06",turnos.held(self.meta,now=20,online=active))
        self.assertNotIn("J06",turnos.held(self.meta,now=20,online=active-{'astra-3'}))
        self.assertNotIn("J06",turnos.held(self.meta,now=280,online=active))
