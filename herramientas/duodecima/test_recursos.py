"""Límites de la duodécima con mediciones ficticias y gestor local simulado."""
import os
import unittest
from unittest.mock import patch

from herramientas import recursos8 as linux
from herramientas.duodecima import recursos as r
from pruebas import test_recursos8 as sistema


class PerfilTests(unittest.TestCase):
    def setUp(self):
        # Este simulador intercepta systemctl, busctl, systemd-run y los archivos
        # de control. Los valores de la jornada previa se conservan fuera del caso.
        self.sim = sistema.ResourceTests()
        self.addCleanup(self.sim.doCleanups)
        self.sim.setUp()
        self.root = self.sim.root
        self.sim.argv = ["python", "-B", str(self.root / "duodecima"), "--comprobar"]
        self.enterContext(patch.object(linux, "ENTRY", r.ENTRY))
        os.environ.pop(r.ENTRY, None)

    def iniciar(self):
        with self.assertRaises(sistema.Reexec):
            r.enter(self.root, self.sim.argv)
        r.enter(self.root, self.sim.argv)
        return r.comprobar_ventana(self.root)

    def test_presupuesto_dinamico_con_tope_y_margen(self):
        s = self.iniciar()
        self.assertEqual(s["max"], 7 * r.GiB)
        self.assertEqual(s["high"], r.regulacion(7 * r.GiB))
        self.assertEqual(s["parent_free"], 7 * r.GiB)
        self.assertGreater(r.capacidad(s), 5 * r.GiB)
        for pct in (45, 55, 63, 80, 88, 90, 92, 94):
            total = 13778464 * 1024
            datos = dict(total=total, available=total * (100 - pct) // 100)
            maximo = r.presupuesto(datos)
            self.assertLessEqual(maximo, r.MAX_BYTES)
            self.assertLessEqual(maximo, max(0, total * (92 - pct) // 100))
            if pct < 92:
                self.assertGreater(maximo, linux._budget(datos))

    def test_umbrales_y_recuperacion(self):
        inicial = self.iniciar()
        for pct, estado in ((80, "run"), (89, "run"), (90, "wait"), (91, "wait"),
                            (92, "reduce"), (93, "reduce"), (94, "stop"), (95, "stop")):
            with self.subTest(pct=pct):
                self.sim.ram((100 - pct) * 10 * r.GiB // 100)
                s = r.sample(self.root)
                self.assertEqual(s["action"], estado)
                if estado != "run":
                    self.assertEqual(r.capacidad(s), 0)
                    with self.assertRaises(r.Unsafe):
                        r.comprobar_ventana(self.root)
        meta = {}
        retirar = ["kimi", "opus", "astra-1a"]
        alta = dict(inicial, used_pct=92, action="reduce")
        self.assertEqual(r.observar(meta, alta, 0, retirar), "kimi")
        self.assertIsNone(r.observar(meta, alta, 1, retirar[1:]))
        self.assertEqual(r.observar(meta, alta, 5, retirar[1:]), "opus")
        r.observar(meta, inicial, 10)
        r.observar(meta, dict(inicial, used_pct=86), 125)
        r.observar(meta, inicial, 126)
        self.assertIn("estabilidad", self.admitir(meta, inicial, 245))
        self.assertEqual(self.admitir(meta, inicial, 246), "")

    def admitir(self, meta, s, ahora=0, **cambios):
        datos = dict(activas=6, nan_activas=3, es_nan=False, coste=400*r.MiB)
        return r.admision(meta, s, ahora, **(datos | cambios))

    def test_octava_plaza_y_reservas_para_integracion(self):
        s = self.iniciar()
        self.assertFalse(self.admitir({}, s, activas=7))
        self.assertIn("Ocho", self.admitir({}, s, activas=8))
        self.assertIn("Cinco", self.admitir({}, s, nan_activas=5, es_nan=True))
        self.assertIn("integración", self.admitir({}, s, plazas=2))
        margen = r.capacidad(s)
        self.assertFalse(self.admitir({}, s, coste=margen))
        self.assertIn("memoria", self.admitir({}, s, coste=margen, reserva=1))
        with self.assertRaises(ValueError):
            self.admitir({}, s, reserva=-1)

    def test_otros_procesos_presion_y_espacio(self):
        s = self.iniciar()
        previo = dict(s, available=s["available"] + r.GiB)
        nueva = dict(s, used_pct=86, available=14*r.GiB//10)
        self.assertEqual(r.decision(nueva, previo)[0], "reduce")
        self.assertEqual(r.decision(s, dict(s, tmp_free=s["tmp_free"] + r.GiB))[0], "stop")
        for campo, valor, estado in (
                ("pressure", 1, "wait"), ("group_pressure", 5, "reduce"), ("oom_kill", 1, "stop"),
                ("current", s["high"], "wait"), ("current", s["max"] * 91 // 100, "reduce"),
                ("current", s["max"] * 96 // 100, "stop"), ("tmp_free", r.TMP_MIN-1, "stop"),
                ("disk_free", r.DISK_MIN-1, "stop"), ("tmp_inodes", 50, "stop"),
                ("disk_inodes", 0, "stop"), ("parent_pct", 90, "stop")):
            with self.subTest(campo=campo, valor=valor):
                muestra = dict(s, **{campo: valor})
                self.assertEqual(r.decision(muestra)[0], estado)
                self.assertEqual(r.capacidad(muestra), 0)

    def test_presupuesto_de_la_sesion_mas_restrictivo(self):
        (self.sim.manager / "memory.max").write_text(str(10*r.GiB))
        (self.sim.manager / "memory.current").write_text(str(4*r.GiB))
        self.assertEqual(self.iniciar()["max"], 4*r.GiB)
        (self.sim.manager / "memory.high").write_text(str(4*r.GiB))
        self.assertEqual(r.sample(self.root)["action"], "wait")

    def test_presupuesto_compartido_y_rechazo_de_otro_perfil(self):
        inicial = self.iniciar()
        self.sim.move(self.sim.manager / "otra.scope")
        os.environ.pop(r.ENTRY)
        self.sim.ram(5*r.GiB)
        self.assertEqual(self.iniciar()["max"], inicial["max"])
        self.assertEqual(sum(c[0]=="busctl" for c in self.sim.commands), 1)
        self.sim.title = "Otra jornada"
        with self.assertRaises(r.Unsafe):
            r.enter(self.root, self.sim.argv)
        (self.sim.group / "memory.high").write_text("1")
        with self.assertRaises(r.Unsafe):
            r.sample(self.root)

    def test_arranque_sin_margen_no_abre_grupo(self):
        self.sim.ram(r.GiB)
        with self.assertRaises(r.Unsafe):
            r.enter(self.root, self.sim.argv)
        self.assertFalse(self.sim.execs)
        self.assertFalse(self.sim.group.exists())

    def test_rechazo_de_la_jornada_anterior_sin_cambiar_sus_limites(self):
        grupo = self.sim.group
        grupo.mkdir()
        limite = 5 * r.GiB
        (grupo / "memory.max").write_text(str(limite))
        (grupo / "memory.high").write_text(str(linux._high(limite)))
        with self.assertRaises(r.Unsafe):
            r.enter(self.root, self.sim.argv)
        self.assertFalse(self.sim.execs)
        self.assertEqual(linux._limits(grupo), (limite, linux._high(limite)))

    def test_presion_durante_la_comprobacion_no_da_exito(self):
        self.iniciar()
        ejecutar = self.sim.run_simulated

        def hijo(cmd, **kw):
            if cmd[0] != r.sys.executable:
                return ejecutar(cmd, **kw)
            self.assertIn("comprobar_ventana", cmd[-1])
            self.sim.ram(r.GiB // 2)
            r.comprobar_ventana(self.root)

        with patch.object(r.subprocess, "run", side_effect=hijo), self.assertRaises(r.Unsafe):
            r.diagnostico(self.root, True)

    def test_diagnostico_sin_agentes(self):
        with patch("builtins.print"):
            r.diagnostico(self.root)
        self.assertFalse(self.sim.commands)
        self.assertFalse(self.sim.execs)
