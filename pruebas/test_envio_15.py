"""La Horda · F08. Adaptador privado y canal ficticio, del permiso al libro.

Solo datos sintéticos. El adaptador recibe una apertura local y un esquema
de prueba que no reproduce el formato del proveedor. No hay red, credencial
real ni activación de producción. Los recorridos con Django se ejecutan en
un proceso hijo con su propia base SQLite y sin sockets.
"""
from hashlib import sha256
from inspect import getsource
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Event, get_ident
from time import monotonic, sleep, time
import unittest
from unittest import mock

from kit.adaptadores import nan_fundadores as nan

MODELO = "deepseek-v4-flash"
USO = dict(input_tokens=12, cache_tokens=3, output_tokens=7)
TEXTO = '{"propuesta": "Comprobar la agenda ficticia"}'
TOKEN = "credencial-sintetica-no-valida-f08"


def peticion(**cambios):
    datos = dict(model=MODELO, max_tokens=64, request_id="solicitud-ficticia-f08",
                 messages=[dict(role="system", content="Responde con un objeto JSON."),
                           dict(role="user", content="Pregunta ficticia de ensayo.")])
    datos.update(cambios)
    return datos


class EsquemaSintetico:
    """Codificación de ensayo. No es ni pretende ser el esquema de NaN."""

    ficticio = True

    def codificar(self, solicitud):
        return json.dumps(dict(model=solicitud.model, request_id=solicitud.request_id,
                               messages=solicitud.messages)).encode()

    def normalizar(self, solicitud, cuerpo):
        return nan.RespuestaPrivada(**json.loads(cuerpo))


def cuerpo(solicitud, **cambios):
    datos = json.loads(solicitud.cuerpo)
    salida = dict(model=datos["model"], request_id=datos["request_id"], content=TEXTO,
                  usage=dict(USO), completa=True, cache_separada=True)
    salida.update(cambios)
    return json.dumps(salida).encode()


class Apertura:
    """Apertura local sintética. Registra cada solicitud HTTP y su hilo."""

    def __init__(self, responder=None):
        self.responder = responder or (lambda s: nan.RespuestaHttp(200, nan.DESTINO, cuerpo(s)))
        self.envios = []

    def __call__(self, solicitud):
        self.envios.append((solicitud, get_ident(), monotonic()))
        return self.responder(solicitud)


class Credencial:
    def __init__(self, valor=TOKEN):
        self.valor, self.hilos = valor, []

    def __call__(self):
        self.hilos.append(get_ident())
        return self.valor


class Sintetico(nan.AdaptadorPrivado):
    ficticio = local_only = True
    produccion = False


def adaptador(tipo=Sintetico, responder=None, valor=TOKEN, esquema=True):
    apertura, credencial = Apertura(responder), Credencial(valor)
    canal = tipo(credencial=credencial, abrir=apertura,
                 esquema=EsquemaSintetico() if esquema else None)
    return canal, apertura, credencial


def _modos():
    """No desactivar nunca la restricción que imponga el entorno."""
    errores = {"0": RuntimeError, "1": PermissionError}
    return tuple((m, errores[m]) for m in (("1",) if nan.solo_ficticios() else ("0", "1")))


class AdaptadorPrivadoTests(unittest.TestCase):
    def setUp(self):
        entorno = mock.patch.dict(os.environ, LA_HORDA_SOLO_FICTICIOS="1")
        entorno.start()
        self.addCleanup(entorno.stop)

    def test_un_envio_al_destino_fijo_con_bearer_y_plazo_total(self):
        canal, apertura, credencial = adaptador()
        inicio = monotonic()
        self.assertEqual(nan.completar(peticion(), transporte=canal, plazo=30),
                         dict(model=MODELO, content=TEXTO, usage=USO))
        self.assertEqual(len(apertura.envios), 1)
        solicitud, hilo, instante = apertura.envios[0]
        self.assertIs(type(solicitud), nan.SolicitudHttp)
        self.assertEqual((solicitud.metodo, solicitud.destino), ("POST", nan.DESTINO))
        self.assertEqual(dict(solicitud.cabeceras)["Authorization"], "Bearer " + TOKEN)
        self.assertNotEqual(hilo, get_ident())
        self.assertEqual(credencial.hilos, [hilo])
        self.assertGreater(solicitud.plazo, 0)
        self.assertLessEqual(instante + solicitud.plazo, inicio + 30 + 0.5)
        self.assertNotIn(TOKEN, repr(solicitud) + repr(canal))
        with self.assertRaises((AttributeError, TypeError)):
            solicitud.destino = "https://otro.example/v1"
        with self.assertRaises(TypeError):
            nan.SolicitudHttp(metodo="POST", destino="https://otro.example", cabeceras=(),
                              cuerpo=b"", plazo=1.0)

    def test_rechazo_por_defecto_sin_evidencia_y_sin_leer_la_credencial(self):
        class SinMarcas(nan.AdaptadorPrivado):
            pass

        casos = (("base", nan.AdaptadorPrivado, True), ("sin_marcas", SinMarcas, True),
                 ("sin_esquema", Sintetico, False))
        for nombre, tipo, esquema in casos:
            canal, apertura, credencial = adaptador(tipo, esquema=esquema)
            with self.subTest(caso=nombre), self.assertRaises(PermissionError):
                nan.completar(peticion(), transporte=canal)
            self.assertEqual((apertura.envios, credencial.hilos), ([], []))
        self.assertTrue(nan.AdaptadorPrivado.pendientes(adaptador(nan.AdaptadorPrivado)[0]))
        self.assertEqual(nan.AdaptadorPrivado.pendientes(adaptador()[0]), ())
        for metodo in ("codificar", "normalizar"):
            self.assertFalse(hasattr(nan.AdaptadorPrivado, metodo))
        for modo, error in _modos():
            canal, apertura, credencial = adaptador()
            with (self.subTest(modo=modo), mock.patch.dict(os.environ, LA_HORDA_SOLO_FICTICIOS=modo)):
                if modo == "0":
                    self.assertTrue(nan.AdaptadorPrivado.pendientes(canal))
                    with self.assertRaises((PermissionError, RuntimeError)):
                        nan.completar(peticion(), transporte=canal)
                    self.assertEqual((apertura.envios, credencial.hilos), ([], []))
        self.assertFalse(nan.estado_produccion()["ready"])

    def test_credencial_solo_invocable_y_valida(self):
        for valor in (TOKEN, b"x", None):
            with self.subTest(valor=type(valor).__name__), self.assertRaises(TypeError):
                Sintetico(credencial=valor, abrir=Apertura(), esquema=EsquemaSintetico())
        for valor in ("", "linea\r\ninyectada", "a\tb", "a\vb", "a\u2028b", None):
            canal, apertura, credencial = adaptador(valor=valor)
            with self.subTest(valor=repr(valor)), self.assertRaises(nan.ResultadoIncierto):
                nan.completar(peticion(), transporte=canal)
            self.assertEqual((apertura.envios, len(credencial.hilos)), ([], 1))

    def test_redireccion_destino_ajeno_o_fallo_quedan_inciertos_sin_reintento(self):
        def fallar(s):
            raise ConnectionError("detalle-privado " + TOKEN)

        casos = {
            "redireccion": lambda s: nan.RespuestaHttp(307, nan.DESTINO, cuerpo(s)),
            "movido": lambda s: nan.RespuestaHttp(301, "https://otro.example/v1/chat/completions", b""),
            "destino_final": lambda s: nan.RespuestaHttp(200, "https://otro.example/v1", cuerpo(s)),
            "error": lambda s: nan.RespuestaHttp(500, nan.DESTINO, cuerpo(s)),
            "sin_sobre": lambda s: (200, nan.DESTINO, cuerpo(s)),
            "fallo": fallar,
        }
        for nombre, responder in casos.items():
            canal, apertura, credencial = adaptador(responder=responder)
            with self.subTest(caso=nombre):
                with self.assertRaises(nan.ResultadoIncierto) as fallo:
                    nan.completar(peticion(), transporte=canal)
                self.assertIsNone(fallo.exception.usage)
                self.assertNotIn(TOKEN, str(fallo.exception))
                self.assertIsNone(fallo.exception.__cause__)
                self.assertEqual((len(apertura.envios), len(credencial.hilos)), (1, 1))

    def test_truncamiento_concilia_y_plazo_vencido_no_abre(self):
        canal, apertura, _ = adaptador(responder=lambda s: nan.RespuestaHttp(
            200, nan.DESTINO, cuerpo(s, completa=False)))
        with self.assertRaises(nan.SalidaInvalida) as fallo:
            nan.completar(peticion(), transporte=canal)
        self.assertEqual((fallo.exception.usage, len(apertura.envios)), (USO, 1))

        canal, apertura, credencial = adaptador()
        vencida = nan.PeticionPrivada(model=MODELO, request_id="r", max_tokens=5,
                                      messages=(("user", "hola"),), limite=monotonic() - 1)
        with self.assertRaises(TimeoutError):
            canal(vencida)
        self.assertEqual((apertura.envios, credencial.hilos), ([], []))

        liberar = Event()

        def lento(s):
            liberar.wait(5)
            return nan.RespuestaHttp(200, nan.DESTINO, cuerpo(s))

        canal, apertura, _ = adaptador(responder=lento)
        inicio = monotonic()
        try:
            with self.assertRaises(nan.ResultadoIncierto):
                nan.completar(peticion(), transporte=canal, plazo=0.2)
        finally:
            liberar.set()
        sleep(0.05)
        self.assertLess(monotonic() - inicio, 3)
        self.assertLessEqual(apertura.envios[0][0].plazo, 0.2)
        self.assertEqual(len(apertura.envios), 1)

    def test_limite_no_finito_no_abre_ni_lee_la_credencial(self):
        for limite in (float("nan"), float("inf")):
            canal, apertura, credencial = adaptador()
            solicitud = nan.PeticionPrivada(model=MODELO, request_id="r", max_tokens=5,
                                            messages=(("user", "hola"),), limite=limite)
            with self.subTest(limite=limite):
                with self.assertRaises(ValueError):
                    canal(solicitud)
                self.assertEqual((apertura.envios, credencial.hilos), ([], []))

    def test_agotar_el_plazo_al_codificar_no_lee_la_credencial(self):
        canal, apertura, credencial = adaptador()
        solicitud = nan.PeticionPrivada(model=MODELO, request_id="r", max_tokens=5,
                                        messages=(("user", "hola"),), limite=10)
        with mock.patch.object(nan, "monotonic", side_effect=[9, 10]):
            with self.assertRaises(TimeoutError):
                canal(solicitud)
        self.assertEqual((apertura.envios, credencial.hilos), ([], []))

    def test_sustituir_la_apertura_tras_comprobar_bloquea(self):
        canal, apertura, credencial = adaptador()
        vinculo = nan._vinculo_ficticio(canal)
        self.assertIsNotNone(vinculo)
        with self.assertRaises(AttributeError):
            canal._abrir = Apertura()
        otro = adaptador()[0]
        self.assertFalse(nan.mismo_vinculo(vinculo, nan._vinculo_ficticio(otro)))
        self.assertTrue(nan.mismo_vinculo(vinculo, nan._vinculo_ficticio(canal)))

    def test_sin_red_ni_credenciales_en_el_modulo(self):
        fuente = getsource(nan)
        for prohibido in ("import socket", "urllib", "http.client", "requests", "os.environ[",
                          "getenv(", "NAN_API"):
            self.assertNotIn(prohibido, fuente)


class EnvioPrivado(unittest.TestCase):
    def recorrido(self, caso):
        with tempfile.TemporaryDirectory() as directorio:
            resultado = subprocess.run(
                [sys.executable, "-B", "-m", "pruebas.test_envio_15", directorio, caso],
                cwd=Path(__file__).resolve().parents[1], timeout=120, capture_output=True, text=True,
                env=dict(HOME=directorio, TMPDIR=directorio, PATH=os.defpath, PYTHONUTF8="1",
                         LA_HORDA_SOLO_FICTICIOS="1"),
            )
            # La credencial sintética nunca llega a la base ni a otros archivos del portal.
            for ruta in Path(directorio).rglob("*"):
                if ruta.is_file():
                    self.assertNotIn(TOKEN.encode(), ruta.read_bytes(), ruta.name)
        self.assertEqual(resultado.returncode, 0, resultado.stdout + resultado.stderr)
        self.assertIn("Recorrido verificado " + caso, resultado.stdout)
        self.assertNotIn(TOKEN, resultado.stdout + resultado.stderr)

    def test_truncamiento_concilia_una_vez_sin_publicar_ni_reenviar(self):
        self.recorrido("truncado")

    def test_perdida_retiene_reserva_sin_reenviar_al_reconectar(self):
        self.recorrido("perdido")

    def test_mismo_canal_para_propuestas_critica_y_decision(self):
        self.recorrido("ronda")

    def test_vinculo_ajeno_y_transaccion_impiden_el_envio(self):
        self.recorrido("vinculo")

    def test_sin_evidencia_se_bloquea_antes_de_reclamar(self):
        self.recorrido("defecto")


def _recorrido(raiz, caso):
    from pruebas import test_portal_investigacion as portal
    from pruebas.test_recorrido_13c import QUESTION, USAGE, respuesta

    portal._configurar(raiz)
    from django.db import transaction
    from kit.nucleo import instalar
    from servidor.administracion.models import Project
    from servidor.agentes import catalogo, conexion_real, fundadores, presupuesto_real, turno_fundador
    from servidor.agentes.models import FounderAttempt

    class Portal(portal.Casos, unittest.TestCase):
        pass

    c = Portal()
    c.assertTrue(nan.solo_ficticios())
    c.assertFalse(nan.estado_produccion()["ready"])
    envios, lecturas = [], []
    principal = get_ident()

    def abrir(solicitud):
        # Registrar antes de cualquier validación. Una excepción de la apertura
        # se traduce en incertidumbre y no debe falsear el caso de pérdida.
        envios.append((solicitud, get_ident(), transaction.get_connection().in_atomic_block, monotonic()))
        if caso == "perdido":
            raise TimeoutError("Respuesta ficticia perdida")
        datos = json.loads(solicitud.cuerpo)
        contexto = json.loads(datos["messages"][1][1])
        texto = json.dumps(respuesta(contexto, datos["model"]))
        # El JSON sería válido. La constancia de fin incompleto impide
        # publicarlo aunque el consumo se pueda conciliar.
        return nan.RespuestaHttp(200, nan.DESTINO, json.dumps(dict(
            model=datos["model"], request_id=datos["request_id"], content=texto, usage=USAGE.copy(),
            completa=caso != "truncado", cache_separada=True)).encode())

    def credencial():
        lecturas.append(get_ident())
        return TOKEN

    def Canal(tipo=Sintetico, esquema=True):
        return tipo(credencial=credencial, abrir=abrir, esquema=EsquemaSintetico() if esquema else None)

    if caso == "vinculo":
        original, sustituto = Canal(), Canal()
        vinculo = turno_fundador.comprobar_transporte(original)
        solicitud = dict(model="deepseek-v4-flash", request_id="solicitud-ficticia", max_tokens=300,
                         messages=[dict(role="user", content="Pregunta de ensayo")])
        with c.assertRaises(PermissionError):
            turno_fundador.completar_real(solicitud, transporte=sustituto, vinculo=vinculo)
        with transaction.atomic(), c.assertRaises(PermissionError):
            turno_fundador.completar_real(solicitud, transporte=original, vinculo=vinculo)
        for rechazado in (Canal(nan.AdaptadorPrivado), Canal(esquema=False)):
            with c.assertRaises(PermissionError):
                turno_fundador.comprobar_transporte(rechazado)
        c.assertEqual((envios, lecturas), ([], []))
        return

    c.setUpClass()
    c.setUp()
    campos = c.form(c.html(c.client.get(c.url("new_project"))), "new_project")
    campos["question"] = QUESTION
    c.assertEqual(c.client.post(c.url("new_project"), campos).status_code, 302)
    proyecto = Project.objects.get(root__text=QUESTION)
    perfiles = instalar.private(raiz / "perfiles")
    ids = conexion_real._identificar(perfiles, {}, crear=True)
    ids.update({n: sha256(n.encode()).hexdigest() for n in catalogo.FOUNDERS - ids.keys()})
    modelos = presupuesto_real.perfiles()
    tarifas = {m: dict(version="ficticia", input=1, cache=1, output=1) for m in modelos.values()}
    inicio, fin = int(time()) - 100, int(time()) + 3600
    catalogo.PROVIDER_RATES = {(m, "ficticia"): dict(provider="doble", rate=t, start=inicio, end=fin)
                               for m, t in tarifas.items()}
    fundadores.connect(user=c.owner, project_id=proyecto.pk, identities=ids, daily_tokens=1000000,
                       individual={ids[n]: 500000 for n in modelos}, period_start=inicio, period_end=fin,
                       included_micros=140 * fundadores.MICRO, included_only=True, rates=tarifas,
                       reason="Libro ficticio del canal privado")
    servicios = conexion_real._servicios(proyecto.pk, c.owner)
    transporte = Canal(nan.AdaptadorPrivado) if caso == "defecto" else Canal()

    def conectar():
        return conexion_real.conectado(perfiles, user=c.owner, transporte=transporte,
                                        servicios=conexion_real._servicios(proyecto.pk, c.owner))

    def paso(ejecutor, esperado):
        resultado = ejecutor.paso()
        c.assertEqual(resultado["state"], esperado, resultado)

    with conectar() as ejecutor:
        paso(ejecutor, "waiting")
        campos = c.form(c.manage(proyecto), "connect_real", proyecto)
        campos.update(real_daily_tokens="1000000", real_limit_Atlas="500000", real_limit_Nara="500000")
        c.assertEqual(c.client.post(c.url("connect_real", proyecto), campos).status_code, 302)
        campos = c.form(c.manage(proyecto), "prepare_real", proyecto)
        campos.update(real_minutes="10", real_tokens="30000", real_margin="100", real_children="1")
        html = c.html(c.client.post(c.url("prepare_real", proyecto), campos))
        confirmar = c.form(html, "start_real", proyecto)
        c.assertIsNotNone(confirmar)
        c.assertEqual(c.client.post(c.url("start_real", proyecto), confirmar).status_code, 302)
        c.assertEqual(envios, [])
        c.assertFalse(FounderAttempt.objects.filter(project_id=proyecto.pk).exists())
        if caso == "defecto":
            paso(ejecutor, "blocked")
            c.assertFalse(ejecutor.estados["transporte"]["ready"])
            # El turno real repite la comprobación aunque el ejecutor la omitiera.
            for rechazado in (transporte, Canal(esquema=False)):
                c.assertEqual(servicios.paso(rechazado)["state"], "blocked")
            c.assertEqual((envios, lecturas), ([], []))
            c.assertFalse(FounderAttempt.objects.filter(project_id=proyecto.pk).exists())
            c.assertEqual(fundadores._Book(None).balance()[0]["reserved_micros"], 0)
            return
        if caso == "ronda":
            for estado in ("proposed", "proposed", "revealed", "discussed", "split"):
                paso(ejecutor, estado)
        else:
            paso(ejecutor, "blocked")

    if caso != "ronda":
        c.assertEqual(len(envios), 1)
        intento = FounderAttempt.objects.get(project_id=proyecto.pk)
        c.assertEqual(intento.state, "incierto" if caso == "perdido" else "completado")
        saldo_inicial = fundadores._Book(None).balance()[0]
        c.assertEqual(saldo_inicial["spent_micros"], 0 if caso == "perdido" else sum(USAGE.values()))
        c.assertEqual(saldo_inicial["reserved_micros"], 30100 if caso == "perdido" else 0)
        with conectar() as nuevo:
            paso(nuevo, "blocked")
            for clave in ("identidades", "presencia", "transporte", "fondo", "permiso"):
                c.assertTrue(nuevo.estados[clave]["ready"], clave)
        actual = FounderAttempt.objects.get(project_id=proyecto.pk)
        c.assertEqual((actual.pk, actual.state, actual.usage, actual.reconciled_at),
                      (intento.pk, intento.state, intento.usage, intento.reconciled_at))
        c.assertFalse(c.rows(proyecto, "round.initial", "planning.receipt"))

    fases = ["proponer", "proponer", "criticar", "decidir"] if caso == "ronda" else ["proponer"]
    c.assertEqual(len(envios), len(fases))
    c.assertEqual(lecturas, [hilo for _, hilo, *_ in envios])
    ids_solicitud = [json.loads(s.cuerpo)["request_id"] for s, *_ in envios]
    c.assertEqual(len(set(ids_solicitud)), len(fases))
    c.assertEqual(FounderAttempt.objects.filter(project_id=proyecto.pk).count(), len(fases))
    libro = fundadores._Book(None)
    for (s, hilo, transaccion, instante), rid, fase in zip(envios, ids_solicitud, fases, strict=True):
        c.assertIs(type(s), nan.SolicitudHttp)
        c.assertEqual((s.metodo, s.destino), ("POST", "https://api.nan.builders/v1/chat/completions"))
        c.assertEqual(dict(s.cabeceras)["Authorization"], "Bearer " + TOKEN)
        c.assertTrue(0 < s.plazo <= nan.PLAZO_SEGUNDOS)
        c.assertNotEqual(hilo, principal)
        c.assertFalse(transaccion)
        intento = FounderAttempt.objects.get(project_id=proyecto.pk, request_id=rid)
        turno = libro.phase_run(intento.run_id)["turno"]
        c.assertEqual((turno["phase"], turno["model"]), (fase, json.loads(s.cuerpo)["model"]))
        if caso == "perdido":
            c.assertEqual(intento.state, "incierto")
            c.assertIsNone(intento.usage)
            c.assertIsNone(intento.reconciled_at)
            c.assertIsNone(libro.settlement(intento.run_id))
        else:
            c.assertIsNotNone(intento.reconciled_at)
            c.assertEqual({k: intento.usage[k] for k in USAGE}, USAGE)
            c.assertEqual(libro.settlement(intento.run_id)["micros"], sum(USAGE.values()))
    saldo = libro.balance()[0]
    c.assertEqual(saldo["spent_micros"], 0 if caso == "perdido" else len(envios) * sum(USAGE.values()))
    c.assertEqual(saldo["reserved_micros"], 30100 if caso == "perdido" else 0)


if __name__ == "__main__":
    if os.environ.get("LA_HORDA_SOLO_FICTICIOS") != "1":
        raise SystemExit("Solo se permite el canal ficticio")

    def sin_red(evento, argumentos):
        if evento.startswith("socket.") and evento not in {"socket.__new__", "socket.gethostname"}:
            raise RuntimeError("La prueba requiere aislamiento de red")

    sys.addaudithook(sin_red)
    _recorrido(Path(sys.argv[1]), sys.argv[2])
    print("Recorrido verificado " + sys.argv[2])
