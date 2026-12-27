"""Repetir el recorrido local con motores independientes."""
from importlib.util import find_spec
import json
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

from herramientas import postgresql as pg
from pruebas.relevo import rehearse, verify_completed, verify_readings


@unittest.skipUnless(find_spec("django"), "Falta Django")
class RelevoTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="relevo-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_relevo_sqlite(self):
        report = rehearse(self.root)
        self.assertEqual(set(report), {"motor", "contraste", "web", "trabajador", "pendiente_recuperada", "final"})
        self.assertEqual(report["final"]["resultados"], 1)
        self.assertEqual(report["contraste"]["lecturas"], 4)
        self.assertFalse(report["contraste"]["despliegue_verificado"])
        inventory = json.loads((pg.ROOT / "despliegue/simulacion.json").read_text())
        original = report["final"]
        initial = dict(web=original, tareas=original)
        for phase in ("before", "after"):
            for role in ("web", "tareas"):
                for key, value in (("proyecto", "02"), ("pregunta", "P18"), ("texto", "Otra pregunta")):
                    readings = dict(before=initial, after=initial)
                    readings[phase] = initial | {role: original | {key: value}}
                    with self.subTest(phase=phase, role=role, key=key), self.assertRaisesRegex(ValueError, key):
                        verify_readings(inventory, **readings)
        pending = dict(original, resultado=None, resultados=0)
        for role in ("web", "tareas"):
            for key, value in (("comprobante", str(uuid4())), ("texto", "Otra pregunta"),
                               ("resultado", "Otro resultado"), ("resultados", True), ("tokens", 421),
                               ("entrega", "D2"), ("tarea", str(uuid4())), ("evento", "E2"),
                               ("versión_fuente", 2), ("sha256", "a" * 64)):
                with self.subTest(final=role, key=key), self.assertRaisesRegex(ValueError, key):
                    verify_completed(pending, **(initial | {role: original | {key: value}}))
            with self.assertRaisesRegex(ValueError, "incompleta"):
                verify_completed(pending, **(initial | {role: None}))
        for key, value in (("versión_fuente", 2), ("evento", "E2"), ("versión", True),
                           ("sha256", "a" * 64), ("bytes", 46), ("entrega", "D2"),
                           ("comprobante", str(uuid4())), ("tarea", str(uuid4()))):
            changed = original | {key: value}
            with self.subTest(key=key), self.assertRaises(ValueError):
                verify_readings(inventory, before=initial, after=dict(web=changed, tareas=changed))
        with self.assertRaises(ValueError):
            verify_readings(inventory, before=initial, after=dict(web=original))
        for readings in (None, dict(web=None, tareas=None),
                         dict(inventory["lecturas"], web=dict(inventory["lecturas"]["web"], base_privada=False))):
            with self.assertRaises(ValueError):
                verify_readings(dict(inventory, lecturas=readings), before=initial, after=initial)
        for role in ("web", "tareas"):
            inventory["lecturas"][role]["version_archivo"] = 2
        with self.assertRaises(ValueError):
            verify_readings(inventory, before=initial, after=initial)

    @unittest.skipUnless(find_spec("psycopg"), "Falta psycopg")
    def test_relevo_postgresql(self):
        cluster = pg.Cluster(self.root)
        try:
            pg.require("postgres", "pg_ctl", "psql")
            cluster.prepare()
            pg.check_socket(cluster.home)
        except pg.Unavailable as exc:
            self.skipTest(str(exc))
        self.addCleanup(cluster.stop)
        cluster.start()
        self.assertEqual(rehearse(self.root, "postgresql")["final"]["resultados"], 1)
