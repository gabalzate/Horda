"""Reparto de Z01 en procesos paralelos con fuentes sintéticas y sin servicios."""
from collections import Counter
from contextlib import redirect_stdout
import io
import os
from pathlib import Path
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from herramientas import fase_z01, z01
from herramientas.duodecima import validacion as v

CABECERA = "import os, subprocess, sys, time, unittest\n"
DOCUMENTALES = {
    "test_auditoria": "class ReviewTests(unittest.TestCase):\n"
                      "    @unittest.skip('documental')\n"
                      "    def test_documentary_coverage_and_unknown_usage(self): pass\n",
    "test_openresearch": "class DocumentTests(unittest.TestCase):\n"
                         "    @unittest.skip('documental')\n    def test_documentary_only(self): pass\n"
                         "    @unittest.skip('documental')\n    def test_reviewed_excerpt(self): pass\n",
    "test_trazabilidad": "@unittest.skip('documental')\nclass ExtractoTests(unittest.TestCase):\n"
                         "    def test_contraste_por_ruta(self): pass\n"
                         "    def test_exige_fecha_origen_y_valores_del_extracto(self): pass\n"
                         "    def test_solo_transcripcion_bpb(self): pass\n",
    "test_postgresql": "class ClusterTests(unittest.TestCase):\n    def test_server_cycle(self): pass\n",
    "test_portal": "class PortalTests(unittest.TestCase):\n"
                   "    @classmethod\n    def setUpClass(cls): cls.listo = True\n"
                   "    def test_a(self): self.assertTrue(self.listo)\n"
                   "    def test_b(self): self.assertTrue(self.listo)\n",
    "test_piloto": "def setUpModule(): global LISTO; LISTO = True\n"
                   "class PilotoTests(unittest.TestCase):\n    def test_a(self): self.assertTrue(LISTO)\n",
}


def fuentes(modulos, tablero=0):
    datos = {f"pruebas/{n}.py": (CABECERA + t).encode() for n, t in modulos.items()}
    datos["herramientas/tablero.py"] = f"def board(root, action): return {tablero}\n".encode()
    return datos


def inventario(trabajo, datos):
    trabajo.mkdir()
    copia, env = v._preparar(trabajo, datos, True)
    ruta = trabajo / "casos.json"
    subprocess.run([sys.executable, "-I", "-B", "-c", z01.INVENTARIO, ruta], cwd=copia, env=env,
                   check=True, timeout=60, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return z01.leer_inventario(ruta)


def vivo(pid):
    try:
        estado = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
    except (FileNotFoundError, ProcessLookupError):
        return False
    return estado != "Z"


class RepartoTests(unittest.TestCase):
    def grupos(self):
        pesados = ["test_portal", "test_piloto", "test_investigacion_real", "test_postgresql",
                   "test_relevo_investigacion", "test_voluntario_investigacion"]
        grupos = [[f"{n}.T.test_{i}" for i in range(3)] for n in pesados]
        grupos += [[f"test_m{k:02}.T.test_{i}" for i in range(k % 7 + 1)] for k in range(30)]
        grupos.append(["test_otro.T.test_a", "pruebas.relevo_hoja_case.T.test_a"])
        grupos.append(["test_otro.T.test_a"])  # Multiplicidad del inventario.
        grupos.append([])
        return grupos

    def test_portal_solo_y_pesados_repartidos(self):
        grupos = self.grupos()
        partes = z01.repartir(grupos, 4)
        self.assertEqual(partes, z01.repartir(grupos, 4))
        self.assertEqual(len(partes), 4)
        self.assertEqual(partes[0], [0])
        z01.cubrir(grupos, partes)
        for parte in partes:
            self.assertEqual(parte, sorted(parte))
        pesados = [sum(1 for i in p if 1 <= i <= 5) for p in partes[1:]]
        self.assertLessEqual(max(pesados) - min(pesados), 1)
        cargas = [sum(z01.peso(grupos[i]) for i in p) for p in partes[1:]]
        self.assertLess(max(cargas), z01.PESOS["test_portal"])
        self.assertEqual(z01.modulo(grupos[-3]), "test_otro")

    def test_octava_exclusiva_primero_y_tres_simultaneos(self):
        grupos = self.grupos()
        grupos.insert(7, ["test_octava.EighthTests.test_a", "test_octava.EighthTests.test_b"])
        self.assertEqual(z01.PROCESOS, 3)
        for procesos in (3, 4):
            partes = z01.repartir(grupos, procesos) if procesos != 3 else z01.repartir(grupos)
            with self.subTest(procesos=procesos):
                self.assertEqual(partes[:2], [[7], [0]])
                self.assertEqual(len(partes), 1 + procesos)
                z01.cubrir(grupos, partes)
        with self.assertRaisesRegex(z01.Bloqueo, "aislar"):
            z01.aislar(grupos, [[0, 7], [i for i in range(1, len(grupos)) if i != 7]])
        self.assertEqual(z01.aislar(grupos, z01.repartir(grupos)), {0})

    def test_pocos_grupos(self):
        grupos = [["test_portal.T.test_a"], ["test_b.T.test_a"]]
        self.assertEqual(z01.repartir(grupos), [[0], [1]])
        self.assertEqual(z01.repartir([["test_a.T.test_a"]]), [[0]])

    def test_reparto_incompleto_o_duplicado(self):
        grupos = [["test_a.T.test_a"], ["test_b.T.test_a"], ["test_a.T.test_a"]]
        z01.cubrir(grupos, [[0, 2], [1]])
        for partes in ([[0], [1]], [[0, 1], [1, 2]], [[2, 0], [1]], [[0, 1, 2], []], [[0, 1, 2, 3]]):
            with self.subTest(partes=partes), self.assertRaisesRegex(z01.Bloqueo, "exactamente una vez"):
                z01.cubrir(grupos, partes)

    def test_contraste_con_multiplicidad(self):
        grupos = [["test_a.T.test_a", "test_a.T.test_b"], ["test_a.T.test_a"], ["test_c.T.test_a"]]
        partes = [[0, 2], [1]]
        z01.contrastar(grupos, partes, [["test_a.T.test_a", "test_a.T.test_b", "test_c.T.test_a"],
                                        ["test_a.T.test_a"]])
        for ejecutados in ([["test_a.T.test_a", "test_a.T.test_b", "test_c.T.test_a"], []],
                           [["test_a.T.test_a", "test_a.T.test_b", "test_c.T.test_a"],
                            ["test_a.T.test_a", "test_a.T.test_a"]],
                           [["test_a.T.test_a", "test_c.T.test_a", "test_a.T.test_b"], ["test_a.T.test_a"]],
                           [["test_a.T.test_a"], ["test_a.T.test_a", "test_a.T.test_b", "test_c.T.test_a"]]):
            with self.subTest(ejecutados=ejecutados), self.assertRaisesRegex(z01.Bloqueo, "no coinciden"):
                z01.contrastar(grupos, partes, ejecutados)

    def test_inventario_invalido(self):
        with TemporaryDirectory() as tmp:
            ruta = Path(tmp) / "casos.json"
            for texto in ('["test_a.T.test_a"]', "[[]]", "[]", '[["con espacio"]]', '{"a": 1}', '[[1]]'):
                ruta.write_text(texto)
                with self.subTest(texto=texto), self.assertRaisesRegex(z01.Bloqueo, "Inventario"):
                    z01.leer_inventario(ruta)


class SerieTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(redirect_stdout(io.StringIO()))

    def preparar(self, modulos):
        datos = fuentes(modulos)
        grupos = inventario(self.tmp / "inventario", datos)
        trabajo = self.tmp / "serie"
        trabajo.mkdir()
        return datos, grupos, trabajo

    def colgado(self, nombre):
        marca = self.tmp / f"{nombre}.pid"
        texto = ("class T(unittest.TestCase):\n    def test_a(self):\n"
                 "        hijo = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
                 f"        open({str(marca)!r}, 'w').write(str(hijo.pid))\n        time.sleep(60)\n")
        return texto, marca

    def esperar_muerto(self, pid):
        for _ in range(50):
            if not vivo(pid):
                return
            time.sleep(0.1)
        self.fail(f"Proceso {pid} sigue vivo")

    def test_serie_paralela_agrega_y_comprueba_identificadores(self):
        datos, grupos, trabajo = self.preparar(DOCUMENTALES)
        partes = z01.repartir(grupos, 4)
        salida = io.StringIO()
        with redirect_stdout(salida):
            info = z01.serie(sys.executable, trabajo, datos, grupos, partes, 60, lambda: None, pausa=0.1,
                             simultaneos=4)
        self.assertEqual(info["ejecutadas"], 10)
        self.assertEqual((info["fallidas"], info["completa"]), ([], True))
        self.assertEqual(sorted(info["omitidas"]), sorted(v._DOCUMENTALES))
        self.assertEqual([p["casos"] for p in info["partes"]], [sum(len(grupos[i]) for i in p) for p in partes])
        self.assertEqual(len(partes), 4)
        for k in range(1, 5):
            ejecutados = (trabajo / f"p{k}/ejecutados").read_text().splitlines()
            self.assertEqual(ejecutados, [n for i in partes[k - 1] for n in grupos[i]])

    def test_octava_antes_que_el_resto_y_como_maximo_tres(self):
        texto, marca = self.colgado("resto")
        # El nieto sobrevive al caso correcto; debe terminar antes del resto.
        octava = texto.replace("        time.sleep(60)\n", "        time.sleep(0.3)\n")
        self.assertNotEqual(octava, texto)
        breve = "class T(unittest.TestCase):\n    def test_a(self): time.sleep(0.3)\n"
        modulos = {"test_octava": octava, **{f"test_{n}": breve for n in ("portal", "a", "b", "c", "d")}}
        datos, grupos, trabajo = self.preparar(modulos)
        partes = z01.repartir(grupos, 4)
        self.assertEqual(len(partes), 5)
        lanzados, activos = [], []

        def registrar(comando, **kwargs):
            vivos = [p for p in lanzados if p.poll() is None]
            activos.append((Path(comando[6]).parent.name, len(vivos), marca.is_file(),
                            marca.is_file() and vivo(int(marca.read_text()))))
            lanzados.append(subprocess.Popen(comando, **kwargs))
            return lanzados[-1]

        info = z01.serie(sys.executable, trabajo, datos, grupos, partes, 60, lambda: None,
                         popen=registrar, pausa=0.05)
        self.assertEqual(activos[0], ("p1", 0, False, False))
        self.assertEqual(activos[1], ("p2", 0, True, False))
        self.assertEqual(sorted(a[0] for a in activos), ["p1", "p2", "p3", "p4", "p5"])
        self.assertLessEqual(max(a[1] for a in activos), 2)
        self.assertEqual(info["ejecutadas"], 6)
        self.assertGreaterEqual(info["partes"][1]["desde"], info["partes"][0]["segundos"])
        self.esperar_muerto(int(marca.read_text()))

    def test_plazo_global_incluye_el_grupo_exclusivo(self):
        lento = "class T(unittest.TestCase):\n    def test_a(self): time.sleep(2)\n"
        datos, grupos, trabajo = self.preparar({"test_octava": lento, "test_b": lento})
        lanzados = []

        def registrar(*args, **kwargs):
            lanzados.append(subprocess.Popen(*args, **kwargs))
            return lanzados[-1]

        inicio = time.monotonic()
        with self.assertRaisesRegex(z01.Bloqueo, "Tiempo agotado"):
            z01.serie(sys.executable, trabajo, datos, grupos, z01.repartir(grupos), 3.5, lambda: None,
                      popen=registrar, pausa=0.05)
        self.assertLess(time.monotonic() - inicio, 15)
        self.assertEqual(len(lanzados), 2)
        self.assertTrue(all(p.returncode is not None for p in lanzados))
        with self.assertRaisesRegex(z01.Bloqueo, "aislar"):
            z01.serie(sys.executable, self.tmp, datos, grupos, [[0, 1]], 60, lambda: None, popen=registrar)
        self.assertEqual(len(lanzados), 2)

    def test_plan_distinto_del_descubrimiento(self):
        datos, grupos, trabajo = self.preparar(DOCUMENTALES)
        grupos[1] = list(reversed(grupos[1]))
        self.assertEqual(len(set(grupos[1])), 2)
        with self.assertRaisesRegex(z01.Bloqueo, "sin confirmar"):
            z01.serie(sys.executable, trabajo, datos, grupos, z01.repartir(grupos), 60, lambda: None, pausa=0.1)

    def test_tiempo_agotado_limpia_los_grupos(self):
        texto, marca = self.colgado("nieto")
        datos, grupos, trabajo = self.preparar({"test_lento": texto, "test_b": DOCUMENTALES["test_piloto"]})
        inicio = time.monotonic()
        with self.assertRaisesRegex(z01.Bloqueo, "Tiempo agotado"):
            z01.serie(sys.executable, trabajo, datos, grupos, z01.repartir(grupos), 3, lambda: None, pausa=0.1)
        self.assertLess(time.monotonic() - inicio, 20)
        self.esperar_muerto(int(marca.read_text()))

    def test_fallo_de_una_parte_detiene_las_demas(self):
        texto, marca = self.colgado("nieto")
        modulos = {"test_lento": texto,
                   "test_roto": "class T(unittest.TestCase):\n    def test_a(self):\n"
                                f"        while not os.path.exists({str(marca)!r}): time.sleep(0.05)\n"
                                "        os._exit(1)\n"}
        datos, grupos, trabajo = self.preparar(modulos)
        inicio = time.monotonic()
        with self.assertRaisesRegex(z01.Bloqueo, "sin confirmar"):
            z01.serie(sys.executable, trabajo, datos, grupos, z01.repartir(grupos), 60, lambda: None, pausa=0.1)
        self.assertLess(time.monotonic() - inicio, 30)
        self.esperar_muerto(int(marca.read_text()))

    def test_salida_abrupta_no_deja_nietos_del_mismo_grupo(self):
        texto, marca = self.colgado("nieto")
        texto = texto.replace("\n        time.sleep(60)\n", "\n        os._exit(1)\n")
        datos, grupos, trabajo = self.preparar({"test_roto": texto})
        with self.assertRaisesRegex(z01.Bloqueo, "sin confirmar"):
            z01.serie(sys.executable, trabajo, datos, grupos, [[0]], 30, lambda: None, pausa=0.1)
        pid = int(marca.read_text())
        try:
            self.esperar_muerto(pid)
        finally:
            if vivo(pid):
                os.kill(pid, signal.SIGKILL)

    def test_arranque_parcial_e_interrupciones(self):
        texto, _ = self.colgado("nieto")
        datos, grupos, trabajo = self.preparar({"test_lento": texto, "test_b": texto})
        lanzados = []

        def falla_segundo(*args, **kwargs):
            if lanzados:
                raise OSError("sin recursos")
            lanzados.append(subprocess.Popen(*args, **kwargs))
            return lanzados[-1]

        with self.assertRaises(OSError):
            z01.serie(sys.executable, trabajo, datos, grupos, z01.repartir(grupos), 60, lambda: None,
                      popen=falla_segundo)
        self.assertIsNotNone(lanzados[0].returncode)
        anterior = signal.getsignal(signal.SIGTERM)
        for numero in (signal.SIGINT, signal.SIGTERM):
            with self.subTest(senal=numero):
                lanzados.clear()
                trabajo = self.tmp / f"serie{numero}"
                trabajo.mkdir()

                def registrar(*args, **kwargs):
                    lanzados.append(subprocess.Popen(*args, **kwargs))
                    return lanzados[-1]

                with self.assertRaises(KeyboardInterrupt):
                    z01.serie(sys.executable, trabajo, datos, grupos, z01.repartir(grupos), 60,
                              lambda: os.kill(os.getpid(), numero), popen=registrar, pausa=0.1)
                self.assertEqual(len(lanzados), 2)
                self.assertTrue(all(p.returncode is not None for p in lanzados))
        self.assertIs(signal.getsignal(signal.SIGTERM), anterior)


class FaseTests(unittest.TestCase):
    def ejecutar(self, modulos, seco, tablero=0):
        resumen, salida = {}, io.StringIO()
        with patch.object(fase_z01, "previa"), patch.object(fase_z01, "margen"), redirect_stdout(salida):
            try:
                fase_z01.serie(sys.executable, fuentes(modulos, tablero), resumen, seco, True)
                return resumen, salida.getvalue().splitlines(), None
            except z01.Bloqueo as exc:
                return resumen, salida.getvalue().splitlines(), str(exc)

    def test_en_seco_conserva_el_listado(self):
        with patch.object(z01, "serie", side_effect=AssertionError("Ejecutó casos")):
            resumen, lineas, error = self.ejecutar(DOCUMENTALES, True)
        nombres = ["test_auditoria.ReviewTests.test_documentary_coverage_and_unknown_usage",
                   "test_openresearch.DocumentTests.test_documentary_only",
                   "test_openresearch.DocumentTests.test_reviewed_excerpt",
                   "test_piloto.PilotoTests.test_a", "test_portal.PortalTests.test_a",
                   "test_portal.PortalTests.test_b", "test_postgresql.ClusterTests.test_server_cycle",
                   "test_trazabilidad.ExtractoTests.test_contraste_por_ruta",
                   "test_trazabilidad.ExtractoTests.test_exige_fecha_origen_y_valores_del_extracto",
                   "test_trazabilidad.ExtractoTests.test_solo_transcripcion_bpb"]
        self.assertIsNone(error)
        self.assertEqual(resumen, {"disponibles": 10})
        self.assertEqual(lineas, ["10 pruebas descubiertas · tablero validar", *nombres,
                                  "En seco · sin ejecutar casos, abrir puertos ni iniciar PostgreSQL"])

    def test_serie_completa_sintetica(self):
        octava = "class EighthTests(unittest.TestCase):\n    def test_a(self): pass\n"
        resumen, lineas, error = self.ejecutar({**DOCUMENTALES, "test_octava": octava}, False)
        self.assertIsNone(error)
        self.assertIn("11 casos · 0 fallos · 6 omisiones", lineas)
        self.assertEqual((resumen["ejecutadas"], resumen["completa"], resumen["fallidas"]), (11, True, []))
        self.assertEqual(Counter(resumen["omitidas"]), Counter(v._DOCUMENTALES))
        self.assertEqual([p["casos"] for p in resumen["partes"]][:2], [1, 2])
        self.assertEqual(len(resumen["partes"]), 4)
        self.assertIn("PostgreSQL y sockets disponibles · iniciando serie completa en 4 partes (máximo 3 simultáneas)", lineas)

    def test_fallos_y_omisiones_conservan_criterios(self):
        extra = ("class X(unittest.TestCase):\n    @unittest.expectedFailure\n    def test_exito(self): pass\n"
                 "    @unittest.expectedFailure\n    def test_esperado(self): self.fail()\n"
                 "    def test_error(self): raise ValueError\n")
        resumen, lineas, error = self.ejecutar({**DOCUMENTALES, "test_extra": extra}, False)
        self.assertEqual(error, "La serie o el tablero fallaron o quedaron incompletos")
        self.assertEqual(sorted(resumen["fallidas"]), ["test_extra.X.test_error", "test_extra.X.test_esperado",
                                                       "test_extra.X.test_exito"])
        omitida = "class X(unittest.TestCase):\n    @unittest.skip('no')\n    def test_a(self): pass\n"
        resumen, lineas, error = self.ejecutar({**DOCUMENTALES, "test_extra": omitida}, False)
        self.assertEqual(error, "Las omisiones deben ser exactamente las seis documentales")
        self.assertIn("Omisión inesperada · test_extra.X.test_a", lineas)
        resumen, lineas, error = self.ejecutar(DOCUMENTALES, False, tablero=1)
        self.assertEqual(error, "La serie o el tablero fallaron o quedaron incompletos")
        self.assertEqual(lineas.count("Fallo · tablero.validar"), 1)
        self.assertEqual(resumen["fallidas"], ["tablero.validar"])
        self.assertIn("10 casos · 1 fallos · 6 omisiones", lineas)


if __name__ == "__main__":
    unittest.main()
