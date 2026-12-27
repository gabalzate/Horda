"""La Horda · F01. Contrato privado del transporte NaN con dobles locales.

Solo datos ficticios. Ninguna prueba abre conexiones ni usa credenciales.
La parte con Django se ejecuta en un proceso hijo con su propia base.
"""

from dataclasses import FrozenInstanceError
from importlib.util import find_spec
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from time import monotonic
import unittest
from unittest import mock

from kit.adaptadores import nan_fundadores as nan

MODELO = "deepseek-v4-flash"
USO = dict(input_tokens=12, cache_tokens=3, output_tokens=7)
TEXTO = '{"propuesta": "Comprobar la agenda ficticia"}'


def peticion(**cambios):
    datos = dict(model=MODELO, max_tokens=64, request_id="solicitud-ficticia-1",
                 messages=[dict(role="system", content="Responde con un objeto JSON."),
                           dict(role="user", content="Pregunta ficticia de ensayo.")])
    datos.update(cambios)
    return datos


def respuesta(solicitud, **cambios):
    datos = dict(model=solicitud.model, request_id=solicitud.request_id, content=TEXTO,
                 usage=dict(USO), completa=True, cache_separada=True)
    datos.update(cambios)
    return nan.RespuestaPrivada(**datos)


class CanalLocal(nan.TransportePrivado):
    """Doble local explícito. Registra la solicitud recibida y su hilo."""

    ficticio = True
    local_only = True

    def __init__(self, responder=respuesta):
        self.responder = responder
        self.envios = []

    def __call__(self, solicitud):
        self.envios.append((solicitud, threading.get_ident(), monotonic()))
        return self.responder(solicitud)


def _modos():
    """No desactivar nunca la restricción que imponga el entorno."""
    errores = {"0": RuntimeError, "1": PermissionError}
    return tuple((m, errores[m]) for m in (("1",) if nan.solo_ficticios() else ("0", "1")))


class RequisitosTests(unittest.TestCase):
    def test_requisitos_locales_separados_del_transporte(self):
        pendientes = nan.requisitos_pendientes()
        self.assertIs(type(pendientes), tuple)
        self.assertTrue(pendientes)
        self.assertTrue(all(type(r) is str and r.strip() for r in pendientes))
        self.assertNotIn("http", " ".join(pendientes))
        self.assertEqual(nan.FALTANTES, pendientes)
        motivos = {"0": "Faltan requisitos del transporte real", "1": "Modo solo ficticios"}
        for modo, _ in _modos():
            with self.subTest(modo=modo), mock.patch.dict(os.environ, LA_HORDA_SOLO_FICTICIOS=modo):
                self.assertEqual(nan.estado_produccion(), dict(ready=False, reason=motivos[modo]))

    def test_destino_unico_y_peticion_inmutable(self):
        self.assertEqual(nan.DESTINO, "https://api.nan.builders/v1/chat/completions")
        solicitud = nan.PeticionPrivada(model=MODELO, request_id="r", max_tokens=5, limite=1.0,
                                        messages=(("user", "hola"),))
        self.assertEqual((solicitud.metodo, solicitud.destino), ("POST", nan.DESTINO))
        for campo in ("destino", "metodo", "model", "messages"):
            with self.subTest(campo=campo), self.assertRaises((FrozenInstanceError, AttributeError)):
                setattr(solicitud, campo, "otro")
        with self.assertRaises(TypeError):
            nan.PeticionPrivada(model=MODELO, request_id="r", max_tokens=5, limite=1.0,
                                messages=(), destino="https://otro.example/v1")
        self.assertNotIn("hola", repr(solicitud))


class EnvioPrivadoTests(unittest.TestCase):
    def test_un_envio_en_otro_hilo_con_peticion_local_y_resultado_normalizado(self):
        canal = CanalLocal()
        inicio = monotonic()
        resultado = nan.completar(peticion(), transporte=canal, plazo=30)
        self.assertEqual(resultado, dict(model=MODELO, content=TEXTO, usage=USO))
        self.assertEqual(len(canal.envios), 1)
        solicitud, hilo, instante = canal.envios[0]
        self.assertIs(type(solicitud), nan.PeticionPrivada)
        self.assertNotEqual(hilo, threading.get_ident())
        self.assertEqual((solicitud.metodo, solicitud.destino), ("POST", nan.DESTINO))
        self.assertEqual((solicitud.model, solicitud.request_id, solicitud.max_tokens),
                         (MODELO, "solicitud-ficticia-1", 64))
        self.assertEqual(solicitud.messages, (("system", "Responde con un objeto JSON."),
                                              ("user", "Pregunta ficticia de ensayo.")))
        self.assertGreater(solicitud.limite, instante)
        self.assertLessEqual(solicitud.limite, inicio + 30 + 1)

    def test_sin_marcas_locales_o_con_produccion_se_bloquea_sin_enviar(self):
        class SinLocal(CanalLocal):
            local_only = False

        class SinFicticio(CanalLocal):
            ficticio = None

        class Produccion(CanalLocal):
            produccion = True

        class MarcaNoBooleana(CanalLocal):
            produccion = 0

        class MarcaCalculada(CanalLocal):
            leidas = []

            @property
            def ficticio(self):
                self.leidas.append(1)
                return True

        for modo, error in _modos():
            for tipo in (SinLocal, SinFicticio, Produccion, MarcaNoBooleana, MarcaCalculada, CanalLocal):
                canal = tipo()
                if tipo is CanalLocal:
                    canal.local_only = False  # La instancia tampoco puede retirar la marca.
                with (self.subTest(modo=modo, tipo=tipo.__name__),
                      mock.patch.dict(os.environ, LA_HORDA_SOLO_FICTICIOS=modo)):
                    with self.assertRaises(error):
                        nan.completar(peticion(), transporte=canal)
                    self.assertEqual(canal.envios, [])
        self.assertEqual(MarcaCalculada.leidas, [])

    def test_no_admite_callables_arbitrarios_ni_mock_que_registre_la_peticion(self):
        canal = CanalLocal()
        simulado = mock.Mock(spec=CanalLocal, side_effect=respuesta)
        simulado.ficticio = simulado.local_only = True
        simulado.produccion = False
        envoltorio = mock.Mock(wraps=canal, spec=CanalLocal)

        class Fachada(nan.TransportePrivado):
            ficticio = local_only = True
            __call__ = staticmethod(canal)

        for modo, error in _modos():
            for transporte in (simulado, envoltorio, canal.__call__, Fachada()):
                with (self.subTest(modo=modo, transporte=type(transporte).__name__),
                      mock.patch.dict(os.environ, LA_HORDA_SOLO_FICTICIOS=modo)):
                    with self.assertRaises(error):
                        nan.completar(peticion(), transporte=transporte)
        self.assertEqual(simulado.mock_calls, [])
        self.assertEqual(envoltorio.mock_calls, [])
        self.assertEqual(canal.envios, [])

    def test_canal_privado_rechaza_mezclas_con_receptores_externos(self):
        class CanalMock(mock.Mock, nan.TransportePrivado):
            ficticio = local_only = True

        class CanalMagico(mock.MagicMock, nan.TransportePrivado):
            ficticio = local_only = True

        for modo, error in _modos():
            for tipo in (CanalMock, CanalMagico):
                receptor = CanalLocal()
                canal = tipo(wraps=receptor)
                with (self.subTest(modo=modo, tipo=tipo.__name__),
                      mock.patch.dict(os.environ, LA_HORDA_SOLO_FICTICIOS=modo)):
                    with self.assertRaises(error):
                        nan.completar(peticion(), transporte=canal)
                    self.assertEqual(canal.mock_calls, [])
                    self.assertEqual(receptor.envios, [])

    def test_correlacion_de_modelo_y_solicitud_y_mediciones_ambiguas_quedan_inciertas(self):
        casos = {
            "solicitud": lambda s: respuesta(s, request_id="otra-solicitud"),
            "modelo": lambda s: respuesta(s, model="qwen4-max"),
            "sin_sobre": lambda s: dict(model=s.model, content=TEXTO, usage=dict(USO)),
            "cache_mezclada": lambda s: respuesta(s, cache_separada=False),
            "total": lambda s: respuesta(s, usage=dict(USO, total_tokens=22)),
            "falta_cache": lambda s: respuesta(s, usage=dict(input_tokens=1, output_tokens=2)),
            "booleano": lambda s: respuesta(s, usage=dict(USO, cache_tokens=True)),
            "excede": lambda s: respuesta(s, usage=dict(USO, output_tokens=65)),
            "completa_ambigua": lambda s: respuesta(s, completa=1),
            "incompleta_ambigua": lambda s: respuesta(s, completa=False, usage=dict(USO, extra=1)),
        }
        for nombre, responder in casos.items():
            canal = CanalLocal(responder)
            with self.subTest(caso=nombre):
                with self.assertRaises(nan.ResultadoIncierto) as fallo:
                    nan.completar(peticion(), transporte=canal)
                self.assertIsNone(fallo.exception.usage)
                self.assertIs(fallo.exception.reenviar, False)
                self.assertEqual(len(canal.envios), 1)

    def test_respuesta_incompleta_o_en_el_limite_concilia_sin_texto(self):
        casos = {
            "incompleta": lambda s: respuesta(s, completa=False),
            "limite": lambda s: respuesta(s, usage=dict(USO, output_tokens=64)),
            "sin_texto": lambda s: respuesta(s, content=None),
            "no_json": lambda s: respuesta(s, content="texto libre"),
        }
        for nombre, responder in casos.items():
            canal = CanalLocal(responder)
            with self.subTest(caso=nombre):
                with self.assertRaises(nan.SalidaInvalida) as fallo:
                    nan.completar(peticion(), transporte=canal)
                esperado = dict(USO, output_tokens=64) if nombre == "limite" else USO
                self.assertEqual(fallo.exception.usage, esperado)
                self.assertEqual(len(canal.envios), 1)

    def test_excepcion_del_canal_queda_incierta_sin_filtrar_su_mensaje(self):
        def fallar(solicitud):
            raise ConnectionError("detalle-privado-del-proveedor")

        def medir(solicitud):
            raise nan.SalidaInvalida("truncada", dict(USO))

        for responder in (fallar, medir):
            canal = CanalLocal(responder)
            with self.subTest(responder=responder.__name__):
                with self.assertRaises(nan.ResultadoIncierto) as fallo:
                    nan.completar(peticion(), transporte=canal)
                self.assertIsNone(fallo.exception.usage)
                self.assertNotIn("detalle-privado", str(fallo.exception))
                self.assertIsNone(fallo.exception.__cause__)
                self.assertEqual(len(canal.envios), 1)

    def test_plazo_vencido_descarta_el_resultado_tardio(self):
        liberar, recibido = threading.Event(), threading.Event()

        def lento(solicitud):
            recibido.set()
            liberar.wait(5)
            return respuesta(solicitud)

        canal = CanalLocal(lento)
        inicio = monotonic()
        try:
            with self.assertRaises(nan.ResultadoIncierto) as fallo:
                nan.completar(peticion(), transporte=canal, plazo=0.2)
        finally:
            liberar.set()
        self.assertTrue(recibido.is_set())
        self.assertIsNone(fallo.exception.usage)
        self.assertLess(monotonic() - inicio, 3)
        self.assertLessEqual(canal.envios[0][0].limite, inicio + 0.2 + 0.1)
        self.assertEqual(len(canal.envios), 1)

    def test_cambio_de_marca_tras_comprobar_bloquea_en_el_hilo(self):
        class Revocable(CanalLocal):
            pass

        canal = Revocable()
        vinculo = nan._vinculo_ficticio(canal)
        self.assertIsNotNone(vinculo)
        self.assertTrue(nan.mismo_vinculo(vinculo, nan._vinculo_ficticio(canal)))
        self.assertFalse(nan.mismo_vinculo(vinculo, nan._vinculo_ficticio(Revocable())))
        original = nan._lanzar

        def revocar(objetivo):
            Revocable.local_only = False
            original(objetivo)

        with mock.patch.object(nan, "_lanzar", revocar), self.assertRaises((PermissionError, RuntimeError)):
            nan.completar(peticion(), transporte=canal)
        self.assertEqual(canal.envios, [])


class CompatibilidadTests(unittest.TestCase):
    def test_doble_v1_conserva_el_diccionario_normalizado(self):
        recibidas = []

        def doble(envio):
            recibidas.append(envio)
            return dict(model=envio["model"], content=TEXTO, usage=dict(USO))

        doble.ficticio = True
        self.assertEqual(nan.completar(peticion(), transporte=doble),
                         dict(model=MODELO, content=TEXTO, usage=USO))
        self.assertEqual(recibidas, [peticion()])


@unittest.skipUnless(find_spec("django"), "Falta Django")
class TurnoPrivadoTests(unittest.TestCase):
    def test_turno_con_canal_privado_en_proceso_aislado(self):
        with tempfile.TemporaryDirectory(prefix="contrato-nan-") as raiz:
            resultado = subprocess.run(
                [sys.executable, "-B", "-m", "pruebas.test_contrato_nan_15", raiz],
                cwd=Path(__file__).resolve().parents[1], text=True, capture_output=True, timeout=120,
                env=dict(PATH=os.defpath, TMPDIR=raiz, HOME=raiz, PYTHONUTF8="1",
                         LA_HORDA_SOLO_FICTICIOS="1"))
        self.assertEqual(resultado.returncode, 0, resultado.stdout + resultado.stderr)
        self.assertIn("OK turno privado", resultado.stdout)


def _turno(raiz):
    from pruebas.test_portal_investigacion import _configurar

    _configurar(raiz)
    from django.db import transaction
    from servidor.agentes import turno_fundador

    check = unittest.TestCase()
    original, sustituto = CanalLocal(), CanalLocal()
    vinculo = turno_fundador.comprobar_transporte(original)
    with check.assertRaises(PermissionError):
        turno_fundador.completar_real(peticion(), transporte=sustituto, vinculo=vinculo)
    with transaction.atomic(), check.assertRaises(PermissionError):
        turno_fundador.completar_real(peticion(), transporte=original, vinculo=vinculo)

    class SinLocal(CanalLocal):
        local_only = False

    with check.assertRaises(PermissionError):
        turno_fundador.comprobar_transporte(SinLocal())
    check.assertEqual((original.envios, sustituto.envios), ([], []))

    check.assertEqual(turno_fundador.completar_real(peticion(), transporte=original, vinculo=vinculo),
                      dict(model=MODELO, content=TEXTO, usage=USO))
    incompleto = CanalLocal(lambda s: respuesta(s, completa=False))
    check.assertEqual(turno_fundador.completar_real(peticion(), transporte=incompleto),
                      dict(model=MODELO, content=None, usage=USO))
    check.assertEqual((len(original.envios), len(incompleto.envios)), (1, 1))
    print("OK turno privado")


if __name__ == "__main__":
    if os.environ.get("LA_HORDA_SOLO_FICTICIOS") != "1":
        raise SystemExit("Solo se permite el canal ficticio")
    _turno(Path(sys.argv[1]))
