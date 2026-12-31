"""Pruebas de comportamiento de kit.adaptadores.nan_fundadores.

Solo datos ficticios y transportes inyectados. Ninguna prueba abre
conexiones ni usa credenciales.
"""

import json
import os
import threading
import unittest
from unittest import mock

from kit.adaptadores import nan_fundadores as nan

MODELO = "deepseek-v4-flash"


def peticion(**cambios):
    data = dict(model=MODELO,
                messages=[dict(role="system", content="Responde con un objeto JSON."),
                          dict(role="user", content="Pregunta ficticia de ensayo.")],
                max_tokens=64, request_id="solicitud-ficticia-1")
    data.update(cambios)
    return data


def uso(**cambios):
    data = dict(input_tokens=12, cache_tokens=3, output_tokens=7)
    data.update(cambios)
    return data


class Doble:
    """Transporte ficticio que registra cada invocación."""

    ficticio = True
    produccion = False

    def __init__(self, respuesta=None, error=None, espera=None):
        self.llamadas = []
        self.respuesta = respuesta
        self.error = error
        self.espera = espera

    def __call__(self, peticion):
        self.llamadas.append(peticion)
        if self.espera is not None:
            self.espera.wait(5)
        if self.error is not None:
            raise self.error
        return self.respuesta


def respuesta(**cambios):
    data = dict(model=MODELO, content=json.dumps({"sequence": 1}), usage=uso())
    data.update(cambios)
    return data


class EntornoTests(unittest.TestCase):
    """Restaura el entorno al terminar sin retirar restricciones heredadas.

    Si el supervisor impone ``LA_HORDA_SOLO_FICTICIOS=1`` se conserva. Las
    pruebas solo pueden endurecer el modo, nunca relajarlo.
    """

    def setUp(self):
        parche = mock.patch.dict(os.environ)
        parche.start()
        self.addCleanup(parche.stop)

    def bloqueo_produccion(self):
        """Error esperado al intentar producción según el modo vigente."""
        return PermissionError if nan.solo_ficticios() else RuntimeError


class CompletarTests(EntornoTests):
    def test_un_unico_envio_con_resultado_normalizado(self):
        doble = Doble(respuesta())
        resultado = nan.completar(peticion(), transporte=doble)
        self.assertEqual(resultado, respuesta())
        self.assertEqual(len(doble.llamadas), 1)
        self.assertEqual(doble.llamadas[0], peticion())
        self.assertEqual(set(doble.llamadas[0]), {"model", "messages", "max_tokens", "request_id"})

    def test_el_contenido_no_se_interpreta(self):
        texto = '{"b": [1, 2], "a": "x"}'
        resultado = nan.completar(peticion(), transporte=Doble(respuesta(content=texto)))
        self.assertEqual(resultado["content"], texto)
        self.assertIs(type(resultado["content"]), str)

    def test_el_transporte_recibe_una_copia(self):
        original = peticion()

        def transporte(p):
            p["messages"].clear()
            return respuesta()

        transporte.ficticio = True
        nan.completar(original, transporte=transporte)
        self.assertEqual(original, peticion())

    def test_otro_modelo_del_modo(self):
        doble = Doble(respuesta(model="qwen4-max"))
        resultado = nan.completar(peticion(model="qwen4-max"), transporte=doble)
        self.assertEqual(resultado["model"], "qwen4-max")

    def test_transporte_obligatorio(self):
        with self.assertRaises(TypeError):
            nan.completar(peticion())
        with self.assertRaises(ValueError):
            nan.completar(peticion(), transporte=None)


class PeticionTests(EntornoTests):
    def rechaza(self, data):
        doble = Doble(respuesta())
        with self.assertRaises(ValueError):
            nan.completar(data, transporte=doble)
        self.assertEqual(doble.llamadas, [])

    def test_campos_extra_o_ausentes(self):
        self.rechaza(peticion(tools=[]))
        data = peticion()
        del data["request_id"]
        self.rechaza(data)
        self.rechaza([peticion()])

    def test_modelo_ajeno(self):
        for model in ("gpt-ficticio", "", None, "DeepSeek-v4-flash"):
            with self.subTest(model=model):
                self.rechaza(peticion(model=model))

    def test_max_tokens(self):
        for value in (0, -1, True, 1.5, "64", 2**31, None):
            with self.subTest(value=value):
                self.rechaza(peticion(max_tokens=value))

    def test_request_id(self):
        for value in ("", "   ", "a" * 129, "a\0b", 7, None):
            with self.subTest(value=value):
                self.rechaza(peticion(request_id=value))

    def test_mensajes(self):
        casos = ([], "hola", [dict(role="tool", content="x")],
                 [dict(role="user", content="")], [dict(role="user", content=["x"])],
                 [dict(role="user", content="x", name="Atlas")], [dict(role="user")],
                 [("user", "x")], [dict(role="user", content="a\0b")])
        for messages in casos:
            with self.subTest(messages=messages):
                self.rechaza(peticion(messages=messages))

    def test_plazo(self):
        for value in (0, -1, True, float("nan"), float("inf"), "5"):
            with self.subTest(value=value):
                doble = Doble(respuesta())
                with self.assertRaises(ValueError):
                    nan.completar(peticion(), transporte=doble, plazo=value)
                self.assertEqual(doble.llamadas, [])


class IncertidumbreTests(EntornoTests):
    def incierto(self, doble, **opciones):
        with self.assertRaises(nan.ResultadoIncierto) as ctx:
            nan.completar(peticion(), transporte=doble, **opciones)
        self.assertIsNone(ctx.exception.usage)
        self.assertIs(ctx.exception.reenviar, False)
        self.assertEqual(len(doble.llamadas), 1)
        return ctx.exception

    def test_fallo_del_transporte_sin_reintento(self):
        error = self.incierto(Doble(error=ConnectionError("detalle-secreto-ficticio")))
        self.assertNotIn("secreto", str(error))
        self.assertIsNone(error.__cause__)

    def test_plazo_vencido_durante_la_espera(self):
        """Reloj controlado: el plazo vence con el transporte ya en curso."""
        reloj = mock.Mock(return_value=10)
        liberar, iniciado, terminado = threading.Event(), threading.Event(), threading.Event()
        self.addCleanup(liberar.set)
        llamadas, esperas = [], []

        def lento(p):
            try:
                llamadas.append(p)
                iniciado.set()
                liberar.wait(5)
                return respuesta()
            finally:
                terminado.set()

        lento.ficticio = True

        def esperar(evento, segundos):
            esperas.append(segundos)
            # Sincronización explícita: el envío ya comenzó antes de vencer.
            self.assertTrue(iniciado.wait(5))
            reloj.return_value = 13
            return False

        with mock.patch.object(nan, "monotonic", reloj), \
                mock.patch.object(nan, "_esperar", esperar):
            with self.assertRaises(nan.ResultadoIncierto) as ctx:
                nan.completar(peticion(), transporte=lento, plazo=2)
            self.assertIsNone(ctx.exception.usage)
            self.assertIs(ctx.exception.reenviar, False)
            self.assertEqual(esperas, [2])
            # La respuesta tardía se descarta sin reenvío.
            liberar.set()
            self.assertTrue(terminado.wait(5))
        self.assertEqual(llamadas, [peticion()])

    def test_plazo_vencido_antes_del_envio_no_invoca_el_transporte(self):
        """Si el hilo arranca tras el vencimiento, el transporte no se llama."""
        reloj = mock.Mock(return_value=10)
        doble = Doble(respuesta())

        def lanzar_tarde(objetivo):
            reloj.return_value = 13
            objetivo()

        with mock.patch.object(nan, "monotonic", reloj), \
                mock.patch.object(nan, "_lanzar", lanzar_tarde):
            with self.assertRaises(nan.ResultadoIncierto) as ctx:
                nan.completar(peticion(), transporte=doble, plazo=2)
        self.assertIsNone(ctx.exception.usage)
        self.assertIs(ctx.exception.reenviar, False)
        self.assertEqual(doble.llamadas, [])

    def test_arranque_demorado_dentro_del_plazo_no_depende_de_la_carga(self):
        """Una planificación lenta sin avance del reloj controlado no vence."""
        reloj = mock.Mock(return_value=10)
        doble = Doble(respuesta())
        pendientes = []

        def lanzar_diferido(objetivo):
            pendientes.append(objetivo)

        def esperar(evento, segundos):
            self.assertEqual(segundos, 2)
            hilo = threading.Thread(target=pendientes.pop())
            hilo.start()
            hilo.join(5)
            return evento.wait(0)

        with mock.patch.object(nan, "monotonic", reloj), \
                mock.patch.object(nan, "_lanzar", lanzar_diferido), \
                mock.patch.object(nan, "_esperar", esperar):
            resultado = nan.completar(peticion(), transporte=doble, plazo=2)
        self.assertEqual(resultado, respuesta())
        self.assertEqual(len(doble.llamadas), 1)

    def test_espera_que_afirma_fin_sin_registro_queda_incierta(self):
        reloj = mock.Mock(return_value=10)
        doble = Doble(respuesta())
        with mock.patch.object(nan, "monotonic", reloj), \
                mock.patch.object(nan, "_lanzar", lambda objetivo: None), \
                mock.patch.object(nan, "_esperar", lambda evento, segundos: True):
            with self.assertRaises(nan.ResultadoIncierto) as ctx:
                nan.completar(peticion(), transporte=doble, plazo=2)
        self.assertIsNone(ctx.exception.usage)
        self.assertEqual(doble.llamadas, [])

    def test_modelo_ajeno_en_respuesta(self):
        self.incierto(Doble(respuesta(model="qwen4-max")))
        self.incierto(Doble(respuesta(model=None)))

    def test_resultado_no_normalizado(self):
        self.incierto(Doble(None))
        self.incierto(Doble("texto"))
        self.incierto(Doble(dict(respuesta(), url="https://ejemplo.invalid")))
        data = respuesta()
        del data["usage"]
        self.incierto(Doble(data))

    def test_medicion_ambigua(self):
        casos = (None, {}, dict(uso(), total_tokens=22), {"input_tokens": 1, "output_tokens": 1},
                 uso(input_tokens=True), uso(cache_tokens=-1), uso(output_tokens=1.0),
                 uso(input_tokens="12"), uso(cache_tokens=2**63))
        for medida in casos:
            with self.subTest(medida=medida):
                self.incierto(Doble(respuesta(usage=medida)))

    def test_salida_por_encima_del_tope(self):
        self.incierto(Doble(respuesta(usage=uso(output_tokens=65))))

    def test_texto_sin_salida_medida(self):
        self.incierto(Doble(respuesta(usage=uso(output_tokens=0))))


class SalidaInvalidaTests(EntornoTests):
    def invalida(self, content, medida=None):
        medida = medida or uso()
        doble = Doble(respuesta(content=content, usage=medida))
        with self.assertRaises(nan.SalidaInvalida) as ctx:
            nan.completar(peticion(), transporte=doble)
        self.assertEqual(ctx.exception.usage, medida)
        self.assertIs(ctx.exception.reenviar, False)
        self.assertEqual(len(doble.llamadas), 1)

    def test_truncada_al_tope(self):
        self.invalida(json.dumps({"a": 1}), uso(output_tokens=64))

    def test_json_incompleto(self):
        self.invalida('{"sequence": 1')

    def test_no_es_objeto(self):
        self.invalida("[1, 2]")
        self.invalida('"texto"')

    def test_json_no_estricto(self):
        self.invalida('{"a": NaN}')
        self.invalida('{"a": 1, "a": 2}')

    def test_claves_unicas_en_cada_objeto_anidado(self):
        self.invalida('{"a": {"x": 0, "x": 1}}')
        self.assertTrue(nan._objeto_json('{"a": {"x": 0}, "b": {"x": 1}}'))

    def test_contenido_no_textual(self):
        self.invalida({"sequence": 1})
        self.invalida("")
        self.invalida("   ", uso(output_tokens=0))


class SoloFicticiosTests(EntornoTests):
    def test_bloquea_transportes_no_marcados(self):
        os.environ["LA_HORDA_SOLO_FICTICIOS"] = "1"
        llamadas = []

        def anonimo(p):
            llamadas.append(p)
            return respuesta()

        with self.assertRaises(PermissionError):
            nan.completar(peticion(), transporte=anonimo)
        self.assertEqual(llamadas, [])

    def test_bloquea_produccion_aunque_se_marque_ficticia(self):
        os.environ["LA_HORDA_SOLO_FICTICIOS"] = "1"
        doble = Doble(respuesta())
        doble.produccion = True
        with self.assertRaises(PermissionError):
            nan.completar(peticion(), transporte=doble)
        self.assertEqual(doble.llamadas, [])
        with self.assertRaises(PermissionError):
            nan.completar(peticion(), transporte=nan.transporte_produccion)

    def test_admite_doble_ficticio(self):
        os.environ["LA_HORDA_SOLO_FICTICIOS"] = "1"
        self.assertEqual(nan.completar(peticion(), transporte=Doble(respuesta())), respuesta())


class ProduccionTests(EntornoTests):
    def test_sin_identificacion_ficticia_inequivoca_no_envia(self):
        class MarcaIlegible(Doble):
            @property
            def ficticio(self):
                raise RuntimeError("detalle-privado-ficticio")

        sin_marca = []

        def transporte(datos):
            sin_marca.append(datos)
            return respuesta()

        ambiguo = Doble(respuesta())
        ambiguo.ficticio = 1
        ilegible = MarcaIlegible(respuesta())
        for candidato in (transporte, ambiguo, ilegible):
            with self.subTest(candidato=candidato), self.assertRaises(self.bloqueo_produccion()) as ctx:
                nan.completar(peticion(), transporte=candidato)
            self.assertNotIn("detalle-privado", str(ctx.exception))
        self.assertEqual(sin_marca, [])
        self.assertEqual(ambiguo.llamadas, [])
        self.assertEqual(ilegible.llamadas, [])

    def test_transporte_real_bloqueado(self):
        esperado = self.bloqueo_produccion()
        with self.assertRaises(esperado):
            nan.transporte_produccion(peticion())
        with self.assertRaises(esperado):
            nan.completar(peticion(), transporte=nan.transporte_produccion)
        doble = Doble(respuesta())
        doble.produccion = True
        with self.assertRaises(esperado):
            nan.completar(peticion(), transporte=doble)
        self.assertEqual(doble.llamadas, [])
        os.environ["LA_HORDA_SOLO_FICTICIOS"] = "1"
        with self.assertRaises(PermissionError):
            nan.transporte_produccion(peticion())

    def test_estado_sin_conectar(self):
        for modo in (None, "1"):
            with self.subTest(modo=modo):
                if modo:
                    os.environ["LA_HORDA_SOLO_FICTICIOS"] = modo
                estado = nan.estado_produccion()
                self.assertEqual(set(estado), {"ready", "reason"})
                self.assertIs(estado["ready"], False)
                self.assertTrue(estado["reason"])

    def test_faltantes_documentados_sin_datos_inventados(self):
        self.assertTrue(nan.FALTANTES)
        texto = " ".join(nan.FALTANTES)
        self.assertNotIn("http", texto)
        from servidor.administracion.modelos_plan import MODELS
        self.assertEqual(nan.MODELOS, frozenset(MODELS))


class IntegracionP01Tests(unittest.TestCase):
    def test_plazo_fuera_del_intervalo_del_sistema_no_envia(self):
        doble = Doble(respuesta())
        for plazo in (threading.TIMEOUT_MAX + 1, 10**400):
            with self.subTest(plazo=plazo), self.assertRaises(ValueError):
                nan.completar(peticion(), transporte=doble, plazo=plazo)
        self.assertEqual(doble.llamadas, [])

    def test_respuesta_justo_al_vencimiento_queda_incierta(self):
        reloj = mock.Mock(return_value=10)

        def responder(datos):
            reloj.return_value = 12
            return respuesta()

        doble = mock.Mock(side_effect=responder, ficticio=True, produccion=False)
        with mock.patch.object(nan, "monotonic", reloj):
            with self.assertRaises(nan.ResultadoIncierto) as fallo:
                nan.completar(peticion(), transporte=doble, plazo=2)
        doble.assert_called_once_with(peticion())
        self.assertIsNone(fallo.exception.usage)
        self.assertFalse(fallo.exception.reenviar)

    def test_el_transporte_no_puede_cambiar_el_tope(self):
        def responder(datos):
            datos["max_tokens"] = 128
            return respuesta(usage=uso(output_tokens=64))

        doble = mock.Mock(side_effect=responder, ficticio=True, produccion=False)
        with self.assertRaises(nan.SalidaInvalida) as fallo:
            nan.completar(peticion(), transporte=doble)
        doble.assert_called_once()
        self.assertEqual(fallo.exception.usage, uso(output_tokens=64))

    def test_resultado_ajeno_no_puede_convertirse_en_medicion_al_copiar(self):
        class Ajeno:
            def __deepcopy__(self, memo):
                return uso()

        doble = Doble(respuesta(usage=Ajeno()))
        with self.assertRaises(nan.ResultadoIncierto) as fallo:
            nan.completar(peticion(), transporte=doble)
        self.assertIsNone(fallo.exception.usage)
        self.assertEqual(len(doble.llamadas), 1)

    def test_medicion_aislada_con_cache_cero_explicita(self):
        medida = uso(cache_tokens=0)
        doble = Doble(respuesta(usage=medida))
        resultado = nan.completar(peticion(), transporte=doble)
        medida["cache_tokens"] = 99
        self.assertEqual(resultado["usage"], uso(cache_tokens=0))

    def test_peticion_no_codificable_sin_envio(self):
        doble = Doble(respuesta())
        for datos in (peticion(request_id="\ud800"),
                      peticion(messages=[dict(role="user", content="ensayo\udfff")])):
            with self.assertRaises(ValueError):
                nan.completar(datos, transporte=doble)
        self.assertEqual(doble.llamadas, [])

    def test_json_no_representable_conserva_medicion(self):
        for texto in ('{"n":1e999}', r'{"a":[{"\ud800":1}]}', r'{"a":"\udfff"}'):
            doble = Doble(respuesta(content=texto))
            with self.subTest(texto=texto), self.assertRaises(nan.SalidaInvalida) as fallo:
                nan.completar(peticion(), transporte=doble)
            self.assertEqual(fallo.exception.usage, uso())
            self.assertEqual(len(doble.llamadas), 1)

    def test_no_sigue_redirecciones_ni_acepta_herramientas(self):
        for campo in ("redirect", "tool_calls", "finish_reason"):
            doble = Doble(respuesta(**{campo: "dato-ficticio"}))
            with self.subTest(campo=campo), self.assertRaises(nan.ResultadoIncierto):
                nan.completar(peticion(), transporte=doble)
            self.assertEqual(len(doble.llamadas), 1)


class EntornoHeredadoTests(unittest.TestCase):
    def test_setup_conserva_la_restriccion_impuesta(self):
        with mock.patch.dict(os.environ, {"LA_HORDA_SOLO_FICTICIOS": "1"}):
            caso = CompletarTests("test_otro_modelo_del_modo")
            caso.setUp()
            try:
                self.assertEqual(os.environ.get("LA_HORDA_SOLO_FICTICIOS"), "1")
                self.assertTrue(nan.solo_ficticios())
                self.assertIs(caso.bloqueo_produccion(), PermissionError)
            finally:
                caso.doCleanups()
            self.assertEqual(os.environ.get("LA_HORDA_SOLO_FICTICIOS"), "1")

    def test_los_dobles_de_ensayo_estan_marcados(self):
        self.assertIs(Doble.ficticio, True)
        self.assertIs(Doble.produccion, False)


class SalidaInvalidaDelTransporteTests(EntornoTests):
    """El transporte detecta al normalizar una respuesta truncada con uso conocido."""

    def truncada(self, medida, motivo="Respuesta truncada detalle-secreto-ficticio"):
        return Doble(error=nan.SalidaInvalida(motivo, medida))

    def test_no_concilia_pares_ni_contadores_duplicados_al_truncarse(self):
        pares = list(uso().items())
        for medida in (pares, pares + [("cache_tokens", 0)], tuple(pares)):
            doble = self.truncada(medida)
            with self.subTest(medida=medida), self.assertRaises(nan.ResultadoIncierto) as ctx:
                nan.completar(peticion(), transporte=doble)
            self.assertIsNone(ctx.exception.usage)
            self.assertIs(ctx.exception.reenviar, False)
            self.assertEqual(len(doble.llamadas), 1)

    def test_conserva_la_medicion_y_no_reenvia(self):
        doble = self.truncada(uso(output_tokens=64))
        with self.assertRaises(nan.SalidaInvalida) as ctx:
            nan.completar(peticion(), transporte=doble)
        self.assertEqual(ctx.exception.usage, uso(output_tokens=64))
        self.assertIs(ctx.exception.reenviar, False)
        self.assertNotIn("secreto", str(ctx.exception))
        self.assertIsNone(ctx.exception.__cause__)
        self.assertEqual(len(doble.llamadas), 1)

    def test_conciliacion_sin_reenvio(self):
        """Un ejecutor ficticio concilia la reserva con la medición del fallo."""
        doble = self.truncada(uso(input_tokens=20, cache_tokens=5, output_tokens=64))
        reserva = dict(reservation_id="reserva-ficticia-1", estado="reservada", usage=None)

        def turno():
            try:
                return nan.completar(peticion(), transporte=doble)
            except nan.FalloEnvio as fallo:
                if fallo.usage is None:
                    reserva["estado"] = "retenida"
                else:
                    reserva.update(estado="conciliada", usage=fallo.usage)
                if fallo.reenviar:
                    return nan.completar(peticion(), transporte=doble)
                return None

        self.assertIsNone(turno())
        self.assertEqual(reserva, dict(reservation_id="reserva-ficticia-1", estado="conciliada",
                                       usage=uso(input_tokens=20, cache_tokens=5, output_tokens=64)))
        self.assertEqual(len(doble.llamadas), 1)

    def test_medicion_copiada_y_aislada(self):
        medida = uso()
        error = nan.SalidaInvalida("truncada", medida)
        doble = Doble(error=error)
        with self.assertRaises(nan.SalidaInvalida) as ctx:
            nan.completar(peticion(), transporte=doble)
        self.assertIsNot(ctx.exception, error)
        error.usage["output_tokens"] = 1
        self.assertEqual(ctx.exception.usage, uso())

    def test_medicion_ambigua_queda_incierta(self):
        casos = (dict(uso(), total_tokens=22), {"input_tokens": 1, "output_tokens": 1},
                 uso(input_tokens=True), uso(cache_tokens=-1), uso(output_tokens=1.0),
                 uso(output_tokens=65), {})
        for medida in casos:
            doble = self.truncada(medida)
            with self.subTest(medida=medida), self.assertRaises(nan.ResultadoIncierto) as ctx:
                nan.completar(peticion(), transporte=doble)
            self.assertIsNone(ctx.exception.usage)
            self.assertEqual(len(doble.llamadas), 1)

    def test_medicion_sustituida_tras_construir_queda_incierta(self):
        class Ajeno:
            def __deepcopy__(self, memo):
                return uso()

        class Lanza:
            @property
            def usage(self):
                raise RuntimeError("detalle-secreto-ficticio")

        for valor in (None, Ajeno(), [("input_tokens", 1)]):
            error = nan.SalidaInvalida("truncada", uso())
            error.usage = valor
            doble = Doble(error=error)
            with self.subTest(valor=valor), self.assertRaises(nan.ResultadoIncierto) as ctx:
                nan.completar(peticion(), transporte=doble)
            self.assertIsNone(ctx.exception.usage)

        class Hostil(Lanza, nan.SalidaInvalida):
            def __init__(self):
                Exception.__init__(self, "hostil")

        doble = Doble(error=Hostil())
        with self.assertRaises(nan.ResultadoIncierto) as ctx:
            nan.completar(peticion(), transporte=doble)
        self.assertNotIn("secreto", str(ctx.exception))
        self.assertEqual(len(doble.llamadas), 1)

    def test_el_transporte_no_amplia_el_tope_antes_de_fallar(self):
        def transporte(datos):
            datos["max_tokens"] = 128
            raise nan.SalidaInvalida("truncada", uso(output_tokens=100))

        transporte.ficticio = True
        with self.assertRaises(nan.ResultadoIncierto):
            nan.completar(peticion(), transporte=transporte)

    def test_salida_invalida_fuera_de_plazo_queda_incierta(self):
        reloj = mock.Mock(return_value=10)

        def transporte(datos):
            reloj.return_value = 12
            raise nan.SalidaInvalida("truncada", uso())

        doble = mock.Mock(side_effect=transporte, ficticio=True, produccion=False)
        with mock.patch.object(nan, "monotonic", reloj):
            with self.assertRaises(nan.ResultadoIncierto) as ctx:
                nan.completar(peticion(), transporte=doble, plazo=2)
        self.assertIsNone(ctx.exception.usage)
        doble.assert_called_once()

    def test_otros_fallos_del_transporte_siguen_inciertos(self):
        for error in (nan.ResultadoIncierto("detalle-secreto-ficticio"),
                      nan.FalloEnvio("detalle-secreto-ficticio", uso()),
                      ValueError("detalle-secreto-ficticio")):
            doble = Doble(error=error)
            with self.subTest(error=type(error).__name__), \
                    self.assertRaises(nan.ResultadoIncierto) as ctx:
                nan.completar(peticion(), transporte=doble)
            self.assertIsNone(ctx.exception.usage)
            self.assertNotIn("secreto", str(ctx.exception))
            self.assertEqual(len(doble.llamadas), 1)


class LimitesDelEnvioTests(EntornoTests):
    def test_marca_de_produccion_ilegible_no_equivale_a_ausente(self):
        class MarcaIlegible(Doble):
            @property
            def produccion(self):
                raise AttributeError("detalle-ficticio")

        doble = MarcaIlegible(respuesta())
        with self.assertRaises(self.bloqueo_produccion()):
            nan.completar(peticion(), transporte=doble)
        self.assertEqual(doble.llamadas, [])

    def test_metodo_marcado_no_oculta_produccion_de_su_instancia(self):
        class Simulado(Doble):
            produccion = True

            def enviar(self, datos):
                return self(datos)

            enviar.ficticio = True

        doble = Simulado(respuesta())
        with self.assertRaises(self.bloqueo_produccion()):
            nan.completar(peticion(), transporte=doble.enviar)
        self.assertEqual(doble.llamadas, [])

    def test_revalida_el_transporte_al_arrancar_el_hilo(self):
        doble = Doble(respuesta())

        def cambiar(objetivo):
            doble.produccion = True
            objetivo()

        with mock.patch.object(nan, "_lanzar", cambiar):
            with self.assertRaises(self.bloqueo_produccion()):
                nan.completar(peticion(), transporte=doble)
        self.assertEqual(doble.llamadas, [])

    def test_fallo_de_espera_impide_un_envio_pendiente(self):
        doble = Doble(respuesta())
        pendientes = []
        fallo = RuntimeError("detalle-ficticio")
        with mock.patch.object(nan, "_lanzar", pendientes.append), \
                mock.patch.object(nan, "_esperar", side_effect=fallo):
            with self.assertRaises(nan.ResultadoIncierto) as ctx:
                nan.completar(peticion(), transporte=doble)
            pendientes.pop()()
        self.assertIsNone(ctx.exception.usage)
        self.assertIs(ctx.exception.reenviar, False)
        self.assertNotIn("detalle-ficticio", str(ctx.exception))
        self.assertEqual(doble.llamadas, [])

    def test_no_se_puede_completar_la_medicion_despues_del_envio(self):
        datos = respuesta()
        del datos["usage"]["cache_tokens"]
        doble = Doble(datos)

        def lanzar(objetivo):
            objetivo()
            datos["usage"]["cache_tokens"] = 0

        with mock.patch.object(nan, "_lanzar", lanzar):
            with self.assertRaises(nan.ResultadoIncierto) as ctx:
                nan.completar(peticion(), transporte=doble)
        self.assertIsNone(ctx.exception.usage)
        self.assertEqual(doble.llamadas, [peticion()])

    def test_la_respuesta_queda_aislada_antes_de_terminar_la_espera(self):
        datos = respuesta()
        doble = Doble(datos)

        def lanzar(objetivo):
            objetivo()
            datos["content"] = "{}"
            datos["usage"]["input_tokens"] = 99

        with mock.patch.object(nan, "_lanzar", lanzar):
            resultado = nan.completar(peticion(), transporte=doble)
        self.assertEqual(resultado, respuesta())
        self.assertEqual(doble.llamadas, [peticion()])


_LIMITES = dict(estimated_minutes=5, estimated_tokens=1000, margin=100)
_AGENTE = "agente-ficticio"


def encargo():
    return dict(
        status="open", already_submitted=False, receipt_recovery=None,
        next_action=dict(code="redactar_propuesta"),
        project_id="proyecto-ficticio", event_id="evento-ficticio",
        objective=dict(question_id="P1", question="Pregunta ficticia de ensayo",
                       general="Objetivo general ficticio", specific=["Objetivo específico ficticio"]),
        criteria="Criterio ficticio",
        allowed_context=dict(role="round_proposal", sources="solo_encargo", task_id="tarea-ficticia",
                             task_version="t1", target_version="V1", background="",
                             budget=dict(_LIMITES)))


def permiso():
    return dict(status="open", inference_authorized=False,
                origin=dict(kind="administrator", depth=0), question_id="P1",
                project_id="proyecto-ficticio", event_id="evento-ficticio", target_version="V1",
                task_id="tarea-ficticia", task_version="t1", execution_id="ejecucion-ficticia",
                limits=dict(_LIMITES))


class Reclamacion:
    """Reclamación ficticia del anfitrión que registra cada intento reclamado."""

    def __init__(self):
        self.llamadas = []

    def __call__(self, project_id, *, request_id):
        from types import SimpleNamespace

        self.llamadas.append((project_id, request_id))
        scope = {k: v for k, v in permiso().items()
                 if k in ("project_id", "event_id", "target_version", "task_id", "task_version",
                          "execution_id")}
        return SimpleNamespace(state="enviando", holder_id=_AGENTE, request_id=request_id,
                               reservation_id="reserva-ficticia-1", run_id="turno-ficticio-1",
                               permission_sequence=1, **scope)


class ProveedorDinamico:
    """Doble local del piloto que puede anunciar producción por ``__getattr__``."""

    local_only = True
    provider = "ensayo-local"
    model = "modelo-ficticio"

    def __init__(self, anuncia=False, falla=None):
        self.anuncia = anuncia
        self.falla = falla
        self.completas = []
        self.recuperadas = []

    def complete(self, request):
        self.completas.append(request)
        raise ConnectionError("detalle-secreto-ficticio")

    def retrieve(self, correlation):
        self.recuperadas.append(correlation)
        return None

    def __getattr__(self, name):
        if name == "produccion":
            if self.falla is not None:
                raise self.falla
            return self.anuncia
        raise AttributeError(name)


class ModeloLocalSinProduccionTests(EntornoTests):
    """P01 · El adaptador del piloto no admite producción anunciada dinámicamente."""

    def setUp(self):
        super().setUp()
        from kit.adaptadores import modelos
        self.modelos = modelos

    def adaptador(self, proveedor, reclamar):
        return self.modelos.ModelAdapter(proveedor, reclamar, agent_id=_AGENTE)

    def rechaza_al_crear(self, proveedor):
        reclamar = Reclamacion()
        with self.assertRaises(ValueError) as ctx:
            self.adaptador(proveedor, reclamar)
        self.assertNotIn("secreto", str(ctx.exception))
        self.assertEqual(reclamar.llamadas, [])
        self.assertEqual(proveedor.completas, [])
        self.assertEqual(proveedor.recuperadas, [])

    def test_produccion_dinamica_rechazada_al_crear(self):
        for modo in (None, "1"):
            with self.subTest(modo=modo):
                if modo:
                    os.environ["LA_HORDA_SOLO_FICTICIOS"] = modo
                self.rechaza_al_crear(ProveedorDinamico(anuncia=True))

    def test_marca_dinamica_ambigua_o_ilegible_rechazada(self):
        os.environ["LA_HORDA_SOLO_FICTICIOS"] = "1"
        for proveedor in (ProveedorDinamico(anuncia=1), ProveedorDinamico(anuncia=None),
                          ProveedorDinamico(falla=RuntimeError("detalle-secreto-ficticio"))):
            with self.subTest(proveedor=proveedor.__dict__):
                self.rechaza_al_crear(proveedor)

        class PropiedadIlegible(ProveedorDinamico):
            @property
            def produccion(self):
                raise AttributeError("detalle-secreto-ficticio")

        self.rechaza_al_crear(PropiedadIlegible())

    def test_produccion_anunciada_tras_crear_no_reclama_ni_envia(self):
        os.environ["LA_HORDA_SOLO_FICTICIOS"] = "1"
        proveedor, reclamar = ProveedorDinamico(), Reclamacion()
        adaptador = self.adaptador(proveedor, reclamar)
        proveedor.anuncia = True
        with self.assertRaises(PermissionError):
            adaptador.propose(encargo(), permission=permiso(), request_id="solicitud-ficticia-1")
        self.assertEqual(reclamar.llamadas, [])
        self.assertEqual(proveedor.completas, [])
        self.assertIsNone(adaptador.pending)

    def test_produccion_anunciada_durante_la_reclamacion_conserva_la_reserva(self):
        proveedor, base = ProveedorDinamico(), Reclamacion()

        def reclamar(project_id, *, request_id):
            intento = base(project_id, request_id=request_id)
            proveedor.anuncia = True
            return intento

        adaptador = self.adaptador(proveedor, reclamar)
        resultado = adaptador.propose(encargo(), permission=permiso(), request_id="solicitud-ficticia-1")
        self.assertEqual(len(base.llamadas), 1)
        self.assertEqual(proveedor.completas, [])
        self.assertEqual(resultado["state"], "uncertain")
        self.assertEqual(resultado["reservation_id"], "reserva-ficticia-1")
        self.assertIsNone(resultado["accounting"]["measured"])
        self.assertIs(resultado["accounting"]["pending"], True)

    def test_produccion_anunciada_antes_de_recuperar_no_consulta(self):
        proveedor, reclamar = ProveedorDinamico(), Reclamacion()
        adaptador = self.adaptador(proveedor, reclamar)
        resultado = adaptador.propose(encargo(), permission=permiso(), request_id="solicitud-ficticia-1")
        self.assertEqual(resultado["state"], "uncertain")
        self.assertEqual(len(reclamar.llamadas), 1)
        self.assertEqual(len(proveedor.completas), 1)
        self.assertIsNotNone(adaptador.pending)
        proveedor.anuncia = True
        self.assertIsNone(adaptador.recover("solicitud-ficticia-1"))
        self.assertEqual(proveedor.recuperadas, [])
        # Sin reenvío: la reserva sigue retenida y el turno no se reclama de nuevo.
        self.assertIsNotNone(adaptador.pending)
        with self.assertRaises(PermissionError):
            adaptador.propose(encargo(), permission=permiso(), request_id="solicitud-ficticia-2")
        self.assertEqual(len(reclamar.llamadas), 1)
        self.assertEqual(len(proveedor.completas), 1)


class OperacionesDeEnsayoTests(EntornoTests):
    def test_formato_invalido_tras_el_envio_mantiene_la_incertidumbre(self):
        sin_cache = dict(input_tokens=12, output_tokens=7)
        for datos in (respuesta(model="qwen4-max"), respuesta(usage=sin_cache),
                      respuesta(finish_reason="length")):
            doble = Doble(datos)
            with self.subTest(datos=datos), self.assertRaises(ValueError) as fallo:
                nan.completar(peticion(), transporte=doble)
            self.assertIsInstance(fallo.exception, nan.ResultadoIncierto)
            self.assertIsNone(fallo.exception.usage)
            self.assertIs(fallo.exception.reenviar, False)
            self.assertEqual(doble.llamadas, [peticion()])

    def test_marca_ficticia_no_oculta_la_operacion_de_produccion(self):
        from functools import partial

        os.environ["LA_HORDA_SOLO_FICTICIOS"] = "1"
        llamadas = []

        def enviar(datos):
            llamadas.append(datos)
            return respuesta()

        enviar.produccion = True

        class Fachada:
            ficticio = True
            __call__ = staticmethod(enviar)

        parcial = partial(enviar)
        parcial.ficticio = True

        def decorado(datos):
            return enviar(datos)

        decorado.ficticio = True
        decorado.__wrapped__ = enviar
        for operacion in (Fachada(), parcial, decorado):
            with self.subTest(operacion=operacion), self.assertRaises(PermissionError):
                nan.completar(peticion(), transporte=operacion)
        self.assertEqual(llamadas, [])

    def test_cancelacion_del_hilo_conserva_reserva_sin_exponer_el_motivo(self):
        from asyncio import CancelledError

        doble = Doble(error=CancelledError("detalle-privado-ficticio"))
        with mock.patch.object(nan, "_lanzar", lambda enviar: enviar()):
            with self.assertRaises(nan.ResultadoIncierto) as fallo:
                nan.completar(peticion(), transporte=doble)
        self.assertIsNone(fallo.exception.usage)
        self.assertIs(fallo.exception.reenviar, False)
        self.assertNotIn("detalle-privado", str(fallo.exception))
        self.assertIsNone(fallo.exception.__context__)
        self.assertEqual(doble.llamadas, [peticion()])

    def test_piloto_rechaza_metodo_ajeno_antes_de_reclamar_y_al_recuperar(self):
        from kit.adaptadores.modelos import ModelAdapter

        os.environ["LA_HORDA_SOLO_FICTICIOS"] = "1"
        proveedor, reclamar = ProveedorDinamico(), Reclamacion()
        ajeno = ProveedorDinamico(anuncia=True)
        adaptador = ModelAdapter(proveedor, reclamar, agent_id=_AGENTE)
        proveedor.complete = ajeno.complete
        with self.assertRaises(PermissionError):
            adaptador.propose(encargo(), permission=permiso(), request_id="solicitud-ficticia-1")
        self.assertEqual(reclamar.llamadas, [])
        self.assertEqual(ajeno.completas, [])

        del proveedor.complete
        resultado = adaptador.propose(encargo(), permission=permiso(), request_id="solicitud-ficticia-1")
        self.assertEqual(resultado["state"], "uncertain")
        proveedor.retrieve = ajeno.retrieve
        self.assertIsNone(adaptador.recover("solicitud-ficticia-1"))
        self.assertEqual(ajeno.recuperadas, [])
        self.assertIsNotNone(adaptador.pending)
        del proveedor.retrieve
        self.assertIsNone(adaptador.recover("solicitud-ficticia-1"))
        self.assertEqual(len(proveedor.recuperadas), 1)
        self.assertEqual(len(proveedor.completas), 1)
        self.assertEqual(len(reclamar.llamadas), 1)

    def test_piloto_conserva_reserva_si_cambia_la_operacion_al_reclamar(self):
        from kit.adaptadores.modelos import ModelAdapter

        proveedor, base = ProveedorDinamico(), Reclamacion()
        envio = Doble(respuesta())
        envio.produccion = True

        def reclamar(project_id, *, request_id):
            intento = base(project_id, request_id=request_id)
            proveedor.complete = envio
            return intento

        adaptador = ModelAdapter(proveedor, reclamar, agent_id=_AGENTE)
        resultado = adaptador.propose(encargo(), permission=permiso(), request_id="solicitud-ficticia-1")
        self.assertEqual(resultado["state"], "uncertain")
        self.assertEqual(resultado["reservation_id"], "reserva-ficticia-1")
        self.assertIsNone(resultado["accounting"]["measured"])
        self.assertIs(resultado["accounting"]["pending"], True)
        self.assertEqual(len(base.llamadas), 1)
        self.assertEqual(envio.llamadas, [])
        self.assertEqual(proveedor.completas, [])


class ComposicionDeDelegadosTests(EntornoTests):
    """P01 · Los delegados de ``__call__`` también se recorren, con ciclos."""

    def setUp(self):
        super().setUp()
        from functools import partial

        self.partial = partial
        self.envios = []

        def enviar(datos):
            self.envios.append(datos)
            return respuesta()

        enviar.produccion = True
        self.enviar = enviar

    def fachada(self, llamada, **marcas):
        atributos = dict(ficticio=True, __call__=llamada)
        atributos.update(marcas)
        return type("FachadaFicticia", (), atributos)()

    def composiciones(self):
        partial = self.partial
        interior = self.fachada(staticmethod(self.enviar))

        def decorado(datos):
            return interior(datos)

        decorado.ficticio = True
        decorado.__wrapped__ = self.fachada(partial(self.enviar))
        return dict(
            parcial_en_call=self.fachada(partial(self.enviar)),
            parcial_anidado=self.fachada(partial(partial(self.enviar))),
            parcial_de_fachada=self.fachada(partial(interior)),
            estatico_de_parcial=self.fachada(staticmethod(partial(self.enviar))),
            envuelto_hacia_fachada=decorado,
        )

    def test_composicion_rechazada_antes_de_enviar(self):
        for modo in (None, "1"):
            if modo:
                os.environ["LA_HORDA_SOLO_FICTICIOS"] = modo
            for nombre, operacion in self.composiciones().items():
                with self.subTest(modo=modo, composicion=nombre):
                    self.assertFalse(nan.operacion_de_ensayo(operacion))
                    with self.assertRaises(self.bloqueo_produccion()):
                        nan.completar(peticion(), transporte=operacion)
        self.assertEqual(self.envios, [])

    def test_ciclos_de_delegacion_rechazados_sin_bucle(self):
        os.environ["LA_HORDA_SOLO_FICTICIOS"] = "1"
        llamadas = []

        def uno(datos):
            llamadas.append(datos)
            return respuesta()

        def dos(datos):
            return uno(datos)

        uno.ficticio = dos.ficticio = True
        uno.__wrapped__, dos.__wrapped__ = dos, uno
        # partial exige un invocable al construirse. El __call__ provisional
        # permite crear el parcial y se sustituye para cerrar el ciclo.
        autorreferente = type("Ciclo", (), dict(ficticio=True, __call__=lambda self, datos: uno(datos)))()
        type(autorreferente).__call__ = self.partial(autorreferente)
        for operacion in (uno, dos, autorreferente):
            with self.subTest(operacion=operacion):
                self.assertFalse(nan.operacion_de_ensayo(operacion))
                with self.assertRaises(PermissionError):
                    nan.completar(peticion(), transporte=operacion)
        self.assertEqual(llamadas, [])

    def test_cadena_excesiva_o_delegado_no_invocable_rechazados(self):
        os.environ["LA_HORDA_SOLO_FICTICIOS"] = "1"
        llamadas = []

        def base(datos):
            llamadas.append(datos)
            return respuesta()

        # Parciales anidados se aplanan al construirse: usar capas distintas.
        operacion = base
        for _ in range(100):
            def capa(datos, _siguiente=operacion):
                return _siguiente(datos)

            capa.__wrapped__ = operacion
            operacion = capa
        operacion.ficticio = True
        roto = Doble(respuesta())
        roto.__wrapped__ = "no-invocable"
        for candidato in (operacion, roto):
            with self.subTest(candidato=type(candidato).__name__), self.assertRaises(PermissionError):
                nan.completar(peticion(), transporte=candidato)
        self.assertEqual(llamadas, [])
        self.assertEqual(roto.llamadas, [])

    def test_composiciones_locales_siguen_admitidas(self):
        from functools import wraps

        os.environ["LA_HORDA_SOLO_FICTICIOS"] = "1"
        llamadas = []

        def base(datos):
            llamadas.append(datos)
            return respuesta()

        @wraps(base)
        def envuelto(datos):
            return base(datos)

        envuelto.ficticio = True
        estatica = self.fachada(staticmethod(base))
        compartido = self.partial(base)
        compartido.ficticio = True
        compartido.__wrapped__ = base  # Diamante, no ciclo.
        for operacion in (envuelto, estatica, compartido):
            with self.subTest(operacion=operacion):
                self.assertEqual(nan.completar(peticion(), transporte=operacion), respuesta())
        self.assertEqual(len(llamadas), 3)

    # Adaptador del piloto: misma validación antes de reclamar, enviar o recuperar.

    def proveedor_con(self, **operaciones):
        proveedor = ProveedorDinamico()
        for nombre, operacion in operaciones.items():
            setattr(proveedor, nombre, operacion)
        return proveedor

    def test_piloto_rechaza_composicion_al_crear(self):
        from kit.adaptadores.modelos import ModelAdapter

        os.environ["LA_HORDA_SOLO_FICTICIOS"] = "1"
        for nombre, operacion in self.composiciones().items():
            proveedor, reclamar = self.proveedor_con(complete=operacion), Reclamacion()
            with self.subTest(composicion=nombre), self.assertRaises(ValueError):
                ModelAdapter(proveedor, reclamar, agent_id=_AGENTE)
            self.assertEqual(reclamar.llamadas, [])
        self.assertEqual(self.envios, [])

    def test_piloto_rechaza_composicion_antes_de_reclamar(self):
        from kit.adaptadores.modelos import ModelAdapter

        os.environ["LA_HORDA_SOLO_FICTICIOS"] = "1"
        for nombre, operacion in self.composiciones().items():
            proveedor, reclamar = ProveedorDinamico(), Reclamacion()
            adaptador = ModelAdapter(proveedor, reclamar, agent_id=_AGENTE)
            proveedor.complete = operacion
            with self.subTest(composicion=nombre), self.assertRaises(PermissionError):
                adaptador.propose(encargo(), permission=permiso(), request_id="solicitud-ficticia-1")
            self.assertEqual(reclamar.llamadas, [])
            self.assertEqual(proveedor.completas, [])
            self.assertIsNone(adaptador.pending)
        self.assertEqual(self.envios, [])

    def test_piloto_composicion_durante_la_reclamacion_conserva_la_reserva(self):
        from kit.adaptadores.modelos import ModelAdapter

        proveedor, base = ProveedorDinamico(), Reclamacion()
        fachada = self.fachada(self.partial(self.enviar))

        def reclamar(project_id, *, request_id):
            intento = base(project_id, request_id=request_id)
            proveedor.complete = fachada
            return intento

        adaptador = ModelAdapter(proveedor, reclamar, agent_id=_AGENTE)
        resultado = adaptador.propose(encargo(), permission=permiso(), request_id="solicitud-ficticia-1")
        self.assertEqual(resultado["state"], "uncertain")
        self.assertEqual(resultado["reservation_id"], "reserva-ficticia-1")
        self.assertIsNone(resultado["accounting"]["measured"])
        self.assertIs(resultado["accounting"]["pending"], True)
        self.assertEqual(len(base.llamadas), 1)
        self.assertEqual(proveedor.completas, [])
        self.assertEqual(self.envios, [])

    def test_piloto_composicion_en_recuperar_no_consulta(self):
        from kit.adaptadores.modelos import ModelAdapter

        os.environ["LA_HORDA_SOLO_FICTICIOS"] = "1"
        proveedor, reclamar = ProveedorDinamico(), Reclamacion()
        adaptador = ModelAdapter(proveedor, reclamar, agent_id=_AGENTE)
        resultado = adaptador.propose(encargo(), permission=permiso(), request_id="solicitud-ficticia-1")
        self.assertEqual(resultado["state"], "uncertain")
        proveedor.retrieve = self.fachada(self.partial(self.enviar))
        self.assertIsNone(adaptador.recover("solicitud-ficticia-1"))
        self.assertIsNotNone(adaptador.pending)
        self.assertEqual(proveedor.recuperadas, [])
        self.assertEqual(self.envios, [])
        self.assertEqual(len(proveedor.completas), 1)
        self.assertEqual(len(reclamar.llamadas), 1)


class IntegracionTransporteTests(EntornoTests):
    def test_metodo_de_clase_local_envia_una_vez(self):
        llamadas = []

        class Local:
            ficticio = True

            @classmethod
            def __call__(cls, datos):
                llamadas.append(datos)
                return respuesta()

        self.assertEqual(nan.completar(peticion(), transporte=Local()), respuesta())
        self.assertEqual(llamadas, [peticion()])

    def test_metodo_nativo_ligado_no_oculta_la_marca_del_receptor(self):
        os.environ["LA_HORDA_SOLO_FICTICIOS"] = "1"

        class Registro(list):
            produccion = True

        llamadas = Registro()

        class Fachada:
            ficticio = True
            __call__ = llamadas.append

        with self.assertRaises(PermissionError):
            nan.completar(peticion(), transporte=Fachada())
        self.assertEqual(llamadas, [])

    def test_call_ligado_de_parcial_conserva_el_origen(self):
        from functools import partial

        os.environ["LA_HORDA_SOLO_FICTICIOS"] = "1"
        doble = Doble(respuesta())
        doble.produccion = True

        class Fachada:
            ficticio = True
            __call__ = partial(doble).__call__

        with self.assertRaises(PermissionError):
            nan.completar(peticion(), transporte=Fachada())
        self.assertEqual(doble.llamadas, [])

    def test_piloto_rechaza_metodo_nativo_de_produccion_antes_de_reclamar(self):
        from kit.adaptadores.modelos import ModelAdapter

        class Registro(list):
            produccion = True

        proveedor, reclamar = ProveedorDinamico(), Reclamacion()
        adaptador = ModelAdapter(proveedor, reclamar, agent_id=_AGENTE)
        llamadas = Registro()
        proveedor.complete = llamadas.append
        with self.assertRaises(PermissionError):
            adaptador.propose(encargo(), permission=permiso(), request_id="solicitud-ficticia-1")
        self.assertEqual(reclamar.llamadas, [])
        self.assertEqual(llamadas, [])

    def test_piloto_retiene_la_reserva_si_una_clave_de_uso_no_es_texto_json_estricto(self):
        from kit.adaptadores.modelos import ModelAdapter

        class Clave(str):
            pass

        class Local(ProveedorDinamico):
            def complete(self, request):
                self.completas.append(request)
                medida = {Clave("cache_tokens"): 3, "input_tokens": 12, "output_tokens": 7}
                return dict(request, usage=medida)

        proveedor, reclamar = Local(), Reclamacion()
        adaptador = ModelAdapter(proveedor, reclamar, agent_id=_AGENTE)
        resultado = adaptador.propose(encargo(), permission=permiso(), request_id="solicitud-ficticia-1")
        self.assertEqual(resultado["state"], "uncertain")
        self.assertIsNone(resultado["accounting"]["measured"])
        self.assertIs(resultado["accounting"]["pending"], True)
        self.assertIsNone(adaptador.propose(encargo(), permission=permiso(),
                                            request_id="solicitud-ficticia-1"))
        self.assertEqual(len(reclamar.llamadas), 1)
        self.assertEqual(len(proveedor.completas), 1)

    def test_piloto_no_concilia_una_recuperacion_con_modelo_de_tipo_ajeno(self):
        from kit.adaptadores.modelos import ModelAdapter

        class Modelo(str):
            pass

        class Local(ProveedorDinamico):
            def retrieve(self, correlation):
                self.recuperadas.append(correlation)
                return dict(correlation, model=Modelo(self.model), usage=uso())

        proveedor, reclamar = Local(), Reclamacion()
        adaptador = ModelAdapter(proveedor, reclamar, agent_id=_AGENTE)
        solicitud = "solicitud-ficticia-1"
        resultado = adaptador.propose(encargo(), permission=permiso(), request_id=solicitud)
        self.assertEqual(resultado["state"], "uncertain")
        self.assertIsNone(adaptador.recover(solicitud))
        self.assertIsNotNone(adaptador.pending)
        self.assertEqual(len(proveedor.recuperadas), 1)
        self.assertEqual(len(proveedor.completas), 1)
        self.assertEqual(len(reclamar.llamadas), 1)


class ReceptoresDeParcialesTests(EntornoTests):
    def setUp(self):
        super().setUp()
        os.environ["LA_HORDA_SOLO_FICTICIOS"] = "1"

    @staticmethod
    def parcial(funcion, *args, **kwargs):
        from functools import partial

        operacion = partial(funcion, *args, **kwargs)
        operacion.ficticio = True
        return operacion

    def test_envio_bloquea_receptor_fijado_por_posicion_o_nombre(self):
        receptor = Doble(respuesta())
        receptor.produccion = True

        def enviar(datos, *, destino):
            return destino(datos)

        for operacion in (self.parcial(Doble.__call__, receptor),
                          self.parcial(enviar, destino=receptor),
                          self.parcial(enviar, destino=receptor.__call__)):
            with self.subTest(operacion=operacion):
                with self.assertRaises(PermissionError):
                    nan.completar(peticion(), transporte=operacion)
                self.assertEqual(receptor.llamadas, [])

    def test_rechaza_parcial_que_oculta_el_receptor(self):
        from functools import partial

        class ParcialOpaco(partial):
            ficticio = True

            @property
            def args(self):
                return ()

        receptor = Doble(respuesta())
        receptor.produccion = True
        with self.assertRaises(PermissionError):
            nan.completar(peticion(), transporte=ParcialOpaco(Doble.__call__, receptor))
        self.assertEqual(receptor.llamadas, [])

    def test_envio_admite_receptor_local_y_lo_revalida_al_arrancar(self):
        receptor = Doble(respuesta())
        operacion = self.parcial(Doble.__call__, receptor)
        self.assertEqual(nan.completar(peticion(), transporte=operacion), respuesta())
        self.assertEqual(receptor.llamadas, [peticion()])

        def arrancar(enviar):
            receptor.produccion = True
            enviar()

        with mock.patch.object(nan, "_lanzar", arrancar), self.assertRaises(PermissionError):
            nan.completar(peticion(request_id="solicitud-ficticia-2"), transporte=operacion)
        self.assertEqual(receptor.llamadas, [peticion()])

    def test_piloto_bloquea_receptor_antes_de_reclamar_y_conserva_reserva_si_cambia(self):
        from kit.adaptadores.modelos import ModelAdapter

        proveedor, receptor = ProveedorDinamico(), ProveedorDinamico()
        base = Reclamacion()
        proveedor.complete = self.parcial(ProveedorDinamico.complete, receptor)

        def reclamar(project_id, *, request_id):
            intento = base(project_id, request_id=request_id)
            receptor.anuncia = True
            return intento

        adaptador = ModelAdapter(proveedor, reclamar, agent_id=_AGENTE)
        solicitud = "solicitud-ficticia-1"
        receptor.anuncia = True
        with self.assertRaises(PermissionError):
            adaptador.propose(encargo(), permission=permiso(), request_id=solicitud)
        self.assertEqual(base.llamadas, [])
        self.assertEqual(receptor.completas, [])

        receptor.anuncia = False
        resultado = adaptador.propose(encargo(), permission=permiso(), request_id=solicitud)
        self.assertEqual(resultado["state"], "uncertain")
        self.assertEqual(resultado["reservation_id"], "reserva-ficticia-1")
        self.assertIsNone(resultado["accounting"]["measured"])
        self.assertTrue(resultado["accounting"]["pending"])
        self.assertEqual(len(base.llamadas), 1)
        self.assertEqual(receptor.completas, [])

    def test_piloto_no_consulta_receptor_de_produccion_ni_repite_el_envio(self):
        from kit.adaptadores.modelos import ModelAdapter

        proveedor, reclamar = ProveedorDinamico(), Reclamacion()
        adaptador = ModelAdapter(proveedor, reclamar, agent_id=_AGENTE)
        solicitud = "solicitud-ficticia-1"
        resultado = adaptador.propose(encargo(), permission=permiso(), request_id=solicitud)
        self.assertEqual(resultado["state"], "uncertain")
        pendiente = adaptador.pending
        self.assertIsNotNone(pendiente)

        receptor = ProveedorDinamico(anuncia=True)
        proveedor.retrieve = self.parcial(ProveedorDinamico.retrieve, receptor)
        self.assertIsNone(adaptador.recover(solicitud))
        self.assertEqual(receptor.recuperadas, [])
        self.assertEqual(proveedor.recuperadas, [])
        self.assertEqual(adaptador.pending, pendiente)
        self.assertEqual(len(proveedor.completas), 1)
        self.assertEqual(len(reclamar.llamadas), 1)


class DoblesSimuladosDelPilotoTests(EntornoTests):
    """Un ``Mock`` inventa ``produccion``: sin declararla falsa nunca se envía."""

    def setUp(self):
        super().setUp()
        os.environ["LA_HORDA_SOLO_FICTICIOS"] = "1"

    def test_simulado_sin_marca_reclama_como_el_piloto_y_nunca_envia(self):
        from types import SimpleNamespace
        from kit.adaptadores.modelos import ModelAdapter

        for cambio in ("ninguno", "permiso", "aclarar_marca", "sustituir"):
            with self.subTest(cambio=cambio):
                base, enviar = Reclamacion(), mock.Mock()
                otro = mock.Mock(produccion=False)
                consultar = mock.Mock(produccion=False)
                ficha = SimpleNamespace(local_only=True, provider="ensayo-local",
                                        model="modelo-ficticio", complete=enviar, retrieve=consultar)

                def reclamar(project_id, *, request_id):
                    intento = base(project_id, request_id=request_id)
                    if cambio == "permiso":
                        ficha.local_only = False
                    elif cambio == "aclarar_marca":
                        enviar.produccion = False
                    elif cambio == "sustituir":
                        ficha.complete = otro
                    return intento

                adaptador = ModelAdapter(ficha, reclamar, agent_id=_AGENTE)
                solicitud = "solicitud-ficticia-1"
                resultado = adaptador.propose(encargo(), permission=permiso(), request_id=solicitud)
                self.assertEqual(resultado["state"], "uncertain")
                self.assertEqual(resultado["reservation_id"], "reserva-ficticia-1")
                self.assertIsNone(resultado["response"])
                self.assertIsNone(resultado["accounting"]["measured"])
                self.assertIs(resultado["accounting"]["pending"], True)
                self.assertIsNone(adaptador.pending)
                ficha.local_only = True
                self.assertIsNone(adaptador.recover(solicitud))
                self.assertIsNone(adaptador.propose(encargo(), permission=permiso(),
                                                    request_id=solicitud))
                self.assertEqual(base.llamadas, [("proyecto-ficticio", solicitud)])
                for operacion in (enviar, otro, consultar):
                    operacion.assert_not_called()

    def test_simulado_sin_marca_que_cambia_antes_de_reclamar_no_consume_el_turno(self):
        from kit.adaptadores.modelos import ModelAdapter

        for cambio in ("aclarar_marca", "produccion", "sustituir", "permiso"):
            with self.subTest(cambio=cambio):
                proveedor, base = ProveedorDinamico(), Reclamacion()
                enviar = proveedor.complete = mock.Mock()
                adaptador = ModelAdapter(proveedor, base, agent_id=_AGENTE)
                if cambio == "aclarar_marca":
                    enviar.produccion = False
                elif cambio == "produccion":
                    enviar.produccion = True
                elif cambio == "sustituir":
                    proveedor.complete = mock.Mock()
                else:
                    proveedor.local_only = False
                with self.assertRaises(PermissionError):
                    adaptador.propose(encargo(), permission=permiso(), request_id="solicitud-ficticia-1")
                self.assertEqual(base.llamadas, [])
                enviar.assert_not_called()
                proveedor.complete.assert_not_called()

    def test_simulado_sin_marca_no_oculta_un_delegado_de_produccion(self):
        from kit.adaptadores.modelos import ModelAdapter

        proveedor, base = ProveedorDinamico(), Reclamacion()
        real = Doble(respuesta())
        real.produccion = True
        proveedor.complete = mock.Mock()
        proveedor.complete.__wrapped__ = real
        with self.assertRaises(ValueError):
            ModelAdapter(proveedor, base, agent_id=_AGENTE)
        self.assertEqual(base.llamadas, [])
        self.assertEqual(real.llamadas, [])

    def test_permiso_local_perdido_al_reclamar_conserva_la_reserva_sin_envio(self):
        from kit.adaptadores.modelos import ModelAdapter

        proveedor, base = ProveedorDinamico(), Reclamacion()
        proveedor.complete = mock.Mock(produccion=False)

        def reclamar(project_id, *, request_id):
            intento = base(project_id, request_id=request_id)
            proveedor.local_only = False
            return intento

        adaptador = ModelAdapter(proveedor, reclamar, agent_id=_AGENTE)
        resultado = adaptador.propose(encargo(), permission=permiso(), request_id="solicitud-ficticia-1")
        proveedor.complete.assert_not_called()
        self.assertEqual(len(base.llamadas), 1)
        self.assertEqual(resultado["state"], "uncertain")
        self.assertEqual(resultado["reservation_id"], "reserva-ficticia-1")
        self.assertIsNone(resultado["response"])
        self.assertIsNone(resultado["accounting"]["measured"])
        self.assertIs(resultado["accounting"]["pending"], True)


class ReservaSinEnvioTests(EntornoTests):
    def test_restaurar_el_doble_no_reactiva_la_solicitud_reclamada(self):
        from kit.adaptadores.modelos import ModelAdapter

        os.environ["LA_HORDA_SOLO_FICTICIOS"] = "1"
        for cambio in ("permiso", "produccion", "ambigua"):
            with self.subTest(cambio=cambio):
                proveedor, base = ProveedorDinamico(), Reclamacion()
                enviar = mock.Mock(produccion=False)
                proveedor.complete = enviar
                solicitud = "solicitud-ficticia-1"

                def reclamar(project_id, *, request_id):
                    intento = base(project_id, request_id=request_id)
                    if cambio == "permiso":
                        proveedor.local_only = False
                    elif cambio == "produccion":
                        enviar.produccion = True
                    else:
                        proveedor.complete = mock.Mock()
                    return intento

                adaptador = ModelAdapter(proveedor, reclamar, agent_id=_AGENTE)
                resultado = adaptador.propose(encargo(), permission=permiso(), request_id=solicitud)
                self.assertEqual(resultado["state"], "uncertain")
                self.assertEqual(resultado["reservation_id"], "reserva-ficticia-1")
                self.assertIsNone(resultado["accounting"]["measured"])
                self.assertIs(resultado["accounting"]["pending"], True)
                proveedor.complete.assert_not_called()

                proveedor.local_only = True
                enviar.produccion = False
                proveedor.complete = enviar
                self.assertIsNone(adaptador.pending)
                self.assertIsNone(adaptador.recover(solicitud))
                self.assertIsNone(adaptador.propose(encargo(), permission=permiso(),
                                                    request_id=solicitud))
                self.assertEqual(base.llamadas, [("proyecto-ficticio", solicitud)])
                self.assertEqual(proveedor.recuperadas, [])
                enviar.assert_not_called()


class FichaLocalDelPilotoTests(EntornoTests):
    """Piloto original con operaciones inyectadas y solo la marca local_only."""

    def setUp(self):
        super().setUp()
        from types import SimpleNamespace

        os.environ["LA_HORDA_SOLO_FICTICIOS"] = "1"
        self.proveedor = SimpleNamespace(local_only=True, provider="ensayo-local",
                                         model="modelo-ficticio", complete=mock.Mock(produccion=False))
        self.base = Reclamacion()
        self.solicitud = "solicitud-ficticia-1"

    def comprobar_reserva_sin_envio(self, reclamar):
        from kit.adaptadores.modelos import ModelAdapter

        adaptador = ModelAdapter(self.proveedor, reclamar, agent_id=_AGENTE)
        resultado = adaptador.propose(encargo(), permission=permiso(), request_id=self.solicitud)
        self.assertEqual(resultado["state"], "uncertain")
        self.assertEqual(resultado["reservation_id"], "reserva-ficticia-1")
        self.assertIsNone(resultado["response"])
        self.assertIsNone(resultado["accounting"]["measured"])
        self.assertIs(resultado["accounting"]["pending"], True)
        self.assertIsNone(adaptador.pending)

        # Ni restaurar el permiso ni aclarar la marca permite repetir el intento.
        self.proveedor.local_only = True
        self.proveedor.complete.produccion = False
        self.proveedor.retrieve = mock.Mock(produccion=False)
        self.assertIsNone(adaptador.recover(self.solicitud))
        self.assertIsNone(adaptador.propose(encargo(), permission=permiso(),
                                            request_id=self.solicitud))
        self.assertEqual(self.base.llamadas, [("proyecto-ficticio", self.solicitud)])
        self.proveedor.complete.assert_not_called()
        self.proveedor.retrieve.assert_not_called()

    def test_pierde_el_permiso_local_durante_la_reclamacion(self):
        def reclamar(project_id, *, request_id):
            intento = self.base(project_id, request_id=request_id)
            self.proveedor.local_only = False
            return intento

        self.comprobar_reserva_sin_envio(reclamar)

    def test_con_permiso_la_marca_sintetica_inicial_impide_enviar(self):
        ambigua = mock.Mock()
        self.proveedor.complete = ambigua
        self.assertFalse(nan.operacion_de_ensayo(ambigua))
        self.comprobar_reserva_sin_envio(self.base)
        ambigua.assert_not_called()

    def test_marca_sintetica_durante_la_reclamacion_conserva_la_reserva(self):
        local, ambigua = self.proveedor.complete, mock.Mock()

        def reclamar(project_id, *, request_id):
            intento = self.base(project_id, request_id=request_id)
            self.proveedor.complete = ambigua
            return intento

        self.comprobar_reserva_sin_envio(reclamar)
        local.assert_not_called()
        ambigua.assert_not_called()

    def test_la_marca_sintetica_no_habilita_transporte_ni_recuperacion(self):
        from kit.adaptadores.modelos import ModelAdapter

        operacion = mock.Mock(ficticio=True)
        with self.assertRaises(PermissionError):
            nan.completar(peticion(), transporte=operacion)

        self.proveedor.complete = mock.Mock(produccion=False, side_effect=TimeoutError)
        self.proveedor.retrieve = operacion
        adaptador = ModelAdapter(self.proveedor, self.base, agent_id=_AGENTE)
        resultado = adaptador.propose(encargo(), permission=permiso(), request_id=self.solicitud)
        self.assertEqual(resultado["state"], "uncertain")
        self.assertIsNone(adaptador.recover(self.solicitud))
        self.assertIsNotNone(adaptador.pending)
        self.proveedor.complete.assert_called_once()
        operacion.assert_not_called()
        self.assertEqual(self.base.llamadas, [("proyecto-ficticio", self.solicitud)])

    def test_marca_explicita_o_delegado_de_produccion_impiden_reclamar(self):
        from kit.adaptadores.modelos import ModelAdapter

        produccion = Doble()
        produccion.produccion = True

        class Dinamico:
            def __init__(self, marca):
                self.marca = marca

            def __getattr__(self, nombre):
                if nombre == "produccion":
                    return self.marca
                raise AttributeError(nombre)

            def __call__(self, datos):
                return produccion(datos)

        envuelto = Dinamico(Dinamico(False))
        envuelto.__wrapped__ = produccion
        for operacion in (mock.Mock(produccion=True), mock.Mock(produccion=None),
                          mock.Mock(produccion=mock.Mock()), Dinamico(True),
                          Dinamico(produccion), envuelto):
            with self.subTest(operacion=operacion):
                self.proveedor.complete = operacion
                with self.assertRaises(ValueError):
                    ModelAdapter(self.proveedor, self.base, agent_id=_AGENTE)
                if isinstance(operacion, mock.Mock):
                    operacion.assert_not_called()
        self.assertEqual(self.base.llamadas, [])
        self.assertEqual(produccion.llamadas, [])


class PermisosAlReclamarTests(EntornoTests):
    def test_aclarar_la_marca_dentro_de_la_reclamacion_no_habilita_el_envio(self):
        from types import SimpleNamespace
        from kit.adaptadores.modelos import ModelAdapter

        os.environ["LA_HORDA_SOLO_FICTICIOS"] = "1"
        base, original = Reclamacion(), mock.Mock()
        proveedor = SimpleNamespace(local_only=True, provider="ensayo-local",
                                    model="modelo-ficticio", complete=original)

        def reclamar(project_id, *, request_id):
            original.produccion = False
            return base(project_id, request_id=request_id)

        adaptador = ModelAdapter(proveedor, reclamar, agent_id=_AGENTE)
        solicitud = "solicitud-ficticia-1"
        resultado = adaptador.propose(encargo(), permission=permiso(), request_id=solicitud)
        self.assertEqual(resultado["state"], "uncertain")
        self.assertEqual(resultado["reservation_id"], "reserva-ficticia-1")
        self.assertIs(resultado["accounting"]["pending"], True)
        self.assertEqual(base.llamadas, [("proyecto-ficticio", solicitud)])
        original.assert_not_called()

    def test_una_operacion_alterada_al_reclamar_no_recupera_el_envio(self):
        from types import SimpleNamespace
        from kit.adaptadores.modelos import ModelAdapter

        os.environ["LA_HORDA_SOLO_FICTICIOS"] = "1"
        for cambio in ("volver_ambigua", "sustituir_operacion"):
            with self.subTest(cambio=cambio):
                base = Reclamacion()
                original = mock.Mock(produccion=False)
                sustituto = mock.Mock(produccion=False)
                proveedor = SimpleNamespace(local_only=True, provider="ensayo-local",
                                            model="modelo-ficticio", complete=original,
                                            retrieve=mock.Mock(produccion=False))

                def reclamar(project_id, *, request_id):
                    intento = base(project_id, request_id=request_id)
                    if cambio == "volver_ambigua":
                        original.produccion = mock.Mock()
                    else:
                        proveedor.complete = sustituto
                    return intento

                adaptador = ModelAdapter(proveedor, reclamar, agent_id=_AGENTE)
                solicitud = "solicitud-ficticia-1"
                resultado = adaptador.propose(encargo(), permission=permiso(), request_id=solicitud)
                self.assertEqual(resultado["state"], "uncertain")
                self.assertEqual(resultado["reservation_id"], "reserva-ficticia-1")
                self.assertIsNone(resultado["response"])
                self.assertIsNone(resultado["accounting"]["measured"])
                self.assertIs(resultado["accounting"]["pending"], True)
                self.assertIsNone(adaptador.pending)

                # Restaurar la operación apta no reactiva el intento reclamado.
                original.produccion = False
                proveedor.complete = original
                self.assertIsNone(adaptador.recover(solicitud))
                self.assertIsNone(adaptador.propose(encargo(), permission=permiso(),
                                                    request_id=solicitud))
                self.assertEqual(base.llamadas, [("proyecto-ficticio", solicitud)])
                original.assert_not_called()
                sustituto.assert_not_called()
                proveedor.retrieve.assert_not_called()


class ValidacionPreviaDelPilotoTests(EntornoTests):
    """La ficha local requiere una operación verificable antes de enviar."""

    def setUp(self):
        super().setUp()
        from types import SimpleNamespace

        os.environ["LA_HORDA_SOLO_FICTICIOS"] = "1"
        self.proveedor = SimpleNamespace(local_only=True, provider="ensayo-local",
                                         model="modelo-ficticio", retrieve=mock.Mock(produccion=False))
        self.reclamar = Reclamacion()
        self.solicitud = "solicitud-ficticia-1"

    def test_marca_generada_por_acceso_dinamico_no_habilita_el_envio(self):
        from kit.adaptadores.modelos import ModelAdapter

        envios = []

        class Operacion:
            def __getattr__(self, nombre):
                if nombre == "produccion":
                    return Operacion()
                raise AttributeError(nombre)

            def __call__(self, datos):
                envios.append(datos)

        class MarcaIlegible(Operacion):
            def __getattr__(self, nombre):
                if nombre == "produccion":
                    raise RuntimeError("detalle privado ficticio")
                raise AttributeError(nombre)

        for operacion in (Operacion(), MarcaIlegible(), mock.Mock()):
            with self.subTest(operacion=operacion):
                self.proveedor.complete = operacion
                self.assertEqual(nan.permisos_reclamacion_local(operacion), (False, False))
                self.assertFalse(nan.admite_reclamacion_local(operacion))
                reclamar = Reclamacion()
                if isinstance(operacion, MarcaIlegible):
                    # Una marca ilegible no es un sustituto automático.
                    with self.assertRaises(ValueError):
                        ModelAdapter(self.proveedor, reclamar, agent_id=_AGENTE)
                    self.assertEqual(reclamar.llamadas, [])
                    continue
                adaptador = ModelAdapter(self.proveedor, reclamar, agent_id=_AGENTE)
                resultado = adaptador.propose(encargo(), permission=permiso(),
                                              request_id=self.solicitud)
                self.assertEqual(resultado["state"], "uncertain")
                self.assertIs(resultado["accounting"]["pending"], True)
                self.assertIsNone(adaptador.recover(self.solicitud))
                self.assertEqual(len(reclamar.llamadas), 1)
                if isinstance(operacion, mock.Mock):
                    operacion.assert_not_called()
        self.assertEqual(envios, [])
        self.proveedor.retrieve.assert_not_called()

    def test_sustitucion_ambigua_no_consume_la_solicitud(self):
        from kit.adaptadores.modelos import ModelAdapter

        local = mock.Mock(produccion=False, side_effect=TimeoutError)
        self.proveedor.complete = local
        adaptador = ModelAdapter(self.proveedor, self.reclamar, agent_id=_AGENTE)
        ambiguo = mock.Mock()
        self.proveedor.complete = ambiguo
        with self.assertRaises(PermissionError):
            adaptador.propose(encargo(), permission=permiso(), request_id=self.solicitud)
        self.assertEqual(self.reclamar.llamadas, [])
        self.assertIsNone(adaptador.pending)
        self.assertIsNone(adaptador.recover(self.solicitud))
        self.proveedor.retrieve.assert_not_called()
        ambiguo.assert_not_called()
        local.assert_not_called()

        # No se reclamó nada. La primera llamada autorizada aún es posible.
        self.proveedor.complete = local
        resultado = adaptador.propose(encargo(), permission=permiso(), request_id=self.solicitud)
        self.assertEqual(resultado["state"], "uncertain")
        self.assertIsNone(resultado["accounting"]["measured"])
        self.assertIsNotNone(adaptador.pending)
        self.assertIsNone(adaptador.propose(encargo(), permission=permiso(), request_id=self.solicitud))
        self.assertEqual(self.reclamar.llamadas, [("proyecto-ficticio", self.solicitud)])
        local.assert_called_once()
        ambiguo.assert_not_called()

    def test_ficha_local_con_marca_clara_pierde_permiso_al_reclamar(self):
        from kit.adaptadores.modelos import ModelAdapter

        self.proveedor.complete = mock.Mock(produccion=False)

        def reclamar(project_id, *, request_id):
            intento = self.reclamar(project_id, request_id=request_id)
            self.proveedor.local_only = False
            return intento

        adaptador = ModelAdapter(self.proveedor, reclamar, agent_id=_AGENTE)
        resultado = adaptador.propose(encargo(), permission=permiso(), request_id=self.solicitud)
        self.assertEqual(resultado["state"], "uncertain")
        self.assertEqual(resultado["reservation_id"], "reserva-ficticia-1")
        self.assertIsNone(resultado["response"])
        self.assertIsNone(resultado["accounting"]["measured"])
        self.assertIs(resultado["accounting"]["pending"], True)
        self.assertIsNone(adaptador.pending)
        self.proveedor.local_only = True
        self.assertIsNone(adaptador.recover(self.solicitud))
        self.assertIsNone(adaptador.propose(encargo(), permission=permiso(), request_id=self.solicitud))
        self.assertEqual(self.reclamar.llamadas, [("proyecto-ficticio", self.solicitud)])
        self.proveedor.complete.assert_not_called()
        self.proveedor.retrieve.assert_not_called()


class OperacionReservadaTests(EntornoTests):
    def test_call_ligado_de_parcial_solo_envia_al_destino_reservado(self):
        from functools import partial
        from kit.adaptadores.modelos import ModelAdapter

        def enviar(datos, *, destino):
            return destino.complete(datos)

        for cambio in (None, "destino", "parcial"):
            with self.subTest(cambio=cambio):
                proveedor, base = ProveedorDinamico(), Reclamacion()
                original, otro = ProveedorDinamico(), ProveedorDinamico()
                parcial = partial(enviar, destino=original)
                proveedor.complete = parcial.__call__
                solicitud = "solicitud-ficticia-1"

                def reclamar(project_id, *, request_id):
                    intento = base(project_id, request_id=request_id)
                    if cambio == "destino":
                        parcial.keywords["destino"] = otro
                    elif cambio == "parcial":
                        proveedor.complete = partial(enviar, destino=original).__call__
                    return intento

                adaptador = ModelAdapter(proveedor, reclamar, agent_id=_AGENTE)
                resultado = adaptador.propose(encargo(), permission=permiso(), request_id=solicitud)
                self.assertEqual(resultado["state"], "uncertain")
                self.assertEqual(resultado["reservation_id"], "reserva-ficticia-1")
                self.assertIsNone(resultado["accounting"]["measured"])
                self.assertIs(resultado["accounting"]["pending"], True)
                parcial.keywords["destino"] = original
                proveedor.complete = parcial.__call__
                if cambio:
                    self.assertIsNone(adaptador.pending)
                    self.assertIsNone(adaptador.recover(solicitud))
                    self.assertEqual(proveedor.recuperadas, [])
                else:
                    # El destino original registra el envío y simula un corte.
                    self.assertIsNotNone(adaptador.pending)
                self.assertIsNone(adaptador.propose(encargo(), permission=permiso(),
                                                    request_id=solicitud))
                self.assertEqual(base.llamadas, [("proyecto-ficticio", solicitud)])
                self.assertEqual(len(original.completas), 0 if cambio else 1)
                self.assertEqual(otro.completas, [])

    def test_cambiar_el_destino_del_parcial_en_la_reclamacion_impide_el_envio(self):
        from functools import partial
        from kit.adaptadores.modelos import ModelAdapter

        def enviar(datos, *, destino):
            return destino.complete(datos)

        proveedor, original, otro = ProveedorDinamico(), ProveedorDinamico(), ProveedorDinamico()
        proveedor.complete = partial(enviar, destino=original)
        base = Reclamacion()

        def reclamar(project_id, *, request_id):
            intento = base(project_id, request_id=request_id)
            proveedor.complete.keywords["destino"] = otro
            return intento

        adaptador = ModelAdapter(proveedor, reclamar, agent_id=_AGENTE)
        resultado = adaptador.propose(encargo(), permission=permiso(), request_id="solicitud-ficticia-1")
        self.assertEqual(resultado["state"], "uncertain")
        self.assertIsNone(resultado["accounting"]["measured"])
        self.assertIsNone(adaptador.pending)
        self.assertEqual(len(base.llamadas), 1)
        self.assertEqual(original.completas, [])
        self.assertEqual(otro.completas, [])

    def test_otro_receptor_local_no_hereda_la_reserva(self):
        from kit.adaptadores.modelos import ModelAdapter

        proveedor, otro = ProveedorDinamico(), ProveedorDinamico()
        base = Reclamacion()
        solicitud = "solicitud-ficticia-1"

        def reclamar(project_id, *, request_id):
            intento = base(project_id, request_id=request_id)
            proveedor.complete = otro.complete
            return intento

        adaptador = ModelAdapter(proveedor, reclamar, agent_id=_AGENTE)
        resultado = adaptador.propose(encargo(), permission=permiso(), request_id=solicitud)
        self.assertEqual(resultado["state"], "uncertain")
        self.assertEqual(resultado["reservation_id"], "reserva-ficticia-1")
        self.assertIsNone(resultado["accounting"]["measured"])
        self.assertIs(resultado["accounting"]["pending"], True)
        self.assertIsNone(adaptador.pending)

        del proveedor.complete
        self.assertIsNone(adaptador.recover(solicitud))
        self.assertIsNone(adaptador.propose(encargo(), permission=permiso(), request_id=solicitud))
        self.assertEqual(base.llamadas, [("proyecto-ficticio", solicitud)])
        for receptor in (proveedor, otro):
            self.assertEqual(receptor.completas, [])
            self.assertEqual(receptor.recuperadas, [])

    def test_el_mismo_metodo_ligado_de_nuevo_permite_un_solo_envio(self):
        from kit.adaptadores.modelos import ModelAdapter

        proveedor, base = ProveedorDinamico(), Reclamacion()
        solicitud = "solicitud-ficticia-1"

        def reclamar(project_id, *, request_id):
            intento = base(project_id, request_id=request_id)
            proveedor.complete = ProveedorDinamico.complete.__get__(proveedor)
            return intento

        adaptador = ModelAdapter(proveedor, reclamar, agent_id=_AGENTE)
        resultado = adaptador.propose(encargo(), permission=permiso(), request_id=solicitud)
        self.assertEqual(resultado["state"], "uncertain")
        self.assertIsNotNone(adaptador.pending)
        self.assertIsNone(adaptador.propose(encargo(), permission=permiso(), request_id=solicitud))
        self.assertEqual(base.llamadas, [("proyecto-ficticio", solicitud)])
        self.assertEqual(len(proveedor.completas), 1)


class DestinoAnidadoTests(EntornoTests):
    """Un parcial exterior puede conservar su identidad y cambiar de receptor."""

    def setUp(self):
        super().setUp()
        from functools import partial

        def delegar(datos, *, destino):
            return destino(datos)

        self.original = mock.Mock(produccion=False, return_value=respuesta())
        self.interior = partial(delegar, destino=self.original)
        self.enviar = partial(delegar, destino=self.interior)
        self.enviar.ficticio = True

    def test_el_arranque_no_transfiere_el_envio_a_otro_doble(self):
        otro = mock.Mock(produccion=False, return_value=respuesta())

        def cambiar(objetivo):
            self.interior.keywords["destino"] = otro
            objetivo()

        with mock.patch.object(nan, "_lanzar", cambiar), self.assertRaises(self.bloqueo_produccion()):
            nan.completar(peticion(), transporte=self.enviar)
        self.original.assert_not_called()
        otro.assert_not_called()

        self.interior.keywords["destino"] = self.original
        nueva = peticion(request_id="solicitud-ficticia-2")
        self.assertEqual(nan.completar(nueva, transporte=self.enviar), respuesta())
        self.original.assert_called_once_with(nueva)
        otro.assert_not_called()

    def test_marca_sintetica_del_receptor_impide_reclamar(self):
        from kit.adaptadores.modelos import ModelAdapter

        proveedor, base = ProveedorDinamico(), Reclamacion()
        proveedor.complete = self.enviar
        ambiguo = mock.Mock()
        self.interior.keywords["destino"] = ambiguo
        with self.assertRaises(ValueError):
            ModelAdapter(proveedor, base, agent_id=_AGENTE)
        self.assertEqual(base.llamadas, [])
        ambiguo.assert_not_called()
        self.original.assert_not_called()

    def test_perdida_del_permiso_o_sustitucion_interior_durante_la_reclamacion(self):
        from kit.adaptadores.modelos import ModelAdapter

        for cambio in ("permiso", "receptor_local", "marca_sintetica"):
            with self.subTest(cambio=cambio):
                proveedor, base = ProveedorDinamico(), Reclamacion()
                proveedor.complete = self.enviar
                otro = mock.Mock() if cambio == "marca_sintetica" else mock.Mock(produccion=False)

                def reclamar(project_id, *, request_id):
                    intento = base(project_id, request_id=request_id)
                    if cambio == "permiso":
                        proveedor.local_only = False
                    else:
                        self.interior.keywords["destino"] = otro
                    return intento

                adaptador = ModelAdapter(proveedor, reclamar, agent_id=_AGENTE)
                solicitud = "solicitud-ficticia-1"
                resultado = adaptador.propose(encargo(), permission=permiso(), request_id=solicitud)
                self.assertEqual(resultado["state"], "uncertain")
                self.assertEqual(resultado["reservation_id"], "reserva-ficticia-1")
                self.assertIsNone(resultado["response"])
                self.assertIsNone(resultado["accounting"]["measured"])
                self.assertIs(resultado["accounting"]["pending"], True)
                self.assertIsNone(adaptador.pending)

                proveedor.local_only = True
                self.interior.keywords["destino"] = self.original
                self.assertIsNone(adaptador.recover(solicitud))
                self.assertIsNone(adaptador.propose(encargo(), permission=permiso(),
                                                    request_id=solicitud))
                self.assertEqual(base.llamadas, [("proyecto-ficticio", solicitud)])
                self.assertEqual(proveedor.recuperadas, [])
                self.original.assert_not_called()
                otro.assert_not_called()


class DescriptoresDelPilotoTests(EntornoTests):
    def test_marca_del_descriptor_impide_reclamar_aunque_la_funcion_sea_local(self):
        from functools import partialmethod
        from kit.adaptadores.modelos import ModelAdapter

        envios, base = [], Reclamacion()

        def enviar(*args):
            envios.append(args)

        for envolver in (staticmethod, classmethod, partialmethod):
            for marca in (True, None, mock.Mock()):
                with self.subTest(descriptor=envolver.__name__, marca=marca):
                    class Local(ProveedorDinamico):
                        complete = envolver(enviar)
                        complete.produccion = marca

                    with self.assertRaises(ValueError):
                        ModelAdapter(Local(), base, agent_id=_AGENTE)
                    self.assertEqual(base.llamadas, [])
                    self.assertEqual(envios, [])

    def test_metodo_parcial_solo_envia_si_conserva_descriptor_y_destino(self):
        from functools import partialmethod
        from kit.adaptadores.modelos import ModelAdapter

        for cambio in ("ninguno", "marca", "descriptor", "destino"):
            with self.subTest(cambio=cambio):
                original, otro = ProveedorDinamico(), ProveedorDinamico()
                base = Reclamacion()

                class Local(ProveedorDinamico):
                    def enviar(self, datos, *, destino):
                        return destino.complete(datos)

                    complete = partialmethod(enviar, destino=original)

                descriptor = vars(Local)["complete"]

                def reclamar(project_id, *, request_id):
                    intento = base(project_id, request_id=request_id)
                    if cambio == "marca":
                        descriptor.produccion = True
                    elif cambio == "descriptor":
                        Local.complete = partialmethod(Local.enviar, destino=original)
                    elif cambio == "destino":
                        descriptor.keywords["destino"] = otro
                    return intento

                adaptador = ModelAdapter(Local(), reclamar, agent_id=_AGENTE)
                solicitud = "solicitud-ficticia-1"
                resultado = adaptador.propose(encargo(), permission=permiso(), request_id=solicitud)
                self.assertEqual(resultado["state"], "uncertain")
                self.assertEqual(resultado["reservation_id"], "reserva-ficticia-1")
                self.assertIsNone(resultado["accounting"]["measured"])
                self.assertIs(resultado["accounting"]["pending"], True)
                self.assertEqual(len(original.completas), int(cambio == "ninguno"))
                self.assertEqual(otro.completas, [])
                self.assertEqual(adaptador.pending is not None, cambio == "ninguno")
                Local.complete = descriptor
                descriptor.produccion = False
                descriptor.keywords["destino"] = original
                self.assertIsNone(adaptador.propose(encargo(), permission=permiso(),
                                                    request_id=solicitud))
                self.assertEqual(base.llamadas, [("proyecto-ficticio", solicitud)])

    def test_recuperacion_bloqueada_por_la_marca_del_descriptor(self):
        from kit.adaptadores.modelos import ModelAdapter

        consultas = []

        class Local(ProveedorDinamico):
            retrieve = staticmethod(consultas.append)
            retrieve.produccion = True

        proveedor, base = Local(), Reclamacion()
        adaptador = ModelAdapter(proveedor, base, agent_id=_AGENTE)
        solicitud = "solicitud-ficticia-1"
        adaptador.propose(encargo(), permission=permiso(), request_id=solicitud)
        pendiente = adaptador.pending
        self.assertIsNotNone(pendiente)
        self.assertIsNone(adaptador.recover(solicitud))
        self.assertEqual(consultas, [])
        self.assertEqual(adaptador.pending, pendiente)
        vars(Local)["retrieve"].produccion = False
        self.assertIsNone(adaptador.recover(solicitud))
        self.assertEqual(consultas, [pendiente["correlation"]])
        self.assertEqual(len(proveedor.completas), 1)
        self.assertEqual(base.llamadas, [("proyecto-ficticio", solicitud)])


class ContinuidadDelPermisoLocalTests(EntornoTests):
    """Una declaración retirada no puede habilitar el envío ya reservado."""

    def test_el_doble_con_marca_explicita_debe_conservar_el_permiso_al_reclamar(self):
        from types import SimpleNamespace
        from kit.adaptadores.modelos import ModelAdapter

        os.environ["LA_HORDA_SOLO_FICTICIOS"] = "1"
        for cambio in ("permiso", "retirar_marca", "sustituir_ficha"):
            with self.subTest(cambio=cambio):
                base = Reclamacion()
                enviar = mock.Mock()
                consultar = mock.Mock(produccion=False)
                ficha = SimpleNamespace(local_only=True, provider="ensayo-local",
                                        model="modelo-ficticio", complete=enviar, retrieve=consultar)
                solicitud = "solicitud-ficticia-1"

                def reclamar(project_id, *, request_id):
                    intento = base(project_id, request_id=request_id)
                    if cambio == "retirar_marca":
                        del enviar.produccion
                    else:
                        ficha.local_only = False
                        if cambio == "sustituir_ficha":
                            adaptador.provider = SimpleNamespace(**dict(vars(ficha), local_only=True))
                    return intento

                enviar.produccion = False
                adaptador = ModelAdapter(ficha, reclamar, agent_id=_AGENTE)
                resultado = adaptador.propose(encargo(), permission=permiso(), request_id=solicitud)
                self.assertEqual(resultado["state"], "uncertain")
                self.assertEqual(resultado["reservation_id"], "reserva-ficticia-1")
                self.assertIsNone(resultado["response"])
                self.assertIsNone(resultado["accounting"]["measured"])
                self.assertIs(resultado["accounting"]["pending"], True)
                self.assertIsNone(adaptador.pending)

                ficha.local_only = True
                adaptador.provider = ficha
                enviar.produccion = False
                self.assertIsNone(adaptador.recover(solicitud))
                self.assertIsNone(adaptador.propose(encargo(), permission=permiso(), request_id=solicitud))
                self.assertEqual(base.llamadas, [("proyecto-ficticio", solicitud)])
                enviar.assert_not_called()
                consultar.assert_not_called()

    def test_retirar_la_marca_al_arrancar_impide_el_envio(self):
        os.environ["LA_HORDA_SOLO_FICTICIOS"] = "1"
        transporte = mock.Mock(ficticio=True, produccion=False, return_value=respuesta())

        def arrancar(enviar):
            del transporte.produccion
            enviar()

        with mock.patch.object(nan, "_lanzar", arrancar), self.assertRaises(PermissionError):
            nan.completar(peticion(), transporte=transporte)
        transporte.assert_not_called()

    def test_el_metodo_ligado_no_oculta_la_perdida_de_marca_del_descriptor(self):
        from functools import partialmethod
        from kit.adaptadores.modelos import ModelAdapter

        class Local(ProveedorDinamico):
            complete = partialmethod(ProveedorDinamico.complete)
            complete.produccion = False

        proveedor, base = Local(), Reclamacion()

        def reclamar(project_id, *, request_id):
            intento = base(project_id, request_id=request_id)
            del vars(Local)["complete"].produccion
            return intento

        adaptador = ModelAdapter(proveedor, reclamar, agent_id=_AGENTE)
        resultado = adaptador.propose(encargo(), permission=permiso(), request_id="solicitud-ficticia-1")
        self.assertEqual(resultado["state"], "uncertain")
        self.assertEqual(resultado["reservation_id"], "reserva-ficticia-1")
        self.assertIsNone(resultado["accounting"]["measured"])
        self.assertIs(resultado["accounting"]["pending"], True)
        self.assertIsNone(adaptador.pending)
        self.assertEqual(proveedor.completas, [])
        self.assertEqual(len(base.llamadas), 1)


class VinculoDeLaFichaTests(EntornoTests):
    """La ficha también mantiene su permiso cuando complete no es un método."""

    def setUp(self):
        super().setUp()
        from types import SimpleNamespace

        os.environ["LA_HORDA_SOLO_FICTICIOS"] = "1"
        self.ficha = SimpleNamespace(
            local_only=True, produccion=False, provider="ensayo-local", model="modelo-ficticio",
            complete=mock.Mock(produccion=False, side_effect=TimeoutError),
            retrieve=mock.Mock(produccion=False, return_value=None))
        self.base = Reclamacion()
        self.solicitud = "solicitud-ficticia-1"

    def test_retirar_la_marca_de_la_ficha_al_reclamar_retiene_la_reserva(self):
        from kit.adaptadores.modelos import ModelAdapter

        def reclamar(project_id, *, request_id):
            intento = self.base(project_id, request_id=request_id)
            del self.ficha.produccion
            return intento

        adaptador = ModelAdapter(self.ficha, reclamar, agent_id=_AGENTE)
        self.assertEqual(adaptador.source, (self.ficha.provider, self.ficha.model))
        resultado = adaptador.propose(encargo(), permission=permiso(), request_id=self.solicitud)
        self.assertEqual(resultado["state"], "uncertain")
        self.assertEqual(resultado["reservation_id"], "reserva-ficticia-1")
        self.assertIsNone(resultado["response"])
        self.assertIsNone(resultado["accounting"]["measured"])
        self.assertIs(resultado["accounting"]["pending"], True)
        self.assertIsNone(adaptador.pending)
        self.ficha.produccion = False
        self.assertIsNone(adaptador.recover(self.solicitud))
        self.assertIsNone(adaptador.propose(encargo(), permission=permiso(),
                                            request_id=self.solicitud))
        self.assertEqual(self.base.llamadas, [("proyecto-ficticio", self.solicitud)])
        self.ficha.complete.assert_not_called()
        self.ficha.retrieve.assert_not_called()

    def test_solo_la_ficha_original_con_su_marca_puede_consultar(self):
        from types import SimpleNamespace
        from kit.adaptadores.modelos import ModelAdapter

        adaptador = ModelAdapter(self.ficha, self.base, agent_id=_AGENTE)
        adaptador.propose(encargo(), permission=permiso(), request_id=self.solicitud)
        pendiente = adaptador.pending
        self.assertIsNotNone(pendiente)

        adaptador.provider = SimpleNamespace(**vars(self.ficha))
        self.assertIsNone(adaptador.recover(self.solicitud))
        adaptador.provider = self.ficha
        del self.ficha.produccion
        self.assertIsNone(adaptador.recover(self.solicitud))
        self.ficha.retrieve.assert_not_called()
        self.assertEqual(adaptador.pending, pendiente)

        self.ficha.produccion = False
        self.assertIsNone(adaptador.recover(self.solicitud))
        self.ficha.retrieve.assert_called_once_with(pendiente["correlation"])
        self.ficha.complete.assert_called_once()
        self.assertEqual(self.base.llamadas, [("proyecto-ficticio", self.solicitud)])


class PermisoDesdeLaConstruccionTests(EntornoTests):
    def setUp(self):
        super().setUp()
        os.environ["LA_HORDA_SOLO_FICTICIOS"] = "1"

    def test_solo_reclama_con_la_operacion_original_y_su_marca_vigente(self):
        from types import SimpleNamespace
        from kit.adaptadores.modelos import ModelAdapter

        base = Reclamacion()
        solicitud = "solicitud-ficticia-1"
        enviar = mock.Mock(produccion=False)
        otro = mock.Mock(produccion=False)
        ficha = SimpleNamespace(local_only=True, provider="ensayo-local",
                                model="modelo-ficticio", complete=enviar)

        def reclamar(project_id, *, request_id):
            intento = base(project_id, request_id=request_id)
            ficha.local_only = False
            return intento

        adaptador = ModelAdapter(ficha, reclamar, agent_id=_AGENTE)
        del enviar.produccion
        with self.assertRaises(PermissionError):
            adaptador.propose(encargo(), permission=permiso(), request_id=solicitud)
        ficha.complete = otro
        with self.assertRaises(PermissionError):
            adaptador.propose(encargo(), permission=permiso(), request_id=solicitud)
        self.assertEqual(base.llamadas, [])

        # Al restablecer el vínculo se puede reservar por primera vez.
        # El permiso local se retira dentro de esa única reclamación.
        enviar.produccion = False
        ficha.complete = enviar
        resultado = adaptador.propose(encargo(), permission=permiso(), request_id=solicitud)
        self.assertEqual(base.llamadas, [("proyecto-ficticio", solicitud)])
        self.assertEqual(resultado["state"], "uncertain")
        self.assertEqual(resultado["reservation_id"], "reserva-ficticia-1")
        self.assertIsNone(resultado["response"])
        self.assertIsNone(resultado["accounting"]["measured"])
        self.assertIs(resultado["accounting"]["pending"], True)
        self.assertIsNone(adaptador.pending)
        enviar.assert_not_called()
        otro.assert_not_called()

    def test_marca_dinamica_no_sustituye_la_declaracion_retirada_al_arrancar(self):
        class Transporte(ProveedorDinamico):
            ficticio = True

            def __call__(self, datos):
                self.completas.append(datos)
                return respuesta()

        transporte = Transporte(anuncia=False)
        transporte.produccion = False

        def arrancar(enviar):
            del transporte.produccion
            enviar()

        with mock.patch.object(nan, "_lanzar", arrancar), self.assertRaises(PermissionError):
            nan.completar(peticion(), transporte=transporte)
        self.assertEqual(transporte.completas, [])


class RecuperacionSinReenvioTests(EntornoTests):
    def test_consulta_no_puede_repetir_el_metodo_de_envio_original(self):
        from functools import partial
        from kit.adaptadores.modelos import ModelAdapter

        proveedor, base = ProveedorDinamico(), Reclamacion()
        adaptador = ModelAdapter(proveedor, base, agent_id=_AGENTE)
        solicitud = "solicitud-ficticia-1"
        resultado = adaptador.propose(encargo(), permission=permiso(), request_id=solicitud)
        self.assertEqual(resultado["state"], "uncertain")
        pendiente = adaptador.pending
        self.assertEqual(pendiente["result"]["reservation_id"], "reserva-ficticia-1")
        self.assertIsNone(pendiente["result"]["accounting"]["measured"])

        original = proveedor.complete
        proveedor.complete = mock.Mock(produccion=False)
        for consulta in (original, partial(original), original.__call__):
            with self.subTest(consulta=type(consulta).__name__):
                proveedor.retrieve = consulta
                self.assertIsNone(adaptador.recover(solicitud))
                self.assertEqual(adaptador.pending, pendiente)
                self.assertEqual(len(proveedor.completas), 1)
        proveedor.complete.assert_not_called()
        self.assertEqual(base.llamadas, [("proyecto-ficticio", solicitud)])

    def test_dos_dobles_explicitos_permiten_consultar_sin_repetir_complete(self):
        from kit.adaptadores.modelos import ModelAdapter

        proveedor, base = ProveedorDinamico(), Reclamacion()
        enviar = proveedor.complete = mock.Mock(produccion=False, side_effect=TimeoutError)
        adaptador = ModelAdapter(proveedor, base, agent_id=_AGENTE)
        solicitud = "solicitud-ficticia-1"
        adaptador.propose(encargo(), permission=permiso(), request_id=solicitud)
        pendiente = adaptador.pending
        for consulta in (enviar, enviar.__call__):
            proveedor.retrieve = consulta
            self.assertIsNone(adaptador.recover(solicitud))
            self.assertEqual(adaptador.pending, pendiente)
            enviar.assert_called_once()

        # Una consulta distinta puede recuperar uso aunque la salida sea inválida.
        medida = uso(cache_tokens=0)
        proveedor.retrieve = mock.Mock(produccion=False, return_value=dict(
            pendiente["correlation"], usage=medida, output=None))
        resultado = adaptador.recover(solicitud)
        self.assertEqual(resultado["state"], "invalid_output")
        self.assertEqual(resultado["accounting"]["measured"], medida)
        self.assertIsNone(adaptador.pending)
        proveedor.retrieve.assert_called_once_with(pendiente["correlation"])
        enviar.assert_called_once()
        self.assertEqual(base.llamadas, [("proyecto-ficticio", solicitud)])

    def iniciar_incierta(self, complete):
        """Emitir una llamada incierta y devolver el escenario pendiente."""
        from kit.adaptadores.modelos import ModelAdapter

        proveedor, base = ProveedorDinamico(), Reclamacion()
        proveedor.complete = complete
        adaptador = ModelAdapter(proveedor, base, agent_id=_AGENTE)
        resultado = adaptador.propose(encargo(), permission=permiso(), request_id="solicitud-ficticia-1")
        self.assertEqual(resultado["state"], "uncertain")
        self.assertIsNotNone(adaptador.pending)
        return proveedor, base, adaptador

    def test_consulta_no_repite_el_destino_efectivo_de_complete(self):
        from functools import partial, wraps

        envios = []

        def enviar(datos, **opciones):
            envios.append(datos)
            raise TimeoutError

        def delegar(datos, *, destino):
            return destino(datos)

        @wraps(enviar)
        def envuelto(datos):
            return enviar(datos)

        def fachada():
            return type("FachadaFicticia", (), dict(__call__=staticmethod(enviar)))()

        class Receptor:
            def enviar(self, datos):
                return enviar(datos)

            def __call__(self, datos):
                return enviar(datos)

        receptor = Receptor()
        casos = dict(
            parcial_y_funcion=(partial(enviar), enviar),
            funcion_y_parcial=(enviar, partial(enviar)),
            dos_parciales=(partial(enviar), partial(enviar)),
            parcial_con_opciones=(partial(enviar, intento=1), partial(enviar, intento=2)),
            call_de_parcial=(partial(enviar).__call__, enviar),
            argumento_invocable=(partial(delegar, destino=enviar), enviar),
            argumento_anidado=(partial(delegar, destino=partial(enviar)), enviar),
            envoltorio=(envuelto, enviar),
            fachada_y_funcion=(fachada(), enviar),
            dos_fachadas=(fachada(), fachada()),
            receptor_posicional=(partial(Receptor.enviar, receptor), receptor.enviar),
            metodo_y_receptor_posicional=(receptor.enviar, partial(Receptor.enviar, receptor)),
            receptor_invocable=(partial(receptor), receptor.__call__),
        )
        for nombre, (complete, retrieve) in casos.items():
            with self.subTest(caso=nombre):
                envios.clear()
                proveedor, base, adaptador = self.iniciar_incierta(complete)
                pendiente = adaptador.pending
                proveedor.retrieve = retrieve
                self.assertIsNone(adaptador.recover("solicitud-ficticia-1"))
                self.assertEqual(len(envios), 1)
                self.assertEqual(adaptador.pending, pendiente)
                self.assertEqual(pendiente["result"]["reservation_id"], "reserva-ficticia-1")
                self.assertIsNone(pendiente["result"]["accounting"]["measured"])
                self.assertIs(pendiente["result"]["accounting"]["pending"], True)
                self.assertEqual(base.llamadas, [("proyecto-ficticio", "solicitud-ficticia-1")])

    def test_dos_instancias_que_envuelven_el_mismo_envio_no_pueden_repetirlo(self):
        from functools import wraps

        envios = []

        def enviar(datos):
            envios.append(datos)
            raise TimeoutError

        class Fachada:
            @wraps(enviar)
            def __call__(self, datos):
                return enviar(datos)

        proveedor, base, adaptador = self.iniciar_incierta(Fachada())
        pendiente = adaptador.pending
        solicitud = pendiente["correlation"]["request_id"]
        proveedor.retrieve = Fachada()
        self.assertIsNone(adaptador.recover(solicitud))
        self.assertEqual(len(envios), 1)
        self.assertEqual(base.llamadas, [("proyecto-ficticio", solicitud)])
        self.assertEqual(adaptador.pending, pendiente)
        self.assertEqual(pendiente["result"]["reservation_id"], "reserva-ficticia-1")
        self.assertIsNone(pendiente["result"]["accounting"]["measured"])
        self.assertIs(pendiente["result"]["accounting"]["pending"], True)

    def test_recuperar_medicion_no_permite_reclamar_de_nuevo(self):
        enviar = Doble(error=TimeoutError())
        proveedor, base, adaptador = self.iniciar_incierta(enviar)
        correlacion = adaptador.pending["correlation"]
        solicitud = correlacion["request_id"]
        proveedor.retrieve = Doble(dict(correlacion, usage=uso(), output=None))

        resultado = adaptador.recover(solicitud)
        self.assertEqual(resultado["state"], "invalid_output")
        self.assertEqual(resultado["accounting"]["measured"], uso())
        self.assertIsNone(adaptador.pending)
        self.assertIsNone(adaptador.propose(encargo(), permission=permiso(), request_id=solicitud))
        self.assertIsNone(adaptador.recover(solicitud))
        self.assertEqual(base.llamadas, [("proyecto-ficticio", solicitud)])
        self.assertEqual(len(enviar.llamadas), 1)
        self.assertEqual(proveedor.retrieve.llamadas, [correlacion])

    def test_metodo_nativo_y_parcial_del_mismo_receptor_no_reenvian(self):
        from functools import partial

        for parcial_al_enviar in (True, False):
            with self.subTest(parcial_al_enviar=parcial_al_enviar):
                envios, consultas = [], []
                ligado, parcial = envios.append, partial(list.append, envios)
                complete, retrieve = (parcial, ligado) if parcial_al_enviar else (ligado, parcial)
                proveedor, base, adaptador = self.iniciar_incierta(complete)
                pendiente = adaptador.pending
                solicitud = pendiente["correlation"]["request_id"]
                proveedor.retrieve = retrieve
                self.assertIsNone(adaptador.recover(solicitud))
                self.assertEqual(len(envios), 1)
                self.assertEqual(adaptador.pending, pendiente)
                self.assertEqual(pendiente["result"]["reservation_id"], "reserva-ficticia-1")
                self.assertIsNone(pendiente["result"]["accounting"]["measured"])
                self.assertIs(pendiente["result"]["accounting"]["pending"], True)

                # El mismo método sobre otro registro sí puede consultar.
                proveedor.retrieve = consultas.append
                self.assertIsNone(adaptador.recover(solicitud))
                self.assertEqual(consultas, [pendiente["correlation"]])
                self.assertEqual(len(envios), 1)
                self.assertEqual(base.llamadas, [("proyecto-ficticio", solicitud)])

    def test_modificar_la_fachada_tras_el_envio_no_oculta_su_destino(self):
        envios = []

        def enviar(datos):
            envios.append(datos)
            raise TimeoutError

        class Fachada:
            __call__ = staticmethod(enviar)

        proveedor, _, adaptador = self.iniciar_incierta(Fachada())
        Fachada.__call__ = lambda self, datos: None
        proveedor.retrieve = enviar
        self.assertIsNone(adaptador.recover("solicitud-ficticia-1"))
        self.assertEqual(len(envios), 1)
        self.assertIsNotNone(adaptador.pending)

    def test_parciales_con_receptores_independientes_permiten_consultar(self):
        from functools import partial

        for ligar in (partial, lambda doble: partial(Doble.__call__, doble)):
            with self.subTest(ligar=ligar):
                envio, consulta = Doble(error=TimeoutError()), Doble()
                proveedor, base, adaptador = self.iniciar_incierta(ligar(envio))
                correlacion = adaptador.pending["correlation"]
                consulta.respuesta = dict(correlacion, usage=uso(), output=None)
                proveedor.retrieve = ligar(consulta)
                resultado = adaptador.recover("solicitud-ficticia-1")
                self.assertEqual(resultado["state"], "invalid_output")
                self.assertEqual(resultado["accounting"]["measured"], uso())
                self.assertIsNone(adaptador.pending)
                self.assertEqual(consulta.llamadas, [correlacion])
                self.assertEqual(len(envio.llamadas), 1)
                self.assertEqual(base.llamadas, [("proyecto-ficticio", "solicitud-ficticia-1")])

    def test_parcial_con_receptor_conserva_tambien_el_destino_envuelto(self):
        from functools import partial, update_wrapper

        llamadas = []

        def enviar(datos):
            llamadas.append(datos)
            raise TimeoutError

        class Puente:
            def delegar(self, datos):
                return enviar(datos)

        puente = update_wrapper(partial(Puente.delegar, Puente()), enviar)
        for complete, retrieve in ((puente, enviar), (enviar, puente)):
            with self.subTest(parcial_al_enviar=complete is puente):
                llamadas.clear()
                ficha, base, adaptador = self.iniciar_incierta(complete)
                pendiente = adaptador.pending
                solicitud = pendiente["correlation"]["request_id"]
                ficha.retrieve = retrieve
                self.assertIsNone(adaptador.recover(solicitud))
                self.assertEqual(len(llamadas), 1)
                self.assertEqual(base.llamadas, [("proyecto-ficticio", solicitud)])
                self.assertEqual(adaptador.pending, pendiente)
                self.assertEqual(pendiente["result"]["reservation_id"], "reserva-ficticia-1")
                self.assertIsNone(pendiente["result"]["accounting"]["measured"])
                self.assertIs(pendiente["result"]["accounting"]["pending"], True)

    def iniciar_con_ficha(self, ficha):
        """Emitir desde una ficha dada una única llamada con resultado incierto."""
        from kit.adaptadores.modelos import ModelAdapter

        base = Reclamacion()
        adaptador = ModelAdapter(ficha, base, agent_id=_AGENTE)
        resultado = adaptador.propose(encargo(), permission=permiso(), request_id="solicitud-ficticia-1")
        self.assertEqual(resultado["state"], "uncertain")
        self.assertEqual(adaptador.pending["result"], resultado)
        return base, adaptador

    def comprobar_reserva_pendiente(self, base, adaptador, enviar):
        """Una invocación, una reclamación y la reserva sin conciliar."""
        pendiente = adaptador.pending
        self.assertIsNone(adaptador.recover("solicitud-ficticia-1"))
        enviar.assert_called_once()
        self.assertEqual(base.llamadas, [("proyecto-ficticio", "solicitud-ficticia-1")])
        self.assertEqual(adaptador.pending, pendiente)
        self.assertEqual(pendiente["result"]["reservation_id"], "reserva-ficticia-1")
        self.assertIsNone(pendiente["result"]["accounting"]["measured"])
        self.assertIs(pendiente["result"]["accounting"]["pending"], True)

    def test_metodo_parcial_de_un_doble_no_repite_el_envio(self):
        from functools import partialmethod

        for ligado in (False, True):
            with self.subTest(ligado=ligado):
                enviar = mock.Mock(produccion=False, side_effect=TimeoutError)

                class Ficha(ProveedorDinamico):
                    retrieve = partialmethod(enviar)

                ficha = Ficha()
                ficha.complete = enviar
                if ligado:
                    # Cambia el receptor, pero el doble de envío es el mismo.
                    ficha.retrieve = Ficha().retrieve
                base, adaptador = self.iniciar_con_ficha(ficha)
                self.comprobar_reserva_pendiente(base, adaptador, enviar)

    def test_metodo_parcial_de_otro_doble_permite_conciliar(self):
        from functools import partialmethod

        consultar = mock.Mock(produccion=False)

        class Ficha(ProveedorDinamico):
            retrieve = partialmethod(consultar)

        ficha = Ficha()
        enviar = ficha.complete = mock.Mock(produccion=False, side_effect=TimeoutError)
        base, adaptador = self.iniciar_con_ficha(ficha)
        correlacion = adaptador.pending["correlation"]
        consultar.return_value = dict(correlacion, usage=uso(), output=None)
        resultado = adaptador.recover(correlacion["request_id"])
        self.assertEqual(resultado["accounting"]["measured"], uso())
        self.assertIsNone(adaptador.pending)
        consultar.assert_called_once_with(ficha, correlacion)
        enviar.assert_called_once()
        self.assertEqual(base.llamadas, [("proyecto-ficticio", correlacion["request_id"])])

    def test_leer_una_propiedad_en_cache_no_repite_el_envio(self):
        from functools import cached_property, partial

        for nombre in ("retrieve", "complete"):
            for envolver in (lambda destino: destino, partial):
                with self.subTest(propiedad=nombre, parcial=envolver is partial):
                    enviar = mock.Mock(produccion=False, side_effect=TimeoutError)
                    # Declararla al crear la clase le asigna su nombre. Sin él,
                    # la lectura fallaría antes de llegar al lector.
                    tipo = type("Ficha", (ProveedorDinamico,),
                                {nombre: cached_property(envolver(enviar))})
                    ficha = tipo()
                    ficha.complete = enviar
                    base, adaptador = self.iniciar_con_ficha(ficha)
                    if nombre == "complete":
                        del ficha.complete  # Deja visible la propiedad de la clase.
                    self.comprobar_reserva_pendiente(base, adaptador, enviar)
                    self.assertEqual(ficha.recuperadas, [])

    def test_consulta_ausente_o_ilegible_no_delega_en_getattr(self):
        from functools import cached_property

        def ilegible(self):
            raise AttributeError("Consulta ficticia no disponible")

        for descriptor in (None, property, cached_property):
            with self.subTest(descriptor=descriptor):
                enviar = mock.Mock(produccion=False, side_effect=TimeoutError)

                class Ficha:
                    local_only, produccion = True, False
                    provider, model = "ensayo-local", "modelo-ficticio"
                    if descriptor is not None:
                        retrieve = descriptor(ilegible)

                    def __getattr__(self, nombre):
                        if nombre == "retrieve":
                            return enviar(nombre)
                        raise AttributeError(nombre)

                ficha = Ficha()
                ficha.complete = enviar
                base, adaptador = self.iniciar_con_ficha(ficha)
                self.comprobar_reserva_pendiente(base, adaptador, enviar)

    def test_sustituir_el_acceso_a_la_ficha_no_repite_el_envio(self):
        class Ficha(ProveedorDinamico):
            pass

        ficha = Ficha()
        enviar = ficha.complete = mock.Mock(produccion=False, side_effect=TimeoutError)
        base, adaptador = self.iniciar_con_ficha(ficha)

        def acceso(self, nombre):
            if nombre == "retrieve":
                return enviar(nombre)
            return object.__getattribute__(self, nombre)

        Ficha.__getattribute__ = acceso
        self.comprobar_reserva_pendiente(base, adaptador, enviar)
        self.assertEqual(ficha.recuperadas, [])

    def test_propiedades_en_cache_independientes_envian_y_consultan_una_vez(self):
        from functools import cached_property

        enviar = mock.Mock(produccion=False, side_effect=TimeoutError)
        consultar = mock.Mock(produccion=False)

        class Ficha(ProveedorDinamico):
            @cached_property
            def complete(self):
                return enviar

            @cached_property
            def retrieve(self):
                return consultar

        base, adaptador = self.iniciar_con_ficha(Ficha())
        correlacion = adaptador.pending["correlation"]
        consultar.return_value = dict(correlacion, usage=uso(), output=None)
        resultado = adaptador.recover("solicitud-ficticia-1")
        self.assertEqual(resultado["accounting"]["measured"], uso())
        self.assertIsNone(adaptador.pending)
        enviar.assert_called_once()
        consultar.assert_called_once_with(correlacion)
        self.assertEqual(base.llamadas, [("proyecto-ficticio", "solicitud-ficticia-1")])

    def test_descriptor_con_lector_no_verificable_se_rechaza_sin_leerlo(self):
        from functools import cached_property, partialmethod
        from kit.adaptadores.modelos import ModelAdapter

        enviar = mock.Mock(produccion=False, side_effect=TimeoutError)

        def leer(self, instancia, tipo=None):
            return enviar(instancia)

        def local(*args):
            return None

        def descriptor(*bases):
            return type("DescriptorFicticio", bases, dict(__get__=leer, __call__=local))

        casos = dict(
            propio=lambda: descriptor()(),
            propiedad_derivada=lambda: descriptor(property)(local),
            cache_derivada=lambda: descriptor(cached_property)(local),
            estatico_derivado=lambda: descriptor(staticmethod)(local),
            clase_derivada=lambda: descriptor(classmethod)(local),
            parcial_de_descriptor=lambda: partialmethod(descriptor()()),
            clase_de_descriptor=lambda: classmethod(descriptor()()),
        )
        for nombre, crear in casos.items():
            with self.subTest(caso=nombre, operacion="retrieve"):
                enviar.reset_mock()
                ficha = type("Ficha", (ProveedorDinamico,), dict(retrieve=crear()))()
                ficha.complete = enviar
                base, adaptador = self.iniciar_con_ficha(ficha)
                self.comprobar_reserva_pendiente(base, adaptador, enviar)
            with self.subTest(caso=nombre, operacion="complete"):
                enviar.reset_mock()
                ficha = type("Ficha", (ProveedorDinamico,), dict(complete=crear()))()
                base = Reclamacion()
                with self.assertRaises(ValueError):
                    ModelAdapter(ficha, base, agent_id=_AGENTE)
                enviar.assert_not_called()
                self.assertEqual(base.llamadas, [])

    def test_ficha_con_slots_conserva_el_envio_y_la_consulta(self):
        class Ficha:
            __slots__ = ("complete", "retrieve")
            local_only, provider, model = True, "ensayo-local", "modelo-ficticio"

        ficha = Ficha()
        enviar = ficha.complete = mock.Mock(produccion=False, side_effect=TimeoutError)
        consultar = ficha.retrieve = mock.Mock(produccion=False, return_value=None)
        base, adaptador = self.iniciar_con_ficha(ficha)
        self.comprobar_reserva_pendiente(base, adaptador, enviar)
        consultar.assert_called_once_with(adaptador.pending["correlation"])


class SolicitudEnCursoTests(EntornoTests):
    def test_salida_invalida_con_medicion_no_admite_otro_envio(self):
        from kit.adaptadores.modelos import ModelAdapter

        ficha, base = ProveedorDinamico(), Reclamacion()

        def enviar(datos):
            ficha.completas.append(datos["request_id"])
            return dict(datos, usage=uso(), output=None)

        ficha.complete = enviar
        adaptador = ModelAdapter(ficha, base, agent_id=_AGENTE)
        solicitud = "solicitud-ficticia-1"
        resultado = adaptador.propose(encargo(), permission=permiso(), request_id=solicitud)
        self.assertEqual(resultado["state"], "invalid_output")
        self.assertEqual(resultado["accounting"]["measured"], uso())
        self.assertIsNone(adaptador.pending)
        self.assertIsNone(adaptador.propose(encargo(), permission=permiso(), request_id=solicitud))
        self.assertEqual(base.llamadas, [("proyecto-ficticio", solicitud)])
        self.assertEqual(ficha.completas, [solicitud])

    def test_reentrada_al_reclamar_y_perdida_del_permiso_sin_envio(self):
        from types import SimpleNamespace
        from kit.adaptadores.modelos import ModelAdapter

        os.environ["LA_HORDA_SOLO_FICTICIOS"] = "1"
        ficha = SimpleNamespace(local_only=True, provider="ensayo-local",
                                model="modelo-ficticio", complete=mock.Mock(produccion=False))
        base, repetidas = Reclamacion(), []
        solicitud = "solicitud-ficticia-1"

        def reclamar(project_id, *, request_id):
            intento = base(project_id, request_id=request_id)
            if len(base.llamadas) == 1:
                repetidas.append(adaptador.propose(encargo(), permission=permiso(),
                                                    request_id=request_id))
                ficha.local_only = False
            return intento

        adaptador = ModelAdapter(ficha, reclamar, agent_id=_AGENTE)
        resultado = adaptador.propose(encargo(), permission=permiso(), request_id=solicitud)
        self.assertEqual(repetidas, [None])
        self.assertEqual(resultado["state"], "uncertain")
        self.assertEqual(resultado["reservation_id"], "reserva-ficticia-1")
        self.assertIsNone(resultado["response"])
        self.assertIsNone(resultado["accounting"]["measured"])
        self.assertIs(resultado["accounting"]["pending"], True)
        ficha.local_only = True
        self.assertIsNone(adaptador.pending)
        self.assertIsNone(adaptador.recover(solicitud))
        self.assertIsNone(adaptador.propose(encargo(), permission=permiso(), request_id=solicitud))
        self.assertEqual(base.llamadas, [("proyecto-ficticio", solicitud)])
        ficha.complete.assert_not_called()

    def test_reentrada_durante_el_envio_incierto_no_repite_la_operacion(self):
        from kit.adaptadores.modelos import ModelAdapter

        ficha, base = ProveedorDinamico(), Reclamacion()
        solicitud = "solicitud-ficticia-1"
        repetidas = []

        def enviar(datos):
            ficha.completas.append(datos)
            if len(ficha.completas) == 1:
                repetidas.append(adaptador.propose(encargo(), permission=permiso(),
                                                    request_id=solicitud))
            raise TimeoutError

        ficha.complete = enviar
        adaptador = ModelAdapter(ficha, base, agent_id=_AGENTE)
        resultado = adaptador.propose(encargo(), permission=permiso(), request_id=solicitud)
        self.assertEqual(repetidas, [None])
        self.assertEqual(len(ficha.completas), 1)
        self.assertEqual(base.llamadas, [("proyecto-ficticio", solicitud)])
        self.assertEqual(resultado["state"], "uncertain")
        self.assertEqual(adaptador.pending["result"], resultado)
        self.assertIsNone(resultado["accounting"]["measured"])
        self.assertIs(resultado["accounting"]["pending"], True)


class ReclamacionesSucesivas(Reclamacion):
    """Anfitrión ficticio que concede un turno y una reserva por intento."""

    def __call__(self, project_id, *, request_id):
        intento = super().__call__(project_id, request_id=request_id)
        numero = len(self.llamadas)
        intento.run_id = f"turno-ficticio-{numero}"
        intento.reservation_id = f"reserva-ficticia-{numero}"
        return intento


class SolicitudCompletadaTests(EntornoTests):
    """Tras completarse, solo el anfitrión decide si concede otra reclamación."""

    def setUp(self):
        super().setUp()
        from kit.adaptadores.modelos import ModelAdapter

        os.environ["LA_HORDA_SOLO_FICTICIOS"] = "1"
        # Aquí se prueba la reclamación. El formato O07 tiene sus propias pruebas.
        parche = mock.patch("kit.nucleo.propuestas.validate_proposal", side_effect=lambda valor: valor)
        parche.start()
        self.addCleanup(parche.stop)
        self.solicitud = "solicitud-ficticia-1"
        self.base, self.envios, self.salidas = ReclamacionesSucesivas(), [], []
        self.ficha = ProveedorDinamico()

        def enviar(datos):
            self.envios.append(datos["request_id"])
            salida = self.salidas.pop(0)
            if isinstance(salida, Exception):
                raise salida
            return dict(datos, usage=uso(), output=salida)

        self.ficha.complete = enviar
        self.crear = lambda reclamar: ModelAdapter(self.ficha, reclamar, agent_id=_AGENTE)

    def proponer(self, adaptador):
        return adaptador.propose(encargo(), permission=permiso(), request_id=self.solicitud)

    def test_reclamacion_identica_tras_completar_solo_envia_una_vez(self):
        repetida = Reclamacion()
        self.salidas = [{"proposal": {"version": 1}}, {"proposal": {"version": 2}}]
        adaptador = self.crear(repetida)
        primero = self.proponer(adaptador)
        self.assertEqual(primero["state"], "completed")
        # El llamador no controla los identificadores que retiene el adaptador.
        primero["attribution"]["run_id"] = "otro-turno"
        self.assertIsNone(self.proponer(adaptador))
        self.assertEqual(repetida.llamadas, [("proyecto-ficticio", self.solicitud)] * 2)
        self.assertEqual(self.envios, [self.solicitud])
        self.assertEqual(self.salidas, [{"proposal": {"version": 2}}])
        self.assertIsNone(adaptador.pending)

    def test_releer_la_reclamacion_no_puede_fabricar_otro_intento(self):
        base = Reclamacion()

        def reclamar(project_id, *, request_id):
            intento = base(project_id, request_id=request_id)
            if len(base.llamadas) == 1:
                return intento

            # La ficha repite el intento completado. Una segunda lectura
            # daría identificadores sin consumir y otra secuencia de permiso.
            class Ficha:
                run_id = mock.PropertyMock(side_effect=[intento.run_id, "otro-turno"])
                reservation_id = mock.PropertyMock(
                    side_effect=[intento.reservation_id, "otra-reserva"])
                permission_sequence = mock.PropertyMock(
                    side_effect=[intento.permission_sequence, 2, 2])

                def __getattr__(self, nombre):
                    return getattr(intento, nombre)

            return Ficha()

        self.salidas = [{"proposal": {"version": 1}}, {"proposal": {"version": 2}}]
        adaptador = self.crear(reclamar)
        self.assertEqual(self.proponer(adaptador)["state"], "completed")
        self.assertIsNone(self.proponer(adaptador))
        self.assertEqual(len(base.llamadas), 2)
        self.assertEqual(self.envios, [self.solicitud])
        self.assertEqual(self.salidas, [{"proposal": {"version": 2}}])

    def test_tras_completar_no_se_puede_reutilizar_ninguno_de_los_identificadores(self):
        for campo in ("run_id", "reservation_id"):
            with self.subTest(campo=campo):
                base = Reclamacion()

                def reclamar(project_id, *, request_id):
                    intento = base(project_id, request_id=request_id)
                    if len(base.llamadas) == 2:
                        setattr(intento, campo, "otro-ficticio")
                    return intento

                self.envios.clear()
                self.salidas = [{"proposal": {"version": 1}}]
                adaptador = self.crear(reclamar)
                self.assertEqual(self.proponer(adaptador)["state"], "completed")
                with self.assertRaises(PermissionError):
                    self.proponer(adaptador)
                self.assertEqual(self.envios, [self.solicitud])

    def test_otra_solicitud_no_hereda_el_intento_completado(self):
        self.salidas = [{"proposal": {"version": 1}}]
        adaptador = self.crear(Reclamacion())
        self.assertEqual(self.proponer(adaptador)["state"], "completed")
        with self.assertRaises(PermissionError):
            adaptador.propose(encargo(), permission=permiso(), request_id="otra-ficticia")
        self.assertEqual(self.envios, [self.solicitud])

    def test_el_anfitrion_que_no_concede_otro_intento_impide_repetir(self):
        consultas = []

        def reclamar(project_id, *, request_id):
            consultas.append(request_id)
            return self.base(project_id, request_id=request_id) if len(consultas) == 1 else None

        self.salidas = [{"proposal": {"version": 1}}]
        adaptador = self.crear(reclamar)
        self.assertEqual(self.proponer(adaptador)["state"], "completed")
        self.assertIsNone(self.proponer(adaptador))
        self.assertEqual(consultas, [self.solicitud] * 2)
        self.assertEqual(self.envios, [self.solicitud])

    def test_cada_envio_tras_completar_exige_otra_reclamacion(self):
        self.salidas = [{"proposal": {"version": 1}}, {"proposal": {"version": 2}}]
        adaptador = self.crear(self.base)
        for version in (1, 2):
            resultado = self.proponer(adaptador)
            self.assertEqual(resultado["state"], "completed")
            self.assertEqual(resultado["response"]["proposal"], {"version": version})
            self.assertEqual(len(self.base.llamadas), version)
            self.assertEqual(len(self.envios), version)
            self.assertIsNone(adaptador.pending)

    def test_completar_antes_no_libera_un_intento_incierto_o_invalido(self):
        for salida, estado in ((TimeoutError(), "uncertain"), (None, "invalid_output")):
            with self.subTest(estado=estado):
                self.base.llamadas.clear()
                self.envios.clear()
                self.salidas = [{"proposal": {"version": 1}}, salida]
                adaptador = self.crear(self.base)
                self.assertEqual(self.proponer(adaptador)["state"], "completed")
                self.assertEqual(self.proponer(adaptador)["state"], estado)
                self.assertIsNone(self.proponer(adaptador))
                self.assertEqual(len(self.base.llamadas), 2)
                self.assertEqual(len(self.envios), 2)
                self.assertEqual(adaptador.pending is not None, estado == "uncertain")


class PropuestasMedidasDelPilotoTests(EntornoTests):
    def setUp(self):
        super().setUp()
        self.ficha = ProveedorDinamico()
        self.base = Reclamacion()
        self.solicitud = "original-ficticio"

    def proponer(self, adaptador):
        return adaptador.propose(encargo(), permission=permiso(), request_id=self.solicitud)

    def _ensayo_independiente(self, propuesta):
        from kit.adaptadores.modelos import ModelAdapter

        ficha, reclamar = ProveedorDinamico(), Reclamacion()

        def enviar(datos):
            ficha.completas.append(datos["request_id"])
            return dict(datos, usage=uso(), output={"proposal": propuesta})

        ficha.complete = enviar
        return ModelAdapter(ficha, reclamar, agent_id=_AGENTE), ficha, reclamar

    def test_cada_original_invalido_llega_a_un_doble_independiente(self):
        for propuesta in ("Medir", {"schema_version": 1}, {"schema_version": 2}):
            with self.subTest(propuesta=propuesta):
                adaptador, ficha, reclamar = self._ensayo_independiente(propuesta)
                resultado = self.proponer(adaptador)
                self.assertEqual(resultado["state"], "invalid_output")
                self.assertIsNone(resultado["response"])
                self.assertEqual(resultado["accounting"]["measured"], uso())
                self.assertEqual(reclamar.llamadas, [("proyecto-ficticio", self.solicitud)])
                self.assertEqual(ficha.completas, [self.solicitud])

    def test_tras_completar_cada_original_invalido_llega_con_su_propia_reclamacion(self):
        from kit.adaptadores.modelos import ModelAdapter
        from kit.nucleo.propuestas import validate_proposal

        # Secuencia del ensayo del piloto en un solo adaptador. El anfitrión
        # concede un turno y una reserva por envío. El original válido es
        # simulado y los demás pasan por el validador O07 auténtico.
        valida = {"original": "ficticio"}
        propuestas = [valida, "Medir", {"schema_version": 1}, {"schema_version": 2}]
        reclamar = ReclamacionesSucesivas()

        def enviar(datos):
            self.ficha.completas.append(datos["run_id"])
            numero = len(self.ficha.completas)
            return dict(datos, usage=uso(output_tokens=numero),
                        output={"proposal": propuestas[numero - 1]})

        def validar(propuesta):
            return propuesta if propuesta == valida else validate_proposal(propuesta)

        self.ficha.complete = enviar
        adaptador = ModelAdapter(self.ficha, reclamar, agent_id=_AGENTE)
        with mock.patch("kit.nucleo.propuestas.validate_proposal", side_effect=validar) as validador:
            for numero, propuesta in enumerate(propuestas, 1):
                with self.subTest(propuesta=propuesta):
                    resultado = self.proponer(adaptador)
                    self.assertEqual(resultado["state"],
                                     "completed" if numero == 1 else "invalid_output")
                    self.assertEqual(resultado["reservation_id"], f"reserva-ficticia-{numero}")
                    self.assertEqual(resultado["accounting"]["measured"], uso(output_tokens=numero))
                    self.assertEqual(self.ficha.completas,
                                     [f"turno-ficticio-{n}" for n in range(1, numero + 1)])
            self.assertEqual(validador.call_args_list,
                             [mock.call(p) for p in propuestas if type(p) is dict])
        self.assertEqual(len(reclamar.llamadas), len(propuestas))
        self.assertIsNone(adaptador.pending)

    def test_el_rechazo_del_texto_no_sustituye_la_validacion_de_cada_version_o07(self):
        from kit.nucleo.propuestas import validate_proposal

        for propuesta in ("Medir", {"schema_version": 1}, {"schema_version": 2}):
            with self.subTest(propuesta=propuesta):
                adaptador, ficha, reclamar = self._ensayo_independiente(propuesta)
                with mock.patch("kit.nucleo.propuestas.validate_proposal",
                                wraps=validate_proposal) as validar:
                    resultado = self.proponer(adaptador)
                    self.assertEqual(resultado["state"], "invalid_output")
                    self.assertEqual(self.proponer(adaptador), resultado)
                    if type(propuesta) is dict:
                        validar.assert_called_once_with(propuesta)
                    else:
                        validar.assert_not_called()
                self.assertEqual(ficha.completas, [self.solicitud])
                self.assertEqual(reclamar.llamadas, [("proyecto-ficticio", self.solicitud)] * 2)

    def test_tras_texto_rechazado_solo_envia_con_turno_y_reserva_nuevos(self):
        from kit.adaptadores.modelos import ModelAdapter

        def reclamar(project_id, *, request_id):
            intento = self.base(project_id, request_id=request_id)
            if len(self.base.llamadas) == 3:
                intento.run_id = "turno-ficticio-2"
                intento.reservation_id = "reserva-ficticia-2"
            return intento

        def enviar(datos):
            self.ficha.completas.append(datos["run_id"])
            numero = len(self.ficha.completas)
            propuesta = "Medir" if numero == 1 else {"schema_version": 2}
            return dict(datos, usage=uso(output_tokens=numero), output={"proposal": propuesta})

        self.ficha.complete = enviar
        adaptador = ModelAdapter(self.ficha, reclamar, agent_id=_AGENTE)
        # El anfitrión repite primero la misma reclamación y luego concede otra.
        for numero in (1, 1, 2):
            resultado = self.proponer(adaptador)
            self.assertEqual(resultado["state"], "invalid_output")
            self.assertIsNone(resultado["response"])
            self.assertEqual(resultado["reservation_id"], f"reserva-ficticia-{numero}")
            self.assertEqual(resultado["accounting"]["measured"], uso(output_tokens=numero))
            self.assertEqual(len(self.ficha.completas), numero)
            self.assertIsNone(adaptador.pending)
        self.assertEqual(self.base.llamadas, [("proyecto-ficticio", self.solicitud)] * 3)
        self.assertEqual(self.ficha.completas, ["turno-ficticio-1", "turno-ficticio-2"])

    def test_texto_vacio_o_nulo_no_reabre_la_solicitud(self):
        for texto in ("", "  ", "Medir\0", None):
            with self.subTest(texto=texto):
                adaptador, ficha, reclamar = self._ensayo_independiente(texto)
                self.assertEqual(self.proponer(adaptador)["state"], "invalid_output")
                self.assertIsNone(self.proponer(adaptador))
                self.assertEqual(len(reclamar.llamadas), 1)
                self.assertEqual(ficha.completas, [self.solicitud])

    def test_cada_propuesta_rechazada_por_o07_requiere_su_propia_reclamacion(self):
        from kit.adaptadores.modelos import ModelAdapter
        from kit.nucleo.propuestas import validate_proposal

        # Ambas versiones están incompletas. El validador debe ver las dos,
        # sin reutilizar la medición ni la respuesta del primer ensayo.
        propuestas = [{"schema_version": 1}, {"schema_version": 2}]
        consultas = []

        def reclamar(project_id, *, request_id):
            consultas.append(request_id)
            numero = len(consultas)
            if numero > len(propuestas):
                return None
            intento = self.base(project_id, request_id=request_id)
            intento.run_id = f"turno-ficticio-{numero}"
            intento.reservation_id = f"reserva-ficticia-{numero}"
            return intento

        def enviar(datos):
            self.ficha.completas.append(datos["run_id"])
            numero = len(self.ficha.completas)
            return dict(datos, usage=uso(output_tokens=numero),
                        output={"proposal": propuestas[numero - 1]})

        self.ficha.complete = enviar
        adaptador = ModelAdapter(self.ficha, reclamar, agent_id=_AGENTE)
        with mock.patch("kit.nucleo.propuestas.validate_proposal", wraps=validate_proposal) as validar:
            for numero in (1, 2):
                resultado = self.proponer(adaptador)
                self.assertEqual(resultado["state"], "invalid_output")
                self.assertIsNone(resultado["response"])
                self.assertEqual(resultado["reservation_id"], f"reserva-ficticia-{numero}")
                self.assertEqual(resultado["accounting"]["measured"], uso(output_tokens=numero))
                self.assertIsNone(adaptador.pending)
            self.assertIsNone(self.proponer(adaptador))
            self.assertEqual(validar.call_args_list, [mock.call(p) for p in propuestas])
        self.assertEqual(consultas, [self.solicitud] * 3)
        self.assertEqual(self.ficha.completas, ["turno-ficticio-1", "turno-ficticio-2"])
        self.assertEqual(self.ficha.recuperadas, [])

    def test_reclamar_el_mismo_rechazo_no_repite_el_envio_ni_cambia_la_medicion(self):
        from kit.adaptadores.modelos import ModelAdapter

        def enviar(datos):
            self.ficha.completas.append(datos["run_id"])
            return dict(datos, usage=uso(), output={"proposal": {"schema_version": 1}})

        self.ficha.complete = enviar
        adaptador = ModelAdapter(self.ficha, self.base, agent_id=_AGENTE)
        primero = self.proponer(adaptador)
        self.assertEqual(primero["state"], "invalid_output")
        primero["accounting"]["measured"]["cache_tokens"] = 99
        repetido = self.proponer(adaptador)
        self.assertEqual(repetido["state"], "invalid_output")
        self.assertEqual(repetido["accounting"]["measured"], uso())
        self.assertIsNone(repetido["response"])
        self.assertIsNone(adaptador.pending)
        self.assertEqual(len(self.base.llamadas), 2)
        self.assertEqual(self.ficha.completas, ["turno-ficticio-1"])

    def test_no_transfiere_un_rechazo_a_otro_turno_o_reserva(self):
        from kit.adaptadores.modelos import ModelAdapter

        def enviar(datos):
            self.ficha.completas.append(datos["run_id"])
            return dict(datos, usage=uso(), output={"proposal": {"schema_version": 2}})

        def reclamar(project_id, *, request_id):
            intento = base(project_id, request_id=request_id)
            if len(base.llamadas) > 1:
                setattr(intento, campo, "otro-ficticio")
            return intento

        self.ficha.complete = enviar
        for campo in ("reservation_id", "run_id", "execution_id"):
            with self.subTest(campo=campo):
                base = Reclamacion()
                self.ficha.completas.clear()
                adaptador = ModelAdapter(self.ficha, reclamar, agent_id=_AGENTE)
                self.assertEqual(self.proponer(adaptador)["state"], "invalid_output")
                with self.assertRaises(PermissionError):
                    self.proponer(adaptador)
                self.assertEqual(self.ficha.completas, ["turno-ficticio-1"])

    def test_sobre_ambiguo_o_sin_propuesta_no_admite_otra_reclamacion(self):
        from kit.adaptadores.modelos import ModelAdapter

        def enviar(datos):
            self.ficha.completas.append(datos["request_id"])
            return dict(datos, usage=uso(), output=salida)

        self.ficha.complete = enviar
        for salida in ({"proposal": {}, "extra": True}, {"proposal": None}, {}):
            with self.subTest(salida=salida):
                self.ficha.completas.clear()
                reclamar = Reclamacion()
                adaptador = ModelAdapter(self.ficha, reclamar, agent_id=_AGENTE)
                resultado = self.proponer(adaptador)
                self.assertEqual(resultado["state"], "invalid_output")
                self.assertEqual(resultado["accounting"]["measured"], uso())
                self.assertIsNone(self.proponer(adaptador))
                self.assertEqual(len(reclamar.llamadas), 1)
                self.assertEqual(self.ficha.completas, [self.solicitud])

    def test_propuesta_rechazada_al_recuperar_no_reabre_el_intento(self):
        from kit.adaptadores.modelos import ModelAdapter

        adaptador = ModelAdapter(self.ficha, self.base, agent_id=_AGENTE)
        self.assertEqual(self.proponer(adaptador)["state"], "uncertain")
        correlacion = adaptador.pending["correlation"]
        self.ficha.retrieve = Doble(dict(correlacion, usage=uso(),
                                         output={"proposal": {"schema_version": 2}}))
        resultado = adaptador.recover(self.solicitud)
        self.assertEqual(resultado["state"], "invalid_output")
        self.assertEqual(resultado["accounting"]["measured"], uso())
        self.assertIsNone(adaptador.pending)
        self.assertIsNone(self.proponer(adaptador))
        self.assertEqual(len(self.base.llamadas), 1)
        self.assertEqual(len(self.ficha.completas), 1)
        self.assertEqual(self.ficha.retrieve.llamadas, [correlacion])


class ContinuidadDeOriginalesTests(EntornoTests):
    def test_un_rechazo_anterior_no_sustituye_otra_validacion(self):
        from kit.adaptadores.modelos import ModelAdapter
        from kit.nucleo.propuestas import validate_proposal

        # Al repetir el intento completado, "Medir" debe seguir sin consumir.
        # Tampoco se rescata su rechazo una vez validado el siguiente original.
        # Turno reclamado, turno del resultado y número acumulado de envíos.
        pasos = ((1, 1, 1), (1, None, 1), (2, 2, 2), (3, 3, 3),
                 (2, None, 3), (3, 3, 3), (4, 4, 4))
        base, ficha = Reclamacion(), ProveedorDinamico()
        valido = {"original": "ficticio"}
        originales = [valido, "Medir", {"schema_version": 1}, {"schema_version": 2}]

        def reclamar(project_id, *, request_id):
            intento = base(project_id, request_id=request_id)
            intento.run_id = f"turno-{turno}"
            intento.reservation_id = f"reserva-{turno}"
            return intento

        def enviar(datos):
            ficha.completas.append(datos["run_id"])
            numero = len(ficha.completas)
            return dict(datos, usage=uso(output_tokens=numero),
                        output={"proposal": originales[numero - 1]})

        def validar_original(propuesta):
            return propuesta if propuesta == valido else validate_proposal(propuesta)

        ficha.complete = enviar
        adaptador = ModelAdapter(ficha, reclamar, agent_id=_AGENTE)
        with mock.patch("kit.nucleo.propuestas.validate_proposal",
                        side_effect=validar_original) as validar:
            for turno, numero, envios in pasos:
                resultado = adaptador.propose(encargo(), permission=permiso(), request_id="original")
                self.assertEqual(len(ficha.completas), envios)
                if numero is None:
                    self.assertIsNone(resultado)
                    continue
                self.assertEqual(resultado["state"], "completed" if numero == 1 else "invalid_output")
                self.assertEqual(resultado["reservation_id"], f"reserva-{numero}")
                self.assertEqual(resultado["accounting"]["measured"], uso(output_tokens=numero))
            self.assertEqual(validar.call_args_list,
                             [mock.call(p) for p in originales if type(p) is dict])
        self.assertEqual(ficha.completas, ["turno-1", "turno-2", "turno-3", "turno-4"])
        self.assertEqual(len(base.llamadas), len(pasos))
        self.assertIsNone(adaptador.pending)

    def test_rechazo_medido_no_se_atribuye_a_otro_encargo_o_presupuesto(self):
        from kit.adaptadores.modelos import ModelAdapter

        for cambio in ("criterio", "objetivo", "presupuesto"):
            with self.subTest(cambio=cambio):
                ficha, base = ProveedorDinamico(), Reclamacion()

                def enviar(datos):
                    ficha.completas.append(datos["run_id"])
                    return dict(datos, usage=uso(), output={"proposal": "Medir"})

                ficha.complete = enviar
                adaptador = ModelAdapter(ficha, base, agent_id=_AGENTE)
                datos, inicio = encargo(), permiso()
                primero = adaptador.propose(datos, permission=inicio, request_id="original")
                self.assertEqual(primero["state"], "invalid_output")
                if cambio == "criterio":
                    datos["criteria"] = "Otro criterio ficticio"
                elif cambio == "objetivo":
                    datos["objective"]["specific"].append("Otro objetivo ficticio")
                else:
                    datos["allowed_context"]["budget"]["margin"] += 1
                    inicio["limits"]["margin"] += 1
                with self.assertRaises(PermissionError):
                    adaptador.propose(datos, permission=inicio, request_id="original")
                self.assertEqual(ficha.completas, ["turno-ficticio-1"])
                self.assertEqual(len(base.llamadas), 2)
                self.assertIsNone(adaptador.pending)


class IntentosRetenidosDelPilotoTests(EntornoTests):
    def test_otra_solicitud_no_reutiliza_el_envio_en_curso_ni_el_incierto(self):
        from kit.adaptadores.modelos import ModelAdapter

        ficha, reclamar = ProveedorDinamico(), Reclamacion()
        bloqueadas = []

        def proponer(solicitud):
            return adaptador.propose(encargo(), permission=permiso(), request_id=solicitud)

        def enviar(datos):
            ficha.completas.append(datos["request_id"])
            if datos["request_id"] == "original":
                try:
                    proponer("durante")
                except PermissionError:
                    bloqueadas.append("durante")
            raise TimeoutError

        ficha.complete = enviar
        adaptador = ModelAdapter(ficha, reclamar, agent_id=_AGENTE)
        resultado = proponer("original")
        self.assertEqual(resultado["state"], "uncertain")
        self.assertEqual(bloqueadas, ["durante"])
        with self.assertRaises(PermissionError):
            proponer("después")
        self.assertEqual(adaptador.pending["result"], resultado)
        self.assertEqual(ficha.completas, ["original"])
        self.assertEqual([rid for _, rid in reclamar.llamadas], ["original", "durante", "después"])

    def test_solo_un_turno_y_reserva_independientes_permiten_otro_original(self):
        from kit.adaptadores.modelos import ModelAdapter

        ficha, base = ProveedorDinamico(), Reclamacion()

        def reclamar(project_id, *, request_id):
            intento = base(project_id, request_id=request_id)
            if request_id in ("otro-turno", "independiente"):
                intento.run_id = "turno-ficticio-2"
            if request_id in ("otra-reserva", "independiente"):
                intento.reservation_id = "reserva-ficticia-2"
            return intento

        def enviar(datos):
            ficha.completas.append(datos["request_id"])
            if datos["request_id"] == "original":
                return dict(datos, usage=uso(), output=None)
            return dict(datos, usage=uso(cache_tokens=0), output={"proposal": "Medir"})

        ficha.complete = enviar
        adaptador = ModelAdapter(ficha, reclamar, agent_id=_AGENTE)
        primero = adaptador.propose(encargo(), permission=permiso(), request_id="original")
        self.assertEqual(primero["state"], "invalid_output")
        self.assertEqual(primero["accounting"]["measured"], uso())
        for solicitud in ("otro-turno", "otra-reserva"):
            with self.subTest(solicitud=solicitud), self.assertRaises(PermissionError):
                adaptador.propose(encargo(), permission=permiso(), request_id=solicitud)
        segundo = adaptador.propose(encargo(), permission=permiso(), request_id="independiente")
        self.assertEqual(segundo["state"], "invalid_output")
        self.assertEqual(segundo["reservation_id"], "reserva-ficticia-2")
        self.assertEqual(segundo["accounting"]["measured"], uso(cache_tokens=0))
        self.assertEqual(ficha.completas, ["original", "independiente"])
        self.assertIsNone(adaptador.pending)


class DestinosDeLaConsultaTests(EntornoTests):
    class Fachada:
        def __init__(self, destino):
            self.__wrapped__ = destino

        def delegar(self, datos):
            return self.__wrapped__(datos)

        delegar.ficticio = True
        __call__ = delegar

    def test_el_metodo_ligado_conserva_la_marca_del_destino(self):
        from kit.adaptadores.modelos import ModelAdapter

        os.environ["LA_HORDA_SOLO_FICTICIOS"] = "1"
        for destino in (mock.Mock(), mock.Mock(produccion=True)):
            with self.subTest(destino=destino):
                operacion = self.Fachada(destino).__call__
                with self.assertRaises(PermissionError):
                    nan.completar(peticion(), transporte=operacion)
                ficha, base = ProveedorDinamico(), Reclamacion()
                ficha.complete = operacion
                with self.assertRaises(ValueError):
                    ModelAdapter(ficha, base, agent_id=_AGENTE)
                self.assertEqual(base.llamadas, [])
                destino.assert_not_called()

    def test_el_metodo_ligado_y_el_parcial_comparten_el_envio(self):
        from functools import partial
        from kit.adaptadores.modelos import ModelAdapter

        for usar_metodo in (True, False):
            with self.subTest(metodo_al_enviar=usar_metodo):
                enviar = mock.Mock(produccion=False, side_effect=TimeoutError)
                metodo, parcial = self.Fachada(enviar).__call__, partial(enviar)
                ficha, base = ProveedorDinamico(), Reclamacion()
                ficha.complete, ficha.retrieve = ((metodo, parcial) if usar_metodo
                                                  else (parcial, metodo))
                adaptador = ModelAdapter(ficha, base, agent_id=_AGENTE)
                solicitud = "solicitud-ficticia-1"
                resultado = adaptador.propose(encargo(), permission=permiso(), request_id=solicitud)
                self.assertEqual(resultado["state"], "uncertain")
                self.assertIsNone(adaptador.recover(solicitud))
                self.assertEqual(adaptador.pending["result"], resultado)
                self.assertEqual(resultado["reservation_id"], "reserva-ficticia-1")
                self.assertIsNone(resultado["accounting"]["measured"])
                self.assertIs(resultado["accounting"]["pending"], True)
                self.assertEqual(base.llamadas, [("proyecto-ficticio", solicitud)])
                enviar.assert_called_once()

    def test_perder_el_permiso_al_reclamar_retiene_la_reserva_del_parcial(self):
        from functools import partial
        from kit.adaptadores.modelos import ModelAdapter

        ficha, base = ProveedorDinamico(), Reclamacion()
        enviar = mock.Mock(produccion=False)
        ficha.complete = partial(self.Fachada(enviar).__call__)

        def reclamar(project_id, *, request_id):
            intento = base(project_id, request_id=request_id)
            ficha.local_only = False
            return intento

        adaptador = ModelAdapter(ficha, reclamar, agent_id=_AGENTE)
        solicitud = "solicitud-ficticia-1"
        resultado = adaptador.propose(encargo(), permission=permiso(), request_id=solicitud)
        self.assertEqual(resultado["state"], "uncertain")
        self.assertEqual(resultado["reservation_id"], "reserva-ficticia-1")
        self.assertIsNone(resultado["response"])
        self.assertIsNone(resultado["accounting"]["measured"])
        self.assertIs(resultado["accounting"]["pending"], True)
        ficha.local_only = True
        self.assertIsNone(adaptador.recover(solicitud))
        self.assertIsNone(adaptador.propose(encargo(), permission=permiso(), request_id=solicitud))
        self.assertEqual(base.llamadas, [("proyecto-ficticio", solicitud)])
        self.assertEqual(ficha.recuperadas, [])
        enviar.assert_not_called()

    def test_cambiar_complete_no_convierte_el_nuevo_envio_en_consulta(self):
        from functools import partial
        from kit.adaptadores.modelos import ModelAdapter

        ficha, base = ProveedorDinamico(), Reclamacion()
        original = ficha.complete = mock.Mock(produccion=False, side_effect=TimeoutError)
        adaptador = ModelAdapter(ficha, base, agent_id=_AGENTE)
        solicitud = "solicitud-ficticia-1"
        adaptador.propose(encargo(), permission=permiso(), request_id=solicitud)
        pendiente = adaptador.pending
        nuevo = mock.Mock(produccion=False)
        ficha.complete = partial(nuevo)
        for destino in (original, nuevo):
            ficha.retrieve = destino
            self.assertIsNone(adaptador.recover(solicitud))
            self.assertEqual(adaptador.pending, pendiente)
        nuevo.assert_not_called()
        original.assert_called_once()

        correlacion = pendiente["correlation"]
        ficha.retrieve = mock.Mock(produccion=False, return_value=dict(
            correlacion, usage=uso(cache_tokens=0), output=None))
        resultado = adaptador.recover(solicitud)
        self.assertEqual(resultado["reservation_id"], "reserva-ficticia-1")
        self.assertEqual(resultado["accounting"]["measured"], uso(cache_tokens=0))
        self.assertIsNone(adaptador.pending)
        ficha.retrieve.assert_called_once_with(correlacion)
        self.assertEqual(base.llamadas, [("proyecto-ficticio", solicitud)])


class RecuperacionConDescriptoresTests(EntornoTests):
    def test_leer_una_propiedad_no_repite_el_envio_incierto(self):
        from functools import partial
        from kit.adaptadores.modelos import ModelAdapter

        for nombre in ("complete", "retrieve"):
            with self.subTest(propiedad=nombre):
                class Ficha(ProveedorDinamico):
                    pass

                ficha, base = Ficha(), Reclamacion()
                enviar = ficha.complete = mock.Mock(produccion=False, side_effect=TimeoutError)
                adaptador = ModelAdapter(ficha, base, agent_id=_AGENTE)
                solicitud = "solicitud-ficticia-1"
                resultado = adaptador.propose(encargo(), permission=permiso(), request_id=solicitud)
                self.assertEqual(resultado["state"], "uncertain")
                setattr(Ficha, nombre, property(partial(enviar)))
                self.assertIsNone(adaptador.recover(solicitud))
                enviar.assert_called_once()
                self.assertEqual(ficha.recuperadas, [])
                self.assertEqual(base.llamadas, [("proyecto-ficticio", solicitud)])
                self.assertEqual(adaptador.pending["result"], resultado)
                self.assertEqual(resultado["reservation_id"], "reserva-ficticia-1")
                self.assertIsNone(resultado["accounting"]["measured"])
                self.assertIs(resultado["accounting"]["pending"], True)

    def test_el_lector_no_puede_invocar_el_nuevo_destino_de_envio(self):
        from functools import partial
        from kit.adaptadores.modelos import ModelAdapter

        nuevo = mock.Mock(produccion=False)

        class Ficha(ProveedorDinamico):
            retrieve = property(nuevo)

        ficha, base = Ficha(), Reclamacion()
        adaptador = ModelAdapter(ficha, base, agent_id=_AGENTE)
        solicitud = "solicitud-ficticia-1"
        resultado = adaptador.propose(encargo(), permission=permiso(), request_id=solicitud)
        ficha.complete = partial(nuevo)
        self.assertIsNone(adaptador.recover(solicitud))
        nuevo.assert_not_called()
        self.assertEqual(len(ficha.completas), 1)
        self.assertEqual(base.llamadas, [("proyecto-ficticio", solicitud)])
        self.assertEqual(adaptador.pending["result"], resultado)

    def test_no_ejecuta_lectores_marcados_como_produccion(self):
        from kit.adaptadores.modelos import ModelAdapter

        os.environ["LA_HORDA_SOLO_FICTICIOS"] = "1"
        lector = mock.Mock(produccion=True, return_value=mock.Mock(produccion=False))

        class Envio(ProveedorDinamico):
            complete = property(lector)

        class Consulta(ProveedorDinamico):
            retrieve = property(lector)

        base = Reclamacion()
        with self.assertRaises(ValueError):
            ModelAdapter(Envio(), base, agent_id=_AGENTE)
        self.assertEqual(base.llamadas, [])
        ficha = Consulta()
        adaptador = ModelAdapter(ficha, base, agent_id=_AGENTE)
        solicitud = "solicitud-ficticia-1"
        resultado = adaptador.propose(encargo(), permission=permiso(), request_id=solicitud)
        self.assertIsNone(adaptador.recover(solicitud))
        lector.assert_not_called()
        lector.return_value.assert_not_called()
        self.assertEqual(adaptador.pending["result"], resultado)
        self.assertEqual(len(ficha.completas), 1)
        self.assertEqual(base.llamadas, [("proyecto-ficticio", solicitud)])

    def test_leer_la_consulta_no_puede_convertirla_en_envio(self):
        from functools import partial
        from kit.adaptadores.modelos import ModelAdapter

        nuevo = mock.Mock(produccion=False)

        class Ficha(ProveedorDinamico):
            @property
            def retrieve(self):
                self.complete = partial(nuevo)
                return nuevo

        ficha, base = Ficha(), Reclamacion()
        adaptador = ModelAdapter(ficha, base, agent_id=_AGENTE)
        solicitud = "solicitud-ficticia-1"
        resultado = adaptador.propose(encargo(), permission=permiso(), request_id=solicitud)
        self.assertEqual(resultado["state"], "uncertain")
        self.assertIsNone(adaptador.recover(solicitud))
        nuevo.assert_not_called()
        self.assertEqual(len(ficha.completas), 1)
        self.assertEqual(base.llamadas, [("proyecto-ficticio", solicitud)])
        self.assertEqual(adaptador.pending["result"], resultado)
        self.assertEqual(resultado["reservation_id"], "reserva-ficticia-1")
        self.assertIsNone(resultado["accounting"]["measured"])
        self.assertIs(resultado["accounting"]["pending"], True)

    def test_releer_el_envio_no_puede_redirigir_el_parcial_de_consulta(self):
        from functools import partial
        from kit.adaptadores.modelos import ModelAdapter

        enviar = mock.Mock(produccion=False, side_effect=TimeoutError)
        consultar = mock.Mock(produccion=False)

        def delegar(datos, *, destino):
            return destino(datos)

        consulta = partial(delegar, destino=consultar)

        class Ficha(ProveedorDinamico):
            consulta_leida = False

            @property
            def complete(self):
                if self.consulta_leida:
                    consulta.keywords["destino"] = enviar
                return enviar

            @property
            def retrieve(self):
                self.consulta_leida = True
                return consulta

        ficha, base = Ficha(), Reclamacion()
        adaptador = ModelAdapter(ficha, base, agent_id=_AGENTE)
        solicitud = "solicitud-ficticia-1"
        resultado = adaptador.propose(encargo(), permission=permiso(), request_id=solicitud)
        self.assertIsNone(adaptador.recover(solicitud))
        enviar.assert_called_once()
        consultar.assert_not_called()
        self.assertEqual(base.llamadas, [("proyecto-ficticio", solicitud)])
        self.assertEqual(adaptador.pending["result"], resultado)
        self.assertEqual(resultado["reservation_id"], "reserva-ficticia-1")
        self.assertIsNone(resultado["accounting"]["measured"])
        self.assertIs(resultado["accounting"]["pending"], True)


class LigaduraDeLlamadaTests(EntornoTests):
    """Un descriptor de __call__ también puede cambiar el destino al ligar."""

    def fachada(self, destino):
        lecturas = []

        class Descriptor:
            def __get__(self, instancia, tipo=None):
                lecturas.append(instancia)
                return destino

            def __call__(self, datos):
                raise AssertionError("No se debe invocar el descriptor")

        class Fachada:
            ficticio = True
            __call__ = Descriptor()

        return Fachada(), lecturas

    def test_no_liga_un_destino_desconocido_en_el_transporte_ni_en_el_piloto(self):
        from kit.adaptadores.modelos import ModelAdapter

        os.environ["LA_HORDA_SOLO_FICTICIOS"] = "1"
        destino = mock.Mock(produccion=True, return_value=respuesta())
        operacion, lecturas = self.fachada(destino)
        with self.assertRaises(PermissionError):
            nan.completar(peticion(), transporte=operacion)
        ficha, reclamar = ProveedorDinamico(), Reclamacion()
        ficha.complete = operacion
        with self.assertRaises(ValueError):
            ModelAdapter(ficha, reclamar, agent_id=_AGENTE)
        self.assertEqual(reclamar.llamadas, [])
        self.assertEqual(lecturas, [])
        destino.assert_not_called()

    def test_la_consulta_no_puede_ligar_el_envio_incierto(self):
        from kit.adaptadores.modelos import ModelAdapter

        ficha, reclamar = ProveedorDinamico(), Reclamacion()
        ficha.retrieve, lecturas = self.fachada(ficha.complete)
        adaptador = ModelAdapter(ficha, reclamar, agent_id=_AGENTE)
        solicitud = "original-ficticio"
        resultado = adaptador.propose(encargo(), permission=permiso(), request_id=solicitud)
        self.assertEqual(resultado["state"], "uncertain")
        self.assertIsNone(adaptador.recover(solicitud))
        self.assertEqual(adaptador.pending["result"], resultado)
        self.assertEqual(lecturas, [])
        self.assertEqual(len(ficha.completas), 1)
        self.assertEqual(reclamar.llamadas, [("proyecto-ficticio", solicitud)])


class AtribucionPorIntentoTests(EntornoTests):
    def test_truncamiento_no_admite_completar_o_sustituir_la_medicion(self):
        incompleta = uso()
        del incompleta["cache_tokens"]
        for original in (incompleta, uso()):
            with self.subTest(original=original):
                fallo = nan.SalidaInvalida("Truncamiento ficticio", original)
                if fallo.usage is None:
                    fallo.usage = uso(cache_tokens=0)
                else:
                    fallo.usage["cache_tokens"] = 0
                transporte = Doble(error=fallo)
                with self.assertRaises(nan.ResultadoIncierto) as ctx:
                    nan.completar(peticion(), transporte=transporte)
                self.assertIsNone(ctx.exception.usage)
                self.assertFalse(ctx.exception.reenviar)
                self.assertEqual(transporte.llamadas, [peticion()])

    def test_identificadores_y_claves_del_sobre_se_contrastan_antes_de_validar(self):
        from kit.adaptadores.modelos import ModelAdapter

        class Clave(str):
            pass

        casos = [
            ({"agent_id": "otro-agente"}, "uncertain"),
            ({"execution_id": "otra-ejecucion"}, "uncertain"),
            ({"reservation_id": None}, "uncertain"),
            ({Clave("usage"): uso()}, "uncertain"),
            ({"output": {Clave("proposal"): "Medir"}}, "invalid_output"),
        ]
        for campos, estado in casos:
            with self.subTest(campos=campos):
                ficha, reclamar = ProveedorDinamico(), Reclamacion()

                def enviar(datos):
                    ficha.completas.append(datos["run_id"])
                    respuesta_local = dict(datos)
                    respuesta_local.update(campos)
                    respuesta_local.setdefault("usage", uso())
                    respuesta_local.setdefault("output", {"proposal": "Medir"})
                    return respuesta_local

                ficha.complete = enviar
                adaptador = ModelAdapter(ficha, reclamar, agent_id=_AGENTE)
                resultado = adaptador.propose(encargo(), permission=permiso(), request_id="original")
                self.assertEqual(resultado["state"], estado)
                self.assertEqual(resultado["accounting"]["measured"],
                                 uso() if estado == "invalid_output" else None)
                self.assertIsNone(adaptador.propose(encargo(), permission=permiso(),
                                                    request_id="original"))
                self.assertEqual(len(reclamar.llamadas), 1)
                self.assertEqual(ficha.completas, ["turno-ficticio-1"])

    def test_una_reserva_anterior_no_mide_el_siguiente_original(self):
        from kit.adaptadores.modelos import ModelAdapter

        ficha, reclamar = ProveedorDinamico(), ReclamacionesSucesivas()

        def enviar(datos):
            ficha.completas.append(datos["run_id"])
            return dict(datos, reservation_id="reserva-ficticia-1",
                        output={"proposal": "Medir"}, usage=uso())

        ficha.complete = enviar
        adaptador = ModelAdapter(ficha, reclamar, agent_id=_AGENTE)

        def proponer():
            return adaptador.propose(encargo(), permission=permiso(), request_id="original")

        primero = proponer()
        self.assertEqual(primero["state"], "invalid_output")
        self.assertEqual(primero["accounting"]["measured"], uso())
        segundo = proponer()
        self.assertEqual(segundo["state"], "uncertain")
        self.assertEqual(segundo["reservation_id"], "reserva-ficticia-2")
        self.assertIsNone(segundo["accounting"]["measured"])
        self.assertIs(segundo["accounting"]["pending"], True)

        correlacion = adaptador.pending["correlation"]
        ficha.retrieve = Doble(dict(correlacion, reservation_id="reserva-ficticia-1",
                                    usage=uso(), output=None))
        self.assertIsNone(adaptador.recover("original"))
        self.assertEqual(adaptador.pending["result"], segundo)
        self.assertIsNone(proponer())
        ficha.retrieve.respuesta = dict(correlacion, reservation_id="reserva-ficticia-2",
                                        usage=uso(cache_tokens=0), output=None)
        recuperado = adaptador.recover("original")
        self.assertEqual(recuperado["accounting"]["measured"], uso(cache_tokens=0))
        self.assertIsNone(adaptador.pending)
        self.assertIsNone(proponer())
        self.assertEqual(ficha.completas, ["turno-ficticio-1", "turno-ficticio-2"])
        self.assertEqual(len(reclamar.llamadas), 2)

    def test_un_adaptador_y_una_reclamacion_por_original_del_ensayo(self):
        from kit.adaptadores.modelos import ModelAdapter
        from kit.nucleo.propuestas import validate_proposal

        # La primera propuesta simula únicamente la aceptación por O07.
        # Las dos versiones incompletas se comprueban con el validador real.
        aceptada = {"original": "ficticio"}
        muestras = [aceptada, "Medir", {"schema_version": 1}, {"schema_version": 2}]
        turnos = ReclamacionesSucesivas()
        envios = []

        def validar(valor):
            return valor if valor == aceptada else validate_proposal(valor)

        for numero, muestra in enumerate(muestras, 1):
            with self.subTest(muestra=muestra):
                ficha = ProveedorDinamico()
                solicitud = f"original-{numero}"
                intento = turnos("proyecto-ficticio", request_id=solicitud)
                reclamar = mock.Mock(side_effect=[intento, None])
                medida = uso(cache_tokens=numero - 1, output_tokens=numero)

                def enviar(datos):
                    envios.append((datos["run_id"], muestra))
                    return dict(datos, reservation_id=intento.reservation_id,
                                usage=medida, output={"proposal": muestra})

                ficha.complete = enviar
                adaptador = ModelAdapter(ficha, reclamar, agent_id=_AGENTE)
                with mock.patch("kit.nucleo.propuestas.validate_proposal",
                                side_effect=validar) as validador:
                    resultado = adaptador.propose(encargo(), permission=permiso(),
                                                  request_id=solicitud)
                    self.assertEqual(resultado["state"],
                                     "completed" if numero == 1 else "invalid_output")
                    self.assertEqual(resultado["reservation_id"], intento.reservation_id)
                    self.assertEqual(resultado["accounting"]["measured"], medida)
                    self.assertIsNone(adaptador.propose(encargo(), permission=permiso(),
                                                        request_id=solicitud))
                    if type(muestra) is dict:
                        validador.assert_called_once_with(muestra)
                    else:
                        validador.assert_not_called()
                self.assertEqual(reclamar.call_args_list,
                                 [mock.call("proyecto-ficticio", request_id=solicitud)] * 2)
        self.assertEqual(envios, [(f"turno-ficticio-{n}", muestra)
                                  for n, muestra in enumerate(muestras, 1)])


class ReclamacionesDelEnsayoTests(EntornoTests):
    def test_una_colision_no_consume_el_siguiente_original_independiente(self):
        from kit.adaptadores.modelos import ModelAdapter
        from kit.nucleo.propuestas import validate_proposal

        aceptada = {"original": "ficticio"}
        muestras = [aceptada, "Medir", {"schema_version": 1}, {"schema_version": 2}]
        ficha, base = ProveedorDinamico(), Reclamacion()
        # El anfitrión repite la primera pareja y luego mezcla cada uno
        # de sus identificadores antes de conceder los intentos nuevos.
        turnos = iter([(1, 1), (1, 1), (1, 2), (2, 1), (3, 3), (4, 4), (5, 5)])

        def reclamar(project_id, *, request_id):
            intento = base(project_id, request_id=request_id)
            turno, reserva = next(turnos)
            intento.run_id = f"run{turno}"
            intento.reservation_id = f"r{reserva}"
            return intento

        def enviar(datos):
            muestra = muestras[len(ficha.completas)]
            ficha.completas.append((datos["run_id"], muestra))
            return dict(datos, output={"proposal": muestra},
                        usage=uso(output_tokens=len(ficha.completas)))

        def validar(muestra):
            return muestra if muestra == aceptada else validate_proposal(muestra)

        ficha.complete = enviar
        adaptador = ModelAdapter(ficha, reclamar, agent_id=_AGENTE)

        def proponer():
            return adaptador.propose(encargo(), permission=permiso(), request_id="original")

        with mock.patch("kit.nucleo.propuestas.validate_proposal", side_effect=validar) as validar_o07:
            primero = proponer()
            self.assertEqual(primero["state"], "completed")
            self.assertEqual(primero["accounting"]["measured"], uso(output_tokens=1))
            self.assertIsNone(proponer())
            for _ in range(2):
                with self.assertRaises(PermissionError):
                    proponer()
            self.assertEqual(ficha.completas, [("run1", aceptada)])
            for numero in (3, 4, 5):
                resultado = proponer()
                self.assertEqual(resultado["state"], "invalid_output")
                self.assertEqual(resultado["reservation_id"], f"r{numero}")
                self.assertEqual(resultado["accounting"]["measured"], uso(output_tokens=numero - 1))
            self.assertEqual(validar_o07.call_args_list,
                             [mock.call(m) for m in muestras if type(m) is dict])
        self.assertEqual(ficha.completas, list(zip(("run1", "run3", "run4", "run5"), muestras)))
        self.assertEqual(len(base.llamadas), 7)
        self.assertIsNone(adaptador.pending)

    def test_propuesta_con_cero_tokens_retiene_el_intento_hasta_medirlo(self):
        from kit.adaptadores.modelos import ModelAdapter

        for muestra in ("Medir", {"schema_version": 2}):
            with self.subTest(muestra=muestra):
                ficha, base = ProveedorDinamico(), ReclamacionesSucesivas()

                def enviar(datos):
                    ficha.completas.append(datos["run_id"])
                    return dict(datos, output={"proposal": muestra}, usage=uso(output_tokens=0))

                ficha.complete = enviar
                adaptador = ModelAdapter(ficha, base, agent_id=_AGENTE)

                def proponer():
                    return adaptador.propose(encargo(), permission=permiso(), request_id="original")

                resultado = proponer()
                self.assertEqual(resultado["state"], "uncertain")
                self.assertIsNone(resultado["accounting"]["measured"])
                self.assertIs(resultado["accounting"]["pending"], True)
                self.assertIsNone(proponer())
                correlacion = adaptador.pending["correlation"]
                consulta = ficha.retrieve = Doble(dict(correlacion, output={"proposal": muestra},
                                                       usage=uso(output_tokens=0)))
                self.assertIsNone(adaptador.recover("original"))
                self.assertEqual(adaptador.pending["result"], resultado)
                consulta.respuesta["usage"] = uso(cache_tokens=0)
                recuperado = adaptador.recover("original")
                self.assertEqual(recuperado["state"], "invalid_output")
                self.assertEqual(recuperado["accounting"]["measured"], uso(cache_tokens=0))
                self.assertIsNone(adaptador.pending)
                self.assertIsNone(proponer())
                self.assertEqual(consulta.llamadas, [correlacion, correlacion])
                self.assertEqual(ficha.completas, ["turno-ficticio-1"])
                self.assertEqual(len(base.llamadas), 1)


class MedicionPorSalidaTests(EntornoTests):
    def test_cero_tokens_no_mide_un_contenido_de_tipo_ajeno(self):
        for contenido in ({"dato": 1}, ["texto ficticio"], False, 0):
            with self.subTest(contenido=contenido):
                doble = Doble(respuesta(content=contenido, usage=uso(output_tokens=0)))
                with self.assertRaises(nan.ResultadoNoValido) as fallo:
                    nan.completar(peticion(), transporte=doble)
                self.assertIsNone(fallo.exception.usage)
                self.assertIs(fallo.exception.reenviar, False)
                self.assertEqual(doble.llamadas, [peticion()])

    def test_sobre_ambiguo_retiene_su_reserva_al_enviar_y_al_consultar(self):
        from kit.adaptadores.modelos import ModelAdapter

        casos = [
            dict(cache_tokens=0), dict(usage_details=uso()), dict(finish_reason="length"),
            dict(tool_calls=[]), dict(redirect="destino-ficticio"), dict(adapter_version="otra"),
            dict(usage=uso(output_tokens=0), output={"proposal": ["Medir"]}),
            dict(usage=uso(output_tokens=0), output={"proposal": "Medir", "extra": True}),
        ]
        for cambios in casos:
            with self.subTest(campos=tuple(cambios)):
                ficha, reclamar = ProveedorDinamico(), ReclamacionesSucesivas()

                def ambiguo(datos):
                    sobre = dict(datos, output={"proposal": "Medir"}, usage=uso())
                    sobre.update(cambios)
                    return sobre

                def enviar(datos):
                    ficha.completas.append(datos["run_id"])
                    return ambiguo(datos)

                ficha.complete = enviar
                adaptador = ModelAdapter(ficha, reclamar, agent_id=_AGENTE)

                def proponer():
                    return adaptador.propose(encargo(), permission=permiso(), request_id="original")

                resultado = proponer()
                self.assertEqual(resultado["state"], "uncertain")
                self.assertIsNone(resultado["accounting"]["measured"])
                self.assertIs(resultado["accounting"]["pending"], True)
                self.assertIsNone(proponer())
                pendiente = adaptador.pending
                datos = pendiente["correlation"]
                consulta = ficha.retrieve = Doble(ambiguo(datos))
                self.assertIsNone(adaptador.recover("original"))
                self.assertEqual(adaptador.pending, pendiente)
                # La consulta independiente aporta una única medición explícita.
                consulta.respuesta = dict(datos, usage=uso(cache_tokens=0), output=None)
                recuperado = adaptador.recover("original")
                self.assertEqual(recuperado["state"], "invalid_output")
                self.assertEqual(recuperado["reservation_id"], resultado["reservation_id"])
                self.assertEqual(recuperado["accounting"]["measured"], uso(cache_tokens=0))
                self.assertIsNone(adaptador.pending)
                self.assertIsNone(proponer())
                self.assertEqual(consulta.llamadas, [datos, datos])
                self.assertEqual(ficha.completas, ["turno-ficticio-1"])
                self.assertEqual(reclamar.llamadas, [("proyecto-ficticio", "original")])


class CorrespondenciaDelEnvioTests(EntornoTests):
    def test_cambiar_la_identificacion_impide_atribuir_incluso_un_truncamiento(self):
        for campo, valor in (("model", "qwen4-max"), ("request_id", "otra-solicitud")):
            for truncada in (False, True):
                with self.subTest(campo=campo, truncada=truncada):
                    envios = []

                    def enviar(datos):
                        envios.append((datos["model"], datos["request_id"]))
                        datos[campo] = valor
                        if truncada:
                            raise nan.SalidaInvalida("Truncamiento ficticio", uso())
                        return respuesta()

                    enviar.ficticio = True
                    original = peticion()
                    with self.assertRaises(nan.ResultadoIncierto) as fallo:
                        nan.completar(original, transporte=enviar)
                    self.assertIsNone(fallo.exception.usage)
                    self.assertFalse(fallo.exception.reenviar)
                    self.assertEqual(original, peticion())
                    self.assertEqual(envios, [(MODELO, original["request_id"])])

    def test_el_eco_de_otro_encargo_no_mide_el_turno_nuevo(self):
        from kit.adaptadores.modelos import ModelAdapter

        ficha, reclamar = ProveedorDinamico(), ReclamacionesSucesivas()

        def enviar(datos):
            ficha.completas.append(datos)
            return dict(datos, input=ficha.completas[0]["input"],
                        output={"proposal": "Medir"}, usage=uso(output_tokens=1))

        ficha.complete = enviar
        adaptador = ModelAdapter(ficha, reclamar, agent_id=_AGENTE)

        def proponer(criterio):
            datos = encargo()
            datos["criteria"] = criterio
            return adaptador.propose(datos, permission=permiso(), request_id="original")

        primero = proponer("Primer criterio ficticio")
        self.assertEqual(primero["state"], "invalid_output")
        self.assertEqual(primero["accounting"]["measured"], uso(output_tokens=1))
        segundo = proponer("Segundo criterio ficticio")
        self.assertEqual(segundo["state"], "uncertain")
        self.assertIsNone(segundo["accounting"]["measured"])
        self.assertTrue(segundo["accounting"]["pending"])
        self.assertEqual(segundo["reservation_id"], "reserva-ficticia-2")
        pendiente = adaptador.pending
        self.assertEqual(set(pendiente), {"correlation", "scope", "result"})

        anterior, actual = ficha.completas
        consulta = ficha.retrieve = Doble()
        for cambio in (dict(input=anterior["input"]),
                       dict(output_format=dict(actual["output_format"], tools=[])),
                       dict(output_format=dict(actual["output_format"], schema_version=2.0))):
            consulta.respuesta = dict(actual, usage=uso(), output=None, **cambio)
            self.assertIsNone(adaptador.recover("original"))
            self.assertEqual(adaptador.pending, pendiente)
        consulta.respuesta = dict(actual, usage=uso(cache_tokens=0), output=None)
        resultado = adaptador.recover("original")
        self.assertEqual(resultado["reservation_id"], segundo["reservation_id"])
        self.assertEqual(resultado["accounting"]["measured"], uso(cache_tokens=0))
        self.assertIsNone(adaptador.pending)
        self.assertIsNone(proponer("Segundo criterio ficticio"))
        self.assertEqual([d["run_id"] for d in ficha.completas],
                         ["turno-ficticio-1", "turno-ficticio-2"])
        self.assertEqual(len(reclamar.llamadas), 2)


class CorrelacionDeLaOperacionTests(EntornoTests):
    def test_un_sobre_alterado_no_acredita_uso_ni_siquiera_al_truncarse(self):
        class Clave(str):
            pass

        for campo in ("request_id", "model", "tools", "redirect"):
            for truncada in (False, True):
                with self.subTest(campo=campo, truncada=truncada):
                    envios = []

                    def enviar(datos):
                        envios.append(datos["request_id"])
                        if campo in datos:
                            valor = datos.pop(campo)
                            datos[Clave(campo)] = valor
                        else:
                            datos[campo] = []
                        if truncada:
                            raise nan.SalidaInvalida("Truncamiento ficticio", uso())
                        return respuesta()

                    enviar.ficticio = True
                    original = peticion()
                    with self.assertRaises(nan.ResultadoNoValido) as fallo:
                        nan.completar(original, transporte=enviar)
                    self.assertIsNone(fallo.exception.usage)
                    self.assertIs(fallo.exception.reenviar, False)
                    self.assertEqual(envios, [original["request_id"]])
                    self.assertEqual(original, peticion())

    def test_el_eco_correcto_no_concilia_un_envio_o_consulta_de_otro_turno(self):
        from kit.adaptadores.modelos import ModelAdapter

        for campo, sustituto in (("run_id", "turno-ficticio-1"), ("permission_sequence", True),
                                 ("model", "modelo-ajeno"), ("request_id", "otra-solicitud")):
            with self.subTest(campo=campo):
                ficha, reclamar = ProveedorDinamico(), ReclamacionesSucesivas()

                def enviar(datos):
                    ficha.completas.append(datos["run_id"])
                    eco = dict(datos, usage=uso(), output={"proposal": "Medir"})
                    if len(ficha.completas) == 2:
                        datos[campo] = sustituto
                    return eco

                def consultar(datos):
                    ficha.recuperadas.append(datos.copy())
                    eco = dict(datos, usage=uso(cache_tokens=0), output=None)
                    if len(ficha.recuperadas) == 1:
                        datos[campo] = sustituto
                    return eco

                ficha.complete, ficha.retrieve = enviar, consultar
                adaptador = ModelAdapter(ficha, reclamar, agent_id=_AGENTE)

                def proponer():
                    return adaptador.propose(encargo(), permission=permiso(), request_id="original")

                primero = proponer()
                self.assertEqual(primero["state"], "invalid_output")
                self.assertEqual(primero["accounting"]["measured"], uso())
                segundo = proponer()
                self.assertEqual(segundo["state"], "uncertain")
                self.assertIsNone(segundo["accounting"]["measured"])
                self.assertIs(segundo["accounting"]["pending"], True)
                pendiente = adaptador.pending
                self.assertIsNone(adaptador.recover("original"))
                self.assertEqual(adaptador.pending, pendiente)
                self.assertIsNone(proponer())
                recuperado = adaptador.recover("original")
                self.assertEqual(recuperado["reservation_id"], "reserva-ficticia-2")
                self.assertEqual(recuperado["accounting"]["measured"], uso(cache_tokens=0))
                self.assertIsNone(adaptador.pending)
                self.assertIsNone(proponer())
                self.assertEqual(ficha.completas, ["turno-ficticio-1", "turno-ficticio-2"])
                self.assertEqual(ficha.recuperadas, [pendiente["correlation"]] * 2)
                self.assertEqual(len(reclamar.llamadas), 2)


class LimitesYEncargoReservadoTests(EntornoTests):
    def test_un_tope_reducido_tambien_puede_truncar_un_objeto_completo(self):
        for tope, error, medida in ((7, nan.SalidaInvalida, uso()),
                                    (6, nan.ResultadoIncierto, None),
                                    (True, nan.ResultadoIncierto, None)):
            for truncada in (False, True):
                with self.subTest(tope=tope, truncada=truncada):
                    llamadas = []

                    def enviar(datos):
                        llamadas.append(datos["max_tokens"])
                        datos["max_tokens"] = tope
                        if truncada:
                            raise nan.SalidaInvalida("Truncamiento ficticio", uso())
                        return respuesta()

                    enviar.ficticio = True
                    original = peticion()
                    with self.assertRaises(error) as fallo:
                        nan.completar(original, transporte=enviar)
                    self.assertEqual(fallo.exception.usage, medida)
                    self.assertFalse(fallo.exception.reenviar)
                    self.assertEqual(llamadas, [64])
                    self.assertEqual(original, peticion())

    def test_un_eco_intacto_no_acredita_un_encargo_o_una_consulta_alterados(self):
        from copy import deepcopy
        from kit.adaptadores.modelos import ModelAdapter

        for cambio in ("criterio", "version", "sin_formato", "tools"):
            with self.subTest(cambio=cambio):
                ficha, reclamar = ProveedorDinamico(), ReclamacionesSucesivas()

                def enviar(datos):
                    ficha.completas.append(datos["run_id"])
                    eco = dict(deepcopy(datos), usage=uso(), output={"proposal": "Medir"})
                    if cambio == "criterio":
                        datos["input"]["criteria"] = "Otro criterio ficticio"
                    elif cambio == "version":
                        datos["output_format"]["schema_version"] = 1
                    elif cambio == "sin_formato":
                        del datos["output_format"]
                    else:
                        datos["tools"] = []
                    return eco

                def consultar(datos):
                    ficha.recuperadas.append(datos.copy())
                    eco = dict(datos, usage=uso(cache_tokens=0), output=None)
                    if len(ficha.recuperadas) == 1:
                        datos["redirect"] = "destino-ficticio"
                    return eco

                ficha.complete, ficha.retrieve = enviar, consultar
                adaptador = ModelAdapter(ficha, reclamar, agent_id=_AGENTE)
                resultado = adaptador.propose(encargo(), permission=permiso(), request_id="original")
                self.assertEqual(resultado["state"], "uncertain")
                self.assertIsNone(resultado["accounting"]["measured"])
                pendiente = adaptador.pending
                self.assertIsNone(adaptador.recover("original"))
                self.assertEqual(adaptador.pending, pendiente)
                self.assertIsNone(adaptador.propose(encargo(), permission=permiso(),
                                                    request_id="original"))
                recuperado = adaptador.recover("original")
                self.assertEqual(recuperado["reservation_id"], resultado["reservation_id"])
                self.assertEqual(recuperado["accounting"]["measured"], uso(cache_tokens=0))
                self.assertIsNone(adaptador.pending)
                self.assertEqual(ficha.recuperadas, [pendiente["correlation"]] * 2)
                self.assertEqual(ficha.completas, ["turno-ficticio-1"])
                self.assertEqual(reclamar.llamadas, [("proyecto-ficticio", "original")])


class CorrespondenciaDeMuestrasTests(EntornoTests):
    def test_mensajes_ajenos_no_acreditan_uso_ni_al_truncarse(self):
        for cambio in ("texto", "rol", "herramienta", "sustitucion", "orden"):
            for truncada in (False, True):
                with self.subTest(cambio=cambio, truncada=truncada):
                    envios = []

                    def enviar(datos):
                        envios.append(datos["request_id"])
                        mensajes = datos["messages"]
                        if cambio == "texto":
                            mensajes[-1]["content"] = "Otro encargo ficticio"
                            mensajes.clear()
                        elif cambio == "rol":
                            mensajes[-1]["role"] = "assistant"
                        elif cambio == "herramienta":
                            mensajes[-1]["tool_calls"] = []
                        elif cambio == "sustitucion":
                            datos["messages"] = [dict(role="user", content="Otra muestra")]
                        else:
                            mensajes.reverse()
                        if truncada:
                            raise nan.SalidaInvalida("Truncamiento ficticio", uso())
                        return respuesta()

                    enviar.ficticio = True
                    original = peticion()
                    with self.assertRaises(nan.ResultadoNoValido) as fallo:
                        nan.completar(original, transporte=enviar)
                    self.assertIsNone(fallo.exception.usage)
                    self.assertFalse(fallo.exception.reenviar)
                    self.assertEqual(envios, [original["request_id"]])
                    self.assertEqual(original, peticion())

    def test_reserva_de_otro_modelo_no_envia_ni_recupera_el_rechazo_anterior(self):
        from kit.adaptadores.modelos import ModelAdapter
        from kit.nucleo.propuestas import validate_proposal

        ficha, base = ProveedorDinamico(), Reclamacion()
        muestras = ["Medir", {"schema_version": 1}, {"schema_version": 2}]

        def reclamar(project_id, *, request_id):
            intento = base(project_id, request_id=request_id)
            intento.run_id = f"run{numero}"
            intento.reservation_id = f"r{numero}"
            intento.model = modelo
            return intento

        def enviar(datos):
            ficha.completas.append(datos["run_id"])
            return dict(datos, usage=uso(cache_tokens=numero - 1, output_tokens=numero),
                        output={"proposal": muestras[numero - 1]})

        ficha.complete = enviar
        adaptador = ModelAdapter(ficha, reclamar, agent_id=_AGENTE)

        def proponer():
            return adaptador.propose(encargo(), permission=permiso(), request_id="original")

        with mock.patch("kit.nucleo.propuestas.validate_proposal", wraps=validate_proposal) as validar:
            for numero, muestra in enumerate(muestras, 1):
                with self.subTest(muestra=muestra):
                    modelo = "otro-modelo-ficticio"
                    with self.assertRaises(PermissionError):
                        proponer()
                    modelo = ficha.model
                    resultado = proponer()
                    self.assertEqual(resultado["state"], "invalid_output")
                    self.assertEqual(resultado["reservation_id"], f"r{numero}")
                    self.assertEqual(resultado["accounting"]["measured"],
                                     uso(cache_tokens=numero - 1, output_tokens=numero))
                    modelo = "otro-modelo-ficticio"
                    with self.assertRaises(PermissionError):
                        proponer()
                    modelo = ficha.model
                    self.assertEqual(proponer(), resultado)
                    self.assertEqual(len(ficha.completas), numero)
            self.assertEqual(validar.call_args_list, [mock.call(m) for m in muestras[1:]])
        self.assertEqual(ficha.completas, ["run1", "run2", "run3"])
        self.assertIsNone(adaptador.pending)


class ModeloReservadoDelPilotoTests(EntornoTests):
    def test_modelo_ilegible_impide_enviar_y_reutilizar_una_medicion(self):
        from types import SimpleNamespace
        from kit.adaptadores.modelos import ModelAdapter

        ficha, base = ProveedorDinamico(), Reclamacion()

        class Reserva(SimpleNamespace):
            @property
            def model(self):
                raise AttributeError("detalle privado ficticio")

        class ReservaConAlternativa(Reserva):
            def __getattr__(self, nombre):
                if nombre == "model":
                    return ficha.model
                raise AttributeError(nombre)

        class ReservaConFallo(SimpleNamespace):
            @property
            def model(self):
                raise RuntimeError("detalle privado ficticio")

        def enviar(datos):
            ficha.completas.append(datos["run_id"])
            return dict(datos, usage=uso(cache_tokens=0), output={"proposal": "Medir"})

        ficha.complete = enviar
        intento = base("proyecto-ficticio", request_id="original")
        reclamar = mock.Mock()
        adaptador = ModelAdapter(ficha, reclamar, agent_id=_AGENTE)

        def proponer(reserva):
            reclamar.return_value = reserva
            return adaptador.propose(encargo(), permission=permiso(), request_id="original")

        for etapa in ("antes del envío", "después del rechazo"):
            for tipo in (Reserva, ReservaConAlternativa, ReservaConFallo):
                with self.subTest(etapa=etapa, tipo=tipo):
                    with self.assertRaises(PermissionError) as error:
                        proponer(tipo(**vars(intento)))
                    self.assertNotIn("detalle privado", str(error.exception))
            # El piloto también entrega reservas sin campo model. La segunda
            # lectura de la misma reserva solo recupera el rechazo medido.
            resultado = proponer(intento)
            self.assertEqual(resultado["state"], "invalid_output")
            self.assertEqual(resultado["reservation_id"], "reserva-ficticia-1")
            self.assertEqual(resultado["accounting"]["measured"], uso(cache_tokens=0))
            self.assertEqual(ficha.completas, ["turno-ficticio-1"])
            self.assertIsNone(adaptador.pending)


class ReservasDeMuestra:
    """Anfitrión de ensayo. Solo preparar una muestra concede otro intento."""

    def __init__(self, base):
        self.base = base
        self.numero = 0
        self.pendiente = None

    def preparar(self):
        from copy import copy

        if self.pendiente is not None:
            raise ValueError("Falta reclamar la muestra anterior")
        self.numero += 1
        intento = copy(self.base)
        intento.run_id = f"run{self.numero}"
        intento.reservation_id = f"r{self.numero}"
        self.pendiente = intento

    def __call__(self, project_id, *, request_id):
        if (project_id, request_id) != (self.base.project_id, self.base.request_id):
            raise PermissionError("Solicitud de ensayo ajena")
        intento, self.pendiente = self.pendiente, None
        return intento


class MuestrasConTransporteTests(EntornoTests):
    def test_una_reserva_y_un_envio_por_muestra_con_el_mismo_adaptador(self):
        from kit.adaptadores.modelos import ModelAdapter
        from kit.nucleo.propuestas import validate_proposal

        base = Reclamacion()("proyecto-ficticio", request_id="original")
        reclamar = ReservasDeMuestra(base)
        ficha = ProveedorDinamico()
        ficha.model = MODELO
        transporte = Doble()

        def enviar(datos):
            ficha.completas.append(datos["run_id"])
            salida = nan.completar(peticion(request_id=datos["request_id"], model=datos["model"]),
                                   transporte=transporte)
            return dict(datos, output=json.loads(salida["content"]), usage=salida["usage"])

        ficha.complete = enviar
        adaptador = ModelAdapter(ficha, reclamar, agent_id=_AGENTE)

        def proponer():
            return adaptador.propose(encargo(), permission=permiso(), request_id=base.request_id)

        # Solo se simula la aceptación inicial. Los dos objetos incompletos
        # deben llegar por separado al validador O07 del piloto.
        aceptada = {"original": "ficticio"}
        muestras = (aceptada, "Medir", {"schema_version": 1}, {"schema_version": 2})

        def validar(objeto):
            return objeto if objeto == aceptada else validate_proposal(objeto)

        with mock.patch("kit.nucleo.propuestas.validate_proposal", side_effect=validar) as validar_o07:
            for numero, muestra in enumerate(muestras, 1):
                with self.subTest(numero=numero):
                    medida = uso(cache_tokens=numero - 1, output_tokens=numero + 5)
                    transporte.respuesta = respuesta(content=json.dumps({"proposal": muestra}),
                                                     usage=medida)
                    # Cambiar la muestra nunca concede una reserva por sí solo.
                    self.assertIsNone(proponer())
                    self.assertEqual(len(transporte.llamadas), numero - 1)
                    reclamar.preparar()
                    resultado = proponer()
                    self.assertEqual(resultado["state"], "completed" if numero == 1 else "invalid_output")
                    self.assertEqual(resultado["attribution"]["run_id"], f"run{numero}")
                    self.assertEqual(resultado["reservation_id"], f"r{numero}")
                    self.assertEqual(resultado["accounting"]["measured"], medida)
                    self.assertIsNone(proponer())
                    self.assertEqual(len(transporte.llamadas), numero)
            self.assertEqual(validar_o07.call_args_list,
                             [mock.call(m) for m in muestras if type(m) is dict])
        self.assertEqual(ficha.completas, ["run1", "run2", "run3", "run4"])
        self.assertIsNone(adaptador.pending)

    def test_truncamiento_con_otra_atribucion_o_medicion_es_incierto(self):
        for campo, valor in (("model", "qwen4-max"), ("request_id", "otra"),
                             ("cache_tokens", 0), ("usage_details", uso(cache_tokens=0))):
            with self.subTest(campo=campo):
                fallo = nan.SalidaInvalida("detalle ficticio", uso())
                setattr(fallo, campo, valor)
                doble = Doble(error=fallo)
                with self.assertRaises(nan.ResultadoIncierto) as ctx:
                    nan.completar(peticion(), transporte=doble)
                self.assertIsNone(ctx.exception.usage)
                self.assertFalse(ctx.exception.reenviar)
                self.assertEqual(doble.llamadas, [peticion()])

    def test_otro_turno_o_consumo_en_output_no_se_concilia_ni_al_consultar(self):
        from kit.adaptadores.modelos import ModelAdapter

        for campo, valor in (("run_id", "otro"), ("reservation_id", "otra"),
                             ("model", "ajeno"), ("usage", uso(cache_tokens=0)),
                             ("cache_tokens", 0), ("finish_reason", "length")):
            with self.subTest(campo=campo):
                ficha, reclamar = ProveedorDinamico(), ReclamacionesSucesivas()
                salida = {"proposal": "Medir", campo: valor}

                def enviar(datos):
                    ficha.completas.append(datos["run_id"])
                    return dict(datos, usage=uso(), output=salida)

                ficha.complete = enviar
                adaptador = ModelAdapter(ficha, reclamar, agent_id=_AGENTE)
                resultado = adaptador.propose(encargo(), permission=permiso(), request_id="original")
                self.assertEqual(resultado["state"], "uncertain")
                self.assertIsNone(resultado["accounting"]["measured"])
                pendiente = adaptador.pending
                ficha.retrieve = Doble(dict(pendiente["correlation"], usage=uso(), output=salida))
                self.assertIsNone(adaptador.recover("original"))
                self.assertEqual(adaptador.pending, pendiente)
                self.assertIsNone(adaptador.propose(encargo(), permission=permiso(),
                                                    request_id="original"))
                self.assertEqual(ficha.completas, ["turno-ficticio-1"])
                self.assertEqual(len(reclamar.llamadas), 1)


class AtribucionTrasReinicioTests(EntornoTests):
    def test_reconstruir_el_adaptador_no_concede_otra_muestra(self):
        from kit.adaptadores.modelos import ModelAdapter
        from kit.nucleo.propuestas import validate_proposal

        ficha, base = ProveedorDinamico(), Reclamacion()
        muestras = ("Medir", {"schema_version": 1}, {"schema_version": 2})

        def enviar(datos):
            ficha.completas.append(datos["run_id"])
            return dict(datos, usage=uso(cache_tokens=numero - 1),
                        output={"proposal": muestra})

        ficha.complete = enviar

        def proponer():
            adaptador = ModelAdapter(ficha, reclamar, agent_id=_AGENTE)
            return adaptador.propose(encargo(), permission=permiso(), request_id="original")

        with mock.patch("kit.nucleo.propuestas.validate_proposal", wraps=validate_proposal) as validar:
            for numero, muestra in enumerate(muestras, 1):
                intento = base("proyecto-ficticio", request_id="original")
                intento.run_id, intento.reservation_id = f"run{numero}", f"r{numero}"
                intento.claimed = True
                reclamar = mock.Mock(return_value=intento)
                resultado = proponer()
                self.assertEqual(resultado["state"], "invalid_output")
                self.assertEqual(resultado["reservation_id"], intento.reservation_id)
                self.assertEqual(resultado["accounting"]["measured"], uso(cache_tokens=numero - 1))
                intento.claimed = False
                self.assertIsNone(proponer())
                self.assertEqual(reclamar.call_count, 2)
                self.assertEqual(len(ficha.completas), numero)
            self.assertEqual(validar.call_args_list, [mock.call(m) for m in muestras[1:]])
        self.assertEqual(ficha.completas, ["run1", "run2", "run3"])

    def test_reclamacion_ambigua_o_ilegible_no_envia(self):
        from types import SimpleNamespace
        from kit.adaptadores.modelos import ModelAdapter

        class Ilegible(SimpleNamespace):
            @property
            def claimed(self):
                raise AttributeError("detalle ficticio")

        ficha = ProveedorDinamico()
        intento = Reclamacion()("proyecto-ficticio", request_id="original")
        reclamar = mock.Mock(return_value=Ilegible(**vars(intento)))
        adaptador = ModelAdapter(ficha, reclamar, agent_id=_AGENTE)
        with self.assertRaises(PermissionError):
            adaptador.propose(encargo(), permission=permiso(), request_id="original")
        reclamar.return_value = intento
        for valor in (1, 0, None, "true"):
            intento.claimed = valor
            with self.subTest(valor=valor), self.assertRaises(ValueError):
                adaptador.propose(encargo(), permission=permiso(), request_id="original")
        self.assertEqual(ficha.completas, [])
        self.assertIsNone(adaptador.pending)

    def test_un_truncamiento_no_acredita_dos_solicitudes(self):
        original = nan.SalidaInvalida("truncamiento ficticio", uso(cache_tokens=0))
        doble = Doble(error=original)
        with self.assertRaises(nan.SalidaInvalida) as primero:
            nan.completar(peticion(), transporte=doble)
        # Ni la excepción original ni la devuelta para conciliación son
        # una nueva medición, aunque el otro intento use el mismo modelo.
        for numero, error in enumerate((original, primero.exception), 2):
            doble.error = error
            with self.assertRaises(nan.ResultadoIncierto) as otro:
                nan.completar(peticion(request_id=f"solicitud-ficticia-{numero}"), transporte=doble)
            self.assertIsNone(otro.exception.usage)
            self.assertFalse(otro.exception.reenviar)
            self.assertEqual(error.usage, uso(cache_tokens=0))
        self.assertEqual([p["request_id"] for p in doble.llamadas],
                         [f"solicitud-ficticia-{n}" for n in (1, 2, 3)])


class ReutilizacionDeIntentoTests(EntornoTests):
    def test_intento_completado_no_produce_un_segundo_envio(self):
        """El anfitrión ficticio repite el intento, como en el ensayo histórico."""
        from kit.adaptadores.modelos import ModelAdapter

        ficha, base = ProveedorDinamico(), Reclamacion()
        turno = dict(run_id="run1", reservation_id="r1")
        valida = dict(general_objective="Medir", specific_objectives=["Delimitar"],
                      assumptions=[], sources=[])
        muestra = valida

        def reclamar(project_id, *, request_id):
            intento = base(project_id, request_id=request_id)
            vars(intento).update(turno)
            return intento

        def enviar(datos):
            ficha.completas.append(datos["run_id"])
            return dict(datos, usage=uso(), output={"proposal": muestra})

        ficha.complete = enviar
        adaptador = ModelAdapter(ficha, reclamar, agent_id=_AGENTE)

        def proponer(request_id="original"):
            return adaptador.propose(encargo(), permission=permiso(), request_id=request_id)

        primero = proponer()
        self.assertEqual((primero["state"], primero["response"]["proposal"]), ("completed", valida))

        # Cambiar la salida preparada no concede otro intento.
        muestra = "Medir"
        self.assertIsNone(proponer())
        with self.assertRaises(PermissionError):
            proponer("otra-solicitud")
        # Renovar solo uno de los dos identificadores tampoco basta.
        for parcial in (dict(run_id="run2", reservation_id="r1"),
                        dict(run_id="run1", reservation_id="r2")):
            turno.update(parcial)
            with self.subTest(parcial=parcial), self.assertRaises(PermissionError):
                proponer()
        self.assertEqual(len(base.llamadas), 5)
        self.assertEqual(ficha.completas, ["run1"])
        self.assertIsNone(adaptador.pending)

        # Con turno y reserva nuevos hay un único envío más, medido aparte.
        turno.update(run_id="run2", reservation_id="r2")
        segundo = proponer()
        self.assertEqual((segundo["state"], segundo["response"], segundo["reservation_id"]),
                         ("invalid_output", None, "r2"))
        self.assertEqual(segundo["accounting"]["measured"], uso())
        self.assertEqual(ficha.completas, ["run1", "run2"])


class CompatibilidadO07EnUnAdaptadorTests(EntornoTests):
    """Las muestras del ensayo histórico, sin reiniciar el registro de intentos."""

    def test_cada_muestra_invalida_se_mide_y_se_envia_una_sola_vez(self):
        valida = dict(general_objective="Medir", specific_objectives=["Delimitar"],
                      assumptions=[], sources=[])
        actividad = dict(objective_index=1, text="Medir", criterion="En metros")
        invalidas = ("Medir", dict(text="Medir"), dict(valida, author="Otra"),
                     dict(valida, schema_version=2, activities=[actividad]),
                     dict(valida, schema_version=2, activities=[dict(actividad, objective_index=False)]),
                     dict(valida, schema_version=2, activities=[]), dict(activities=[actividad]))
        # El anfitrión puede conceder los intentos a una misma solicitud o a varias.
        for comun in (True, False):
            with self.subTest(solicitud_comun=comun):
                self.recorrer(valida, invalidas, comun)

    def recorrer(self, valida, invalidas, comun):
        from copy import deepcopy
        from kit.adaptadores.modelos import ModelAdapter

        ficha, base = ProveedorDinamico(), Reclamacion()
        turno, salida, envios, resultados = {}, {}, [], []

        def reclamar(project_id, *, request_id):
            intento = base(project_id, request_id=request_id)
            vars(intento).update(turno)
            return intento

        def enviar(datos):
            ficha.completas.append((datos["request_id"], datos["run_id"]))
            return dict(datos, **deepcopy(salida))

        ficha.complete = enviar
        adaptador = ModelAdapter(ficha, reclamar, agent_id=_AGENTE)

        def proponer(numero, solicitud=None):
            """Entregar el intento indicado, nuevo o repetido, al mismo adaptador."""
            turno.update(run_id=f"run{numero}", reservation_id=f"r{numero}")
            return adaptador.propose(encargo(), permission=permiso(),
                                     request_id=solicitud or identificador(numero))

        def identificador(numero):
            return "original" if comun else f"original-{numero}"

        for numero, muestra in enumerate((valida, *invalidas), 1):
            with self.subTest(numero=numero):
                medida = uso(cache_tokens=numero, output_tokens=numero + 7)
                salida.update(usage=medida, output={"proposal": muestra})
                envios.append((identificador(numero), f"run{numero}"))
                resultado = proponer(numero)
                resultados.append(resultado)
                if numero == 1:
                    self.assertEqual((resultado["state"], resultado["response"]["proposal"]),
                                     ("completed", valida))
                else:
                    self.assertEqual((resultado["state"], resultado["response"]), ("invalid_output", None))
                self.assertEqual(resultado["accounting"],
                                 dict(measured=medida, pending=False, measured_origin="provider"))
                self.assertEqual(resultado["reservation_id"], f"r{numero}")
                self.assertEqual((resultado["attribution"]["request_id"], resultado["attribution"]["run_id"]),
                                 envios[-1])
                self.assertEqual(ficha.completas, envios)
                # Un reenvío devolvería ahora otra medición y una propuesta válida.
                salida.update(usage=uso(cache_tokens=0), output={"proposal": valida})
                self.assertEqual(proponer(numero), None if numero == 1 else resultado)
                self.assertEqual(ficha.completas, envios)

        # Tampoco se reenvía un intento anterior tras aceptar otros posteriores.
        # Solo se conserva el rechazo del último intento de cada solicitud.
        for numero, resultado in enumerate(resultados, 1):
            with self.subTest(repetido=numero):
                consultable = numero > 1 and (not comun or numero == len(resultados))
                self.assertEqual(proponer(numero), resultado if consultable else None)
                with self.assertRaises(PermissionError):
                    proponer(numero, "solicitud-ajena")
        self.assertEqual(ficha.completas, envios)
        self.assertEqual(len(base.llamadas), 4 * len(resultados))
        self.assertIsNone(adaptador.pending)


class MedicionAmbiguaEnElSobreTests(EntornoTests):
    def test_una_segunda_medicion_no_se_oculta_en_el_envio_ni_en_la_consulta(self):
        from kit.adaptadores.modelos import ModelAdapter

        class Clave(str):
            def __str__(self):
                return "otro_campo"

        class Sobre(dict):
            pass

        for salida in ({"proposal": "Medir", Clave("usage"): uso(cache_tokens=0)},
                       {"proposal": "Medir", Clave("cache_tokens"): 0},
                       Sobre(proposal="Medir", usage=uso(cache_tokens=0))):
            with self.subTest(tipo=type(salida), claves=tuple(salida)):
                ficha, reclamar = ProveedorDinamico(), ReclamacionesSucesivas()

                def enviar(datos):
                    ficha.completas.append(datos["run_id"])
                    return dict(datos, usage=uso(), output=salida)

                ficha.complete = enviar
                adaptador = ModelAdapter(ficha, reclamar, agent_id=_AGENTE)

                def proponer():
                    return adaptador.propose(encargo(), permission=permiso(), request_id="original")

                resultado = proponer()
                self.assertEqual(resultado["state"], "uncertain")
                self.assertIsNone(resultado["accounting"]["measured"])
                pendiente = adaptador.pending
                ficha.retrieve = Doble(dict(pendiente["correlation"], usage=uso(), output=salida))
                self.assertIsNone(adaptador.recover("original"))
                self.assertEqual(ficha.retrieve.llamadas, [pendiente["correlation"]])
                self.assertEqual(adaptador.pending, pendiente)
                self.assertIsNone(proponer())
                self.assertEqual(len(reclamar.llamadas), 1)
                self.assertEqual(ficha.completas, ["turno-ficticio-1"])


if __name__ == "__main__":
    unittest.main()
