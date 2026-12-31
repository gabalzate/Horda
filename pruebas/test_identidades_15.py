"""F05 · Alta privada del fondo e identidades fundadoras. Solo datos ficticios.

Varios recorridos usan un doble de ``preparar_fondo``, la entrega F03. Escribe en el
libro real de una base temporal, sin saldo ni tarifas. No acredita a un proveedor
ni demuestra la idempotencia contable o la concurrencia que corresponden a F03.

``_alta_efectiva`` y ``_alta_entre_vinculos`` recorren la implementación de F03
con tarifas sintéticas inyectadas en el catálogo. F03 es obligatoria.

Sin un alta registrada, la conexión solo prepara los perfiles locales. Esas pruebas
no acreditan un vínculo con el libro, que exige el fondo.

Los recorridos de PostgreSQL arrancan una instancia temporal sobre un socket
Unix privado. Se omiten si faltan sus programas o el controlador.
``ExclusionPostgresTests`` solo comprueba con un doble el orden de las órdenes y el
rechazo de otra sesión: no demuestra el bloqueo efectivo.
"""

from contextlib import closing, contextmanager, nullcontext, redirect_stderr, redirect_stdout
import fcntl
from functools import partial
from hashlib import sha256
from importlib.util import find_spec
from io import StringIO
import json
import os
from pathlib import Path
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
from threading import Thread
from time import monotonic, sleep, time
import traceback
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from servidor.agentes import conexion_real as real

RAIZ = Path(__file__).resolve().parents[1]
PID = "a" * 32
SECRETO = "clave-ficticia-123"
RESPUESTAS = ("2001-01-01 00:00", "2001-02-01 00:00", "5000", "4000", "3000",
              "ficticia-a", "ficticia-b", "SIN RECARGAS", "ACREDITAR")
TOPES = ("period_start", "period_end", "daily_tokens", "individual")
# initdb rechaza al administrador del sistema.
POSTGRES = bool(shutil.which("initdb") and shutil.which("pg_ctl") and os.geteuid()
                and (find_spec("psycopg") or find_spec("psycopg2")))


def ficha(**cambios):
    datos = dict(period_start=1000, period_end=2000, included_micros=5000, included_only=True,
                 daily_tokens=10_000, individual=dict(Atlas=4000, Nara=3000),
                 versions={"deepseek-v4-flash": "ficticia-a", "qwen4-max": "ficticia-b"})
    return dict(datos, **cambios)


class FichaTests(unittest.TestCase):
    def setUp(self):
        entorno = patch.dict(os.environ, LA_HORDA_SOLO_FICTICIOS="1")
        entorno.start()
        self.addCleanup(entorno.stop)
        # Cuenta opaca y ya acreditada: estas pruebas solo examinan la ficha y el alta.
        self.cuenta = object()
        self.servicios = SimpleNamespace(project_id=PID, titular=lambda: "raiz",
                                         acreditar=lambda cuenta: None)

    def test_copia_independiente(self):
        for validar in (real._ficha, lambda datos: real.presupuesto_real._validar_ficha(datos, None)):
            with self.subTest(validar=validar.__name__):
                original = ficha()
                copia = validar(original)
                self.assertEqual(copia, original)
                original["individual"]["Atlas"] = 1
                original["versions"].clear()
                self.assertEqual(copia, ficha())

    def test_libro_revalida_el_tope_tras_la_conexion(self):
        datos = real._ficha(ficha())
        datos["individual"]["Nara"] = datos["daily_tokens"] + 1
        with self.assertRaises(ValueError):
            real.presupuesto_real._validar_ficha(datos, None)

    def test_la_terminal_exige_versiones_imprimibles(self):
        datos = ficha()
        datos["versions"]["qwen4-max"] = "a\tb"
        with self.assertRaises(real.FondoInvalido):
            real._ficha(datos)

    def test_formato_invalido_no_crea_identidades(self):
        por_identidad = ficha()
        del por_identidad["daily_tokens"]
        self.assertEqual(real._ficha(por_identidad), ficha(daily_tokens="individual"))
        self.assertEqual(real.presupuesto_real._validar_ficha(por_identidad, None), real._ficha(por_identidad))
        sin_tope = dict(por_identidad)
        del sin_tope["individual"]
        casos = (
            {}, [], sin_tope, ficha(clave=SECRETO),
            ficha(period_start=True), ficha(period_start=-1), ficha(period_end=1000),
            ficha(included_micros=0), ficha(included_micros=1.5), ficha(included_only=1),
            ficha(included_only=False), ficha(daily_tokens=0), ficha(daily_tokens="10000"),
            ficha(daily_tokens=2**63), ficha(included_micros=True),
            ficha(individual=dict(Atlas=4000)), ficha(individual=dict(Atlas=4000, Nara=3000, Vega=1)),
            ficha(individual=dict(Atlas=10_001, Nara=3000)), ficha(individual=dict(Atlas=True, Nara=3000)),
            ficha(versions={}), ficha(versions={"deepseek-v4-flash": "", "qwen4-max": "b"}),
            ficha(versions={"deepseek-v4-flash": "a", "otro": "b"}),
        )
        with tempfile.TemporaryDirectory() as temporal:
            destino = Path(temporal).resolve() / "ausente"
            for n, caso in enumerate(casos):
                with self.subTest(caso=n):
                    with self.assertRaises(ValueError) as libro:
                        real.presupuesto_real._validar_ficha(caso, None)
                    self.assertNotIn(SECRETO, str(libro.exception))
                    with self.assertRaises(ValueError) as error:
                        with real.conectado(destino, user=self.cuenta, servicios=self.servicios, fondo=caso):
                            self.fail("No debe conectar")
                    self.assertIsInstance(error.exception, real.Impedimento)
                    self.assertNotIn(SECRETO, str(error.exception))
                    self.assertFalse(destino.exists())

    def test_sin_alta_disponible_bloquea_antes_de_escribir(self):
        with tempfile.TemporaryDirectory() as temporal:
            destino = Path(temporal).resolve() / "ausente"
            with patch.object(real.presupuesto_real, "preparar_fondo", None, create=True):
                with self.assertRaises(PermissionError) as error:
                    with real.conectado(destino, user=self.cuenta, servicios=self.servicios, fondo=ficha()):
                        self.fail("No debe conectar")
            self.assertIsInstance(error.exception, real.Impedimento)
            self.assertFalse(destino.exists())

    def test_fondo_exige_cuenta_aunque_los_servicios_no_acrediten(self):
        """Con el alta disponible, solo la cuenta ausente puede impedir la escritura."""
        servicios = SimpleNamespace(project_id=PID, titular=lambda: "raiz")
        alcanzado = AssertionError("El rechazo debe preceder a las huellas y al alta")
        with tempfile.TemporaryDirectory() as temporal:
            destino = Path(temporal).resolve() / "ausente"
            with (patch.object(real.presupuesto_real, "preparar_fondo", create=True,
                               side_effect=alcanzado) as preparar,
                  patch.object(real, "_huellas_previas", side_effect=alcanzado) as huellas):
                for cuenta in (None, True, "", " "):
                    with self.subTest(cuenta=cuenta):
                        with self.assertRaises(PermissionError):
                            with real.conectado(destino, user=cuenta, servicios=servicios, fondo=ficha()):
                                self.fail("No debe conectar")
                        self.assertFalse(destino.exists())
            huellas.assert_not_called()
            preparar.assert_not_called()


class TransporteTests(unittest.TestCase):
    """Diagnóstico de los dobles. Ninguna prueba llega a invocar un transporte."""

    def setUp(self):
        entorno = patch.dict(os.environ, LA_HORDA_SOLO_FICTICIOS="1")
        entorno.start()
        self.addCleanup(entorno.stop)
        self.llamadas = llamadas = []

        class Receptor:
            def enviar(self, peticion):
                llamadas.append(peticion)

            def sin_marca(self, peticion):
                llamadas.append(peticion)

            enviar.ficticio = enviar.local_only = True
            enviar.produccion = False

        self.Receptor = Receptor

    def funcion(self, **marcas):
        def transporte(peticion):
            self.llamadas.append(peticion)

        for clave, valor in marcas.items():
            setattr(transporte, clave, valor)
        return transporte

    def comprobar(self, transporte, listo):
        estado = real.estado_transporte(transporte)
        self.assertEqual(estado, dict(ready=listo, reason="" if listo else "Solo se admiten dobles ficticios"))
        self.assertEqual(self.llamadas, [])

    def test_metodo_ligado_y_funcion_historica(self):
        self.comprobar(self.Receptor().enviar, True)
        self.comprobar(self.funcion(ficticio=True, produccion=False), True)
        self.comprobar(self.Receptor().sin_marca, False)
        receptor = self.Receptor()
        receptor.ficticio = True
        self.comprobar(receptor.enviar, True)
        self.comprobar(receptor.sin_marca, False)

    def test_vetos_del_receptor(self):
        for veto in (dict(ficticio=False), dict(ficticio=None), dict(ficticio=1), dict(produccion=True)):
            with self.subTest(veto=veto):
                receptor = self.Receptor()
                vars(receptor).update(veto)
                self.comprobar(receptor.enviar, False)

    def test_marca_dinamica_del_receptor(self):
        lecturas = []

        class Impostor(self.Receptor):
            """Declara al vuelo una marca que su función no tiene."""

            def __getattr__(self, clave):
                if clave in ("ficticio", "local_only"):
                    return True
                raise AttributeError(clave)

        class Negado(self.Receptor):
            """Desmiente al vuelo la marca de su función."""

            @property
            def ficticio(self):
                lecturas.append("ficticio")
                return False

        self.comprobar(Impostor().sin_marca, False)
        self.comprobar(Negado().enviar, False)
        self.assertEqual(lecturas, [])

    def test_vetos_de_los_delegados(self):
        privado = self.funcion(ficticio=True, produccion=True)
        parcial = partial(privado)
        parcial.ficticio, parcial.produccion = True, False
        envuelto = self.funcion(ficticio=True, produccion=False, __wrapped__=privado)
        for nombre, transporte in (("partial", parcial), ("__wrapped__", envuelto)):
            with self.subTest(delegado=nombre):
                self.comprobar(transporte, False)

    def test_produccion_sigue_bloqueada(self):
        self.comprobar(real.nan_fundadores.transporte_produccion, False)
        with patch.object(real.nan_fundadores, "estado_produccion", return_value=dict(ready=True, reason="")):
            self.assertEqual(real.estado_transporte(), dict(ready=False, reason="Modo solo ficticios"))

    def test_transporte_disponible_no_concede_permiso(self):
        servicios = SimpleNamespace(
            project_id=PID, titular=lambda: "raiz", registrar=lambda links: None, presencia=lambda: [],
            permiso=lambda event_id: None, fondo=lambda: dict(ready=True, reason=""),
            paso=lambda transporte: self.fail("Sin permiso no se trabaja"))
        trabajador = real.Trabajador({}, servicios, transporte=self.Receptor().enviar)
        self.assertEqual(trabajador.paso()["state"], "waiting")
        self.assertTrue(trabajador.estados["transporte"]["ready"])
        self.assertFalse(trabajador.estados["permiso"]["ready"])
        self.assertEqual(self.llamadas, [])


class ConfirmacionTests(unittest.TestCase):
    def responder(self, *respuestas):
        self.salida = StringIO()
        with patch("builtins.input", side_effect=respuestas) as entrada, redirect_stdout(self.salida):
            try:
                return real._confirmar_conexion()
            finally:
                self.preguntas = entrada.call_count

    def test_ruta_anterior_no_pide_datos(self):
        self.assertEqual(self.responder("CONECTAR"), {})
        self.assertEqual(self.preguntas, 1)
        for orden in ("", "conectar", "FONDO"):
            with self.subTest(orden=orden):
                self.assertIsNone(self.responder(orden))
                self.assertEqual(self.preguntas, 1)

    def test_fondo_con_confirmacion_explicita(self):
        opciones = self.responder("CONECTAR CON FONDO", *RESPUESTAS)
        self.assertEqual(opciones, dict(fondo=ficha(period_start=978_307_200, period_end=980_985_600, daily_tokens='individual')))

    def test_limites_con_confirmacion_explicita(self):
        opciones = self.responder("CONECTAR CON LÍMITES", *RESPUESTAS)
        self.assertEqual(opciones, dict(fondo=ficha(period_start=978_307_200, period_end=980_985_600, daily_tokens='individual')))
        self.assertIn("CONECTAR CON LÍMITES", self.salida.getvalue())
        self.assertNotIn("CONECTAR CON FONDO", self.salida.getvalue())

    def test_periodo_con_segundos_exactos(self):
        casos = (
            ("2001-01-01 00:00:01", "2001-02-01 00:00:59", 978_307_201, 980_985_659),
            ("2001-01-01 00:00", "2001-02-01 00:00:01", 978_307_200, 980_985_601),
            # El fin es exclusivo: un segundo es el periodo más corto posible.
            ("2001-01-01 00:00:00", "2001-01-01 00:00:01", 978_307_200, 978_307_201),
        )
        for inicio, fin, desde, hasta in casos:
            with self.subTest(inicio=inicio, fin=fin):
                opciones = self.responder("CONECTAR CON FONDO", inicio, fin, *RESPUESTAS[2:])
                self.assertEqual(opciones, dict(fondo=ficha(period_start=desde, period_end=hasta, daily_tokens='individual')))
        with self.assertRaises(real.FondoInvalido):
            self.responder("CONECTAR CON FONDO", "2001-01-01 00:00:01", "2001-01-01 00:00:01",
                           *RESPUESTAS[2:])
        for valor in ("2001-01-01 00:00:60", "2001-01-01 00:00:01.5", "2001-01-01"):
            with self.subTest(valor=valor):
                with self.assertRaises(real.FondoInvalido):
                    self.responder("CONECTAR CON FONDO", valor)

    def test_sin_exclusion_de_recargas_o_sin_confirmar(self):
        with self.assertRaises(real.FondoInvalido):
            self.responder("CONECTAR CON FONDO", *RESPUESTAS[:-2], "")
        with self.assertRaises(real.Impedimento):
            self.responder("CONECTAR CON FONDO", *RESPUESTAS[:-1], "")

    def test_un_dato_rechazado_no_se_repite(self):
        for previas in (0, 2):
            with self.subTest(previas=previas):
                with self.assertRaises(real.FondoInvalido) as error:
                    self.responder("CONECTAR CON FONDO", *RESPUESTAS[:previas], SECRETO)
                self.assertNotIn(SECRETO, str(error.exception) + self.salida.getvalue())


class ExclusionPostgresTests(unittest.TestCase):
    """Orden de las llamadas con una conexión doble. No acredita un PostgreSQL real."""

    def setUp(self):
        self.pasos = pasos = []
        self.retenido = True

        @contextmanager
        def cursor():
            yield SimpleNamespace(execute=lambda sql, params: pasos.append((sql, params)),
                                  fetchone=lambda: (self.retenido,))

        doble = patch("django.db.connection", SimpleNamespace(vendor="postgresql", cursor=cursor))
        doble.start()
        self.addCleanup(doble.stop)
        self.tomar, self.soltar = [(f"SELECT pg_advisory_{orden}(%s)", [real.CERROJO_POSTGRES])
                                   for orden in ("lock", "unlock")]

    def test_abarca_el_bloque_sin_buscar_un_archivo(self):
        self.assertTrue(real._exclusion_garantizada())
        with real._constancia() as anotaciones:
            self.assertEqual(anotaciones, "")
            self.pasos.append("dentro")
        self.assertEqual(self.pasos, [self.tomar, "dentro", self.soltar])

    def test_un_fallo_libera_y_conserva_su_motivo(self):
        with self.assertRaisesRegex(real.Impedimento, "^motivo ficticio$"), real._constancia():
            raise real.Impedimento("motivo ficticio")
        self.assertEqual(self.pasos, [self.tomar, self.soltar])

    def test_perder_la_sesion_impide_continuar(self):
        self.retenido = False
        with self.assertRaises(real.Impedimento) as error, real._constancia():
            pass
        self.assertEqual(str(error.exception), real.EXCLUSION_PERDIDA)

    def test_comprobar_el_bloqueo_antes_de_un_efecto(self):
        real._exigir_exclusion()
        self.assertEqual(self.pasos, [(real.CONSULTA_CERROJO, [real.CERROJO_POSTGRES])])
        self.retenido = False
        with self.assertRaises(real.Impedimento) as error:
            real._exigir_exclusion()
        self.assertEqual(str(error.exception), real.EXCLUSION_PERDIDA)

    def test_otra_sesion_se_cierra_y_se_rechaza_solo_durante_el_bloque(self):
        from django.db.backends.signals import connection_created

        cierres = []

        def abrir(alias="default"):
            connection_created.send(sender=None, connection=SimpleNamespace(
                alias=alias, close=lambda: cierres.append(alias)))

        with real._constancia():
            abrir("otra")
            hilo = Thread(target=abrir)
            hilo.start()
            hilo.join()
            self.assertEqual(cierres, [])
            for intento in (1, 2):
                with self.assertRaises(real.Impedimento) as error:
                    abrir()
                self.assertEqual(str(error.exception), real.EXCLUSION_PERDIDA)
                self.assertEqual(cierres, ["default"] * intento)
        abrir()
        self.assertEqual(len(cierres), 2)


class IdentidadesTests(unittest.TestCase):
    def test_presencia_exige_solo_a_atlas_y_nara(self):
        ids = {"Atlas": "1" * 64, "Nara": "2" * 64}
        fichas = [dict(name=name, model=model, agent_id=ids[name], expires_at=200)
                  for name, model in real.perfiles().items()]
        vega = dict(name="Vega", model="deepseek-v4-flash", agent_id="3" * 64, expires_at=200)
        self.assertTrue(real.estado_presencia(fichas, ids, now=100)["ready"])
        for cards in (fichas + [vega], [vega] + fichas, [fichas[0], vega]):
            with self.subTest(nombres=[card["name"] for card in cards]):
                self.assertFalse(real.estado_presencia(cards, ids, now=100)["ready"])

    def aislar(self, recorrido, consulta=""):
        with tempfile.TemporaryDirectory() as carpeta:
            env = {k: os.environ[k] for k in ("PATH", "LANG", "LC_ALL") if k in os.environ}
            env.update(HOME=carpeta, TMPDIR=carpeta, LA_HORDA_SOLO_FICTICIOS="1")
            codigo = f"from pruebas import test_identidades_15 as t; t._aislado(t.{recorrido}, {consulta!r})"
            hijo = subprocess.run([sys.executable, "-B", "-c", codigo],
                                  cwd=RAIZ, env=env, capture_output=True, text=True, timeout=180)
            self.assertEqual(hijo.returncode, 0, hijo.stderr[-3500:])

    def test_recorrido_en_base_privada(self):
        self.aislar("_recorrido")

    def test_instalacion_previa_sin_fondo(self):
        self.aislar("_transicion")

    def test_otra_conexion_sin_fondo_no_sustituye(self):
        self.aislar("_sustitucion_sin_fondo")

    def test_antecedentes_ambiguos_o_denegados(self):
        self.aislar("_antecedentes")

    def test_alta_en_curso_frena_otra_conexion_sin_fondo(self):
        self.aislar("_carrera_con_alta")

    def test_conexion_sin_fondo_en_curso_frena_otra_alta(self):
        self.aislar("_carrera_sin_alta")

    def test_dos_primeras_conexiones_sin_fondo(self):
        self.aislar("_carrera_sin_fondos")

    def test_eliminar_el_archivo_durante_el_alta_no_abre_el_bloqueo(self):
        self.aislar("_carrera_con_alta_y_perdida")

    def test_eliminar_el_archivo_durante_la_conexion_no_abre_el_bloqueo(self):
        self.aislar("_carrera_sin_alta_y_perdida")

    def test_perder_el_archivo_no_permite_sustituir(self):
        self.aislar("_constancia_perdida")

    def test_constancia_de_una_version_anterior(self):
        self.aislar("_constancia_antigua")

    def test_actor_invalido_bloquea_conexion_y_diagnostico(self):
        self.aislar("_actor_invalido")

    def test_actor_invalido_en_memoria(self):
        self.aislar("_actor_invalido", "mode=memory")

    @unittest.skipUnless(POSTGRES, "Requiere initdb, pg_ctl y el controlador de PostgreSQL")
    def test_actor_invalido_en_postgres(self):
        self.aislar("_actor_invalido", "postgresql")

    def test_fondo_registrado_con_identidades_invalidas(self):
        for consulta in ("", "mode=memory"):
            with self.subTest(consulta=consulta):
                self.aislar("_fondo_invalido", consulta)

    @unittest.skipUnless(POSTGRES, "Requiere initdb, pg_ctl y el controlador de PostgreSQL")
    def test_postgres_fondo_registrado_con_identidades_invalidas(self):
        self.aislar("_fondo_invalido", "postgresql")

    def test_terminal_sin_constancia_exige_confirmar_identidades(self):
        for recorrido in ("_terminal_cancelada", "_terminal_confirmada", "_terminal_un_perfil"):
            for consulta in ("", "mode=memory"):
                with self.subTest(recorrido=recorrido, consulta=consulta):
                    self.aislar(recorrido, consulta)

    @unittest.skipUnless(POSTGRES, "Requiere initdb, pg_ctl y el controlador de PostgreSQL")
    def test_postgres_terminal_sin_constancia_exige_confirmar_identidades(self):
        for recorrido in ("_terminal_cancelada", "_terminal_confirmada", "_terminal_un_perfil"):
            with self.subTest(recorrido=recorrido):
                self.aislar(recorrido, "postgresql")

    def test_perfiles_cambiados_tras_la_confirmacion(self):
        for consulta in ("", "mode=memory"):
            with self.subTest(consulta=consulta):
                self.aislar("_perfiles_cambiados", consulta)

    @unittest.skipUnless(POSTGRES, "Requiere initdb, pg_ctl y el controlador de PostgreSQL")
    def test_postgres_perfiles_cambiados_tras_la_confirmacion(self):
        self.aislar("_perfiles_cambiados", "postgresql")

    def test_proteccion_conjunta_durante_la_constancia_y_el_alta(self):
        self.aislar("_proteccion_conjunta")

    def test_cambio_de_acceso_durante_la_apertura_impide_anotar(self):
        self.aislar("_acceso_antes_de_anotar")

    @unittest.skipUnless(POSTGRES, "Requiere initdb, pg_ctl y el controlador de PostgreSQL")
    def test_postgres_cambio_de_acceso_durante_la_apertura_impide_anotar(self):
        self.aislar("_acceso_antes_de_anotar", "postgresql")

    def test_sin_reversion_del_esquema_se_requiere_tabla_previa(self):
        self.aislar("_sin_reversion_del_esquema")

    def test_sustitucion_con_la_misma_huella_durante_la_preparacion_local(self):
        self.aislar("_sustitucion_durante_preparacion")

    def test_aparicion_durante_la_creacion_de_un_perfil(self):
        for consulta in ("", "mode=memory"):
            with self.subTest(consulta=consulta):
                self.aislar("_aparicion_al_crear", consulta)

    @unittest.skipUnless(POSTGRES, "Requiere initdb, pg_ctl y el controlador de PostgreSQL")
    def test_postgres_aparicion_durante_la_creacion_de_un_perfil(self):
        self.aislar("_aparicion_al_crear", "postgresql")

    def test_preparacion_local_no_es_una_conexion(self):
        for consulta in ("", "mode=memory"):
            with self.subTest(consulta=consulta):
                self.aislar("_preparacion_local", consulta)

    @unittest.skipUnless(POSTGRES, "Requiere initdb, pg_ctl y el controlador de PostgreSQL")
    def test_postgres_preparacion_local_no_es_una_conexion(self):
        self.aislar("_preparacion_local", "postgresql")

    def test_formatos_de_actor_en_eventos_y_constancias(self):
        for consulta in ("", "mode=memory"):
            with self.subTest(consulta=consulta):
                self.aislar("_formatos_de_actor", consulta)

    @unittest.skipUnless(POSTGRES, "Requiere initdb, pg_ctl y el controlador de PostgreSQL")
    def test_postgres_formatos_de_actor_en_eventos_y_constancias(self):
        self.aislar("_formatos_de_actor", "postgresql")

    def test_presencia_ilegible_no_es_una_ausencia(self):
        for consulta in ("", "mode=memory"):
            with self.subTest(consulta=consulta):
                self.aislar("_presencia_ilegible", consulta)

    @unittest.skipUnless(POSTGRES, "Requiere initdb, pg_ctl y el controlador de PostgreSQL")
    def test_postgres_presencia_ilegible_no_es_una_ausencia(self):
        self.aislar("_presencia_ilegible", "postgresql")

    def test_procesos_derivados_no_comparten_el_bloqueo(self):
        self.aislar("_bifurcacion")

    def test_primeras_conexiones_de_procesos_derivados(self):
        self.aislar("_carrera_bifurcada")

    def test_base_indicada_con_uri(self):
        """La misma base por URI. Los procesos rivales la abren por su ruta."""
        for recorrido in ("_transicion", "_sustitucion_sin_fondo", "_carrera_sin_fondos"):
            with self.subTest(recorrido=recorrido):
                self.aislar(recorrido, "mode=rwc")

    def test_base_sin_garantias_solo_impide_el_alta(self):
        # "unix" es el acceso habitual de SQLite en Linux: la base funciona, pero el
        # ejecutor no puede dar por seguro un acceso elegido en la configuración.
        for consulta in ("vfs=unix", "nolock=1"):
            with self.subTest(consulta=consulta):
                self.aislar("_sin_garantias", consulta)

    def test_base_sin_garantias_excluye_a_quien_la_abre_por_su_ruta(self):
        self.aislar("_carrera_sin_fondos", "vfs=unix")

    def test_otro_motor_conserva_la_ruta_sin_fondo(self):
        self.aislar("_otro_motor")

    def test_base_en_memoria_no_sustituye_la_pareja(self):
        self.aislar("_base_en_memoria", "mode=memory")

    @unittest.skipUnless(POSTGRES, "Requiere initdb, pg_ctl y el controlador de PostgreSQL")
    def test_postgres_no_sustituye_la_pareja(self):
        self.aislar("_recorrido_postgres", "postgresql")

    @unittest.skipUnless(POSTGRES, "Requiere initdb, pg_ctl y el controlador de PostgreSQL")
    def test_postgres_no_acredita_ni_vincula_tras_perder_la_sesion(self):
        self.aislar("_perdida_postgres", "postgresql")

    def test_transaccion_externa_no_puede_revertir_la_constancia(self):
        self.aislar("_transaccion_externa")

    def test_huellas_sin_confirmar_en_una_transaccion_sql(self):
        for consulta in ("", "mode=memory"):
            with self.subTest(consulta=consulta):
                self.aislar("_huellas_sin_confirmar", consulta)

    @unittest.skipUnless(POSTGRES, "Requiere initdb, pg_ctl y el controlador de PostgreSQL")
    def test_postgres_huellas_sin_confirmar_en_una_transaccion_sql(self):
        self.aislar("_huellas_sin_confirmar", "postgresql")

    def test_comprobar_contrasta_la_pareja_anterior_al_alta(self):
        self.aislar("_diagnostico_sin_fondo")

    def test_alta_independiente_no_sustituye_la_pareja_anterior(self):
        for consulta in ("", "mode=memory"):
            with self.subTest(consulta=consulta):
                self.aislar("_alta_independiente", consulta)

    def test_alta_independiente_durante_la_primera_conexion(self):
        for consulta in ("", "mode=memory"):
            with self.subTest(consulta=consulta):
                self.aislar("_alta_independiente_en_curso", consulta)

    def test_alta_independiente_tras_confirmar_la_pareja(self):
        for consulta in ("", "mode=memory"):
            with self.subTest(consulta=consulta):
                self.aislar("_alta_tras_confirmar", consulta)

    @unittest.skipUnless(POSTGRES, "Requiere initdb, pg_ctl y el controlador de PostgreSQL")
    def test_postgres_alta_independiente_tras_confirmar_la_pareja(self):
        self.aislar("_alta_tras_confirmar", "postgresql")

    def test_vinculos_sin_fondo_bajo_el_bloqueo_del_libro(self):
        for consulta in ("", "mode=memory"):
            with self.subTest(consulta=consulta):
                self.aislar("_bloqueo_de_vinculos", consulta)

    @unittest.skipUnless(POSTGRES, "Requiere initdb, pg_ctl y el controlador de PostgreSQL")
    def test_postgres_vinculos_sin_fondo_bajo_el_bloqueo_del_libro(self):
        self.aislar("_bloqueo_de_vinculos", "postgresql")

    def test_alta_independiente_entre_vinculos(self):
        # Una base en memoria necesita caché compartida para abrir dos conexiones.
        for consulta in ("", "mode=memory&cache=shared"):
            with self.subTest(consulta=consulta):
                self.aislar("_alta_entre_vinculos", consulta)

    @unittest.skipUnless(POSTGRES, "Requiere initdb, pg_ctl y el controlador de PostgreSQL")
    def test_postgres_alta_independiente_entre_vinculos(self):
        self.aislar("_alta_entre_vinculos", "postgresql")

    @unittest.skipUnless(POSTGRES, "Requiere initdb, pg_ctl y el controlador de PostgreSQL")
    def test_postgres_alta_independiente_no_sustituye(self):
        for recorrido in ("_alta_independiente", "_alta_independiente_en_curso"):
            with self.subTest(recorrido=recorrido):
                self.aislar(recorrido, "postgresql")

    def test_alta_efectiva_de_f03(self):
        self.assertTrue(callable(getattr(real.presupuesto_real, "preparar_fondo", None)),
                        "La integración requiere presupuesto_real.preparar_fondo")
        self.aislar("_alta_efectiva")


@contextmanager
def _servidor_postgres(carpeta):
    """PostgreSQL temporal, sin puertos TCP. El socket queda en la carpeta privada."""
    datos = str(carpeta / "postgres")

    def ejecutar(*orden):
        subprocess.run(orden, check=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, timeout=60)

    ejecutar("initdb", "-D", datos, "-U", "horda", "--auth=trust", "--encoding=UTF8", "--locale=C", "--no-sync")
    with open(Path(datos) / "postgresql.conf", "a", encoding="utf-8") as archivo:
        archivo.write(f"\nlisten_addresses = ''\nunix_socket_directories = '{carpeta}'\n")
    ejecutar("pg_ctl", "-D", datos, "-l", str(carpeta / "postgres.log"), "-w", "start")
    try:
        yield
    finally:
        ejecutar("pg_ctl", "-D", datos, "-m", "immediate", "-w", "stop")


@contextmanager
def _base_privada(carpeta, consulta=""):
    """Django sobre la base temporal indicada, sin red. Una vez por proceso hijo.

    Con ``consulta`` la base se configura mediante una URI ``file:`` con esos parámetros,
    salvo ``postgresql``, que arranca un servidor temporal.
    """
    import socket

    import django
    from django.conf import settings
    from django.db import connections

    if os.environ.get("LA_HORDA_SOLO_FICTICIOS") != "1" or settings.configured:
        raise AssertionError("El hijo exige un entorno ficticio privado")
    archivo = carpeta / "privada.sqlite"
    if consulta == "postgresql":
        servidor = _servidor_postgres(carpeta)
        base = dict(ENGINE="django.db.backends.postgresql", NAME="postgres", USER="horda", HOST=str(carpeta))
    else:
        servidor = nullcontext()
        base = dict(ENGINE="django.db.backends.sqlite3",
                    NAME=archivo.as_uri() + "?" + consulta if consulta else str(archivo))
    with patch.object(socket.socket, "connect", side_effect=AssertionError("red")), servidor:
        settings.configure(
            INSTALLED_APPS=["django.contrib.contenttypes", "django.contrib.auth", "servidor.administracion",
                            "servidor.telemetria", "servidor.investigacion", "servidor.agentes"],
            DATABASES={"default": base},
            CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}},
            SECRET_KEY="ficticia-solo-para-este-hijo", USE_TZ=True)
        django.setup()
        try:
            yield
        finally:
            connections.close_all()


def _aislado(recorrido, consulta=""):
    from django.core.management import call_command

    with tempfile.TemporaryDirectory() as tmp:
        carpeta = Path(tmp).resolve()
        with _base_privada(carpeta, consulta):
            call_command("migrate", verbosity=0, interactive=False)
            recorrido(unittest.TestCase(), carpeta)


def _topes(ids):
    """Periodo y topes que conserva el libro, con los individuales por nombre."""
    from servidor.agentes import fundadores

    config = fundadores._Book(None).config
    return dict({clave: config[clave] for clave in TOPES},
                individual={name: config["individual"][ids[name]] for name in real.perfiles()})


def _alta_ficticia(project_id, *, user, identidades, ficha, models=None):
    """Doble de F03. Conserva los topes solicitados y rechaza otros distintos."""
    from servidor.agentes import fundadores
    from servidor.agentes.models import FounderEvent

    if FounderEvent.objects.filter(kind="connect").exists():
        if _topes(identidades) != {clave: ficha[clave] for clave in TOPES}:
            raise PermissionError("Fondo distinto")
        return False
    # La ficha solo limita a Atlas y Nara. Los otros tres no trabajan: su valor es
    # un relleno prudente de este doble y no define lo que deba registrar F03.
    relleno = min(ficha["individual"].values())
    # Saldo cero y sin tarifas: el alta ficticia nunca habilita una inferencia.
    fundadores.connect(user=user, project_id=project_id, identities=identidades,
                       daily_tokens=ficha["daily_tokens"],
                       individual={uid: ficha["individual"].get(name, relleno)
                                   for name, uid in identidades.items()},
                       period_start=ficha["period_start"], period_end=ficha["period_end"],
                       included_micros=0, included_only=True, rates={}, reason="Alta ficticia")
    return True


def _reabrir():
    """Otro proceso, sin memoria del primero: solo dispone de la base y del directorio."""
    entrada = json.loads(sys.argv[1])
    carpeta, ids, datos = Path(entrada["carpeta"]), entrada["ids"], entrada["datos"]
    case = unittest.TestCase()
    with _base_privada(carpeta):
        from django.contrib.auth import get_user_model
        from servidor.agentes.models import FounderEvent

        titular = get_user_model().objects.get(username="titular-ficticio")
        servicio = real._servicios(entrada["proyecto"], titular)
        altas = []

        def preparar(project_id, *, user, identidades, ficha, now=None, models=None):
            cambio = _alta_ficticia(project_id, user=user, identidades=identidades, ficha=ficha)
            altas.append((identidades, cambio))
            return cambio

        with (patch.object(real.presupuesto_real, "preparar_fondo", preparar, create=True),
              patch.object(real.nan_fundadores, "completar", side_effect=AssertionError("envío"))):
            for fondo in (datos, None):
                with real.conectado(carpeta / "fundadores", user=titular, servicios=servicio,
                                    fondo=fondo) as trabajador:
                    case.assertEqual({n: link.agent_id for n, link in trabajador.links.items()},
                                     {n: ids[n] for n in real.perfiles()})
                    case.assertEqual(trabajador.paso()["state"], "waiting")
                    case.assertTrue(trabajador.estados["presencia"]["ready"])
        # Solo la conexión con fondo pasa por el alta, y no la repite.
        case.assertEqual(altas, [(ids, False)])
        case.assertEqual(FounderEvent.objects.filter(kind="connect").count(), 1)
        case.assertEqual(real._huellas_previas(titular), ids)
        case.assertEqual(_topes(ids), {clave: datos[clave] for clave in TOPES})


def _rechazo(operacion):
    """Tipo y texto del rechazo. Si la operación termina bien, la prueba falla."""
    try:
        operacion()
    except Exception as exc:
        return type(exc), str(exc)
    raise AssertionError("La operación debía rechazarse")


def _huella(directory):
    """Contenido, permisos, inodo y fecha de escritura de cada entrada.

    La fecha delata una escritura aunque se restaure el contenido, y la de cada
    carpeta delata un archivo temporal ya borrado. Solo se omite ``-shm``, la
    memoria de coordinación que SQLite puede tocar durante una lectura.
    """
    entradas = {}
    for path in (directory, *directory.rglob("*")):
        if path.name.endswith("-shm"):
            continue
        dato = path.lstat()
        contenido = None
        if path.is_file() and not path.is_symlink():
            contenido = sha256(path.read_bytes()).hexdigest()
        entradas[str(path.relative_to(directory))] = (
            dato.st_mode, dato.st_ino, dato.st_mtime_ns, contenido)
    return entradas


def _es_sqlite(path):
    if path.is_symlink() or not path.is_file():
        return False
    with path.open("rb") as archivo:
        return archivo.read(16) == b"SQLite format 3\0"


@contextmanager
def _sin_escrituras_sql(case):
    """Observar el diagnóstico también en los motores sin archivo SQLite."""
    from django.db import connection

    consultas = []

    def observar(execute, sql, params, many, context):
        consultas.append(sql)
        return execute(sql, params, many, context)

    with connection.execute_wrapper(observar):
        yield
    case.assertTrue(consultas)
    case.assertEqual([sql for sql in consultas if re.match(
        r"\s*(INSERT|UPDATE|DELETE|REPLACE|CREATE|ALTER|DROP)\b", sql, re.IGNORECASE)], [])


@contextmanager
def _sin_escrituras(case, directory):
    """Exigir que el bloque no escriba en los perfiles ni en la base compartida."""
    from django.db import connection

    # La base compartida está fuera del directorio de identidades.
    base = Path(connection.settings_dict["NAME"])
    case.assertTrue(_es_sqlite(base))
    raices = (directory, base, *(base.with_name(base.name + fin) for fin in ("-wal", "-journal")))

    def huellas():
        return {path: _huella(path) for path in raices if path.exists()}

    # Con un lector abierto en cada base, SQLite no crea ni retira auxiliares al
    # leer. data_version cambia si cualquier otra conexión confirma una escritura.
    lectores = {}
    try:
        for path in (base, *sorted(directory.rglob("*"))):
            if _es_sqlite(path):
                lector = lectores[path] = sqlite3.connect(path.as_uri() + "?mode=rw", uri=True)
                lector.execute("SELECT count(*) FROM sqlite_master").fetchone()

        def versiones():
            return {path: lector.execute("PRAGMA data_version").fetchone()[0]
                    for path, lector in lectores.items()}

        antes = versiones(), huellas()
        case.assertIn(base, antes[0])
        case.assertIn(base, antes[1])
        sleep(0.05)  # Superar la resolución de las fechas del sistema de archivos.
        with _sin_escrituras_sql(case):
            yield
        case.assertEqual(huellas(), antes[1])
        case.assertEqual(versiones(), antes[0])
    finally:
        for lector in lectores.values():
            lector.close()


def _transicion(case, carpeta):
    """Una instalación con la ruta histórica acredita el fondo en su mismo directorio."""
    from uuid import uuid4

    from django.contrib.auth import get_user_model
    from servidor.administracion.proyectos import activate
    from servidor.agentes import catalogo
    from servidor.agentes.models import FounderEvent

    titular = get_user_model().objects.create(username="titular-ficticio", is_active=True, is_superuser=True)
    proyecto = activate(user=titular, question="¿Qué ficha de ensayo es esta?", attempt=uuid4())
    servicio = real._servicios(proyecto.pk, titular)
    now = int(time())
    datos = ficha(period_start=now - 60, period_end=now + 3600)
    destino = carpeta / "fundadores"
    altas = []

    def preparar(project_id, *, user, identidades, ficha, now=None, models=None):
        altas.append(identidades)
        return _alta_ficticia(project_id, user=user, identidades=identidades, ficha=ficha)

    def preparados():
        return {name for name in catalogo.FOUNDERS if (destino / name.lower()).exists()}

    def vinculados(trabajador):
        return {name: link.agent_id for name, link in trabajador.links.items()}

    with (patch.object(real.presupuesto_real, "preparar_fondo", preparar, create=True),
          patch.object(real.nan_fundadores, "completar", side_effect=AssertionError("envío"))):
        with real.conectado(destino, user=titular, servicios=servicio) as trabajador:
            previas = vinculados(trabajador)
            case.assertTrue(trabajador.local)
            case.assertEqual(trabajador.paso()["state"], "waiting")
            case.assertEqual(trabajador.estados["presencia"], dict(ready=False, reason=real.PREPARACION_LOCAL))
        case.assertEqual(FounderEvent.objects.count(), 0)
        case.assertEqual(previas.keys(), real.perfiles().keys())
        case.assertEqual(preparados(), set(real.perfiles()))
        case.assertEqual(real._identificar(destino, {}, crear=False), previas)
        # La ruta histórica no pasa por el alta ni configura el fondo.
        case.assertEqual(altas, [])
        case.assertFalse(FounderEvent.objects.filter(kind="connect").exists())

        # Reconectar el mismo directorio no añade otra pareja.
        with real.conectado(destino, user=titular, servicios=servicio) as trabajador:
            case.assertEqual(vinculados(trabajador), previas)
        case.assertEqual(real._parejas_guardadas(str(titular.pk)), [previas])
        # La exclusión recae en la base: no se crea ningún archivo auxiliar que perder.
        case.assertFalse(real._ruta_constancia().exists())

        # Otro proceso, sin memoria de este, intenta la sustitución por la llamada directa.
        nuevo = carpeta / "otro-directorio"
        original = _huella(destino)
        entrada = json.dumps(dict(carpeta=str(carpeta), proyecto=proyecto.pk, datos=datos))
        sustitucion = subprocess.run(
            [sys.executable, "-B", "-c", "from pruebas.test_identidades_15 import _sustituir; _sustituir()", entrada],
            cwd=RAIZ, env=dict(os.environ), capture_output=True, text=True, timeout=90)
        case.assertEqual(sustitucion.returncode, 0, sustitucion.stderr[-3000:])
        case.assertEqual(_huella(destino), original)
        case.assertEqual(real._parejas_guardadas(str(titular.pk)), [previas])
        case.assertFalse(FounderEvent.objects.filter(kind="connect").exists())

        # Con la pareja ya anotada, la terminal no ofrece crear otra: conectado la rechaza.
        # La confirmación sin antecedentes se recorre en _terminal_cancelada.
        with patch("builtins.input", side_effect=AssertionError("pregunta")) as entrada:
            for directorio in (destino, nuevo):
                real._confirmar_identidades(directorio, titular)
            entrada.assert_not_called()
        case.assertFalse(any((nuevo / name.lower()).exists() for name in catalogo.FOUNDERS))

        with real.conectado(destino, user=titular, servicios=servicio, fondo=datos) as trabajador:
            case.assertEqual(vinculados(trabajador), previas)
            case.assertFalse(trabajador.local)
            case.assertEqual(trabajador.paso()["state"], "waiting")
            case.assertTrue(trabajador.estados["presencia"]["ready"])
        case.assertEqual(len(altas), 1)
        ids = altas[0]
        case.assertEqual({name: ids[name] for name in previas}, previas)
        case.assertEqual(ids.keys() - previas.keys(), {"Vega", "Lira", "Iris"})
        case.assertEqual(len(set(ids.values())), 5)
        case.assertEqual(preparados(), catalogo.FOUNDERS)
        case.assertEqual(real._identificar(destino, previas, crear=False), previas)
        case.assertEqual(real._huellas_previas(titular), ids)
        case.assertEqual(FounderEvent.objects.filter(kind="connect").count(), 1)


def _sustituir():
    """Otro proceso intenta el primer alta con fundadores distintos de los vinculados."""
    entrada = json.loads(sys.argv[1])
    carpeta, datos = Path(entrada["carpeta"]), entrada["datos"]
    case = unittest.TestCase()
    with _base_privada(carpeta):
        from django.contrib.auth import get_user_model
        from servidor.agentes import catalogo
        from servidor.agentes.models import FounderEvent

        titular = get_user_model().objects.get(username="titular-ficticio")
        servicio = real._servicios(entrada["proyecto"], titular)
        vacio, ocupado = carpeta / "otro-directorio", carpeta / "otros-fundadores"
        ocupado.mkdir(mode=0o700)
        ajenas = real._identificar(ocupado, {}, crear=True)
        antes = FounderEvent.objects.count()
        with patch.object(real.presupuesto_real, "preparar_fondo", create=True,
                          side_effect=AssertionError("alta")) as preparar:
            for directorio in (vacio, ocupado):
                for fondo in (datos, None):
                    def conectar():
                        with real.conectado(directorio, user=titular, servicios=servicio, fondo=fondo):
                            pass

                    case.assertEqual(_rechazo(conectar), (real.Impedimento, real.DIRECTORIO_ORIGINAL))
            preparar.assert_not_called()
        case.assertFalse(any((vacio / name.lower()).exists() for name in catalogo.FOUNDERS))
        case.assertFalse(any((ocupado / name.lower()).exists() for name in catalogo.FOUNDERS - ajenas.keys()))
        case.assertEqual(real._identificar(ocupado, {}, crear=False), ajenas)
        case.assertEqual(FounderEvent.objects.count(), antes)


def _sustitucion_sin_fondo(case, carpeta):
    """La segunda conexión sin fondo no cambia la pareja y el original se puede acreditar."""
    from servidor.agentes import catalogo, fundadores
    from servidor.agentes.models import FounderEvent

    titular, _, servicio, datos = _instalacion()
    actor = str(titular.pk)
    original, vacio, ocupado = [carpeta / nombre for nombre in ("original", "vacio", "ocupado")]
    altas = []

    def preparar(project_id, *, user, identidades, ficha, now=None, models=None):
        altas.append(identidades)
        return _alta_ficticia(project_id, user=user, identidades=identidades, ficha=ficha)

    def conectar(directorio, fondo=None):
        with real.conectado(directorio, user=titular, servicios=servicio, fondo=fondo) as trabajador:
            return {name: link.agent_id for name, link in trabajador.links.items()}

    with (patch.object(real.presupuesto_real, "preparar_fondo", preparar, create=True),
          patch.object(real.nan_fundadores, "completar", side_effect=AssertionError("envío"))):
        previas = conectar(original)
        ocupado.mkdir(mode=0o700)
        ajenas = real._identificar(ocupado, {}, crear=True)
        antes = FounderEvent.objects.count()
        with patch.object(fundadores, "pair_runner", side_effect=AssertionError("vínculo")) as vincular:
            for directorio in (vacio, ocupado):
                for fondo in (None, datos):
                    with case.subTest(directorio=directorio.name, con_fondo=fondo is not None):
                        case.assertEqual(_rechazo(lambda: conectar(directorio, fondo)),
                                         (real.Impedimento, real.DIRECTORIO_ORIGINAL))
            vincular.assert_not_called()
        case.assertEqual(altas, [])
        case.assertFalse(any((vacio / name.lower()).exists() for name in catalogo.FOUNDERS))
        case.assertEqual(real._identificar(ocupado, {}, crear=False), ajenas)
        case.assertEqual(real._parejas_guardadas(actor), [previas])
        case.assertEqual(FounderEvent.objects.count(), antes)

        # El rechazo no deja antecedentes contradictorios: el original sigue siendo válido.
        case.assertEqual(conectar(original), previas)
        case.assertEqual(altas, [])
        case.assertEqual(conectar(original, datos), previas)
        case.assertEqual(len(altas), 1)
        case.assertEqual({name: altas[0][name] for name in previas}, previas)


def _antecedentes(case, carpeta):
    """Una consulta denegada, dos parejas o un registro ilegible bloquean la conexión."""
    from django.core.exceptions import PermissionDenied
    from django.db import connection
    from servidor.agentes import catalogo
    from servidor.agentes.models import FounderEvent

    titular, _, servicio, datos = _instalacion()
    uno, dos, mezcla = [carpeta / nombre for nombre in ("uno", "dos", "mezcla")]

    def rechazar(directorio, fondo):
        def conectar():
            with real.conectado(directorio, user=titular, servicios=servicio, fondo=fondo):
                pass

        return _rechazo(conectar)

    with (patch.object(real.presupuesto_real, "preparar_fondo", create=True,
                       side_effect=AssertionError("alta")) as preparar,
          patch.object(real.nan_fundadores, "completar", side_effect=AssertionError("envío"))):
        # Se inyecta el fallo de la consulta, no una evidencia favorable.
        with patch.object(real, "_presencias_guardadas", side_effect=PermissionDenied):
            for fondo in (datos, None):
                case.assertEqual(rechazar(uno, fondo), (
                    real.FondoSinAcreditar, "No se pudieron consultar las conexiones anteriores"))
        case.assertFalse(any((uno / name.lower()).exists() for name in catalogo.FOUNDERS))

        # Ni la conexión ni la anotación admiten una segunda pareja. Se escribe en la
        # tabla la que pudo dejar una versión anterior: ninguna ruta elige entre las dos.
        with real.conectado(uno, user=titular, servicios=servicio) as trabajador:
            primera = {name: link.agent_id for name, link in trabajador.links.items()}
        dos.mkdir(mode=0o700)
        segunda = real._identificar(dos, {}, crear=True)
        case.assertNotEqual(primera, segunda)
        case.assertEqual(_rechazo(lambda: real._anotar_pareja("", segunda, user=titular)),
                         (real.Impedimento, real.DIRECTORIO_ORIGINAL))
        case.assertEqual(real._parejas_guardadas(str(titular.pk)), [primera])
        with connection.cursor() as cursor:
            cursor.execute(f"INSERT INTO {real.TABLA_CONSTANCIA} (actor, identities) VALUES (%s, %s)",
                           [str(titular.pk), json.dumps(segunda, sort_keys=True)])
        mezcla.mkdir(mode=0o700)
        shutil.copytree(uno / "atlas", mezcla / "atlas")
        shutil.copytree(dos / "nara", mezcla / "nara")
        for directorio in (uno, dos, mezcla):
            for fondo in (datos, None):
                with case.subTest(directorio=directorio.name, con_fondo=fondo is not None):
                    case.assertEqual(rechazar(directorio, fondo),
                                     (real.FondoSinAcreditar, real.ANTECEDENTES_AMBIGUOS))
                    case.assertFalse((directorio / "vega").exists())

        _escribir_constancia("ilegible\n")
        case.assertEqual(rechazar(uno, datos), (real.FondoSinAcreditar, real.CONSTANCIA_INVALIDA))
        preparar.assert_not_called()
    case.assertFalse(FounderEvent.objects.filter(kind="connect").exists())


def _instalacion():
    """Titular, proyecto, servicios y ficha vigente, todos ficticios."""
    from uuid import uuid4

    from django.contrib.auth import get_user_model
    from servidor.administracion.proyectos import activate

    titular = get_user_model().objects.create(username="titular-ficticio", is_active=True, is_superuser=True)
    proyecto = activate(user=titular, question="¿Qué ficha de ensayo es esta?", attempt=uuid4())
    now = int(time())
    return (titular, proyecto, real._servicios(proyecto.pk, titular),
            ficha(period_start=now - 60, period_end=now + 3600))


def _escribir_constancia(texto):
    """Archivo contiguo de una versión anterior, con sus permisos privados."""
    path = real._ruta_constancia()
    path.touch(mode=0o600)
    path.write_text(texto, encoding="utf-8")
    return path


def _carrera_con_alta(case, carpeta):
    _carrera(case, carpeta, con_fondo=True, rival_con_fondo=False)


def _carrera_sin_alta(case, carpeta):
    _carrera(case, carpeta, con_fondo=False, rival_con_fondo=True)


def _carrera_sin_fondos(case, carpeta):
    _carrera(case, carpeta, con_fondo=False, rival_con_fondo=False)


def _carrera_con_alta_y_perdida(case, carpeta):
    _carrera(case, carpeta, con_fondo=True, rival_con_fondo=False, perder=True)


def _carrera_sin_alta_y_perdida(case, carpeta):
    _carrera(case, carpeta, con_fondo=False, rival_con_fondo=True, perder=True)


def _carrera(case, carpeta, *, con_fondo, rival_con_fondo, perder=False):
    """Otro proceso compite desde otro directorio mientras este acredita o vincula.

    Con ``perder``, el archivo contiguo existe al empezar y se elimina con el
    bloqueo ya adquirido, antes de que llegue el rival.
    """
    from servidor.agentes.models import FounderEvent

    titular, proyecto, servicio, datos = _instalacion()
    preparar_local = real._preparar_local
    rivales = []
    contiguo = _escribir_constancia("") if perder else None

    def enfrentar():
        """Lanzar al rival y comprobar que espera antes de consultar los antecedentes."""
        if rivales:
            return
        if contiguo is not None:
            contiguo.unlink()
        entrada = json.dumps(dict(carpeta=str(carpeta), proyecto=proyecto.pk,
                                  datos=datos if rival_con_fondo else None))
        rival = subprocess.Popen(
            [sys.executable, "-B", "-c", "from pruebas.test_identidades_15 import _rival; _rival()", entrada],
            cwd=RAIZ, env=dict(os.environ), stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        rivales.append(rival)
        limite = monotonic() + 60
        while not (carpeta / "esperando").exists():
            case.assertIsNone(rival.poll(), "El rival terminó sin llegar al bloqueo")
            case.assertLess(monotonic(), limite)
            sleep(0.02)
        sleep(0.5)
        case.assertIsNone(rival.poll(), "El rival no esperó")
        case.assertFalse((carpeta / "dentro").exists())

    def preparar(project_id, *, user, identidades, ficha, now=None, models=None):
        enfrentar()
        return _alta_ficticia(project_id, user=user, identidades=identidades, ficha=ficha)

    def acreditar_local(*args):
        enfrentar()
        return preparar_local(*args)

    try:
        with (patch.object(real.presupuesto_real, "preparar_fondo", preparar, create=True),
              patch.object(real, "_preparar_local", acreditar_local),
              patch.object(real.nan_fundadores, "completar", side_effect=AssertionError("envío")),
              real.conectado(carpeta / "fundadores", user=titular, servicios=servicio,
                             fondo=datos if con_fondo else None) as trabajador):
            # El rival se resuelve con este ejecutor aún conectado: el bloqueo no dura más.
            case.assertEqual(len(rivales), 1)
            _, error = rivales[0].communicate(timeout=60)
            case.assertEqual(rivales[0].returncode, 0, error[-3000:])
            case.assertTrue((carpeta / "dentro").exists())
            activos = {name: link.agent_id for name, link in trabajador.links.items()}
    finally:
        for rival in rivales:
            if rival.poll() is None:
                rival.kill()
                rival.communicate()
    case.assertEqual(FounderEvent.objects.filter(kind="connect").count(), int(con_fondo))
    if con_fondo:
        previas = real._huellas_previas(titular)
        case.assertEqual({name: previas[name] for name in activos}, activos)
        case.assertEqual(real._parejas_guardadas(str(titular.pk)), [])
    else:
        case.assertEqual(real._parejas_guardadas(str(titular.pk)), [activos])


def _rival():
    """Proceso que llega segundo. No debe crear, acreditar ni vincular a nadie."""
    entrada = json.loads(sys.argv[1])
    carpeta = Path(entrada["carpeta"])
    case = unittest.TestCase()
    with _base_privada(carpeta):
        from django.contrib.auth import get_user_model
        from servidor.agentes import catalogo, fundadores

        titular = get_user_model().objects.get(username="titular-ficticio")
        servicio = real._servicios(entrada["proyecto"], titular)
        bloquear, destino = real._constancia, carpeta / "rival"

        @contextmanager
        def observar():
            (carpeta / "esperando").touch()
            with bloquear() as anotaciones:
                (carpeta / "dentro").touch()
                yield anotaciones

        def conectar():
            with real.conectado(destino, user=titular, servicios=servicio, fondo=entrada["datos"]):
                pass

        with (patch.object(real, "_constancia", observar),
              patch.object(real.presupuesto_real, "preparar_fondo", create=True,
                           side_effect=AssertionError("alta")) as preparar,
              patch.object(fundadores, "pair_runner", side_effect=AssertionError("vínculo")) as vincular):
            case.assertEqual(_rechazo(conectar), (real.Impedimento, real.DIRECTORIO_ORIGINAL))
            preparar.assert_not_called()
            vincular.assert_not_called()
        case.assertFalse(any((destino / name.lower()).exists() for name in catalogo.FOUNDERS))


def _constancia_perdida(case, carpeta):
    """Borrar o vaciar el archivo contiguo no convierte la instalación en una nueva."""
    from servidor.agentes import catalogo
    from servidor.agentes.models import FounderEvent

    titular, _, servicio, datos = _instalacion()
    destino, otro = carpeta / "fundadores", carpeta / "otro"
    altas = []

    def preparar(project_id, *, user, identidades, ficha, now=None, models=None):
        altas.append(identidades)
        return _alta_ficticia(project_id, user=user, identidades=identidades, ficha=ficha)

    def conectar(directorio, fondo=None):
        with real.conectado(directorio, user=titular, servicios=servicio, fondo=fondo) as trabajador:
            return {name: link.agent_id for name, link in trabajador.links.items()}

    with (patch.object(real.presupuesto_real, "preparar_fondo", preparar, create=True),
          patch.object(real.nan_fundadores, "completar", side_effect=AssertionError("envío"))):
        previas = conectar(destino)
        linea = json.dumps(dict(actor=str(titular.pk), identities=previas)) + "\n"
        archivo = real._ruta_constancia()
        for nombre, perder in (("eliminado", archivo.unlink), ("vaciado", lambda: os.truncate(archivo, 0))):
            with case.subTest(archivo=nombre):
                _escribir_constancia(linea)
                perder()
                for fondo in (datos, None):
                    case.assertEqual(_rechazo(lambda: conectar(otro, fondo)),
                                     (real.Impedimento, real.DIRECTORIO_ORIGINAL))
                case.assertFalse(any((otro / name.lower()).exists() for name in catalogo.FOUNDERS))
        case.assertEqual(altas, [])
        case.assertFalse(FounderEvent.objects.filter(kind="connect").exists())
        # El directorio original sí puede acreditar el fondo, aun sin el archivo.
        archivo.unlink()
        case.assertEqual(conectar(destino, datos), previas)
        case.assertEqual(len(altas), 1)
        case.assertEqual({name: altas[0][name] for name in previas}, previas)


def _constancia_antigua(case, carpeta):
    """La pareja que solo consta en el archivo se respeta y pasa a la base al conectar."""
    from django.db import connection
    from servidor.agentes.models import FounderEvent

    titular, proyecto, servicio, datos = _instalacion()
    actor = str(titular.pk)
    uno, otro = carpeta / "uno", carpeta / "otro"

    def conectar(directorio, fondo=None):
        with real.conectado(directorio, user=titular, servicios=servicio, fondo=fondo) as trabajador:
            return {name: link.agent_id for name, link in trabajador.links.items()}

    with (patch.object(real.presupuesto_real, "preparar_fondo", create=True,
                       side_effect=AssertionError("alta")) as preparar,
          patch.object(real.nan_fundadores, "completar", side_effect=AssertionError("envío"))):
        primera = conectar(uno)
        # Reproducir el estado anterior: sin tabla y con la pareja solo en el archivo.
        with connection.cursor() as cursor:
            cursor.execute(f"DROP TABLE {real.TABLA_CONSTANCIA}")
        case.assertEqual(real._parejas_guardadas(actor), [])
        def anotar(pareja):
            return json.dumps(dict(actor=actor, project_id=proyecto.pk, identities=pareja)) + "\n"

        linea = anotar(primera)
        ajena = anotar(dict(Atlas="1" * 64, Nara="2" * 64))
        for fondo in (datos, None):
            with case.subTest(con_fondo=fondo is not None):
                archivo = _escribir_constancia(linea)
                case.assertEqual(_rechazo(lambda: conectar(otro, fondo)),
                                 (real.Impedimento, real.DIRECTORIO_ORIGINAL))
                # Una línea cortada no equivale a una ausencia.
                archivo.write_text(linea[:len(linea) // 2])
                case.assertEqual(_rechazo(lambda: conectar(uno, fondo)),
                                 (real.FondoSinAcreditar, real.CONSTANCIA_INVALIDA))
                # Tampoco se elige entre dos parejas anotadas.
                archivo.write_text(linea + ajena)
                case.assertEqual(_rechazo(lambda: conectar(uno, fondo)),
                                 (real.FondoSinAcreditar, real.ANTECEDENTES_AMBIGUOS))
                # Ni se acepta un archivo que otras cuentas puedan leer.
                archivo.write_text(linea)
                archivo.chmod(0o644)
                case.assertEqual(_rechazo(lambda: conectar(uno, fondo)),
                                 (real.FondoSinAcreditar, real.CONSTANCIA_INVALIDA))
                archivo.chmod(0o600)
        case.assertEqual(real._parejas_guardadas(actor), [])
        # Reconectar el original guarda la pareja en la base, aunque después se pierda el archivo.
        case.assertEqual(conectar(uno), primera)
        archivo.unlink()
        case.assertEqual(real._parejas_guardadas(actor), [primera])
        for fondo in (datos, None):
            case.assertEqual(_rechazo(lambda: conectar(otro, fondo)),
                             (real.Impedimento, real.DIRECTORIO_ORIGINAL))
        preparar.assert_not_called()
    case.assertFalse(FounderEvent.objects.filter(kind="connect").exists())


def _actor_invalido(case, carpeta):
    """El único antecedente bloquea si su actor está mal escrito o repite una identidad."""
    from django.db import connection
    from servidor.agentes import catalogo, fundadores, piloto_fundadores
    from servidor.agentes.models import FounderEvent

    titular, proyecto, servicio, datos = _instalacion()
    actor = str(titular.pk)
    destino, ausente =carpeta / "sustitutos", carpeta / "ausente"
    destino.mkdir(mode=0o700)
    pareja = dict(Atlas="1" * 64, Nara="2" * 64)
    repetida = dict(Atlas="1" * 64, Nara="1" * 64)
    invalida = (real.FondoSinAcreditar, real.CONSTANCIA_INVALIDA)
    ambigua = (real.FondoSinAcreditar, real.ANTECEDENTES_AMBIGUOS)
    en_disco = connection.vendor == "sqlite" and not connection.is_in_memory_db()

    def linea(cuenta, identidades=pareja):
        return json.dumps(dict(actor=cuenta, project_id=proyecto.pk, identities=identidades)) + "\n"

    def conectar(directorio, fondo):
        with real.conectado(directorio, user=titular, servicios=servicio, fondo=fondo):
            case.fail("Se admitió una pareja sustituta")

    def comprobar_terminal(directorio, motivo):
        salida = StringIO()
        with (patch.dict(os.environ), patch.object(piloto_fundadores, "_signin", return_value=titular),
              patch.object(real.sys, "stdin", SimpleNamespace(isatty=lambda: True)),
              patch("builtins.input", side_effect=AssertionError("pregunta")) as preguntar,
              redirect_stdout(salida), redirect_stderr(salida)):
            codigo = real.main(["--proyecto", proyecto.pk, "--directorio", str(directorio), "--comprobar"])
        case.assertEqual(codigo, 1)
        case.assertIn(motivo, salida.getvalue())
        preguntar.assert_not_called()

    def exigir_rechazo(esperado=invalida):
        for fondo in (datos, None):
            case.assertEqual(_rechazo(lambda: conectar(destino, fondo)), esperado)
            # Al acreditar los límites se revisan los antecedentes antes de crear la carpeta.
            case.assertEqual(_rechazo(lambda: conectar(ausente, fondo)), esperado)
            case.assertFalse(any((ausente / name.lower()).exists() for name in catalogo.FOUNDERS))
            if fondo is not None:
                case.assertFalse(ausente.exists())
            else:
                case.assertEqual(list(ausente.iterdir()), [])
                ausente.rmdir()
        with _sin_escrituras(case, destino) if en_disco else _sin_escrituras_sql(case):
            for directorio in (destino, ausente):
                case.assertEqual(_rechazo(lambda: real.comprobar(
                    directorio, user=titular, servicios=servicio)), esperado)
                comprobar_terminal(directorio, esperado[1])
        case.assertEqual(list(destino.iterdir()), [])
        case.assertFalse(ausente.exists())

    def admitir_ausente():
        """Con antecedentes válidos, un directorio que falta solo consta sin preparar."""
        with _sin_escrituras(case, destino) if en_disco else _sin_escrituras_sql(case):
            identidades, actuales = real.comprobar(ausente, user=titular, servicios=servicio)
        case.assertEqual(identidades, {})
        case.assertFalse(actuales["identidades"]["ready"])
        case.assertFalse(ausente.exists())

    otra = str(titular.pk + 1)
    case.assertEqual(real._parejas_anotadas(linea(actor), actor), [pareja])
    case.assertEqual(real._parejas_anotadas(linea(otra), actor), [])
    # Valores que ambos motores admiten en VARCHAR(64), pero no son str(pk).
    textos = ("0" + actor, "+" + actor, "", " ", " " + actor, actor + " ", "0", "-1", "١", str(2**63))
    cuentas = (titular.pk, True, None, [], {}, actor + "\0", "x" * 65, *textos)
    casos = [(repr(cuenta), linea(cuenta)) for cuenta in cuentas]
    # El último actor es ajeno. Un lector que conserve solo ese valor perdería el antecedente.
    casos.append(("actor repetido", '{"actor": ' + json.dumps(actor) + ', ' + linea(otra).removeprefix("{")))
    casos.append(("perfil repetido", linea(otra).replace('"Atlas":', '"Atlas": "otra", "Atlas":', 1)))
    casos.extend((f"identidad repetida de {cuenta}", linea(cuenta, repetida)) for cuenta in (actor, otra))
    with (patch.object(real, "_identificar", side_effect=AssertionError("perfiles")) as identificar,
          patch.object(real.presupuesto_real, "preparar_fondo", side_effect=AssertionError("alta")) as alta,
          patch.object(fundadores, "pair_runner", side_effect=AssertionError("vínculo")) as vincular,
          patch.object(fundadores, "record_connections", side_effect=AssertionError("presencia")) as registrar,
          patch.object(real.nan_fundadores, "completar", side_effect=AssertionError("envío")) as enviar):
        admitir_ausente()
        # La presencia del libro no pasa por la validación de la constancia.
        presencia = [{name: dict(agent_id=uid) for name, uid in repetida.items()}]
        with (case.subTest(presencia="identidad repetida"),
              patch.object(real, "_presencias_guardadas", return_value=presencia)):
            exigir_rechazo(ambigua)
        if en_disco:
            for descripcion, texto in casos:
                with case.subTest(archivo=descripcion):
                    archivo = _escribir_constancia(texto)
                    antes = _huella(archivo)
                    exigir_rechazo()
                    case.assertEqual(_huella(archivo), antes)
                    archivo.unlink()

        # Partir de una sola fila, sin archivo histórico ni presencia en el libro.
        case.assertEqual(real._parejas_guardadas(actor), [])
        with real._constancia() as anotaciones:
            case.assertEqual(anotaciones, "")
            real._anotar_pareja(anotaciones, pareja, user=titular)
        case.assertEqual(real._parejas_guardadas(actor), [pareja])
        case.assertEqual(real._parejas_guardadas(otra), [])
        admitir_ausente()
        for cuenta in textos:
            with case.subTest(tabla=cuenta):
                with connection.cursor() as cursor:
                    cursor.execute(f"UPDATE {real.TABLA_CONSTANCIA} SET actor = %s", [cuenta])
                    case.assertEqual(cursor.rowcount, 1)
                case.assertEqual(_rechazo(lambda: real._parejas_guardadas(actor)), invalida)
                exigir_rechazo()
                with connection.cursor() as cursor:
                    cursor.execute(f"SELECT actor, identities FROM {real.TABLA_CONSTANCIA}")
                    case.assertEqual([(uid, json.loads(texto)) for uid, texto in cursor], [(cuenta, pareja)])

        # Una sola huella para ambos perfiles tampoco es una pareja, aunque el actor sea válido.
        for cuenta in (actor, otra):
            with case.subTest(tabla="identidad repetida", cuenta=cuenta):
                with connection.cursor() as cursor:
                    cursor.execute(f"UPDATE {real.TABLA_CONSTANCIA} SET actor = %s, identities = %s",
                                   [cuenta, json.dumps(repetida, sort_keys=True)])
                    case.assertEqual(cursor.rowcount, 1)
                case.assertEqual(_rechazo(lambda: real._parejas_guardadas(actor)), invalida)
                exigir_rechazo()
                with connection.cursor() as cursor:
                    cursor.execute(f"SELECT actor, identities FROM {real.TABLA_CONSTANCIA}")
                    case.assertEqual([(uid, json.loads(texto)) for uid, texto in cursor], [(cuenta, repetida)])

        for operacion in (identificar, alta, vincular, registrar, enviar):
            operacion.assert_not_called()
    case.assertFalse(FounderEvent.objects.exists())


def _leyendo(kind, data):
    """Alterar al leer el contenido de los asientos de una clase. La base no cambia."""
    from servidor.agentes.models import FounderEvent

    leer = FounderEvent.from_db

    def alterar(cls, *args, **kwargs):
        evento = leer(*args, **kwargs)
        if evento.kind == kind:
            evento.data = data
        return evento

    return patch.object(FounderEvent, "from_db", classmethod(alterar))


def _terminal(titular, proyecto, directorio, *opciones, respuestas=()):
    """Entrada completa de la terminal. Se sustituyen la contraseña y la espera final."""
    from servidor.agentes import piloto_fundadores

    salida = StringIO()
    with (patch.dict(os.environ), patch.object(piloto_fundadores, "_signin", return_value=titular),
          patch.object(real.sys, "stdin", SimpleNamespace(isatty=lambda: True)),
          patch.object(real, "atender"),
          patch("builtins.input", side_effect=respuestas) as entrada,
          redirect_stdout(salida), redirect_stderr(salida)):
        codigo = real.main(["--proyecto", proyecto.pk, "--directorio", str(directorio), *opciones])
    return codigo, entrada.call_count, salida.getvalue()


def _terminal_cancelada(case, carpeta):
    """Una instalación histórica sin constancia no se sustituye al errar el directorio."""
    from django.db import connection
    from servidor.agentes import catalogo, fundadores
    from servidor.agentes.models import FounderEvent

    titular, proyecto, _, _ = _instalacion()
    actor = str(titular.pk)
    original, vacio, parcial, ausente = [
        carpeta / nombre for nombre in ("original", "vacio", "parcial", "ausente")]
    for directorio in (original, vacio, parcial):
        directorio.mkdir(mode=0o700)
    # Los perfiles existen, pero ni la base ni el archivo contiguo los mencionan.
    previas = real._identificar(original, {}, crear=True)
    shutil.copytree(original / "atlas", parcial / "atlas")

    def intactos():
        case.assertEqual(list(vacio.iterdir()), [])
        case.assertEqual([path.name for path in parcial.iterdir()], ["atlas"])
        case.assertFalse(ausente.exists())

    with (patch.object(real.presupuesto_real, "preparar_fondo", side_effect=AssertionError("alta")) as alta,
          patch.object(real.nan_fundadores, "completar", side_effect=AssertionError("envío"))):
        with patch.object(fundadores, "pair_runner", side_effect=AssertionError("vínculo")) as vincular:
            for directorio in (vacio, parcial, ausente):
                for respuestas in (("CONECTAR", ""), ("CONECTAR", "CONECTAR"),
                                   ("CONECTAR CON FONDO", *RESPUESTAS, "")):
                    with case.subTest(directorio=directorio.name, respuestas=respuestas):
                        with _sin_escrituras_sql(case):
                            codigo, preguntas, salida = _terminal(
                                titular, proyecto, directorio, respuestas=respuestas)
                        case.assertEqual((codigo, preguntas), (1, len(respuestas)), salida)
                        case.assertIn("Conexión cancelada. " + real.DIRECTORIO_ORIGINAL, salida)
                        intactos()
            vincular.assert_not_called()
        with connection.cursor() as cursor:
            case.assertFalse(real._existe_constancia(cursor))
        case.assertEqual(FounderEvent.objects.count(), 0)

        # El original sigue siendo válido, sin otra pregunta, y queda anotado.
        codigo, preguntas, salida = _terminal(titular, proyecto, original, respuestas=("CONECTAR",))
        case.assertEqual((codigo, preguntas), (0, 1), salida)
        case.assertEqual(real._parejas_guardadas(actor), [previas])
        # Con ese antecedente ya no se ofrece crear otra pareja.
        codigo, preguntas, salida = _terminal(titular, proyecto, vacio, respuestas=("CONECTAR",))
        case.assertEqual((codigo, preguntas), (1, 1), salida)
        case.assertIn(real.DIRECTORIO_ORIGINAL, salida)
        case.assertFalse(any((vacio / name.lower()).exists() for name in catalogo.FOUNDERS))
        case.assertEqual(real._parejas_guardadas(actor), [previas])
        alta.assert_not_called()


def _terminal_confirmada(case, carpeta):
    """Con la orden expresa, la primera conexión sin fondo crea y anota la pareja."""
    from servidor.agentes.models import FounderEvent

    titular, proyecto, _, _ = _instalacion()
    destino = carpeta / "fundadores"
    with (patch.object(real.presupuesto_real, "preparar_fondo", side_effect=AssertionError("alta")) as alta,
          patch.object(real.nan_fundadores, "completar", side_effect=AssertionError("envío"))):
        codigo, preguntas, salida = _terminal(
            titular, proyecto, destino, respuestas=("CONECTAR", "IDENTIDADES NUEVAS"))
        case.assertEqual((codigo, preguntas), (0, 2), salida)
        creadas = real._identificar(destino, {}, crear=False)
        case.assertEqual(creadas.keys(), real.perfiles().keys())
        case.assertEqual(real._parejas_guardadas(str(titular.pk)), [creadas])
        alta.assert_not_called()
    case.assertFalse(FounderEvent.objects.filter(kind="connect").exists())


def _terminal_un_perfil(case, carpeta):
    """Autorizar el único perfil que falta crea a Nara y conserva a Atlas."""
    titular, proyecto, _, _ = _instalacion()
    destino = carpeta / "fundadores"
    destino.mkdir(mode=0o700)
    atlas = real._identificar(destino, {}, crear=True, nombres=("Atlas",))
    with (patch.object(real.presupuesto_real, "preparar_fondo", side_effect=AssertionError("alta")) as alta,
          patch.object(real.nan_fundadores, "completar", side_effect=AssertionError("envío"))):
        codigo, preguntas, salida = _terminal(
            titular, proyecto, destino, respuestas=("CONECTAR", "IDENTIDADES NUEVAS"))
        alta.assert_not_called()
    case.assertEqual((codigo, preguntas), (0, 2), salida)
    case.assertIn("Faltan perfiles en este directorio · Nara.", salida)
    pareja = real._identificar(destino, {}, crear=False)
    case.assertEqual(pareja.keys(), real.perfiles().keys())
    case.assertEqual(pareja["Atlas"], atlas["Atlas"])
    case.assertEqual(real._parejas_guardadas(str(titular.pk)), [pareja])


def _perfiles_cambiados(case, carpeta):
    """Un cambio entre la confirmación y el bloqueo no crea ni registra identidades."""
    from django.db import connection
    from kit import planificar
    from servidor.agentes import catalogo, fundadores
    from servidor.agentes.models import FounderEvent

    distribuir_kit = planificar.distribution
    titular, proyecto, servicio, datos = _instalacion()
    original, ajeno = carpeta / "original", carpeta / "ajeno"
    for directorio in (original, ajeno):
        directorio.mkdir(mode=0o700)
    # Instalación histórica: los perfiles existen, pero no consta ningún antecedente.
    ids = real._identificar(original, {}, crear=True, nombres=sorted(catalogo.FOUNDERS))
    # Identidades válidas y distintas, para sustituir contenidos.
    ajenas = real._identificar(ajeno, {}, crear=True)
    case.assertTrue(set(ids.values()).isdisjoint(ajenas.values()))
    activos = {name: ids[name] for name in real.perfiles()}
    huellas = {name.lower(): uid for name, uid in ids.items()}
    confirmar, revalidar = real._confirmar_identidades, real._revalidar_perfiles
    ordenes = (("CONECTAR",), ("CONECTAR CON FONDO", *RESPUESTAS))
    nuevas = ("IDENTIDADES NUEVAS",)

    def retirar(*partes):
        return lambda directorio: shutil.rmtree(directorio.joinpath(*partes))

    def vaciar(directorio):
        for name in real.perfiles():
            kit = directorio / name.lower() / "kit"
            shutil.rmtree(kit)
            kit.mkdir(mode=0o700)

    def reemplazar(directorio):
        # El original se conserva aparte: la copia no puede reutilizar su inodo.
        apartado = directorio.with_name(directorio.name + "-nara")
        (directorio / "nara").rename(apartado)
        shutil.copytree(apartado, directorio / "nara")

    def recuperar(directorio):
        shutil.copytree(original / "nara", directorio / "nara")

    def conservar(directorio):
        pass

    def en_el_mismo_kit(nombre, alterar):
        """Cambiar el contenido sin sustituir la carpeta ni dejarla vacía."""
        def cambiar(directorio):
            kit = directorio / nombre / "kit"
            antes = kit.stat()
            alterar(nombre, kit)
            case.assertTrue(os.path.samestat(kit.stat(), antes))
            case.assertTrue(any(kit.iterdir()))

        return cambiar

    def retirar_contenido(kit):
        for entrada in list(kit.iterdir()):
            if entrada.is_dir() and not entrada.is_symlink():
                shutil.rmtree(entrada)
            else:
                entrada.unlink()

    def suplantar(nombre, kit):
        retirar_contenido(kit)
        shutil.copytree(ajeno / nombre / "kit", kit, dirs_exist_ok=True)

    def quitar_seleccion(nombre, kit):
        (kit / ".perfiles.json").unlink()

    def contradecir_seleccion(nombre, kit):
        # La huella es de otra identidad y la clave sigue siendo la original.
        shutil.copy2(ajeno / nombre / "kit" / ".perfiles.json", kit / ".perfiles.json")

    def dejar_un_resto(nombre, kit):
        retirar_contenido(kit)
        (kit / "resto").write_text("ficticio", encoding="utf-8")

    cambiados, indeterminado = real.PERFILES_CAMBIADOS, real.PERFIL_INDETERMINADO
    defectos = (("sin selección", quitar_seleccion), ("selección contradictoria", contradecir_seleccion),
                ("solo un resto", dejar_un_resto))
    # Estado inicial, respuesta adicional, cambio posterior a la decisión y motivo.
    casos = [
        ("sin Atlas", conservar, (), retirar("atlas"), cambiados),
        ("sin Nara", conservar, (), retirar("nara"), cambiados),
        ("sin el kit de Nara", conservar, (), retirar("nara", "kit"), cambiados),
        ("kits vacíos", conservar, (), vaciar, cambiados),
        ("Nara reemplazada", conservar, (), reemplazar, cambiados),
        ("sin Vega", conservar, (), retirar("vega"), cambiados),
        # Autorizar a una Nara nueva no autoriza a sustituir a Atlas.
        ("confirmada Nara y sin Atlas", retirar("nara"), nuevas, retirar("atlas"), cambiados),
        ("confirmada Nara y recuperada", retirar("nara"), nuevas, recuperar, cambiados),
        ("Nara suplantada en su kit", conservar, (), en_el_mismo_kit("nara", suplantar), cambiados),
        ("confirmada Nara y Atlas suplantado", retirar("nara"), nuevas,
         en_el_mismo_kit("atlas", suplantar), cambiados),
    ]
    casos.extend(("Nara " + nombre, conservar, (), en_el_mismo_kit("nara", alterar), indeterminado)
                 for nombre, alterar in defectos)

    def rechazar(directorio, respuestas, confirmacion, motivo):
        """La terminal completa termina sin escribir en la base ni en los perfiles."""
        antes = []

        def observar(*args):
            decision = confirmacion(*args)
            antes.append(_huella(directorio))
            return decision

        with patch.object(real, "_confirmar_identidades", observar), _sin_escrituras_sql(case):
            codigo, preguntas, salida = _terminal(titular, proyecto, directorio, respuestas=respuestas)
        case.assertEqual((codigo, preguntas), (1, len(respuestas)), salida)
        case.assertIn(motivo, salida)
        case.assertEqual([_huella(directorio)], antes)
        with connection.cursor() as cursor:
            case.assertFalse(real._existe_constancia(cursor))
        case.assertEqual(FounderEvent.objects.count(), 0)

    with patch.object(real.nan_fundadores, "completar", side_effect=AssertionError("envío")):
        with (patch.object(real.presupuesto_real, "preparar_fondo", side_effect=AssertionError("alta")) as alta,
              patch.object(fundadores, "pair_runner", side_effect=AssertionError("vínculo")) as vincular,
              patch.object(fundadores, "record_connections", side_effect=AssertionError("presencia")) as registrar):
            for orden in ordenes:
                for n, (descripcion, preparar, respuestas, cambiar, motivo) in enumerate(casos):
                    with case.subTest(orden=orden[0], cambio=descripcion):
                        directorio = carpeta / f"cambio-{len(orden)}-{n}"
                        shutil.copytree(original, directorio)
                        preparar(directorio)

                        def confirmar_y_cambiar(*args):
                            decision = confirmar(*args)
                            cambiar(directorio)
                            return decision

                        rechazar(directorio, orden + respuestas, confirmar_y_cambiar, motivo)

                with case.subTest(orden=orden[0], cambio="antecedente perdido"):
                    # Se omitió la pregunta por una pareja que después ya no consta.
                    directorio = carpeta / f"antecedente-{len(orden)}"
                    directorio.mkdir(mode=0o700)

                    def confirmar_con_antecedente(*args):
                        with patch.object(real, "_pareja_anterior", return_value=activos):
                            return confirmar(*args)

                    rechazar(directorio, orden, confirmar_con_antecedente, real.DIRECTORIO_ORIGINAL)

                with case.subTest(orden=orden[0], cambio="kits vacíos desde el principio"):
                    # Una carpeta kit sin contenido no exime de la pregunta.
                    directorio = carpeta / f"vacios-{len(orden)}"
                    shutil.copytree(original, directorio)
                    vaciar(directorio)
                    codigo, preguntas, salida = _terminal(
                        titular, proyecto, directorio, respuestas=(*orden, ""))
                    case.assertEqual((codigo, preguntas), (1, len(orden) + 1), salida)
                    case.assertIn("Conexión cancelada", salida)
                    for name in real.perfiles():
                        case.assertEqual(list((directorio / name.lower() / "kit").iterdir()), [])

            # Cambios posteriores a la última revisión, con la decisión ya contrastada.
            suplantar_nara = en_el_mismo_kit("nara", suplantar)
            tardios = (("Nara suplantada", conservar, (), suplantar_nara),
                       ("confirmada Nara y recuperada", retirar("nara"), nuevas, recuperar))
            for orden in ordenes:
                for n, (descripcion, preparar, respuestas, cambiar) in enumerate(tardios):
                    with case.subTest(orden=orden[0], tras_la_revision=descripcion):
                        directorio = carpeta / f"revisado-{len(orden)}-{n}"
                        shutil.copytree(original, directorio)
                        preparar(directorio)
                        vueltas, antes = [], []

                        def revisar_y_cambiar(*args):
                            acreditadas = revalidar(*args)
                            vueltas.append(acreditadas)
                            if len(vueltas) == 2:
                                cambiar(directorio)
                                antes.append(_huella(directorio))
                            return acreditadas

                        with (patch.object(real, "_revalidar_perfiles", revisar_y_cambiar),
                              _sin_escrituras_sql(case)):
                            codigo, preguntas, salida = _terminal(
                                titular, proyecto, directorio, respuestas=orden + respuestas)
                        case.assertEqual((codigo, preguntas), (1, len(orden + respuestas)), salida)
                        case.assertIn(cambiados, salida)
                        case.assertEqual(len(vueltas), 2)
                        case.assertEqual([_huella(directorio)], antes)

                # El propio kit debe exigir la huella al abrir a Nara.
                for por_terminal in (True, False):
                    with case.subTest(orden=orden[0], al_abrir=True, por_terminal=por_terminal):
                        directorio = carpeta / f"apertura-{len(orden)}-{int(por_terminal)}"
                        shutil.copytree(original, directorio)
                        exigidas = {}

                        def distribuir(path):
                            client = distribuir_kit(path)

                            def abrir(kit, nombre, *, expected_agent_id):
                                exigidas[nombre] = expected_agent_id
                                if nombre == "nara":
                                    suplantar_nara(directorio)
                                return client.open_profile(kit, nombre, expected_agent_id=expected_agent_id)

                            return SimpleNamespace(open_profile=abrir)

                        def conectar_directo():
                            with real.conectado(directorio, user=titular, servicios=servicio,
                                                fondo=datos if len(orden) > 1 else None):
                                pass

                        with (patch.object(planificar, "distribution", distribuir),
                              _sin_escrituras_sql(case)):
                            if por_terminal:
                                codigo, preguntas, salida = _terminal(
                                    titular, proyecto, directorio, respuestas=orden)
                                case.assertEqual((codigo, preguntas), (1, len(orden)), salida)
                            else:
                                _rechazo(conectar_directo)
                        case.assertEqual(exigidas["nara"], ids["Nara"])
                        case.assertEqual(exigidas, {nombre: huellas[nombre] for nombre in exigidas})

                # Atlas ya se abrió correctamente. Cambiarlo mientras se abre Nara
                # deja obsoleta su marca aunque todas las aperturas tengan éxito.
                for mismo_kit in (True, False):
                    with case.subTest(orden=orden[0], atlas_ya_abierto=True, mismo_kit=mismo_kit):
                        directorio = carpeta / f"abierto-{len(orden)}-{int(mismo_kit)}"
                        shutil.copytree(original, directorio)
                        abiertas = {}

                        def distribuir_con_cambio(path):
                            client = distribuir_kit(path)

                            def abrir(kit, nombre, *, expected_agent_id):
                                if nombre == "nara":
                                    case.assertEqual(abiertas["atlas"], ids["Atlas"])
                                    if mismo_kit:
                                        en_el_mismo_kit("atlas", suplantar)(directorio)
                                    else:
                                        # Una copia conserva la huella, pero cambia el inodo.
                                        atlas = directorio / "atlas"
                                        atlas.rename(directorio / "apartado")
                                        shutil.copytree(original / "atlas", atlas)
                                local = client.open_profile(kit, nombre, expected_agent_id=expected_agent_id)
                                abiertas[nombre] = local.agent_id
                                return local

                            return SimpleNamespace(open_profile=abrir)

                        fondo = datos if len(orden) > 1 else None
                        with (patch.object(planificar, "distribution", distribuir_con_cambio),
                              patch.object(real, "_anotar_pareja", wraps=real._anotar_pareja) as anotar,
                              patch.object(real, "_emparejar", wraps=real._emparejar) as emparejar,
                              patch.object(real, "_preparar_local", wraps=real._preparar_local) as preparar,
                              _sin_escrituras_sql(case)):
                            with case.assertRaises(real.Impedimento) as error:
                                with real.conectado(directorio, user=titular, servicios=servicio, fondo=fondo):
                                    case.fail("Se aceptó un perfil ya sustituido")
                            case.assertEqual(str(error.exception), cambiados)
                            for operacion in (alta, anotar, preparar, emparejar, vincular, registrar):
                                operacion.assert_not_called()
                        esperados = catalogo.FOUNDERS if fondo else real.perfiles()
                        case.assertEqual(abiertas, {name.lower(): ids[name] for name in esperados})
                        actual = real._kit_preparado(directorio, "Atlas")
                        case.assertEqual(actual[2], (ajenas if mismo_kit else ids)["Atlas"])
                with connection.cursor() as cursor:
                    case.assertFalse(real._existe_constancia(cursor))
                case.assertEqual(FounderEvent.objects.count(), 0)
                # _rechazo admite cualquier excepción: descartar que proceda de estos dobles.
                for operacion in (alta, vincular, registrar):
                    operacion.assert_not_called()

            # Un Atlas indeterminado desde el principio tampoco permite crear a la Nara que falta.
            for n, (descripcion, alterar) in enumerate(defectos):
                directorio = carpeta / f"indeterminado-{n}"
                shutil.copytree(original, directorio)
                retirar("nara")(directorio)
                en_el_mismo_kit("atlas", alterar)(directorio)
                antes = _huella(directorio)

                def conectar(fondo):
                    with real.conectado(directorio, user=titular, servicios=servicio, fondo=fondo):
                        case.fail("No debe conectar")

                with case.subTest(desde_el_principio=descripcion), _sin_escrituras_sql(case):
                    for orden in ordenes:
                        # La terminal no llega a ofrecer identidades nuevas.
                        codigo, preguntas, salida = _terminal(titular, proyecto, directorio, respuestas=orden)
                        case.assertEqual((codigo, preguntas), (1, len(orden)), salida)
                        case.assertIn(indeterminado, salida)
                    codigo, preguntas, salida = _terminal(titular, proyecto, directorio, "--comprobar")
                    case.assertEqual((codigo, preguntas), (1, 0), salida)
                    case.assertIn(indeterminado, salida)
                    for fondo in (datos, None):
                        case.assertEqual(_rechazo(lambda: conectar(fondo)), (real.Impedimento, indeterminado))
                    case.assertEqual(_huella(directorio), antes)
            case.assertEqual(FounderEvent.objects.count(), 0)
            for operacion in (alta, vincular, registrar):
                operacion.assert_not_called()

        # Control: sin cambios, el original conecta sin otra pregunta y conserva la pareja.
        revisiones = []

        def observar_bloqueo(directorio, confirmacion):
            with case.assertRaises(real.Impedimento), real._exclusivo(directorio):
                case.fail("La revisión debe ocurrir con el directorio bloqueado")
            revisiones.append(confirmacion["nuevas"])
            return revalidar(directorio, confirmacion)

        with patch.object(real, "_revalidar_perfiles", observar_bloqueo):
            codigo, preguntas, salida = _terminal(titular, proyecto, original, respuestas=("CONECTAR",))
        case.assertEqual((codigo, preguntas), (0, 1), salida)
        # Antes de consultar los antecedentes y justo antes de preparar perfiles.
        case.assertEqual(revisiones, [False, False])
        case.assertEqual(real._parejas_guardadas(str(titular.pk)), [activos])


def _proteccion_conjunta(case, carpeta):
    """Observar las lecturas reales del kit durante cada escritura y al volver a abrir."""
    from kit.nucleo import instalar
    from servidor.agentes import catalogo

    titular, _, servicio, datos = _instalacion()
    destino = carpeta / "fundadores"
    lectura, anotar, emparejar = instalar.active_profile, real._anotar_pareja, real._emparejar
    protegidas, pasos = [], []

    @contextmanager
    def observar(*args, **kwargs):
        with lectura(*args, **kwargs) as perfil:
            protegidas.append(args)
            try:
                yield perfil
            finally:
                protegidas.pop()

    def exigir(identidades, nombres):
        case.assertEqual(identidades.keys(), set(nombres))
        case.assertCountEqual(protegidas, [(destino / name.lower() / "kit", uid)
                                           for name, uid in identidades.items()])

    def constancia(anotaciones, identidades, *, user):
        exigir(identidades, real.perfiles())
        anotar(anotaciones, identidades, user=user)
        exigir(identidades, real.perfiles())
        pasos.append("constancia")

    def alta(project_id, *, user, identidades, ficha, models=None):
        exigir(identidades, catalogo.FOUNDERS)
        cambio = _alta_ficticia(project_id, user=user, identidades=identidades, ficha=ficha)
        exigir(identidades, catalogo.FOUNDERS)
        pasos.append("alta")
        return cambio

    def vincular(*args):
        case.assertEqual(protegidas, [])
        pasos.append("vínculo")
        return emparejar(*args)

    with (patch.object(instalar, "active_profile", observar),
          patch.object(real, "_anotar_pareja", constancia),
          patch.object(real.presupuesto_real, "preparar_fondo", alta),
          patch.object(real, "_emparejar", vincular),
          patch.object(real.nan_fundadores, "completar", side_effect=AssertionError("envío"))):
        for fondo in (None, datos):
            with real.conectado(destino, user=titular, servicios=servicio, fondo=fondo) as trabajador:
                case.assertEqual(protegidas, [])
                case.assertEqual(trabajador.local, fondo is None)
    case.assertEqual(pasos, ["constancia", "alta", "vínculo"])


def _acceso_antes_de_anotar(case, carpeta):
    """La cuenta sigue siendo titular, pero la sesión inicial dejó de valer."""
    from django.contrib.auth import get_user_model
    from django.db import connection
    from servidor.agentes.models import FounderEvent

    titular, proyecto, servicio, _ = _instalacion()
    destino = carpeta / "fundadores"
    abrir = real._abrir_perfil
    abiertas = {}

    def abrir_y_cambiar(directory, name, marca):
        original = abrir(directory, name, marca)
        abiertas[name] = original[2]
        if abiertas.keys() == real.perfiles().keys():
            # Otro acceso invalida la sesión sin tocar la cuenta en memoria.
            filas = get_user_model().objects.filter(pk=titular.pk).update(password="!sesion-invalidada")
            case.assertEqual(filas, 1)
        return original

    with (patch.object(real, "_abrir_perfil", abrir_y_cambiar),
          patch.object(real, "_anotar_pareja", wraps=real._anotar_pareja) as anotar,
          patch.object(real.nan_fundadores, "completar", side_effect=AssertionError("envío"))):
        with case.assertRaises(PermissionError), real.conectado(destino, user=titular, servicios=servicio):
            case.fail("La sesión anterior no puede confirmar la pareja")
        anotar.assert_not_called()
    case.assertEqual(abiertas.keys(), real.perfiles().keys())
    case.assertEqual(real._identificar(destino, {}, crear=False), abiertas)
    with connection.cursor() as cursor:
        case.assertFalse(real._existe_constancia(cursor))

    # Una sesión nueva supera la comprobación previa. Invalidarla justo antes
    # de tomar la fila exige que la propia transacción vuelva a contrastarla.
    titular.refresh_from_db()
    servicio = real._servicios(proyecto.pk, titular)
    guardar = real._anotar_pareja

    def cambiar_y_anotar(anotaciones, identidades, *, user):
        filas = get_user_model().objects.filter(pk=user.pk).update(password="!otro-cambio-ficticio")
        case.assertEqual(filas, 1)
        guardar(anotaciones, identidades, user=user)

    with (patch.object(real, "_anotar_pareja", side_effect=cambiar_y_anotar) as anotar,
          patch.object(real.nan_fundadores, "completar", side_effect=AssertionError("envío"))):
        with case.assertRaises(PermissionError), real.conectado(destino, user=titular, servicios=servicio):
            case.fail("El cambio de acceso durante la espera debe impedir la escritura")
        anotar.assert_called_once()
    # Una tabla creada y vacía también devolvería una lista de parejas vacía.
    with connection.cursor() as cursor:
        case.assertFalse(real._existe_constancia(cursor))
    case.assertEqual(real._parejas_guardadas(str(titular.pk)), [])
    case.assertEqual(FounderEvent.objects.count(), 0)


def _sin_reversion_del_esquema(case, carpeta):
    """Simular solo la falta de esa garantía en SQLite, sin acreditar otro motor."""
    from django.db import connection

    titular, _, servicio, _ = _instalacion()
    destino = carpeta / "fundadores"

    def conectar():
        with real.conectado(destino, user=titular, servicios=servicio) as trabajador:
            return {name: link.agent_id for name, link in trabajador.links.items()}

    with patch.object(connection.features, "can_rollback_ddl", False):
        with case.assertRaisesRegex(real.Impedimento, "tabla de constancias previa"):
            conectar()
        with connection.cursor() as cursor:
            case.assertFalse(real._existe_constancia(cursor))

    pareja = conectar()
    with patch.object(connection.features, "can_rollback_ddl", False):
        case.assertEqual(conectar(), pareja)
    case.assertEqual(real._parejas_guardadas(str(titular.pk)), [pareja])


def _sustitucion_durante_preparacion(case, carpeta):
    """Una copia de Atlas conserva la huella, pero queda fuera del bloqueo original."""
    from kit.nucleo import instalar
    from servidor.agentes import fundadores
    from servidor.agentes.models import FounderEvent

    titular, _, servicio, _ = _instalacion()
    destino = carpeta / "fundadores"
    destino.mkdir(mode=0o700)
    pareja = real._identificar(destino, {}, crear=True)
    atlas = destino / "atlas" / "kit"
    apartado = carpeta / "kit-original"
    lectura, anotar, enlazar = instalar.active_profile, real._anotar_pareja, real._EnlaceLocal
    lecturas = {}

    @contextmanager
    def observar(*args, **kwargs):
        with lectura(*args, **kwargs) as perfil:
            token = object()
            lecturas[token] = args
            try:
                yield perfil
            finally:
                del lecturas[token]

    def sustituir():
        atlas.rename(apartado)
        shutil.copytree(apartado, atlas)
        case.assertNotEqual(atlas.stat().st_ino, apartado.stat().st_ino)
        case.assertEqual(real._kit_preparado(destino, "Atlas")[2], pareja["Atlas"])

    def restaurar():
        atlas.rename(carpeta / momento)
        apartado.rename(atlas)

    def confirmar(*args, **kwargs):
        anotar(*args, **kwargs)
        case.assertCountEqual(lecturas.values(), [(destino / n.lower() / "kit", uid)
                                                   for n, uid in pareja.items()])
        originales.update(lecturas)
        if momento == "temporal":
            sustituir()

    def preparar(directory, name, marca):
        case.assertEqual(lecturas, originales)
        enlace = enlazar(directory, name, marca)
        enlaces.append(enlace)
        if name == "Nara":
            if momento == "temporal":
                # Atlas se leyó en la copia. Al final las dos rutas vuelven a coincidir.
                restaurar()
            else:
                # Los enlaces conservan las marcas correctas, pero ya cambió la ruta de Atlas.
                sustituir()
        return enlace

    with (patch.object(instalar, "active_profile", observar),
          patch.object(fundadores, "pair_runner", side_effect=AssertionError("vínculo")),
          patch.object(fundadores, "record_connections", side_effect=AssertionError("presencia")),
          patch.object(real.nan_fundadores, "completar", side_effect=AssertionError("envío"))):
        for momento in ("temporal", "ultimo-enlace"):
            originales, enlaces = {}, []
            with (case.subTest(momento=momento),
                  patch.object(real, "_anotar_pareja", confirmar),
                  patch.object(real, "_EnlaceLocal", preparar)):
                with case.assertRaises(real.Impedimento) as error:
                    with real.conectado(destino, user=titular, servicios=servicio):
                        case.fail("Se entregó un trabajador con un kit sustituido")
                case.assertEqual(str(error.exception), real.PERFILES_CAMBIADOS)
                case.assertEqual([link.name for link in enlaces], ["Atlas", "Nara"])
                case.assertTrue(all(link.cerrado for link in enlaces))
                case.assertEqual(lecturas, {})
                case.assertEqual(real._parejas_guardadas(str(titular.pk)), [pareja])
                if apartado.exists():
                    restaurar()
        with real.conectado(destino, user=titular, servicios=servicio) as trabajador:
            case.assertTrue(trabajador.local)
            case.assertEqual(lecturas, {})
            case.assertEqual({n: link.agent_id for n, link in trabajador.links.items()}, pareja)
        case.assertEqual(FounderEvent.objects.count(), 0)


def _aparicion_al_crear(case, carpeta):
    """Una Nara que aparece mientras se crea la suya se conserva y detiene la conexión."""
    from django.db import connection
    from kit import planificar
    from servidor.agentes import fundadores
    from servidor.agentes.models import FounderEvent

    distribuir_kit = planificar.distribution
    titular, _, servicio, datos = _instalacion()
    ajeno = carpeta / "ajeno"
    ajeno.mkdir(mode=0o700)
    ajenas = real._identificar(ajeno, {}, crear=True)

    def completa(kit):
        shutil.copytree(ajeno / "nara" / "kit", kit, dirs_exist_ok=True)

    def vacia(kit):
        kit.mkdir(mode=0o700)

    def resto(kit):
        kit.mkdir(mode=0o700, exist_ok=True)
        (kit / "resto").write_text("ficticio", encoding="utf-8")

    def observar(aperturas, al_crear=None):
        """Apertura real del kit. ``al_crear`` actúa tras generar a Nara, antes de publicarla."""
        def distribuir(path):
            client = distribuir_kit(path)

            def abrir(kit, nombre, *, expected_agent_id):
                local = client.open_profile(kit, nombre, expected_agent_id=expected_agent_id)
                aperturas.append((nombre, kit, expected_agent_id, local.agent_id))
                if al_crear is not None and nombre == "nara" and expected_agent_id is None:
                    al_crear()
                return local

            return SimpleNamespace(open_profile=abrir)

        return patch.object(planificar, "distribution", distribuir)

    def conectar(directorio, fondo):
        with real.conectado(directorio, user=titular, servicios=servicio, fondo=fondo):
            case.fail("No debe conectar")

    # Si el kit vacío ya existía, solo un contenido posterior es una aparición.
    casos = (("completa", False, completa), ("vacía", False, vacia), ("resto", False, resto),
             ("completa en un kit vacío", True, completa), ("resto en un kit vacío", True, resto))
    with patch.object(real.nan_fundadores, "completar", side_effect=AssertionError("envío")):
        with (patch.object(real.presupuesto_real, "preparar_fondo", side_effect=AssertionError("alta")) as alta,
              patch.object(real, "_anotar_pareja", side_effect=AssertionError("constancia")) as anotar,
              patch.object(real, "_preparar_local", side_effect=AssertionError("local")) as preparar,
              patch.object(fundadores, "pair_runner", side_effect=AssertionError("vínculo")) as vincular):
            for fondo in (datos, None):
                for n, (descripcion, existia, aparecer) in enumerate(casos):
                    with case.subTest(aparicion=descripcion, con_fondo=fondo is not None):
                        directorio = carpeta / f"aparicion-{int(fondo is not None)}-{n}"
                        directorio.mkdir(mode=0o700)
                        kit = directorio / "nara" / "kit"
                        if existia:
                            kit.parent.mkdir(mode=0o700)
                            kit.mkdir(mode=0o700)
                        aperturas, antes = [], []

                        def al_crear():
                            aparecer(kit)
                            antes.append(_huella(kit))

                        with observar(aperturas, al_crear), _sin_escrituras_sql(case):
                            case.assertEqual(_rechazo(lambda: conectar(directorio, fondo)),
                                             (real.Impedimento, real.PERFILES_CAMBIADOS))
                        # Lo aparecido queda intacto y la identidad generada no llega a abrirse.
                        case.assertEqual([_huella(kit)], antes)
                        case.assertEqual([esperada for nombre, _, esperada, _ in aperturas
                                          if nombre == "nara"], [None])
                        case.assertEqual(list(directorio.glob(".identidad-*")), [])
                        if aparecer is completa:
                            case.assertEqual(real._kit_preparado(directorio, "Nara")[2], ajenas["Nara"])
            for operacion in (alta, anotar, preparar, vincular):
                operacion.assert_not_called()
        with connection.cursor() as cursor:
            case.assertFalse(real._existe_constancia(cursor))
        case.assertEqual(FounderEvent.objects.count(), 0)

        # Control: sin apariciones se publica la identidad generada, también en un kit vacío.
        for existia in (False, True):
            with case.subTest(kit_vacio=existia):
                directorio = carpeta / f"control-{int(existia)}"
                directorio.mkdir(mode=0o700)
                kit = directorio / "nara" / "kit"
                if existia:
                    kit.parent.mkdir(mode=0o700)
                    kit.mkdir(mode=0o700)
                aperturas = []
                with observar(aperturas):
                    creada = real._identificar(directorio, {}, crear=True, nombres=("Nara",))
                case.assertEqual(len(aperturas), 2)
                (_, origen, sin_huella, generada), (_, final, exigida, abierta) = aperturas
                case.assertNotEqual(origen, kit)
                case.assertIsNone(sin_huella)
                case.assertEqual(final, kit)
                case.assertEqual((exigida, abierta), (generada, generada))
                case.assertEqual(creada, dict(Nara=generada))
                case.assertEqual(real._identificar(directorio, {}, crear=False, nombres=("Nara",)), creada)
                case.assertEqual([path.name for path in directorio.iterdir()], ["nara"])


def _preparacion_local(case, carpeta):
    """Sin fondo solo se vigilan los perfiles. Un alta posterior exige volver a conectar."""
    from servidor.agentes import catalogo, fundadores
    from servidor.agentes.models import FounderEvent

    titular, proyecto, servicio, datos = _instalacion()
    destino = carpeta / "fundadores"
    destino.mkdir(mode=0o700)
    pareja = real._identificar(destino, {}, crear=True)
    ids = {name: sha256(name.encode()).hexdigest() for name in catalogo.FOUNDERS}
    ids.update(pareja)
    solo_local = dict(ready=False, reason=real.PREPARACION_LOCAL)

    def conectar():
        return real.conectado(destino, user=titular, servicios=servicio)

    with patch.object(real.nan_fundadores, "completar", side_effect=AssertionError("envío")):
        with (patch.object(fundadores, "pair_runner", side_effect=AssertionError("vínculo")) as vincular,
              patch.object(fundadores, "record_connections", side_effect=AssertionError("presencia")) as registrar):
            with conectar() as trabajador:
                case.assertTrue(trabajador.local)
                case.assertEqual({name: link.agent_id for name, link in trabajador.links.items()}, pareja)
                case.assertEqual(trabajador.paso()["state"], "waiting")
                case.assertEqual(trabajador.estados["presencia"], solo_local)
                case.assertFalse(trabajador.estados["fondo"]["ready"])

                # Un perfil que cambia detiene el trabajador, aunque no esté vinculado.
                apartado = carpeta / "nara-apartada"
                (destino / "nara").rename(apartado)
                try:
                    case.assertEqual(_rechazo(trabajador.paso)[0], real.Impedimento)
                finally:
                    apartado.rename(destino / "nara")

                # El alta con la misma pareja no convierte estos enlaces en una conexión.
                case.assertTrue(_alta_ficticia(proyecto.pk, user=titular, identidades=ids, ficha=datos))
                case.assertEqual(trabajador.paso()["state"], "waiting")
                case.assertEqual(trabajador.estados["presencia"], solo_local)
                # Tampoco un permiso vigente permite trabajar con ellos.
                permiso = dict(project_id=proyecto.pk, event_id=servicio.titular())
                with (patch.object(servicio, "permiso", return_value=permiso),
                      patch.object(servicio, "paso", side_effect=AssertionError("turno")) as turno):
                    case.assertEqual(trabajador.paso(), dict(state="blocked", reason=real.PREPARACION_LOCAL))
                    turno.assert_not_called()
            case.assertEqual(_rechazo(trabajador.paso)[0], real.Impedimento)

            # Si el alta coincide pero llega durante la preparación, también se rechaza.
            links = {}
            with real._constancia():
                case.assertEqual(_rechazo(lambda: real._preparar_local(
                    destino, pareja, proyecto.pk, titular, links)), (real.Impedimento, real.FONDO_RECIENTE))
            case.assertEqual(links, {})
            vincular.assert_not_called()
            registrar.assert_not_called()
        case.assertFalse(FounderEvent.objects.filter(kind="project_presence").exists())

        # Con el fondo registrado, un rechazo del libro no recurre a la preparación local.
        def conectar_y_salir():
            with conectar():
                pass

        with (patch.object(fundadores, "pair_runner", side_effect=PermissionError("rechazo ficticio")),
              patch.object(real, "_preparar_local", side_effect=AssertionError("local")) as preparar):
            case.assertEqual(_rechazo(conectar_y_salir), (PermissionError, "rechazo ficticio"))
            preparar.assert_not_called()

        # La reconexión efectiva sí pasa por el libro.
        with conectar() as trabajador:
            case.assertFalse(trabajador.local)
            case.assertEqual(trabajador.paso()["state"], "waiting")
            case.assertTrue(trabajador.estados["presencia"]["ready"])


def _formatos_de_actor(case, carpeta):
    """Los eventos guardan admin-<pk> y las constancias str(pk), sin mezclar cuentas."""
    from django.contrib.auth import get_user_model
    from django.core.exceptions import PermissionDenied
    from django.db import connection
    from servidor.administracion.proyectos import require_administrator
    from servidor.agentes.models import FounderEvent

    titular, _, servicio, datos = _instalacion()
    otro, inactivo = [get_user_model().objects.create(username=name, is_active=activo, is_superuser=True)
                      for name, activo in (("otro-ficticio", True), ("inactivo-ficticio", False))]
    destino, actor = carpeta / "fundadores", str(titular.pk)
    evento = require_administrator(titular)
    case.assertEqual(evento, "admin-" + actor)
    case.assertEqual(real._actor_constancia(titular), actor)
    case.assertEqual(_rechazo(lambda: real._validar_actor(evento))[0], ValueError)

    with (patch.object(real.presupuesto_real, "preparar_fondo", _alta_ficticia),
          patch.object(real.nan_fundadores, "completar", side_effect=AssertionError("envío"))):
        with real.conectado(destino, user=titular, servicios=servicio) as trabajador:
            pareja = {name: link.agent_id for name, link in trabajador.links.items()}
        with connection.cursor() as cursor:
            cursor.execute(f"SELECT actor, identities FROM {real.TABLA_CONSTANCIA}")
            case.assertEqual([(uid, json.loads(texto)) for uid, texto in cursor.fetchall()], [(actor, pareja)])
        with real.conectado(destino, user=titular, servicios=servicio, fondo=datos) as trabajador:
            case.assertEqual(trabajador.paso()["state"], "waiting")
            case.assertTrue(trabajador.estados["presencia"]["ready"])
    for kind in ("connect", "project_presence"):
        case.assertEqual(set(FounderEvent.objects.filter(kind=kind).values_list("actor_id", flat=True)), {evento})
    # El titular reúne ambos antecedentes. Otra cuenta válida no recibe ninguno.
    case.assertTrue(real._presencias_guardadas(titular))
    case.assertEqual(real._pareja_anterior("", titular), pareja)
    case.assertEqual(real._registros_anteriores("", otro), [])
    case.assertEqual(_rechazo(lambda: real._huellas_previas(otro)),
                     (real.Impedimento, "El periodo registrado pertenece a otro titular"))
    # Disponer de pk no sustituye la validación del administrador.
    rechazo = _rechazo(lambda: real._anotar_pareja("", pareja, user=inactivo))[0]
    case.assertTrue(issubclass(rechazo, (PermissionDenied, PermissionError)))
    case.assertEqual(real._parejas_guardadas(str(inactivo.pk)), [])


def _presencia_ilegible(case, carpeta):
    """Solo {} retira la presencia. Un registro defectuoso bloquea todas las rutas.

    Los asientos proceden del registro efectivo. Se altera su contenido al leerlos.
    """
    from django.db import connection
    from servidor.agentes import catalogo, fundadores
    from servidor.agentes.models import FounderEvent

    titular, proyecto, servicio, datos = _instalacion()
    destino, vacio, ausente = [carpeta / nombre for nombre in ("fundadores", "vacio", "ausente")]
    vacio.mkdir(mode=0o700)
    en_disco = connection.vendor == "sqlite" and not connection.is_in_memory_db()
    invalida = (real.FondoSinAcreditar, real.CONSTANCIA_INVALIDA)

    def conectar(directorio, fondo=None, latir=False):
        with real.conectado(directorio, user=titular, servicios=servicio, fondo=fondo) as trabajador:
            if latir:
                case.assertEqual(trabajador.paso()["state"], "waiting")
                case.assertTrue(trabajador.estados["presencia"]["ready"])
            return {name: link.agent_id for name, link in trabajador.links.items()}

    def comprobar(directorio):
        return real.comprobar(directorio, user=titular, servicios=servicio)[0]

    def preparar(project_id, *, user, identidades, ficha, now=None, models=None):
        return _alta_ficticia(project_id, user=user, identidades=identidades, ficha=ficha)

    def rechazar():
        for directorio in (destino, vacio):
            for fondo in (datos, None):
                case.assertEqual(_rechazo(lambda: conectar(directorio, fondo)), invalida)
        with _sin_escrituras(case, destino) if en_disco else _sin_escrituras_sql(case):
            for directorio in (destino, vacio, ausente):
                case.assertEqual(_rechazo(lambda: comprobar(directorio)), invalida)
                codigo, preguntas, salida = _terminal(titular, proyecto, directorio, "--comprobar")
                case.assertEqual((codigo, preguntas), (1, 0), salida)
                case.assertIn(real.CONSTANCIA_INVALIDA, salida)
        case.assertEqual(list(vacio.iterdir()), [])
        case.assertFalse(ausente.exists())

    with (patch.object(real.presupuesto_real, "preparar_fondo", preparar),
          patch.object(real.nan_fundadores, "completar", side_effect=AssertionError("envío"))):
        activos = conectar(destino, datos, latir=True)
        asientos = [evento.data for evento in
                    FounderEvent.objects.filter(kind="project_presence").order_by("sequence")]
        # El registro efectivo guarda ambas huellas y el cierre lo retira con {}.
        presente = asientos[0]
        case.assertEqual({name: card["agent_id"] for name, card in presente["profiles"].items()}, activos)
        case.assertEqual(asientos[-1]["profiles"], {})
        antes = FounderEvent.objects.count()

        def con(perfiles_guardados):
            return dict(presente, profiles=perfiles_guardados)

        def con_atlas(card):
            return con(dict(presente["profiles"], Atlas=card))

        casos = [("asiento nulo", None), ("asiento en lista", []),
                 ("sin perfiles", {k: v for k, v in presente.items() if k != "profiles"}),
                 ("perfil ajeno", con(dict(presente["profiles"], atlas=dict(agent_id="3" * 64)))),
                 ("Vega sin huella", con(dict(presente["profiles"], Vega={})))]
        casos.extend((f"perfiles {valor!r}", con(valor)) for valor in (None, [], "", 0, False, ["Atlas"]))
        casos.extend((f"ficha {card!r}", con_atlas(card)) for card in (None, {}, [], "", dict(name="Atlas")))
        casos.extend((f"huella {uid!r}", con_atlas(dict(agent_id=uid)))
                     for uid in (None, "", " ", 0, [], activos["Atlas"] + " ", "x" * 129))
        with (patch.object(real, "_identificar", side_effect=AssertionError("perfiles")) as identificar,
              patch.object(real.presupuesto_real, "preparar_fondo", side_effect=AssertionError("alta")) as alta,
              patch.object(fundadores, "pair_runner", side_effect=AssertionError("vínculo")) as vincular,
              patch.object(fundadores, "record_connections", side_effect=AssertionError("presencia")) as registrar):
            for descripcion, data in casos:
                with case.subTest(presencia=descripcion), _leyendo("project_presence", data):
                    rechazar()
                    # Lo mismo antes del alta, cuando la presencia es el único antecedente.
                    with patch.object(real, "_huellas_previas", return_value={}):
                        rechazar()
            for operacion in (identificar, alta, vincular, registrar):
                operacion.assert_not_called()

        # La retirada y un antecedente parcial bien formado siguen siendo legítimos.
        huellas = real._huellas_previas(titular)
        case.assertEqual(huellas.keys(), catalogo.FOUNDERS)
        solo_nara = dict(Nara=presente["profiles"]["Nara"])
        for perfiles_guardados, registros in (
                ({}, []), (solo_nara, [dict(Atlas=None, Nara=activos["Nara"])] * len(asientos))):
            with _leyendo("project_presence", con(perfiles_guardados)):
                case.assertEqual(real._registros_anteriores("", titular), registros)
                real._contrastar_huellas(huellas, "", user=titular)
        for fondo in (datos, None):
            case.assertEqual(conectar(destino, fondo), activos)
        case.assertEqual(comprobar(destino), activos)
        case.assertEqual(FounderEvent.objects.count(), antes)


def _fondo_invalido(case, carpeta):
    """Un alta registrada con identidades incompletas no se completa ni pasa por ausente.

    El asiento es real. Solo se altera su contenido al leerlo, porque el libro
    puede impedir que se modifique una fila ya escrita.
    """
    from django.db import connection
    from servidor.agentes import catalogo, fundadores
    from servidor.agentes.models import FounderEvent

    titular, proyecto, servicio, datos = _instalacion()
    actor = str(titular.pk)
    destino, vacio, ausente = [carpeta / nombre for nombre in ("fundadores", "vacio", "ausente")]
    for directorio in (destino, vacio):
        directorio.mkdir(mode=0o700)
    # Solo existen Atlas y Nara: crear a cualquiera de los otros tres sería visible.
    activos = real._identificar(destino, {}, crear=True)
    ids = {name: sha256(name.encode()).hexdigest() for name in catalogo.FOUNDERS}
    ids.update(activos)
    en_disco = connection.vendor == "sqlite" and not connection.is_in_memory_db()
    invalidas = (real.FondoSinAcreditar, real.IDENTIDADES_INVALIDAS)

    # Sin asiento, y solo entonces, no hay huellas previas.
    case.assertEqual(real._huellas_previas(titular), {})
    case.assertTrue(_alta_ficticia(proyecto.pk, user=titular, identidades=ids, ficha=datos))
    case.assertEqual(real._huellas_previas(titular), ids)
    antes = FounderEvent.objects.count()

    def preparados(directorio):
        return {name for name in catalogo.FOUNDERS if (directorio / name.lower()).exists()}

    def conectar(directorio, fondo=None):
        with real.conectado(directorio, user=titular, servicios=servicio, fondo=fondo) as trabajador:
            return {name: link.agent_id for name, link in trabajador.links.items()}

    leyendo = partial(_leyendo, "connect")
    sin_vega = {name: uid for name, uid in ids.items() if name != "Vega"}
    casos = (
        ("vacío", dict(identities={})),
        ("sin Vega", dict(identities=sin_vega)),
        ("solo Atlas y Nara", dict(identities=activos)),
        ("perfil ajeno", dict(identities=dict(ids, Otro="3" * 64))),
        ("Vega repite a Atlas", dict(identities=dict(ids, Vega=ids["Atlas"]))),
        ("Nara repite a Atlas", dict(identities=dict(ids, Nara=ids["Atlas"]))),
        ("huella vacía", dict(identities=dict(ids, Vega=""))),
        ("huella nula", dict(identities=dict(ids, Vega=None))),
        ("huella con espacio", dict(identities=dict(ids, Vega=ids["Vega"] + " "))),
        ("lista", dict(identities=list(ids))),
        ("nulo", dict(identities=None)),
        ("sin el campo", {}),
        ("asiento nulo", None),
    )
    with patch.object(real.nan_fundadores, "completar", side_effect=AssertionError("envío")):
        with (patch.object(real, "_identificar", side_effect=AssertionError("perfiles")) as identificar,
              patch.object(real.presupuesto_real, "preparar_fondo", side_effect=AssertionError("alta")) as alta,
              patch.object(fundadores, "pair_runner", side_effect=AssertionError("vínculo")) as vincular,
              patch.object(fundadores, "record_connections", side_effect=AssertionError("presencia")) as registrar):
            for descripcion, data in casos:
                with case.subTest(asiento=descripcion), leyendo(data):
                    for directorio in (destino, vacio):
                        for fondo in (datos, None):
                            case.assertEqual(_rechazo(lambda: conectar(directorio, fondo)), invalidas)
                        # La terminal tampoco lo trata como un alta pendiente.
                        case.assertEqual(_rechazo(lambda: real._confirmar_identidades(
                            directorio, titular)), invalidas)
                    with _sin_escrituras(case, destino) if en_disco else _sin_escrituras_sql(case):
                        for directorio in (destino, vacio, ausente):
                            case.assertEqual(_rechazo(lambda: real.comprobar(
                                directorio, user=titular, servicios=servicio)), invalidas)
                    case.assertEqual(preparados(destino), activos.keys())
                    case.assertEqual(preparados(vacio), set())
                    case.assertFalse(ausente.exists())
            for operacion in (identificar, alta, vincular, registrar):
                operacion.assert_not_called()
        case.assertEqual(FounderEvent.objects.count(), antes)
        case.assertEqual(real._parejas_guardadas(actor), [])

        # Control: el mismo asiento, íntegro, conserva la reconexión de Atlas y Nara.
        case.assertEqual(real._huellas_previas(titular), ids)
        case.assertEqual(conectar(destino), activos)
        # Con fondo se exigen los cinco perfiles locales, sin crear los que faltan.
        with patch.object(real.presupuesto_real, "preparar_fondo", side_effect=AssertionError("alta")) as alta:
            case.assertEqual(_rechazo(lambda: conectar(destino, datos)),
                             (real.Impedimento, real.DIRECTORIO_ORIGINAL))
            alta.assert_not_called()
        case.assertEqual(preparados(destino), activos.keys())


def _bifurcar(tarea):
    """Ejecutar la tarea en un proceso derivado con ``fork``, sin volver al recorrido."""
    from django.db import connections

    # SQLite no admite que un hijo utilice una conexión abierta por su padre.
    connections.close_all()
    pid = os.fork()
    if pid:
        return pid
    codigo = 1
    try:
        signal.alarm(60)  # Un fallo del padre no debe dejar un proceso esperando.
        tarea()
        codigo = 0
    except BaseException:
        traceback.print_exc()
    finally:
        sys.stderr.flush()
        os._exit(codigo)


def _terminar(case, pid):
    case.assertEqual(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), 0, "Falló el proceso derivado")


class _Pausa:
    """El hijo avisa al llegar y espera la orden del padre. Solo usa tuberías locales."""

    def __init__(self):
        self.leer_aviso, self.avisar = os.pipe()
        self.leer_orden, self.ordenar = os.pipe()

    def detenerse(self):
        os.write(self.avisar, b"1")
        os.read(self.leer_orden, 1)

    def esperar(self, case):
        # Sin la copia del padre, la muerte del hijo se lee como fin de datos.
        os.close(self.avisar)
        case.assertEqual(os.read(self.leer_aviso, 1), b"1", "El hijo terminó sin avisar")

    def seguir(self):
        os.write(self.ordenar, b"1")


def _bloqueo_libre(base):
    """Intentar el bloqueo con el descriptor de este proceso, sin esperar."""
    fd = real._descriptor_base(base)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    fcntl.flock(fd, fcntl.LOCK_UN)
    return True


def _bifurcacion(case, carpeta):
    """Un descriptor usado por el padre no une su bloqueo al de sus hijos."""
    base = real._ruta_base()
    with real._constancia():
        pass
    case.assertEqual(len(real._BASES), 1)

    # El padre ya adquirió y liberó. Con un descriptor común, su intento tendría éxito.
    pausa = _Pausa()

    def retener():
        with real._constancia():
            pausa.detenerse()

    hijo = _bifurcar(retener)
    pausa.esperar(case)
    case.assertFalse(_bloqueo_libre(base))
    pausa.seguir()
    _terminar(case, hijo)
    case.assertTrue(_bloqueo_libre(base))

    # Un hijo creado mientras el padre retiene no hereda la exclusión ni la libera,
    # tampoco si abandona el contexto que copió.
    contexto = real._constancia()
    contexto.__enter__()

    def abandonar():
        contexto.__exit__(None, None, None)

    def comprobar():
        case.assertEqual(real._BASES, [])
        case.assertFalse(real._EXCLUSION.locked())
        case.assertFalse(_bloqueo_libre(base))

    try:
        for tarea in (abandonar, comprobar):
            _terminar(case, _bifurcar(tarea))
    finally:
        contexto.__exit__(None, None, None)
    case.assertTrue(_bloqueo_libre(base))


def _carrera_bifurcada(case, carpeta):
    """Dos hijos del mismo padre compiten por la primera conexión sin fondo."""
    titular, _, servicio, _ = _instalacion()
    with real._constancia():
        pass
    anotar, pausa = real._anotar_pareja, _Pausa()

    def conectar(nombre):
        with real.conectado(carpeta / nombre, user=titular, servicios=servicio):
            pass

    def primero():
        def detener(*args, **kwargs):
            # Antes de anotar: sin exclusión, el segundo no hallaría antecedentes.
            pausa.detenerse()
            return anotar(*args, **kwargs)

        with patch.object(real, "_anotar_pareja", side_effect=detener):
            conectar("primero")

    def segundo():
        case.assertEqual(_rechazo(lambda: conectar("segundo")), (real.Impedimento, real.DIRECTORIO_ORIGINAL))

    with patch.object(real.nan_fundadores, "completar", side_effect=AssertionError("envío")):
        ganador = _bifurcar(primero)
        pausa.esperar(case)
        rival = _bifurcar(segundo)
        sleep(0.5)
        case.assertEqual(os.waitpid(rival, os.WNOHANG), (0, 0), "El segundo no esperó")
        pausa.seguir()
        _terminar(case, ganador)
        _terminar(case, rival)
    case.assertEqual(real._parejas_guardadas(str(titular.pk)),
                     [real._identificar(carpeta / "primero", {}, crear=False)])
    case.assertFalse(any((carpeta / "segundo" / name.lower()).exists() for name in real.perfiles()))


def _sin_garantias(case, carpeta):
    """Sin exclusión garantizada se conserva la ruta sin fondo y solo se impide el alta."""
    from servidor.agentes import catalogo, fundadores
    from servidor.agentes.models import FounderEvent

    titular, _, servicio, datos = _instalacion()
    actor = str(titular.pk)
    original, otro = carpeta / "original", carpeta / "otro"
    otro.mkdir(mode=0o700)
    sin_exclusion = (real.FondoSinAcreditar, real.BASE_SIN_EXCLUSION)
    sustitucion = (real.Impedimento, real.DIRECTORIO_ORIGINAL)
    case.assertFalse(real._exclusion_garantizada())

    def conectar(directorio, fondo=None):
        with real.conectado(directorio, user=titular, servicios=servicio, fondo=fondo) as trabajador:
            return {name: link.agent_id for name, link in trabajador.links.items()}

    def comprobar(directorio):
        return real.comprobar(directorio, user=titular, servicios=servicio)[0]

    with (patch.object(real.presupuesto_real, "preparar_fondo", create=True,
                       side_effect=AssertionError("alta")) as preparar,
          patch.object(real.nan_fundadores, "completar", side_effect=AssertionError("envío"))):
        case.assertEqual(_rechazo(lambda: conectar(original, datos)), sin_exclusion)
        case.assertFalse(any((original / name.lower()).exists() for name in catalogo.FOUNDERS))

        previas = conectar(original)
        case.assertEqual(previas.keys(), real.perfiles().keys())
        case.assertEqual(conectar(original), previas)
        case.assertEqual(comprobar(original), previas)
        case.assertEqual(_rechazo(lambda: conectar(original, datos)), sin_exclusion)

        with patch.object(fundadores, "pair_runner", side_effect=AssertionError("vínculo")) as vincular:
            for operacion in (lambda: conectar(otro), lambda: conectar(otro, datos), lambda: comprobar(otro)):
                case.assertEqual(_rechazo(operacion), sustitucion)
            case.assertFalse(any((otro / name.lower()).exists() for name in catalogo.FOUNDERS))
            # Una lectura vencida, como la de dos conexiones simultáneas sin bloqueo
            # común: la transacción repite el contraste y rechaza antes de vincular.
            with patch.object(real, "_contrastar_anteriores", return_value={}):
                case.assertEqual(_rechazo(lambda: conectar(otro)), sustitucion)
            vincular.assert_not_called()
        case.assertEqual(real._parejas_guardadas(actor), [previas])
        case.assertEqual(conectar(original), previas)
        preparar.assert_not_called()
    case.assertFalse(FounderEvent.objects.filter(kind="connect").exists())


def _otro_motor(case, carpeta):
    """El ejecutor no reconoce el motor. La base sigue siendo SQLite: no acredita otro."""
    with patch.object(real, "_motor", return_value="otro"):
        case.assertIsNone(real._ruta_base())
        _sin_garantias(case, carpeta)


def _base_en_memoria(case, carpeta):
    """La constancia dura lo mismo que la base y rechaza otra pareja, con fondo o sin él."""
    case.assertIsNone(real._ruta_base())
    case.assertTrue(real._exclusion_garantizada())
    _sustitucion_sin_fondo(case, carpeta)


def _recorrido_postgres(case, carpeta):
    """El mismo recorrido sobre PostgreSQL, y su bloqueo visto desde otra sesión."""
    from django.db import connection

    case.assertEqual(real._motor(), "postgresql")
    intentos = []

    def intentar():
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_try_advisory_lock(%s)", [real.CERROJO_POSTGRES])
                intentos.append(cursor.fetchone()[0])
        finally:
            connection.close()

    def desde_otra_sesion():
        hilo = Thread(target=intentar)
        hilo.start()
        hilo.join()

    with real._constancia():
        desde_otra_sesion()
    desde_otra_sesion()
    case.assertEqual(intentos, [False, True])
    _sustitucion_sin_fondo(case, carpeta)


def _perdida_postgres(case, carpeta):
    """La sesión se cierra o la corta el servidor en cada tramo previo a un efecto."""
    from django.db import connection
    from servidor.agentes import fundadores
    from servidor.agentes.models import FounderEvent

    titular, _, servicio, datos = _instalacion()
    actor = str(titular.pk)
    contrastar, anotar = real._contrastar_anteriores, real._anotar_pareja
    perdidas = []

    def cerrar():
        connection.close()
        perdidas.append("cerrada")

    def cortar():
        """Terminar esta sesión desde otra y esperar a que el servidor la retire."""
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_backend_pid()")
            pid = cursor.fetchone()[0]

        def terminar():
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_terminate_backend(%s)", [pid])
                    limite = monotonic() + 30
                    while monotonic() < limite:
                        cursor.execute("SELECT count(*) FROM pg_stat_activity WHERE pid = %s", [pid])
                        if cursor.fetchone()[0] == 0:
                            perdidas.append("cortada")
                            return
                        sleep(0.02)
            finally:
                connection.close()

        hilo = Thread(target=terminar)
        hilo.start()
        hilo.join()

    def conectar(directorio, fondo):
        with real.conectado(directorio, user=titular, servicios=servicio, fondo=fondo) as trabajador:
            return {name: link.agent_id for name, link in trabajador.links.items()}

    def rechazar(directorio, fondo):
        """La pérdida ocurre una vez y ninguna vinculación llega a empezar."""
        perdidas.clear()
        with patch.object(fundadores, "pair_runner", side_effect=AssertionError("vínculo")) as vincular:
            case.assertEqual(_rechazo(lambda: conectar(directorio, fondo)),
                             (real.Impedimento, real.EXCLUSION_PERDIDA))
            vincular.assert_not_called()
        case.assertEqual(len(perdidas), 1)
        case.assertFalse(FounderEvent.objects.filter(kind="connect").exists())

    with patch.object(real.nan_fundadores, "completar", side_effect=AssertionError("envío")):
        for perder in (cerrar, cortar):
            destino = carpeta / ("fundadores-" + perder.__name__)

            def contraste_y_perdida(*args, **kwargs):
                previas = contrastar(*args, **kwargs)
                perder()
                return previas

            def perdida_y_alta(project_id, *, user, identidades, ficha, now=None, models=None):
                # Después de la última comprobación: el alta intenta escribir igualmente.
                perder()
                return _alta_ficticia(project_id, user=user, identidades=identidades, ficha=ficha)

            with case.subTest(perdida=perder.__name__):
                with (patch.object(real, "_contrastar_anteriores", contraste_y_perdida),
                      patch.object(real.presupuesto_real, "preparar_fondo", create=True,
                                   side_effect=AssertionError("alta")) as preparar):
                    for fondo in (datos, None):
                        rechazar(destino, fondo)
                    preparar.assert_not_called()
                with patch.object(real.presupuesto_real, "preparar_fondo", perdida_y_alta, create=True):
                    rechazar(destino, datos)
                case.assertEqual(real._parejas_guardadas(actor), [])

        # Con la pareja ya confirmada, la pérdida impide vincular pero no borra la constancia.
        def anotacion_y_perdida(*args, **kwargs):
            anotar(*args, **kwargs)
            cortar()

        with patch.object(real, "_anotar_pareja", anotacion_y_perdida):
            rechazar(destino, None)
        previas = real._identificar(destino, {}, crear=False)
        case.assertEqual(real._parejas_guardadas(actor), [previas])
        # El mismo proceso puede reintentarlo con una sesión nueva.
        with patch.object(real.presupuesto_real, "preparar_fondo", _alta_ficticia, create=True):
            case.assertEqual(conectar(destino, datos), previas)
        case.assertEqual(FounderEvent.objects.filter(kind="connect").count(), 1)


def _transaccion_externa(case, carpeta):
    """No se empareja con una constancia que otra transacción todavía pueda revertir."""
    from django.db import connection, transaction
    from servidor.agentes import catalogo, fundadores
    from servidor.agentes.models import FounderEvent

    titular, _, servicio, datos = _instalacion()
    actor = str(titular.pk)
    destino, otro = carpeta / "fundadores", carpeta / "otro"
    pendiente = (real.Impedimento, real.TRANSACCION_ABIERTA)

    def conectar(directorio, fondo=None):
        with real.conectado(directorio, user=titular, servicios=servicio, fondo=fondo) as trabajador:
            return {name: link.agent_id for name, link in trabajador.links.items()}

    def en_transaccion(operacion):
        """El rechazo atraviesa el bloque externo y lo revierte."""
        with transaction.atomic():
            operacion()

    def sin_confirmacion_automatica(operacion):
        transaction.set_autocommit(False)
        try:
            operacion()
        finally:
            transaction.rollback()
            transaction.set_autocommit(True)

    def con_sql_directo(operacion):
        with connection.cursor() as cursor:
            cursor.execute("BEGIN")
        try:
            # Los indicadores de Django no delatan esta transacción.
            case.assertTrue(connection.get_autocommit())
            case.assertFalse(connection.in_atomic_block)
            operacion()
        finally:
            with connection.cursor() as cursor:
                cursor.execute("ROLLBACK")

    def interrumpir(directory, identidades, project_id, user, links):
        """Al ir a preparar los enlaces, otra conexión ya debe leer la pareja confirmada."""
        case.assertTrue(connection.get_autocommit())
        with closing(sqlite3.connect(connection.settings_dict["NAME"])) as externa:
            filas = externa.execute(f"SELECT actor, identities FROM {real.TABLA_CONSTANCIA}").fetchall()
        case.assertEqual([(cuenta, json.loads(texto)) for cuenta, texto in filas], [(actor, identidades)])
        raise RuntimeError("interrupción ficticia")

    with patch.object(real.nan_fundadores, "completar", side_effect=AssertionError("envío")):
        with (patch.object(real.presupuesto_real, "preparar_fondo", create=True,
                           side_effect=AssertionError("alta")) as preparar,
              patch.object(fundadores, "pair_runner", side_effect=AssertionError("vínculo")) as vincular):
            for envolver in (en_transaccion, sin_confirmacion_automatica, con_sql_directo):
                for fondo in (datos, None):
                    with case.subTest(contexto=envolver.__name__, con_fondo=fondo is not None):
                        case.assertEqual(_rechazo(lambda: envolver(lambda: conectar(destino, fondo))), pendiente)
                        case.assertFalse(destino.exists())
                # La anotación tampoco lo admite por su cuenta.
                ajena = dict(Atlas="1" * 64, Nara="2" * 64)
                case.assertEqual(_rechazo(lambda: envolver(
                    lambda: real._anotar_pareja("", ajena, user=titular))), pendiente)
            preparar.assert_not_called()
            vincular.assert_not_called()
        case.assertEqual(real._parejas_guardadas(actor), [])
        case.assertEqual(FounderEvent.objects.count(), 0)

        # Fuera de la transacción, un fallo posterior conserva la constancia.
        with patch.object(real, "_preparar_local", side_effect=interrumpir):
            case.assertEqual(_rechazo(lambda: conectar(destino)), (RuntimeError, "interrupción ficticia"))
        previas = real._identificar(destino, {}, crear=False)
        case.assertEqual(real._parejas_guardadas(actor), [previas])
        case.assertEqual(_rechazo(lambda: conectar(otro)), (real.Impedimento, real.DIRECTORIO_ORIGINAL))
        case.assertFalse(any((otro / name.lower()).exists() for name in catalogo.FOUNDERS))
        case.assertEqual(conectar(destino), previas)


def _huellas_sin_confirmar(case, carpeta):
    """Reconectar con las huellas de un BEGIN explícito no empareja, y revertirlo las borra."""
    from django.db import connection
    from servidor.administracion.proyectos import require_administrator
    from servidor.agentes import catalogo, fundadores
    from servidor.agentes.models import FounderEvent

    titular, _, servicio, datos = _instalacion()
    actor = require_administrator(titular)
    destino = carpeta / "fundadores"
    destino.mkdir(mode=0o700)
    ids = real._identificar(destino, {}, crear=True, nombres=sorted(catalogo.FOUNDERS))
    activos = {name: ids[name] for name in real.perfiles()}
    case.assertEqual(FounderEvent.objects.count(), 0)

    def conectar(fondo=None):
        with real.conectado(destino, user=titular, servicios=servicio, fondo=fondo) as trabajador:
            return {name: link.agent_id for name, link in trabajador.links.items()}

    def rechazo_sin_confirmar(fondo):
        """Reconectar con el alta visible pero pendiente, y revertirla después."""
        with connection.cursor() as cursor:
            cursor.execute("BEGIN")
        try:
            # Solo se necesitan las huellas que lee _huellas_previas. La base
            # genera el id y la fecha del propio INSERT con las protecciones activas.
            FounderEvent.objects.create(sequence=1, kind="connect", actor_id=actor,
                                        reason="Alta ficticia pendiente", data={"identities": ids})
            case.assertTrue(connection.get_autocommit())
            case.assertFalse(connection.in_atomic_block)
            case.assertEqual(real._huellas_previas(titular), ids)
            resultado = _rechazo(lambda: conectar(fondo))
        finally:
            with connection.cursor() as cursor:
                cursor.execute("ROLLBACK")
        case.assertEqual(real._huellas_previas(titular), {})
        case.assertEqual(FounderEvent.objects.count(), 0)
        return resultado

    with patch.object(real.nan_fundadores, "completar", side_effect=AssertionError("envío")):
        with (patch.object(real.presupuesto_real, "preparar_fondo", create=True,
                           side_effect=AssertionError("alta")) as preparar,
              patch.object(fundadores, "pair_runner", side_effect=AssertionError("vínculo")) as vincular):
            for fondo in (datos, None):
                with case.subTest(con_fondo=fondo is not None):
                    case.assertEqual(rechazo_sin_confirmar(fondo),
                                     (real.Impedimento, real.TRANSACCION_ABIERTA))
            preparar.assert_not_called()
            vincular.assert_not_called()
            # Control: sin la comprobación, esta misma reconexión sí llega a vincular.
            # El asiento mínimo solo simula huellas; conserva el catálogo del
            # proyecto para que el control no dependa de reconstruir ese libro.
            with (patch.object(real, "_exigir_confirmacion"),
                  patch.object(servicio, "modelos", return_value=servicio.modelos())):
                case.assertEqual(rechazo_sin_confirmar(None), (AssertionError, "vínculo"))
            vincular.assert_called_once()

        # Terminada la transacción, la misma sesión vuelve a admitir la conexión.
        case.assertEqual(conectar(), activos)
        case.assertEqual(real._parejas_guardadas(str(titular.pk)), [activos])


def _diagnostico_sin_fondo(case, carpeta):
    """Antes del alta, comprobar rechaza lo mismo que la conexión y solo lee."""
    from django.db import connection
    from kit import planificar
    from servidor.agentes import fundadores
    from servidor.agentes.models import FounderEvent

    titular, _, servicio, _ = _instalacion()
    actor = str(titular.pk)
    original, ocupado, vacio = [carpeta / nombre for nombre in ("original", "ocupado", "vacio")]
    for directorio in (ocupado, vacio):
        directorio.mkdir(mode=0o700)
    ajenas = real._identificar(ocupado, {}, crear=True)

    def comprobar(directorio):
        return real.comprobar(directorio, user=titular, servicios=servicio)

    # Sin antecedentes, un directorio ya preparado es admisible.
    case.assertEqual(comprobar(ocupado)[0], ajenas)
    with real.conectado(original, user=titular, servicios=servicio) as trabajador:
        previas = {name: link.agent_id for name, link in trabajador.links.items()}
    antes = FounderEvent.objects.count()

    def contrastar():
        with _sin_escrituras(case, original):
            identidades, actuales = comprobar(original)
        case.assertEqual(identidades, previas)
        case.assertTrue(actuales["identidades"]["ready"])
        for directorio in (ocupado, vacio):
            with case.subTest(directorio=directorio.name), _sin_escrituras(case, directorio):
                case.assertEqual(_rechazo(lambda: comprobar(directorio)),
                                 (real.Impedimento, real.DIRECTORIO_ORIGINAL))

    with (patch.object(real.presupuesto_real, "preparar_fondo", create=True, side_effect=AssertionError("alta")),
          patch.object(planificar, "distribution", side_effect=AssertionError("apertura")),
          patch.object(fundadores, "pair_runner", side_effect=AssertionError("vínculo")),
          patch.object(fundadores, "record_connections", side_effect=AssertionError("presencia")),
          patch.object(real.nan_fundadores, "completar", side_effect=AssertionError("envío"))):
        contrastar()
        case.assertEqual(real._parejas_guardadas(actor), [previas])
        # Igual si la pareja solo consta en el archivo de una versión anterior.
        with connection.cursor() as cursor:
            cursor.execute(f"DROP TABLE {real.TABLA_CONSTANCIA}")
        archivo = _escribir_constancia(json.dumps(dict(actor=actor, identities=previas)) + "\n")
        huella = _huella(archivo)
        contrastar()
        case.assertEqual(_huella(archivo), huella)
        case.assertEqual(real._parejas_guardadas(actor), [])
    case.assertEqual(FounderEvent.objects.count(), antes)
    case.assertEqual(list(vacio.iterdir()), [])


def _alta_independiente(case, carpeta):
    """Un alta hecha con fundadores.connect y otra pareja no elude los antecedentes."""
    from django.db import connection
    from servidor.agentes import catalogo, fundadores
    from servidor.agentes.models import FounderEvent

    titular, proyecto, servicio, datos = _instalacion()
    actor = str(titular.pk)
    original, independiente, vacio = [carpeta / nombre for nombre in ("original", "independiente", "vacio")]
    for directorio in (independiente, vacio):
        directorio.mkdir(mode=0o700)
    en_disco = real._ruta_base() is not None
    ambiguos = (real.FondoSinAcreditar, real.ANTECEDENTES_AMBIGUOS)
    altas = []

    def preparar(project_id, *, user, identidades, ficha, now=None, models=None):
        cambio = _alta_ficticia(project_id, user=user, identidades=identidades, ficha=ficha)
        altas.append((identidades, cambio))
        return cambio

    def conectar(directorio, fondo=None):
        with real.conectado(directorio, user=titular, servicios=servicio, fondo=fondo) as trabajador:
            return {name: link.agent_id for name, link in trabajador.links.items()}

    def comprobar(directorio):
        with _sin_escrituras(case, directorio) if en_disco else nullcontext():
            return real.comprobar(directorio, user=titular, servicios=servicio)

    def rechazar(antecedente):
        antes = FounderEvent.objects.count()
        guardadas = real._parejas_guardadas(actor)
        with (patch.object(real.presupuesto_real, "preparar_fondo", create=True,
                           side_effect=AssertionError("alta")) as alta,
              patch.object(fundadores, "pair_runner", side_effect=AssertionError("vínculo")) as vincular):
            for directorio in (independiente, original, vacio):
                with case.subTest(antecedente=antecedente, directorio=directorio.name):
                    for fondo in (datos, None):
                        case.assertEqual(_rechazo(lambda: conectar(directorio, fondo)), ambiguos)
                    case.assertEqual(_rechazo(lambda: real.comprobar(
                        directorio, user=titular, servicios=servicio)), ambiguos)
            # El diagnóstico tampoco omite la contradicción si el directorio no existe.
            ausente = carpeta / "ausente"
            case.assertEqual(_rechazo(lambda: real.comprobar(
                ausente, user=titular, servicios=servicio)), ambiguos)
            case.assertFalse(ausente.exists())
            if en_disco:
                with _sin_escrituras(case, independiente):
                    case.assertEqual(_rechazo(lambda: real.comprobar(
                        independiente, user=titular, servicios=servicio)), ambiguos)
            alta.assert_not_called()
            vincular.assert_not_called()
        case.assertEqual(FounderEvent.objects.count(), antes)
        case.assertEqual(real._parejas_guardadas(actor), guardadas)
        case.assertFalse(any((vacio / name.lower()).exists() for name in catalogo.FOUNDERS))
        case.assertFalse((original / "vega").exists())

    with patch.object(real.nan_fundadores, "completar", side_effect=AssertionError("envío")):
        primera = conectar(original)
        ids = real._identificar(independiente, {}, crear=True, nombres=sorted(catalogo.FOUNDERS))
        segunda = {name: ids[name] for name in real.perfiles()}
        case.assertNotEqual(primera, segunda)
        # El alta no pasa por conexion_real y el libro la admite.
        case.assertTrue(_alta_ficticia(proyecto.pk, user=titular, identidades=ids, ficha=datos))
        case.assertEqual(real._huellas_previas(titular), ids)
        case.assertEqual(real._parejas_guardadas(actor), [primera])
        rechazar("tabla")

        # Cada antecedente basta por sí solo.
        with connection.cursor() as cursor:
            cursor.execute(f"DROP TABLE {real.TABLA_CONSTANCIA}")
        if en_disco:
            archivo = _escribir_constancia(json.dumps(dict(actor=actor, identities=primera)) + "\n")
            rechazar("archivo")
            archivo.unlink()
        parcial = [dict(Nara=dict(agent_id=primera["Nara"]))]
        with patch.object(real, "_presencias_guardadas", return_value=parcial):
            rechazar("presencia parcial")

        # Sin constancia, o con una parcial que coincide, la instalación histórica es válida.
        with patch.object(real.presupuesto_real, "preparar_fondo", preparar, create=True):
            coincidente = [dict(Nara=dict(agent_id=segunda["Nara"]))]
            with patch.object(real, "_presencias_guardadas", return_value=coincidente):
                case.assertEqual(conectar(independiente), segunda)
                case.assertEqual(comprobar(independiente)[0], segunda)
            identidades, actuales = comprobar(independiente)
            case.assertEqual(identidades, segunda)
            case.assertTrue(actuales["identidades"]["ready"])
            for fondo in (datos, None):
                case.assertEqual(conectar(independiente, fondo), segunda)
        case.assertEqual(altas, [(ids, False)])
        case.assertEqual(FounderEvent.objects.filter(kind="connect").count(), 1)


def _alta_independiente_en_curso(case, carpeta):
    """El alta llega después del contraste y antes de anotar: no se vincula otra pareja."""
    from servidor.agentes import catalogo, fundadores

    titular, proyecto, servicio, datos = _instalacion()
    original, independiente = carpeta / "original", carpeta / "independiente"
    independiente.mkdir(mode=0o700)
    ids = real._identificar(independiente, {}, crear=True, nombres=sorted(catalogo.FOUNDERS))
    contrastar = real._contrastar_anteriores

    def contraste_y_alta(*args, **kwargs):
        previas = contrastar(*args, **kwargs)
        case.assertEqual(previas, {})
        case.assertTrue(_alta_ficticia(proyecto.pk, user=titular, identidades=ids, ficha=datos))
        return previas

    def conectar(directorio):
        with real.conectado(directorio, user=titular, servicios=servicio) as trabajador:
            return {name: link.agent_id for name, link in trabajador.links.items()}

    with patch.object(real.nan_fundadores, "completar", side_effect=AssertionError("envío")):
        with (patch.object(real, "_contrastar_anteriores", contraste_y_alta),
              patch.object(fundadores, "pair_runner", side_effect=AssertionError("vínculo")) as vincular):
            case.assertEqual(_rechazo(lambda: conectar(original)), (real.Impedimento, real.DIRECTORIO_ORIGINAL))
            vincular.assert_not_called()
        case.assertEqual(real._parejas_guardadas(str(titular.pk)), [])
        # El rechazo no deja un antecedente que impida usar las identidades del fondo.
        case.assertEqual(conectar(independiente), {name: ids[name] for name in real.perfiles()})


def _alta_tras_confirmar(case, carpeta):
    """Un alta entre la confirmación y el primer vínculo cambia solo a Nara."""
    from django.db import connection
    from servidor.agentes import catalogo, fundadores

    titular, proyecto, servicio, datos = _instalacion()
    actor = str(titular.pk)
    original, independiente = carpeta / "original", carpeta / "independiente"
    independiente.mkdir(mode=0o700)
    ids = real._identificar(independiente, {}, crear=True, nombres=sorted(catalogo.FOUNDERS))
    anotar = real._anotar_pareja

    def anotar_y_acreditar(anotaciones, identidades, *, user):
        anotar(anotaciones, identidades, user=user)
        case.assertTrue(connection.get_autocommit())
        case.assertFalse(real._transaccion_efectiva(connection.connection))
        case.assertEqual(real._parejas_guardadas(actor), [identidades])
        case.assertEqual(real._huellas_previas(user), {})
        ids["Atlas"] = identidades["Atlas"]
        case.assertNotEqual(ids["Nara"], identidades["Nara"])
        # Un alta del libro ajena al bloqueo del ejecutor, sin saldo ni tarifas.
        case.assertTrue(_alta_ficticia(proyecto.pk, user=user, identidades=ids, ficha=datos))

    def conectar():
        with real.conectado(original, user=titular, servicios=servicio):
            case.fail("Una pareja contradictoria no puede quedar vinculada")

    with (patch.object(real.nan_fundadores, "completar", side_effect=AssertionError("envío")),
          patch.object(fundadores, "pair_runner", side_effect=AssertionError("vínculo")) as vincular):
        with patch.object(real, "_anotar_pareja", side_effect=anotar_y_acreditar) as anotacion:
            case.assertEqual(_rechazo(conectar), (real.Impedimento, real.DIRECTORIO_ORIGINAL))
            anotacion.assert_called_once()
        pareja = real._identificar(original, {}, crear=False)
        case.assertEqual(real._parejas_guardadas(actor), [pareja])
        case.assertEqual(real._huellas_previas(titular), ids)
        # La contradicción persiste. Ni el reintento ni el diagnóstico eligen una pareja.
        ambiguos = (real.FondoSinAcreditar, real.ANTECEDENTES_AMBIGUOS)
        case.assertEqual(_rechazo(conectar), ambiguos)
        case.assertEqual(_rechazo(lambda: real.comprobar(original, user=titular, servicios=servicio)),
                         ambiguos)
        vincular.assert_not_called()


def _bloqueo_de_vinculos(case, carpeta):
    """Observar el bloqueo real del libro sin sustituir sus operaciones."""
    from django.db import connection
    from servidor.agentes import fundadores

    titular, proyecto, servicio, _ = _instalacion()
    bloquear = fundadores._locked_project
    leer = real._huellas_previas
    acreditar = real._kit_preparado
    pasos = []

    @contextmanager
    def observar_bloqueo(project_id):
        case.assertEqual(project_id, proyecto.pk)
        with bloquear(project_id) as recursos:
            pasos.append("bloqueado")
            yield recursos
        pasos.append("libre")

    def observar_lectura(user):
        huellas = leer(user)
        if pasos and pasos[-1] != "libre":
            case.assertTrue(connection.in_atomic_block)
            pasos.append("contraste")
        return huellas

    def observar_perfil(directory, name):
        if pasos and pasos[-1] != "libre":
            case.assertTrue(connection.in_atomic_block)
            pasos.append(name)
        return acreditar(directory, name)

    with (patch.object(real.nan_fundadores, "completar", side_effect=AssertionError("envío")),
          patch.object(fundadores, "_locked_project", observar_bloqueo),
          patch.object(real, "_huellas_previas", observar_lectura),
          patch.object(real, "_kit_preparado", observar_perfil),
          patch.object(fundadores, "pair_runner", side_effect=AssertionError("vínculo")),
          real.conectado(carpeta / "original", user=titular, servicios=servicio) as trabajador):
        case.assertEqual(pasos, ["bloqueado", "contraste", "Atlas", "Nara", "libre"])
        case.assertEqual(trabajador.links.keys(), real.perfiles().keys())
        case.assertTrue(connection.get_autocommit())
        case.assertEqual(real._huellas_previas(titular), {})


def _alta_entre_vinculos(case, carpeta):
    """Tras acreditar el perfil local de Atlas, otra sesión intenta el alta de otra Nara."""
    from concurrent.futures import ThreadPoolExecutor
    from types import MappingProxyType

    from django.contrib.auth import get_user_model
    from django.db import OperationalError, connection
    from servidor.agentes import catalogo
    from servidor.agentes.models import FounderEvent

    titular, proyecto, servicio, datos = _instalacion()
    if connection.vendor == "sqlite" and not connection.is_in_memory_db():
        # En WAL un lector por sí solo no impediría la confirmación del rival.
        with connection.cursor() as cursor:
            cursor.execute("PRAGMA journal_mode=WAL")
            case.assertEqual(cursor.fetchone()[0], "wal")
    principal = connection.connection
    destino = carpeta / "original"
    destino.mkdir(mode=0o700)
    pareja = real._identificar(destino, {}, crear=True)
    rival = {name: sha256(name.encode()).hexdigest() for name in catalogo.FOUNDERS}
    rival["Atlas"] = pareja["Atlas"]
    case.assertNotEqual(rival["Nara"], pareja["Nara"])
    now = int(time())
    referencias = MappingProxyType({
        (model, version): dict(provider="proveedor-ficticio", start=now - 120, end=now + 7200,
                               rate=dict(version=version, input=1, cache=1, output=1))
        for model, version in ficha()["versions"].items()})
    enlazar = real._EnlaceLocal
    pasos = []

    def acreditar(*, esperar_bloqueo):
        # Django resuelve la conexión en el hilo rival. El alta entra por F03
        # directamente, sin tomar el bloqueo de directorio ni el del ejecutor.
        try:
            cuenta = get_user_model().objects.get(pk=titular.pk)
            case.assertIsNot(connection.connection, principal)
            with connection.cursor() as cursor:
                if connection.vendor == "postgresql":
                    cursor.execute("SET lock_timeout = '300ms'")
                else:
                    cursor.execute("PRAGMA busy_timeout = 300")

            def alta():
                return real.presupuesto_real.preparar_fondo(
                    proyecto.pk, user=cuenta, identidades=rival.copy(), ficha=datos)

            if not esperar_bloqueo:
                case.assertIs(alta(), True)
                return
            # Ni un error de formato ni la mera demora del hilo demuestran exclusión.
            with case.assertRaises(OperationalError) as error:
                alta()
            causa = error.exception.__cause__
            if connection.vendor == "postgresql":
                codigo = getattr(causa, "sqlstate", None) or getattr(causa, "pgcode", None)
                case.assertEqual(codigo, "55P03")  # lock_not_available
            else:
                case.assertIn(causa.sqlite_errorcode & 0xff, (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED))
        finally:
            connection.close()

    def observar_enlace(directory, name, marca):
        if name == "Nara":
            case.assertEqual(pasos, ["Atlas"])
            hilo.submit(acreditar, esperar_bloqueo=True).result(timeout=15)
            case.assertFalse(FounderEvent.objects.filter(kind="connect").exists())
            pasos.append("alta bloqueada")
        enlace = enlazar(directory, name, marca)
        pasos.append(name)
        return enlace

    with (patch.object(catalogo, "PROVIDER_RATES", referencias),
          patch.object(real.nan_fundadores, "completar", side_effect=AssertionError("envío")),
          ThreadPoolExecutor(max_workers=1) as hilo):
        with (patch.object(real, "_EnlaceLocal", observar_enlace),
              real.conectado(destino, user=titular, servicios=servicio) as trabajador):
            case.assertEqual(pasos, ["Atlas", "alta bloqueada", "Nara"])
            case.assertEqual({n: link.agent_id for n, link in trabajador.links.items()}, pareja)
            case.assertEqual(real._huellas_previas(titular), {})
        # Control positivo fuera del bloqueo. La misma alta es válida y visible
        # desde la sesión original, que conserva su constancia y rechaza el conflicto.
        hilo.submit(acreditar, esperar_bloqueo=False).result(timeout=15)
        case.assertEqual(real._huellas_previas(titular), rival)
        case.assertEqual(real._parejas_guardadas(str(titular.pk)), [pareja])
        case.assertEqual(_rechazo(lambda: real.comprobar(destino, user=titular, servicios=servicio)),
                         (real.FondoSinAcreditar, real.ANTECEDENTES_AMBIGUOS))


def _alta_efectiva(case, carpeta):
    """La implementación de F03, sin doble del alta. Solo las tarifas son sintéticas."""
    from types import MappingProxyType
    from uuid import uuid4

    from django.contrib.auth import get_user_model
    from servidor.administracion.proyectos import activate
    from servidor.agentes import catalogo, fundadores, intentos
    from servidor.agentes.contrato import Rejected
    from servidor.agentes.models import FounderEvent

    titular = get_user_model().objects.create(username="titular-ficticio", is_active=True, is_superuser=True)
    proyecto = activate(user=titular, question="¿Qué ficha de ensayo es esta?", attempt=uuid4())
    servicio = real._servicios(proyecto.pk, titular)
    now = int(time())
    datos = ficha(period_start=now - 60, period_end=now + 3600)
    destino = carpeta / "fundadores"
    # Referencias ajenas a la ficha, que solo aporta la versión.
    referencias = MappingProxyType({
        (model, version): dict(provider="proveedor-ficticio", start=now - 120, end=now + 7200,
                               rate=dict(version=version, input=1, cache=1, output=1))
        for model, version in datos["versions"].items()})

    def conectar(fondo):
        with real.conectado(destino, user=titular, servicios=servicio, fondo=fondo) as trabajador:
            case.assertEqual(trabajador.links.keys(), real.perfiles().keys())
            case.assertEqual(trabajador.paso()["state"], "waiting")
            case.assertTrue(trabajador.estados["presencia"]["ready"])
            case.assertFalse(trabajador.estados["permiso"]["ready"])
            return {name: link.agent_id for name, link in trabajador.links.items()}

    def libro():
        return (dict(fundadores._Book(None).config),
                FounderEvent.objects.filter(kind="connect").count())

    with patch.object(real.nan_fundadores, "completar", side_effect=AssertionError("envío")):
        # Sin referencias independientes, lo que declare la ficha no acredita nada.
        with patch.object(catalogo, "PROVIDER_RATES", MappingProxyType({})):
            with case.assertRaises(PermissionError):
                conectar(datos)
        case.assertEqual(FounderEvent.objects.count(), 0)

        with patch.object(catalogo, "PROVIDER_RATES", referencias):
            activos = conectar(datos)
            acreditado = libro()
            config = acreditado[0]
            case.assertEqual(config["identities"].keys(), catalogo.FOUNDERS)
            case.assertEqual({name: config["identities"][name] for name in activos}, activos)
            case.assertEqual(_topes(config["identities"]), {clave: datos[clave] for clave in TOPES})
            case.assertEqual(config["included_micros"], datos["included_micros"])
            case.assertIs(config["included_only"], True)

            # Reconectar conserva el saldo, los topes y las identidades.
            case.assertEqual(conectar(datos), activos)
            case.assertEqual(libro(), acreditado)

            # Ni topes distintos ni más saldo sustituyen a los acreditados.
            for cambio in (dict(daily_tokens=20_000), dict(individual=dict(Atlas=4001, Nara=3000)),
                           dict(included_micros=6000)):
                with case.subTest(cambio=cambio):
                    with case.assertRaises((PermissionError, ValueError)):
                        conectar(dict(datos, **cambio))
                    case.assertEqual(libro(), acreditado)

            # Una reserva del libro reduce el saldo y ninguna reconexión lo repone.
            # Se anota con las funciones contables de reservar. El permiso de P1 no se
            # simula ni se comprueba aquí: corresponde al recorrido de aceptación.
            turno = dict(project_id=proyecto.pk, event_id=str(proyecto.root_id), question_id="pregunta-ficticia",
                         target_version="version-ficticia", execution_id="b" * 32, permission_sequence=1, cut=1,
                         agent_id=activos["Atlas"], model=real.perfiles()["Atlas"], phase="criticar",
                         request_id="solicitud-ficticia", run_id="intento-ficticio",
                         estimated_tokens=2000, margin=500)

            def estimar(book, name, total):
                return fundadores._estimate(book, name, total, session_cap=total, project_id=proyecto.pk,
                                            binding=book.project_profiles[proyecto.pk])

            def disponible(name):
                """Mayor estimación que admite el libro para este perfil."""
                book = fundadores._Book(None)
                admitido, excesivo = 0, datos["individual"][name] + 1
                while excesivo - admitido > 1:
                    medio = (admitido + excesivo) // 2
                    try:
                        estimar(book, name, medio)
                    except Rejected:
                        excesivo = medio
                    else:
                        admitido = medio
                return admitido

            def disponibles():
                return {name: disponible(name) for name in real.perfiles()}

            iniciales = disponibles()
            with fundadores._locked_project(proyecto.pk) as (book, _):
                _, price, micros, _ = estimar(book, "Atlas", 2500)
                reserva = intentos.reclamar_fase(book, turno, "Atlas", price, micros)
            restantes = disponibles()
            # Nara no ha reservado: su reducción solo puede proceder del saldo común.
            for name in real.perfiles():
                case.assertLess(restantes[name], iniciales[name])
            for fondo in (datos, None):
                case.assertEqual(conectar(fondo), activos)
                case.assertEqual(disponibles(), restantes)
                case.assertEqual(libro(), acreditado)
                with fundadores._locked_project(proyecto.pk) as (book, _):
                    case.assertEqual(intentos.reserva_previa(book, turno), reserva)


def _recorrido(case, carpeta):
    from uuid import uuid4

    from django.contrib.auth import get_user_model
    from kit import planificar
    from servidor.administracion.proyectos import activate
    from servidor.agentes import catalogo, fundadores, piloto_fundadores
    from servidor.agentes.models import FounderEvent
    from servidor.investigacion.acciones import timeline

    titular, otro = [get_user_model().objects.create(username=name, is_active=True, is_superuser=True)
                     for name in ("titular-ficticio", "otro-ficticio")]
    proyecto = activate(user=titular, question="¿Qué ficha de ensayo es esta?", attempt=uuid4())
    servicio = real._servicios(proyecto.pk, titular)
    ajeno = real._servicios(proyecto.pk, otro)
    now = int(time())
    datos = ficha(period_start=now - 60, period_end=now + 3600)
    destino = carpeta / "fundadores"
    pasos, altas = [], []
    rechazo = [PermissionError("unverified_rate")]
    vincular = fundadores.pair_runner
    movimientos = list(timeline(proyecto.pk).values_list("sequence", "kind"))

    def preparar(project_id, *, user, identidades, ficha, now=None, models=None):
        pasos.append("fondo")
        altas.append(dict(project_id=project_id, user=user, identidades=identidades, ficha=ficha))
        if rechazo:
            raise rechazo.pop()
        return _alta_ficticia(project_id, user=user, identidades=identidades, ficha=ficha)

    def emparejar(name, *args, **kwargs):
        pasos.append(name)
        return vincular(name, *args, **kwargs)

    def conectar(directory=destino, **cambios):
        return real.conectado(directory, **dict(dict(user=titular, servicios=servicio, fondo=datos), **cambios))

    def terminal(usuario, *opciones, respuestas=()):
        """Entrada completa de la terminal. Solo se sustituye la contraseña."""
        salida = StringIO()
        argv = ["--proyecto", proyecto.pk, "--directorio", str(destino), *opciones]
        with (patch.dict(os.environ), patch.object(piloto_fundadores, "_signin", return_value=usuario),
              patch.object(real.sys, "stdin", SimpleNamespace(isatty=lambda: True)),
              patch("builtins.input", side_effect=respuestas) as entrada,
              redirect_stdout(salida), redirect_stderr(salida)):
            codigo = real.main(argv)
        return codigo, entrada.call_count, salida.getvalue()

    with (patch.object(real.presupuesto_real, "preparar_fondo", preparar, create=True),
          patch.object(fundadores, "pair_runner", side_effect=emparejar),
          patch.object(real.nan_fundadores, "completar", side_effect=AssertionError("envío"))):
        # Una sesión válida pero ajena al proyecto no recibe ninguna pregunta.
        codigo, preguntas, salida = terminal(otro, respuestas=("CONECTAR CON FONDO", *RESPUESTAS))
        case.assertEqual((codigo, preguntas), (1, 0), salida)
        case.assertIn("Solo el titular del proyecto puede conectar", salida)
        # El titular sí la recibe. Sin confirmación no se prepara nada.
        codigo, preguntas, salida = terminal(titular, respuestas=("",))
        case.assertEqual((codigo, preguntas), (0, 1), salida)

        # Otro titular tampoco llega a preparar identidades por la llamada directa.
        # Tampoco si acompaña su cuenta con los servicios del titular, o al revés.
        for cuenta, servicios in ((otro, ajeno), (otro, servicio), (titular, ajeno)):
            for fondo in (datos, None):
                with case.assertRaises(PermissionError), conectar(user=cuenta, servicios=servicios, fondo=fondo):
                    case.fail("No debe conectar")
            with case.assertRaises(PermissionError):
                real.comprobar(destino, user=cuenta, servicios=servicios)
        case.assertFalse(destino.exists())
        # Sin cuenta, los servicios del titular no bastan para escribir ni diagnosticar.
        # El rechazo precede a las huellas y a los estados: alcanzarlos es un fallo.
        sin_cuenta, existente = carpeta / "sin-cuenta", carpeta / "existente"
        existente.mkdir(mode=0o700)
        with (patch.object(real, "_huellas_previas", side_effect=AssertionError("huellas")),
              patch.object(real, "estados", side_effect=AssertionError("diagnóstico"))):
            for directorio in (sin_cuenta, existente):
                for fondo in (datos, None):
                    with case.assertRaises(PermissionError), conectar(directorio, user=None, fondo=fondo):
                        case.fail("No debe conectar")
                with case.assertRaises(PermissionError):
                    real.comprobar(directorio, user=None, servicios=servicio)
        case.assertFalse(sin_cuenta.exists())
        case.assertEqual(list(existente.iterdir()), [])
        case.assertEqual(pasos, [])
        case.assertEqual(altas, [])
        case.assertEqual(FounderEvent.objects.count(), 0)

        # Un fondo sin acreditar no vincula a nadie ni escribe en el libro.
        with case.assertRaises(PermissionError) as error, conectar():
            case.fail("No debe conectar")
        case.assertEqual(str(error.exception), real.MOTIVOS["unverified_rate"])
        case.assertEqual(pasos, ["fondo"])
        case.assertEqual(FounderEvent.objects.count(), 0)
        ids = altas[0]["identidades"]
        case.assertEqual(ids.keys(), catalogo.FOUNDERS)
        case.assertEqual(len(set(ids.values())), 5)

        # Primera conexión aceptada, con las identidades ya persistidas.
        activos = {name: ids[name] for name in real.perfiles()}
        pasos.clear()
        with conectar() as trabajador:
            case.assertEqual(pasos, ["fondo", "Atlas", "Nara"])
            case.assertEqual(altas[-1], dict(project_id=proyecto.pk, user=titular, identidades=ids, ficha=datos))
            case.assertEqual({n: link.agent_id for n, link in trabajador.links.items()}, activos)
            case.assertEqual(trabajador.paso()["state"], "waiting")
            case.assertTrue(trabajador.estados["identidades"]["ready"])
            case.assertTrue(trabajador.estados["presencia"]["ready"])
            case.assertFalse(trabajador.estados["fondo"]["ready"])
            case.assertFalse(trabajador.estados["permiso"]["ready"])
            case.assertEqual({c["name"]: c["agent_id"] for c in servicio.presencia()}, activos)
        case.assertEqual(real._huellas_previas(titular), ids)
        case.assertEqual(_topes(ids), {clave: datos[clave] for clave in TOPES})
        case.assertEqual(_topes(ids)["individual"], dict(Atlas=4000, Nara=3000))

        # Reinicio en otro proceso, con y sin fondo.
        entrada = json.dumps(dict(carpeta=str(carpeta), proyecto=proyecto.pk, ids=ids, datos=datos))
        reinicio = subprocess.run(
            [sys.executable, "-B", "-c", "from pruebas.test_identidades_15 import _reabrir; _reabrir()", entrada],
            cwd=RAIZ, env=dict(os.environ), capture_output=True, text=True, timeout=90)
        case.assertEqual(reinicio.returncode, 0, reinicio.stderr[-3000:])
        case.assertEqual(servicio.presencia(), [])

        # Ni otro directorio ni un perfil perdido sustituyen a un fundador.
        pasos.clear()
        antes = FounderEvent.objects.count()
        original = "Utiliza el directorio original de los fundadores"
        nuevo = carpeta / "sustitutos"
        with case.assertRaises(real.Impedimento) as error, conectar(nuevo):
            case.fail("No debe conectar")
        case.assertEqual(str(error.exception), original)
        case.assertFalse(any((nuevo / name.lower()).exists() for name in catalogo.FOUNDERS))
        apartado = carpeta / "vega-apartada"
        (destino / "vega").rename(apartado)
        try:
            with case.assertRaises(real.Impedimento) as error, conectar():
                case.fail("No debe conectar")
            case.assertEqual(str(error.exception), original)
            case.assertFalse((destino / "vega").exists())
        finally:
            apartado.rename(destino / "vega")

        # Tampoco otra huella. El mismo perfil se admite con la suya, así que lo único
        # que puede motivar el rechazo, anterior a cualquier apertura, es la esperada.
        falsa = "f" * 64

        def abrir(esperada):
            return real._identificar(destino, dict(Vega=esperada), crear=False, nombres=("Vega",))

        def conectar_sustituida():
            with conectar():
                pass

        case.assertEqual(abrir(ids["Vega"]), dict(Vega=ids["Vega"]))
        por_identidad = _rechazo(lambda: abrir(falsa))
        case.assertEqual(por_identidad, (real.Impedimento, original))
        with patch.object(real, "_huellas_previas", return_value=dict(ids, Vega=falsa)):
            case.assertEqual(_rechazo(conectar_sustituida), por_identidad)
        case.assertEqual(abrir(ids["Vega"]), dict(Vega=ids["Vega"]))
        case.assertEqual(pasos, [])
        case.assertEqual(FounderEvent.objects.count(), antes)

        # Comprobar solo lee, por la función y por la terminal.
        with (patch.object(fundadores, "record_connections", side_effect=AssertionError("presencia")),
              patch.object(planificar, "distribution", side_effect=AssertionError("apertura"))):
            with _sin_escrituras(case, destino):
                identidades, actuales = real.comprobar(destino, user=titular, servicios=servicio)
            with _sin_escrituras(case, destino):
                codigo, preguntas, salida = terminal(titular, "--comprobar")
            ausente = carpeta / "ausente"
            case.assertEqual(real.comprobar(ausente, user=titular, servicios=servicio)[0], {})
        case.assertEqual(identidades, activos)
        case.assertTrue(actuales["identidades"]["ready"])
        case.assertFalse(actuales["presencia"]["ready"])
        case.assertEqual((codigo, preguntas), (0, 0), salida)
        case.assertIn("Comprobación terminada sin envíos", salida)
        for name, agent_id in activos.items():
            case.assertIn(name + " · " + agent_id[:12], salida)
        case.assertNotIn("Vega", salida)
        case.assertFalse(ausente.exists())
        case.assertEqual(pasos, [])
        case.assertEqual(FounderEvent.objects.count(), antes)
    case.assertEqual(list(timeline(proyecto.pk).values_list("sequence", "kind")), movimientos)


if __name__ == "__main__":
    unittest.main()
