"""La Horda · Reparto del segundo relevo con colas ficticias."""
import unittest
from unittest.mock import patch

from herramientas import jornada
from herramientas.undecima import bloques, clientes, paralelo, prioridad, reservas, taller, turnos


class DesbloqueoTests(unittest.TestCase):
    def setUp(self):
        self.meta = dict(start=0, end=43200, published={}, queue={}, done={}, reviews={}, integrations={},
                         omitted={}, decisions={}, seen={}, attempts={})

    def lectura(self, rol):
        for i in range(3):
            self.meta["done"][f"{rol}-{i}"] = dict(role=rol, refs={}, changed={}, time=1, contraste=["J14"])

    def test_cupo_por_lector_admite_revisiones_del_plan(self):
        m = self.meta
        for rol in clientes.READERS:
            self.lectura(rol)
            with patch.object(turnos, "_plan", return_value=(None, "")):
                t, motivo = turnos.choose(m, rol, 6000, ())
                self.assertIsNone(t)
                self.assertIn("3 informes", motivo)
            with patch.object(turnos, "_plan", return_value=(dict(job="R09"), "")):
                t, _ = turnos.choose(m, rol, 6000, ())
                self.assertEqual(t["job"], "R09")
        self.assertEqual(len(prioridad.secundarios(m)), 6)

    def test_reabrir_un_solo_lote_antes_de_las_lecturas(self):
        m = self.meta
        self.lectura("deepseek")
        pendientes = ["F06B", "N10-D07", "N10-D14"]
        m["upgrade"] = dict(revisar=pendientes)
        for k in pendientes + ["E01"]:
            m["done"][k] = dict(role="opus", refs={}, changed={}, time=20)
        m["seen"] = dict.fromkeys(pendientes, 5)
        self.assertEqual(prioridad.elegibles(m, set(pendientes), 40), set(pendientes))
        grupos = {k:[k] for k in m["done"]}
        self.assertEqual(set(prioridad.seleccionar(m, grupos, {}, {})), set(pendientes))
        m["done"]["X0101"] = dict(role=clientes.LEAD, batch_ids=pendientes, validacion_local=pendientes, time=80)
        self.assertFalse(prioridad.reabrir(m))
        self.assertFalse(prioridad.elegibles(m, set(pendientes), 100))
        self.assertEqual(prioridad.seleccionar(m, {"E01":["E01"], "s":["deepseek-0"]}, {}, {}), ["E01"])

    def test_recuperacion_con_un_solo_responsable(self):
        m = self.meta
        m["done"]["J04"] = dict(role=clientes.LEAD)
        m["omitted"]["F30A"] = "Corte"
        m["published"] = dict.fromkeys(turnos.recuperar.ARCHIVOS, taller.ABSENT)
        used = {"J04", "F30A"}
        self.assertEqual(turnos._rescate(m, used)["rescate"], "F30A")
        self.assertIsNone(turnos._rescate(m, used, (clientes.INTEGRATOR,)))
        m["queue"][clientes.INTEGRATOR] = turnos.recuperar.elegir(m)
        self.assertIsNone(turnos._rescate(m, used))

    def test_siete_talleres_sin_solapar_tareas_ni_ampliar_permisos(self):
        m = self.meta
        used = set(bloques.TASKS)
        for rol, casos in reservas.JOBS.items():
            for _, _, (ruta,), deps in casos:
                m["published"][ruta] = "a"*64
                for dep in deps:
                    m["done"][dep] = dict(role=clientes.LEAD)
        for rol, casos in reservas.JOBS.items():
            t, _ = paralelo.elegir(m, rol, used)
            self.assertEqual(t["job"], casos[0][0])
            with self.assertRaises(jornada.Halt):
                taller._check(rol, casos[1][0], t["refs"])
            m["queue"][rol] = t
            used.add(t["job"])
        self.assertEqual(len({next(iter(t["refs"])) for t in m["queue"].values()}), 7)
        rol = "opus"
        m["queue"].pop(rol)
        ruta, = reservas.JOBS[rol][1][2]
        m["queue"][clientes.LEAD] = dict(job="X0100", refs={ruta:"a"*64})
        self.assertIsNone(paralelo.elegir(m, rol, used)[0])
