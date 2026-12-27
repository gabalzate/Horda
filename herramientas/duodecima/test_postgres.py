"""Serie PostgreSQL de La Horda con fuentes ficticias y sin iniciar procesos."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from herramientas.duodecima import postgres as pg


class SerieTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.ruta = self.root / pg.RUTA
        self.enterContext(patch("builtins.print"))
        self.ventana = self.enterContext(patch.object(pg.recursos, "comprobar_ventana"))
        self.esperar = self.enterContext(patch.object(pg.validacion, "_esperar", return_value=10))
        self.cluster = self.enterContext(patch.object(pg.postgresql, "Cluster"))
        for name in ("servidor/cola.py", "kit/ensayo.py", "herramientas/postgresql.py",
                     "pruebas/queue_case.py", "pruebas/test_postgresql.py", "pruebas/test_desacuerdo.py",
                     "pruebas/test_independencia.py", "pruebas/test_storage_postgres.py",
                     "pruebas/test_kit_update.py", "docs/protocolo/manual.md", "docs/protocolo/acceso.json",
                     "docs/protocolo/reservas.json", "docs/protocolo/catalogo.json",
                     "docs/protocolo/entregas.json", "pruebas/test_ajena.py", ".privado"):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"ficticio")

    def j20(self):
        p = pg.leer(self.root).get("pruebas", {})
        return "pg-j20" in pg.evidencias(p)

    def test_serie_aislada_en_disco(self):
        carpetas = []

        def comprobar(python, nombre, copia, tmp, limite):
            self.assertEqual(python, self.root / ".venv/bin/python")
            self.assertEqual(tmp.parent, copia.parent)
            self.assertEqual(tmp.parent.parent, self.root)
            self.assertEqual(tmp.stat().st_mode & 0o777, 0o700)
            self.assertFalse(any(tmp.iterdir()))
            self.assertFalse((copia / ".privado").exists())
            self.assertFalse((copia / "pruebas/test_ajena.py").exists())
            self.assertEqual((copia / "servidor/cola.py").read_bytes(), b"ficticio")
            self.assertTrue(0 < limite <= 90)
            self.assertFalse(any(p.exists() for p in carpetas))
            carpetas.append(tmp.parent)
            return 10

        self.esperar.side_effect = comprobar
        self.assertEqual(pg.ejecutar(self.root), 0)
        self.assertFalse(any(p.exists() for p in carpetas))
        nombres = [call.args[1] for call in self.esperar.call_args_list]
        self.assertEqual(nombres, [f"{clase}.{clave}" for clave, clase in pg.PRUEBAS.items()])
        self.assertEqual(nombres[:2], ["pruebas.test_postgresql.ClusterTests.test_server_cycle",
                                      "pruebas.test_storage_postgres.AttemptRaceTests.test_queue_concurrent"])
        self.assertEqual(self.ventana.call_count, len(nombres))
        self.assertTrue(self.j20())
        self.cluster.assert_not_called()

    def test_ciclo_bloqueado_no_abre_mas_clusters(self):
        self.esperar.return_value = 14
        self.assertEqual(pg.ejecutar(self.root), 2)
        self.assertEqual(self.esperar.call_count, 1)
        pruebas = pg.leer(self.root)["pruebas"]
        self.assertEqual(pruebas[pg.CICLO]["estado"], "bloqueada")
        self.assertEqual(pruebas[pg.J20]["codigo"], 25)
        self.assertFalse(self.j20())

    def test_omision_o_expiracion_no_cuentan_como_exito(self):
        self.esperar.side_effect = [10, 13, 18, 21, 10, 10, 10, 10]
        self.assertEqual(pg.ejecutar(self.root), 2)
        self.assertFalse(self.j20())
        self.assertIn("test_queue_concurrent · omitida", pg.contexto(self.root))
        self.assertIn("test_portal_activation_concurrent · expirada", pg.contexto(self.root))

    def test_d05_fallida_no_invalida_j20(self):
        self.esperar.side_effect = [10] * 5 + [11, 10, 10]
        self.assertEqual(pg.ejecutar(self.root), 1)
        self.assertTrue(self.j20())
        self.assertIn("test_pending_store_postgresql · fallo", pg.contexto(self.root))
        self.assertEqual(pg.evidencias(pg.leer(self.root)["pruebas"]), {"pg-j20", "pg-d09"})

    def test_d09_requiere_los_dos_ordenes(self):
        for ultimas in ([10, 11], [11, 10]):
            self.esperar.side_effect = [10] * 6 + ultimas
            self.assertEqual(pg.ejecutar(self.root), 1)
            self.assertEqual(pg.evidencias(pg.leer(self.root)["pruebas"]), {"pg-j20", "pg-d05"})

    def test_control_de_presion_y_plazo_global(self):
        self.ventana.side_effect = pg.recursos.Unsafe("presión")
        self.assertEqual(pg.ejecutar(self.root), 2)
        self.assertEqual(pg.leer(self.root)["pruebas"][pg.CICLO]["codigo"], 23)
        with patch.object(pg, "TOTAL", 0):
            self.assertEqual(pg.ejecutar(self.root), 2)
        self.assertEqual(pg.leer(self.root)["pruebas"][pg.CICLO]["codigo"], 21)
        self.esperar.assert_not_called()

    def test_pausa_previa_conserva_serie_vigente(self):
        self.assertEqual(pg.ejecutar(self.root), 0)
        registro = self.ruta.read_bytes()
        self.esperar.reset_mock()
        self.assertEqual(pg.ejecutar(self.root, cancelar=lambda: True), 2)
        self.esperar.assert_not_called()
        self.assertEqual(self.ruta.read_bytes(), registro)

    def test_pausa_entre_pruebas_mantiene_j20_y_no_abre_otro_cluster(self):
        with patch.object(pg, "_vigilar", return_value=10) as vigilar:
            self.assertEqual(pg.ejecutar(self.root, cancelar=lambda: vigilar.call_count >= 2), 2)
        self.assertEqual(vigilar.call_count, 2)
        self.assertEqual(self.ventana.call_count, 2)
        pruebas = pg.leer(self.root)["pruebas"]
        self.assertEqual(pg.evidencias(pruebas), {"pg-j20"})
        self.assertTrue(all(pruebas[k]["codigo"] == 24 for k in list(pg.PRUEBAS)[2:]))
        self.assertFalse(any(self.root.glob(".pg-*")))

    def test_pausa_durante_prueba_detiene_solo_su_grupo(self):
        with (patch.object(pg.subprocess, "Popen") as iniciar,
              patch("herramientas.duodecima.validacion._terminar") as terminar):
            proceso = iniciar.return_value.__enter__.return_value
            proceso.poll.return_value = None
            proceso.wait.side_effect = pg.subprocess.TimeoutExpired("local", 1)
            self.assertEqual(pg.ejecutar(self.root, cancelar=lambda: bool(proceso.wait.call_count)), 2)
            iniciar.assert_called_once()
            self.assertTrue(iniciar.call_args.kwargs["start_new_session"])
            self.assertEqual(iniciar.call_args.kwargs["env"]["LA_HORDA_SOLO_FICTICIOS"], "1")
            self.assertLessEqual(proceso.wait.call_args.kwargs["timeout"], 1)
            terminar.assert_called_once_with(proceso)
        self.assertFalse(self.j20())
        self.assertEqual(pg.leer(self.root)["pruebas"][pg.CICLO]["codigo"], 24)
        self.assertFalse(any(self.root.glob(".pg-*")))

    def test_serie_supervisada_completa_y_corta_ante_presion(self):
        with patch.object(pg.subprocess, "Popen") as iniciar:
            proceso = iniciar.return_value.__enter__.return_value
            proceso.poll.return_value = proceso.returncode = 10
            self.assertEqual(pg.ejecutar(self.root, cancelar=lambda: False), 0)
            self.assertTrue(self.j20())
            self.assertEqual(iniciar.call_count, len(pg.PRUEBAS))
            iniciar.reset_mock()
            self.ventana.side_effect = [None, pg.recursos.Unsafe("presión")]
            self.assertEqual(pg.ejecutar(self.root, cancelar=lambda: False), 2)
            iniciar.assert_called_once()
        self.assertFalse(self.j20())
        self.assertEqual(pg.leer(self.root)["pruebas"][pg.J20]["codigo"], 23)

    def test_cambio_en_curso_y_alta_posterior(self):
        destino = self.root / "servidor/cola.py"

        def cambiar(python, nombre, copia, tmp, limite):
            destino.write_bytes(b"otra")
            self.assertEqual((copia / "servidor/cola.py").read_bytes(), b"ficticio")
            return 10

        self.esperar.side_effect = cambiar
        self.assertEqual(pg.ejecutar(self.root), 2)
        self.assertFalse(self.j20())
        self.assertNotIn("Una prueba superada", pg.contexto(self.root))
        destino.write_bytes(b"ficticio")
        self.assertTrue(self.j20())
        (destino.parent / "nueva.py").touch()
        self.assertFalse(self.j20())

    def test_interrupcion_reemplaza_la_evidencia_anterior(self):
        self.assertEqual(pg.ejecutar(self.root), 0)
        self.esperar.side_effect = [10, KeyboardInterrupt()]
        with self.assertRaises(KeyboardInterrupt):
            pg.ejecutar(self.root)
        self.assertFalse(self.j20())
        self.assertEqual(pg.leer(self.root)["pruebas"][pg.J20]["codigo"], 24)

    def test_descarta_detalle_ajeno_y_rechaza_enlace(self):
        self.assertEqual(pg.ejecutar(self.root), 0)
        data = json.loads(self.ruta.read_text())
        data["pruebas"][pg.J20]["detalle"] = "texto ajeno"
        self.ruta.write_text(json.dumps(data))
        self.assertEqual(pg.contexto(self.root), "")
        self.ruta.unlink()
        self.ruta.symlink_to(self.root / ".privado")
        with self.assertRaises(pg.jornada.Halt):
            pg.ejecutar(self.root)
        self.assertEqual((self.root / ".privado").read_bytes(), b"ficticio")

    def test_limpia_solo_el_cluster_de_su_temporal(self):
        def expirar(python, nombre, copia, tmp, limite):
            self.efimero = tmp / "caso"
            pid = self.efimero / ".postgresql-ensayo/datos/postmaster.pid"
            pid.parent.mkdir(parents=True)
            pid.touch()
            return 21

        self.esperar.side_effect = expirar
        self.assertEqual(pg.ejecutar(self.root), 2)
        self.cluster.assert_called_once_with(self.efimero)
        self.cluster.return_value.stop.assert_called_once_with()
