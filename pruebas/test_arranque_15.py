"""La Horda · F15. Aceptación local desde el alta hasta el comprobante.

Solo el hijo aislado configura Django. El portal y cada ejecutor tienen
memoria independiente. El canal Unix sirve para avanzar de a un paso y
observar el transporte. Las acreditaciones deben viajar por la base.
"""
from collections import Counter
from contextlib import contextmanager
from html.parser import HTMLParser
import json
import multiprocessing
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
from time import time
import unittest


class Arranque15(unittest.TestCase):
    def test_del_alta_al_comprobante_sin_cuenta(self):
        self._aislado("recorrido")

    def test_corte_y_reconexion_sin_reenvio(self):
        self._aislado("corte")

    def _aislado(self, modo):
        with tempfile.TemporaryDirectory(prefix="horda-f15-") as temporal:
            resultado = subprocess.run(
                [sys.executable, "-B", "-m", "pruebas.test_arranque_15", modo],
                cwd=Path(__file__).resolve().parents[1],
                env=dict(PATH=os.defpath, HOME=temporal, TMPDIR=temporal,
                         LA_HORDA_SOLO_FICTICIOS="1", PYTHONUTF8="1"),
                capture_output=True, text=True, timeout=240)
            informe = resultado.stdout + resultado.stderr
            self.assertEqual(resultado.returncode, 0, informe)
            self.assertIn("F15 completado · " + modo, resultado.stdout, informe)


AYUDA = "Falta una segunda agenda para contrastar el recuento del Norte."


def _solo_local(evento, args):
    if evento == "socket.__new__" and args[1] != socket.AF_UNIX:
        raise RuntimeError("F15 solo admite sockets Unix")
    if evento in {"socket.connect", "socket.bind", "socket.sendto", "socket.sendmsg",
                  "socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyaddr",
                  "socket.getnameinfo"}:
        raise RuntimeError("F15 solo utiliza un par local sin dirección")


def _etapa(contrato):
    # El padre conserva la última unión alcanzada junto con la traza del fallo.
    print("F15 · " + contrato, flush=True)


def _fondo(ahora):
    from pruebas.test_portal_investigacion import MODELS
    from servidor.agentes import fundadores

    return dict(period_start=ahora - 100, period_end=ahora + 3600,
                included_micros=140 * fundadores.MICRO, included_only=True,
                daily_tokens=1000000, individual=dict(Atlas=500000, Nara=500000),
                versions={modelo: "ficticia" for modelo in MODELS.values()})


def _referencias(ahora):
    # Catálogo sintético de 13C, independiente de los datos enviados por el titular.
    from pruebas.test_portal_investigacion import MODELS

    return {(modelo, "ficticia"): dict(provider="doble", start=ahora - 100, end=ahora + 3600,
                                      rate=dict(version="ficticia", input=1, cache=1, output=1))
            for modelo in MODELS.values()}


def _transporte(envios, corte):
    from django.db import connection
    from pruebas.test_recorrido_13c import USAGE, respuesta

    def enviar(peticion):
        # Registrar incluso un intento mal formado o cuyo resultado se pierda.
        envio = dict(atomic=connection.in_atomic_block)
        envios.append(envio)
        modelo = peticion["model"]
        contexto = json.loads(peticion["messages"][1]["content"])
        envio.update(model=modelo, context=contexto)
        if corte:
            raise TimeoutError("Respuesta ficticia perdida después del envío")
        contenido = respuesta(contexto, modelo)
        if "assessment" in contenido and "sala Norte" in contexto["question"]:
            # deliberacion admite human_help como único campo en cualquier fase.
            contenido = {"human_help": AYUDA}
        envio["content"] = contenido
        return dict(model=modelo, content=json.dumps(contenido), usage=USAGE.copy())

    enviar.ficticio = True
    enviar.local_only = True
    return enviar


def _trabajar(canal, portal, pid, titular, directorio, ficha, corte):
    from django.contrib.auth import get_user_model
    from django.db import connections
    from servidor.agentes import conexion_real

    portal.close()  # Descartar el otro extremo heredado para detectar el cierre del portal.
    envios = []
    try:
        usuario = get_user_model().objects.get(pk=titular)
        servicios = conexion_real._servicios(pid, usuario)
        with conexion_real.conectado(directorio, user=usuario, servicios=servicios,
                                      fondo=ficha, transporte=_transporte(envios, corte)) as trabajador:
            canal.send(("conectado", os.getpid(), set(trabajador.links), envios))
            while canal.recv() == "paso":
                resultado = trabajador.paso()
                canal.send(("paso", resultado, trabajador.estados, envios))
                envios.clear()
        canal.send(("cerrado", None, None, envios))
    finally:
        connections.close_all()
        canal.close()


@contextmanager
def _ejecutor(c, proyecto, directorio, ficha, envios, corte):
    from django.core.cache import cache
    from django.db import connections
    from pruebas.test_portal_investigacion import MODELS
    from servidor.administracion import activacion_real

    # Ni conexiones SQLite abiertas ni presencia heredada al bifurcar.
    connections.close_all()
    cache.clear()
    procesos = multiprocessing.get_context("fork")
    portal, privado = procesos.Pipe(duplex=True)
    proceso = procesos.Process(target=_trabajar, args=(
        privado, portal, proyecto.pk, c.owner.pk, directorio, ficha, corte))
    proceso.start()
    privado.close()
    previos = len(envios)

    def recibir(tipo):
        c.assertTrue(portal.poll(60), f"El ejecutor no respondió en {tipo}")
        etapa, resultado, estados, actuales = portal.recv()
        c.assertEqual(etapa, tipo)
        envios.extend(actuales)
        c.assertFalse(any(e["atomic"] for e in actuales), "Envío dentro de una transacción")
        return resultado, estados

    def paso(esperado, cantidad):
        portal.send("paso")
        resultado, estados = recibir("paso")
        c.assertEqual(set(resultado), {"state", "reason"})
        c.assertEqual(len(envios), cantidad, (resultado, estados))
        c.assertTrue(estados["presencia"]["ready"], estados)
        if esperado is not None:
            c.assertEqual(resultado["state"], esperado, (resultado, estados))
        return resultado

    try:
        otro_pid, perfiles = recibir("conectado")
        c.assertNotEqual(otro_pid, os.getpid())
        c.assertEqual(perfiles, set(MODELS))
        c.assertEqual(len(envios), previos)
        yield paso
        cantidad = len(envios)
        portal.send("cerrar")
        recibir("cerrado")
        c.assertEqual(len(envios), cantidad)
        proceso.join(10)
        c.assertEqual(proceso.exitcode, 0)
        c.assertFalse(activacion_real.presencia(proyecto.pk, user=c.owner))
    finally:
        portal.close()
        if proceso.is_alive():
            proceso.terminate()
        proceso.join()
        proceso.close()


def _panel(c, proyecto):
    return c.html(c.client.get(c.url("control", proyecto)))


def _sin_referencia(c, proyecto, directorio, ficha, envios):
    from servidor.administracion import activacion_real
    from servidor.agentes import catalogo, conexion_real
    from servidor.agentes.models import FounderAttempt, FounderEvent

    _etapa("F03/F05/F08 · servidor/agentes/conexion_real.py y presupuesto_real.py · "
           "denegar el alta sin referencia independiente")
    servicios = conexion_real._servicios(proyecto.pk, c.owner)
    catalogo.PROVIDER_RATES = {}
    c.assertFalse(any(directorio.iterdir()))
    identidades, estados = conexion_real.comprobar(directorio, user=c.owner, servicios=servicios)
    c.assertFalse(identidades)
    c.assertFalse(estados["fondo"]["ready"])
    c.assertFalse(any(directorio.iterdir()))
    with c.assertRaises(PermissionError):
        with conexion_real.conectado(directorio, user=c.owner, servicios=servicios,
                                      fondo=ficha, transporte=_transporte(envios, False)):
            c.fail("El ejecutor aceptó un fondo sin tarifas acreditadas")
    c.assertFalse(FounderEvent.objects.filter(kind="connect").exists())
    c.assertFalse(FounderAttempt.objects.exists())
    c.assertFalse(activacion_real.presencia(proyecto.pk, user=c.owner))
    c.assertFalse(c.real_rows(proyecto))
    c.assertEqual(envios, [])


def _identidades(c, ficha):
    from servidor.agentes import catalogo
    from servidor.agentes.models import FounderEvent

    alta = FounderEvent.objects.get(kind="connect").data
    identidades = alta["identities"]
    c.assertEqual(set(identidades), set(catalogo.FOUNDERS))
    c.assertEqual(len(set(identidades.values())), 5)
    c.assertEqual(alta["daily_tokens"], ficha["daily_tokens"])
    c.assertEqual(alta["individual"], {identidades[n]: v for n, v in ficha["individual"].items()})
    return identidades


def _preparar(c, proyecto, **estimacion):
    # Mismo recorrido que Casos.prepare: formulario real y confirmación devuelta
    # por el portal. Solo sustituye la estimación común por la de F15.
    from pruebas.test_portal_investigacion import ESTIMATES

    campos = c.form(c.manage(proyecto), "prepare_real", proyecto)
    c.assertIsNotNone(campos)
    respuesta = c.client.post(c.url("prepare_real", proyecto), dict(campos, **{**ESTIMATES, **estimacion}))
    confirmacion = c.form(c.html(respuesta), "start_real", proyecto)
    c.assertIsNotNone(confirmacion)
    return confirmacion


def _autorizar(c, proyecto, ficha, paso):
    from pruebas.test_portal_investigacion import MODELS
    from servidor.administracion import activacion_real
    from servidor.agentes.models import FounderAttempt

    _etapa("F08/F09 · servidor/agentes/fundadores.py y servidor/administracion/activacion_real.py · "
           "presencia entre procesos antes de conectar el proyecto")
    paso("waiting", 0)
    ids = _identidades(c, ficha)
    tarjetas = activacion_real.presencia(proyecto.pk, user=c.owner)
    c.assertCountEqual([(t["name"], t["model"], t["agent_id"]) for t in tarjetas],
                       [(n, modelo, ids[n]) for n, modelo in MODELS.items()])
    panel = _panel(c, proyecto)
    for nombre in MODELS:
        c.assertIn(f'data-perfil="{nombre}" data-conectado="1"', panel)
    c.assertEqual(c.real_rows(proyecto), [])

    _etapa("F09/F10 · servidor/administracion/activacion_real.py · topes del formulario y del fondo")
    campos = c.form(c.manage(proyecto), "connect_real", proyecto)
    c.assertIsNotNone(campos)
    limites = dict(real_daily_tokens=str(ficha["daily_tokens"]))
    limites.update({f"real_limit_{n}": str(v) for n, v in ficha["individual"].items()})
    url = c.url("connect_real", proyecto)
    for clave, valor in limites.items():
        c.assertEqual(campos[clave], "")
        distintos = dict(campos, **limites)
        # Mantener los individuales por debajo del diario aun en el caso negativo.
        distintos[clave] = str(int(valor) + (1 if clave == "real_daily_tokens" else -1))
        c.assertIn(c.client.post(url, distintos).status_code, (400, 409), clave)
        c.assertFalse(c.real_rows(proyecto))
    c.assertEqual(c.client.post(url, dict(campos, **limites)).status_code, 302)
    c.assertEqual([r.kind for r in c.real_rows(proyecto)], ["real.config"])
    paso("waiting", 0)

    _etapa("F10/F11 · servidor/administracion/activacion_real.py · intención y POST del titular con CSRF")
    confirmacion = _preparar(c, proyecto, real_tokens="30000", real_margin="100", real_children="1")
    c.assertTrue(confirmacion["intention_id"])
    c.assertEqual(len(c.rows(proyecto, "real.intent")), 1)
    paso("waiting", 0)
    inicio = c.url("start_real", proyecto)
    ajeno = c.login(c.other)
    token = c.form(c.manage(proyecto, ajeno), "language")["csrfmiddlewaretoken"]
    c.assertEqual(ajeno.post(inicio, dict(confirmacion, csrfmiddlewaretoken=token)).status_code, 403)
    sin_csrf = confirmacion.copy()
    del sin_csrf["csrfmiddlewaretoken"]
    c.assertEqual(c.client.post(inicio, sin_csrf).status_code, 403)
    alterada = dict(confirmacion, real_tokens="30001")
    c.assertEqual(c.client.post(inicio, alterada).status_code, 409)
    c.assertIsNone(activacion_real.permiso(proyecto.pk, proyecto.root_id, user=c.owner))
    c.assertFalse(c.rows(proyecto, "real.permit", "round.initial"))
    c.assertFalse(FounderAttempt.objects.exists())
    paso("waiting", 0)
    for _ in range(2):
        c.assertEqual(c.client.post(inicio, confirmacion).status_code, 302)
    permiso, = c.rows(proyecto, "real.permit")
    c.assertIs(permiso.data["allow_children"], True)
    c.assertFalse(FounderAttempt.objects.exists())
    return ids


def _reserva_incierta(c, proyecto):
    from servidor.agentes import fundadores
    from servidor.agentes.models import FounderAttempt

    intento = FounderAttempt.objects.get(project_id=proyecto.pk)
    c.assertEqual(intento.state, "incierto")
    c.assertIsNone(intento.reconciled_at)
    c.assertIsNone(intento.usage)
    saldo = fundadores._Book(None).balance()[0]
    c.assertEqual(saldo["spent_micros"], 0)
    c.assertEqual(saldo["reserved_micros"], 30100)
    c.assertFalse(c.rows(proyecto, "round.initial"))
    return intento.run_id, intento.reservation_id


def _ronda(c, proyecto, codigo, ids, paso, envios):
    from pruebas.test_portal_investigacion import MODELS
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.grafo import snapshot
    from servidor.investigacion.rondas import public_round

    _etapa(f"F12/F13 · servidor/agentes/investigacion_real.py · originales O07 y crítica de {codigo}")
    pid = proyecto.pk
    nodo = snapshot(pid).nodes[codigo]
    evento = nodo["event_id"]
    inicio = len(envios)
    for i in range(2):
        paso("proposed", inicio + i + 1)
        contexto = envios[-1]["context"]
        c.assertEqual(contexto["question"], nodo["text"])
        c.assertNotIn("proposals", contexto)
        c.assertFalse((public_round(pid, evento) or {}).get("proposals"))
        if codigo == "P1":
            html = _panel(c, proyecto)
            c.assertEqual(html.count("Original cerrado"), i + 1)
            for envio in envios[inicio:]:
                c.assertNotIn(envio["content"]["general_objective"], html)

    originales = envios[inicio:]
    c.assertCountEqual([e["model"] for e in originales], MODELS.values())
    paso("revealed", inicio + 2)
    abiertos = public_round(pid, evento)["proposals"]
    c.assertCountEqual([p["actor"] for p in abiertos], [ids[n] for n in MODELS])
    for nombre, modelo in MODELS.items():
        original = next(e["content"] for e in originales if e["model"] == modelo)
        publicado = next(p["proposal"] for p in abiertos if p["actor"] == ids[nombre])
        for campo in ("general_objective", "specific_objectives", "activities"):
            c.assertTrue(publicado[campo])
            c.assertEqual(publicado[campo], original[campo])
    c.assertEqual(len({p["proposal"]["general_objective"] for p in abiertos}), 2)

    paso("discussed", inicio + 3)
    comentario, = public_round(pid, evento)["comments"]
    critica = envios[-1]["content"]
    c.assertEqual(comentario["target"], critica["target"])
    objetivo = next(p for p in abiertos if p["sequence"] == comentario["target"])
    c.assertNotEqual(comentario["actor"], objetivo["actor"])
    c.assertIn(comentario["actor"], {ids[n] for n in MODELS})
    c.assertIn(critica["reason"], json.dumps(comentario, ensure_ascii=False, default=str))

    _etapa(f"F13/F14 · servidor/agentes/investigacion_real.py · decisión y ayuda de {codigo}")
    # La ayuda se comprueba en el historial de la hija, independientemente
    # de la etiqueta que muestre la consola para ese paso.
    estado = {"P1": "split", "P2": None, "P3": "atomic"}[codigo]
    resultado = paso(estado, inicio + 4)
    decision = envios[-1]["content"]
    historial = list(timeline(pid, event_id=evento))
    if codigo == "P2":
        c.assertEqual(decision, {"human_help": AYUDA})
        c.assertEqual(resultado["state"], "waiting", resultado)
        ayuda = [fila for fila in historial if fila.kind == "real.human_help"]
        c.assertEqual(len(ayuda), 1, (resultado, [fila.kind for fila in historial]))
        c.assertEqual(ayuda[0].data["human_help"], AYUDA)
        c.assertEqual(ayuda[0].data["phase"], "decidir")
        c.assertIn(ayuda[0].actor_id, set(ids.values()))
        c.assertFalse([fila for fila in historial if fila.kind == "tree.decision"])
        c.assertIsNone(snapshot(pid).nodes[codigo]["decision"])
    else:
        c.assertIn(decision["selected"], {p["sequence"] for p in abiertos})
        c.assertEqual(snapshot(pid).nodes[codigo]["decision"], estado)
        c.assertTrue(decision["reason"].strip())
        # estructura.decide guarda la justificación en el motivo de tree.decision.
        registro = [fila for fila in historial if fila.kind == "tree.decision"][-1]
        c.assertEqual(registro.data["decision"], estado)
        c.assertIn(registro.actor_id, set(ids.values()))
        c.assertIn(decision["reason"], registro.reason, "La decisión no conserva su justificación")
        if codigo == "P1":
            grafo = snapshot(pid)
            c.assertCountEqual(grafo.children["P1"], ["P2", "P3"])
            c.assertEqual([grafo.nodes[q]["text"] for q in ("P2", "P3")],
                          [h["text"] for h in decision["children"]])


def _oferta(c, proyecto):
    from servidor.agentes import mercado
    from servidor.investigacion.grafo import snapshot

    _etapa("F13/F14 · servidor/agentes/mercado.py · oferta solo en la hermana elegible")
    grafo = snapshot(proyecto.pk)
    c.assertEqual(grafo.nodes["P3"]["decision"], "atomic")
    disponibles, _ = mercado.market_context(grafo)
    c.assertTrue(disponibles["P3"]["ready"])
    # market_context solo mide insumos. La elegibilidad de oferta exige además
    # la decisión atómica, que P2 no tiene por su solicitud de ayuda.
    c.assertIsNone(grafo.nodes["P2"]["decision"])
    c.assertEqual(set(mercado._ready_leaves(grafo, disponibles)), {"P3"})
    ofertas = [r.event_id for r in c.rows(proyecto, "market.publish")
               if r.data["role"] != "round_proposal"]
    c.assertEqual(ofertas, [grafo.nodes["P3"]["event_id"]])
    c.assertEqual(_panel(c, proyecto).count('data-tipo="offer"'), 1)


class _TextoPanel(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.partes = []
        self.feed(html)
        self.close()

    def handle_data(self, data):
        self.partes.append(data)


def _consumo(c, proyecto, ids, envios, *, relevo=False):
    from pruebas.test_portal_investigacion import MODELS
    from pruebas.test_recorrido_13c import USAGE
    from servidor.administracion import actividad
    from servidor.agentes import consumo, fundadores
    from servidor.agentes.models import FounderAttempt
    from servidor.investigacion.grafo import snapshot

    _etapa("F03/F05/F12/F14 · servidor/agentes/consumo.py y servidor/administracion/actividad.py · "
           "conciliación por intento, perfil y fase en el panel")
    pid = proyecto.pk
    corte = snapshot(pid).cut
    modelos = {ids[n]: modelo for n, modelo in MODELS.items()}
    c.assertEqual(Counter(e["model"] for e in envios), {m: 6 for m in modelos.values()})
    tokens = sum(USAGE.values())
    total = 12 * tokens
    esperados = {agente: 6 * tokens for agente in modelos}
    intentos = list(FounderAttempt.objects.filter(project_id=pid))
    c.assertEqual(len(intentos), 12)
    c.assertEqual(len({a.reservation_id for a in intentos}), 12)
    c.assertEqual(len({a.run_id for a in intentos}), 12)
    libro = fundadores._Book(None)
    for intento in intentos:
        c.assertIsNotNone(intento.reconciled_at)
        for clave, valor in USAGE.items():
            c.assertEqual(intento.usage[clave], valor)
        turno = libro.phase_run(intento.run_id)["turno"]
        c.assertEqual(turno["agent_id"], intento.holder_id)
        c.assertEqual(turno["model"], modelos[intento.holder_id])
        c.assertEqual(libro.settlement(intento.run_id)["micros"], tokens)
    saldo, autores, _, pendientes = libro.balance()
    c.assertFalse(pendientes)
    c.assertFalse(saldo["suspended"])
    c.assertEqual(saldo["spent_micros"], total)
    c.assertEqual(saldo["reserved_micros"], 0)
    c.assertEqual(autores, esperados)
    cobertura, espera, faltan = consumo.coverage_and_pending_at_cut(pid, corte)
    c.assertFalse(espera or faltan)
    plazas, lecturas, _ = consumo._read_cut(pid, corte)
    sin_informe = {rid: dict(founder=plazas[rid].data["founder"], role=plazas[rid].data["role"],
                             actor=plazas[rid].actor_id, event=plazas[rid].event_id)
                   for rid, runs in lecturas.items() if not runs}
    cedidas = set()
    if relevo:
        # Solo la plaza voluntaria que guardó un avance y se liberó sin entregar
        # queda sin informe. Es incertidumbre ajena al fondo, nunca un cero.
        hoja = snapshot(pid).nodes["P3"]["event_id"]
        filas = c.rows(proyecto, "handoff.progress", "handoff.delivery")
        entregadas = {f.data["input"]["reservation_id"] for f in filas if f.kind == "handoff.delivery"}
        cedidas = {f.data["input"]["reservation_id"] for f in filas
                   if f.kind == "handoff.progress" and f.event_id == hoja} - entregadas
        c.assertEqual(len(cedidas), 1, sin_informe)
        for rid in cedidas:
            c.assertIs(plazas[rid].data["founder"], False)
            c.assertEqual(plazas[rid].event_id, hoja)
    c.assertEqual(set(sin_informe), cedidas, sin_informe)
    c.assertEqual(cobertura["unreported_reservations"], len(cedidas), sin_informe)
    c.assertEqual(cobertura["founders"]["measured"], total)
    fases = consumo.por_fase_en_corte(pid, corte)
    c.assertEqual({k: v["measured"] for k, v in fases.items()},
                  dict(proponer=6 * tokens, criticar=3 * tokens, decidir=3 * tokens))
    for datos_fase in fases.values():
        c.assertEqual(datos_fase["pending_runs"], 0)
        c.assertEqual(datos_fase["reserved_micros"], 0)
    datos = actividad.founder_activity(proyecto, corte)["authors"]
    c.assertEqual(len(datos), 2)
    c.assertEqual({a["actor"]: a["measured"] for a in datos}, esperados)
    for autor in datos:
        c.assertEqual(autor["measured_runs"], 6)
        for clave in ("unknown_runs", "unreported", "reserved", "pending_runs"):
            c.assertEqual(autor[clave], 0, clave)
    texto = " ".join(_TextoPanel(_panel(c, proyecto)).partes)
    cifras = Counter(int(n) for n in re.findall(r"\b[0-9]+\b", texto))
    for cantidad, veces in Counter(esperados.values()).items():
        c.assertGreaterEqual(cifras[cantidad], veces, "Falta el consumo por fundador en el panel")


def _espera_ayuda(paso):
    # investigacion_real antepone la ayuda pendiente de P2 a idle y el
    # ejecutor la comunica con el motivo reservado, sin ningún envío nuevo.
    from servidor.agentes import conexion_real

    resultado = paso("waiting", 12)
    if resultado["reason"] != conexion_real.MOTIVO_RESERVADO:
        raise AssertionError(resultado)


def _recorrido(raiz, corte):
    from pruebas.test_portal_investigacion import Casos, MODELS, _configurar
    from pruebas.test_recorrido_13c import QUESTION

    _etapa("F15 · pruebas/test_portal_investigacion.py · base privada y formulario de alta")
    _configurar(raiz)
    from django.contrib.auth import get_user_model
    from kit.nucleo import instalar
    from servidor.administracion.models import Project
    from servidor.agentes import catalogo, conexion_real
    from servidor.agentes.models import FounderAttempt, FounderEvent

    class Portal(Casos, unittest.TestCase):
        pass

    c = Portal()
    c.setUpClass()
    c.setUp()
    c.assertFalse(Project.objects.exists())
    c.assertFalse(FounderEvent.objects.exists())
    c.assertFalse(FounderAttempt.objects.exists())
    alta = c.url("new_project")
    campos = c.form(c.html(c.client.get(alta)), "new_project")
    c.assertIsNotNone(campos)
    campos["question"] = QUESTION
    c.assertEqual(c.client.post(alta, campos).status_code, 302)
    proyecto = Project.objects.select_related("root").get()
    c.assertEqual(proyecto.root.text, QUESTION)
    c.assertFalse(c.real_rows(proyecto))
    directorio = instalar.private(raiz / "perfiles")
    ahora = int(time())
    ficha, envios = _fondo(ahora), []
    _sin_referencia(c, proyecto, directorio, ficha, envios)
    catalogo.PROVIDER_RATES = _referencias(ahora)

    def conectar():
        _etapa("F03/F05/F08 · servidor/agentes/conexion_real.py · conectado con fondo explícito")
        return _ejecutor(c, proyecto, directorio, ficha, envios, corte)

    with conectar() as paso:
        ids = _autorizar(c, proyecto, ficha, paso)
        if corte:
            _etapa("F05/F12 · servidor/agentes/investigacion_real.py · retener el envío incierto")
            paso("blocked", 1)
            reserva = _reserva_incierta(c, proyecto)

    _etapa("F08 · servidor/agentes/conexion_real.py · diagnóstico sin registrar presencia")
    activos, estados = conexion_real.comprobar(
        directorio, user=c.owner, servicios=conexion_real._servicios(proyecto.pk, c.owner))
    c.assertEqual(activos, {n: ids[n] for n in MODELS})
    c.assertTrue(estados["identidades"]["ready"])
    c.assertFalse(estados["presencia"]["ready"])
    c.assertFalse(estados["transporte"]["ready"])
    c.assertEqual(len(envios), int(corte))

    with conectar() as paso:
        c.assertEqual(_identidades(c, ficha), ids)
        if corte:
            paso("blocked", 1)
            c.assertEqual(_reserva_incierta(c, proyecto), reserva)
        else:
            for codigo in ("P1", "P2", "P3"):
                _ronda(c, proyecto, codigo, ids, paso, envios)
            paso("published", 12)
            _oferta(c, proyecto)
            _espera_ayuda(paso)
    if corte:
        c.assertEqual(len(envios), 1)
        c.assertEqual(_reserva_incierta(c, proyecto), reserva)
        return

    _consumo(c, proyecto, ids, envios)
    with conectar() as paso:
        c.assertEqual(_identidades(c, ficha), ids)
        _espera_ayuda(paso)
        _oferta(c, proyecto)
    _etapa("F14/F15 · pruebas/relevo_recorrido.py · comprobante de la hoja elegible sin cuenta")
    from pruebas.relevo_recorrido import verificar

    cuentas = get_user_model().objects.count()
    comprobante = verificar(c, raiz, proyecto)
    c.assertTrue(comprobante["tracking_url"])
    c.assertEqual(get_user_model().objects.count(), cuentas)
    c.assertEqual(len(envios), 12)
    _consumo(c, proyecto, ids, envios, relevo=True)


if __name__ == "__main__":
    if (os.environ.get("LA_HORDA_SOLO_FICTICIOS") != "1" or
            sys.argv[1:] not in (["recorrido"], ["corte"])):
        raise SystemExit("F15 requiere el proceso aislado con datos ficticios.")
    sys.addaudithook(_solo_local)
    with tempfile.TemporaryDirectory() as temporal:
        _recorrido(Path(temporal), sys.argv[1] == "corte")
    print("F15 completado · " + sys.argv[1], flush=True)
