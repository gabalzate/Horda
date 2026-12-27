"""La Horda, F02. Selección, publicación y reanudación en procesos privados."""
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


def _en_hijo(script):
    resultado = subprocess.run(
        [sys.executable, "-B", "-c", script], capture_output=True, encoding="utf-8",
        env={"LA_HORDA_SOLO_FICTICIOS": "1", "PYTHONUTF8": "1"})
    if resultado.returncode:
        raise AssertionError(f"El proceso aislado terminó con código {resultado.returncode}\n"
                             f"{resultado.stdout}{resultado.stderr}")


class Ramas15(unittest.TestCase):
    def comprobar(self, orden, *, anterior=False):
        with TemporaryDirectory() as directorio:
            base = directorio + "/ramas.sqlite3"
            # El segundo intérprete solo recibe la base privada, sin el orden,
            # los permisos, el corte ni los objetos Python del primero.
            for recorrido in (orden, None):
                _en_hijo("from pruebas.test_ramas_15 import escenario; "
                         f"escenario({recorrido!r}, {base!r}, anterior={anterior!r})")

    def test_ayuda_antes_de_la_hoja(self):
        self.comprobar(("P2", "P3"))

    def test_hoja_antes_de_la_ayuda(self):
        self.comprobar(("P3", "P2"))

    def test_lote_completo_con_dos_hojas_y_una_espera(self):
        self.comprobar(("P3", "P2", "P4"))

    def test_rechaza_lote_dividido_en_dos_cortes_con_huella_valida(self):
        _en_hijo("from pruebas.test_ramas_15 import escenario; "
                 "escenario(('P3', 'P2', 'P4'), dividir_lote=True)")

    def test_rechaza_hoja_sin_corte_con_clave_ordinaria(self):
        _en_hijo("from pruebas.test_ramas_15 import escenario; "
                 "escenario(('P2', 'P3'), ocultar_hoja=True)")

    def test_respuesta_perdida_de_lote_anterior_sin_huella(self):
        self.comprobar(("P3", "P2", "P4"), anterior=True)

    def test_rechaza_oferta_inconsistente_en_el_corte_avanzado(self):
        _en_hijo("from pruebas.test_ramas_15 import escenario; "
                 "escenario(('P2', 'P3'), comprobar_reuso=True)")

    def test_rechaza_oferta_inconsistente_antes_de_publicar_la_hermana(self):
        _en_hijo("from pruebas.test_ramas_15 import escenario; "
                 "escenario(('P4', 'P3', 'P2'), comprobar_reuso=True)")


def _comprobar_reanudacion(pid, user, corte, ayuda, eventos, paso, *, privado=False):
    from servidor.agentes import investigacion_real as real, mercado

    check = unittest.TestCase()
    check.assertEqual(real.snapshot(pid).cut, corte)
    rows = real.timeline(pid)
    ofertas = rows.filter(kind="market.publish", data__role="check")
    originales = list(ofertas.values_list("sequence", "event_id", "data"))
    check.assertCountEqual([evento for _, evento, _ in originales], eventos)
    solicitud = rows.get(kind="real.human_help")
    check.assertEqual(solicitud.event_id, ayuda)
    reanudado = paso()
    check.assertEqual(reanudado["state"], "waiting", reanudado)
    if privado:
        check.assertEqual(reanudado["reason"], "Consulta el detalle en el portal")
    else:
        check.assertIn("ayuda", reanudado["reason"])
    recuperadas = mercado.publish_real_tasks(pid, user=user, cut=corte, work={}, reuse_published=True)
    check.assertCountEqual([row.sequence for row in recuperadas.values()], [seq for seq, _, _ in originales])
    check.assertEqual(real.snapshot(pid).cut, corte)
    check.assertEqual(list(ofertas.values_list("sequence", "event_id", "data")), originales)
    check.assertEqual(rows.get(kind="real.human_help").sequence, solicitud.sequence)


class AceptacionRamas15(unittest.TestCase):
    """Portal, permisos, árbol y libro reales en una base privada por orden."""

    def comprobar(self, indice):
        with TemporaryDirectory() as directorio:
            _en_hijo("from pruebas.test_ramas_15 import _aceptacion; "
                     f"_aceptacion({directorio!r}, {indice})")

    def test_ayuda_antes_de_la_hoja(self):
        self.comprobar(0)

    def test_hoja_antes_de_la_ayuda(self):
        self.comprobar(1)


def _ficha_ficticia(inicio, fin):
    from kit.adaptadores import nan_fundadores
    from servidor.agentes import catalogo, fundadores, presupuesto_real

    check = unittest.TestCase()
    check.assertTrue(nan_fundadores.solo_ficticios())
    perfiles = presupuesto_real.perfiles()
    check.assertEqual(perfiles, {"Atlas": "deepseek-v4-flash", "Nara": "qwen4-max"})
    tarifas = {modelo: dict(version="ficticia", input=1, cache=1, output=1)
               for modelo in perfiles.values()}
    catalogo.PROVIDER_RATES = {
        (modelo, "ficticia"): dict(provider="doble", rate=tarifa.copy(), start=inicio, end=fin)
        for modelo, tarifa in tarifas.items()
    }
    return dict(period_start=inicio, period_end=fin, included_only=True,
                included_micros=140 * fundadores.MICRO, daily_tokens=1000000,
                individual={nombre: 500000 for nombre in perfiles},
                versions={modelo: tarifa["version"] for modelo, tarifa in tarifas.items()})


def _alta_fondo():
    """Leer las cinco identidades acreditadas sin suministrarlas al ejecutor."""
    from servidor.agentes import catalogo
    from servidor.agentes.models import FounderEvent

    check = unittest.TestCase()
    alta = FounderEvent.objects.filter(kind="connect").order_by("-sequence").first()
    check.assertIsNotNone(alta)
    identidades = alta.data["identities"]
    check.assertEqual(set(identidades), set(catalogo.FOUNDERS))
    check.assertTrue(all(type(uid) is str and uid.strip() for uid in identidades.values()))
    check.assertEqual(len(set(identidades.values())), 5)
    return alta.sequence, identidades


def _comprobar_libro(pid, raiz, ayuda, hoja):
    """Cada envío tiene un asiento, una conciliación y un único acuse o solicitud."""
    from servidor.agentes import fundadores, presupuesto_real
    from servidor.investigacion.acciones import timeline

    check = unittest.TestCase()
    libro = fundadores._Book(None)
    _, identidades = _alta_fondo()
    activos = {(identidades[nombre], modelo) for nombre, modelo in presupuesto_real.perfiles().items()}
    inicios = [run for kind, run in libro._phase_entries if kind == "start"]
    check.assertEqual(len(inicios), 9)
    pendientes = [run for run in inicios if libro.settlement(run) is None]
    check.assertEqual(pendientes, [])
    rows = timeline(pid)
    turnos = []
    participantes = set()
    for run in inicios:
        intento = libro.phase_run(run)
        turno = intento["turno"]
        check.assertEqual((turno["project_id"], turno["run_id"]), (pid, run))
        participantes.add((turno["agent_id"], turno["model"]))
        evento, fase = turno["event_id"], turno["phase"]
        turnos.append((evento, fase))
        rama = rows.filter(event_id=evento, actor_id=turno["agent_id"])
        rama.get(kind="usage.founder", data__entry=libro._phase_entries["start", run])
        acuse = rama.get(kind__in=("planning.receipt", "planning.action", "real.human_help"),
                         data__request_id=turno["request_id"])
        if evento == ayuda:
            check.assertEqual(acuse.kind, "real.human_help")
        elif fase == "proponer":
            check.assertEqual(acuse.kind, "planning.receipt")
            rama.get(kind="market.reserve", data__reservation_id=acuse.data["reservation_id"])
        else:
            check.assertEqual(acuse.kind, "planning.action")
            check.assertEqual(acuse.data["reservation_id"], intento["reservation_id"])
    esperados = [(evento, fase) for evento in (raiz, hoja)
                 for fase in ("proponer", "proponer", "criticar", "decidir")]
    check.assertEqual(participantes, activos)
    check.assertCountEqual(turnos, esperados + [(ayuda, "proponer")])


def _reanudar(directorio, base, inicio, fin, pid, usuario, corte, ayuda, hoja):
    """El modo rw impide sustituir una base ausente por un proyecto vacío."""
    from pathlib import Path

    import django
    from django.conf import settings

    settings.configure(
        DATABASES={"default": {"ENGINE": "django.db.backends.sqlite3",
                               "NAME": Path(base).as_uri() + "?mode=rw", "OPTIONS": {"uri": True}}},
        INSTALLED_APPS=["django.contrib.contenttypes", "django.contrib.auth", "servidor.telemetria",
                        "servidor.administracion", "servidor.investigacion", "servidor.agentes"],
        USE_TZ=True, SECRET_KEY="ensayo-aislado-de-ramas",
    )
    django.setup()
    from django.contrib.auth import get_user_model
    from servidor.agentes import conexion_real
    from servidor.administracion.models import Project

    ficha = _ficha_ficticia(inicio, fin)
    titular = get_user_model().objects.get(pk=usuario)
    proyecto = Project.objects.get(pk=pid)
    check = unittest.TestCase()
    alta = _alta_fondo()
    llamadas = []

    def transporte(request):
        llamadas.append(request["request_id"])
        raise AssertionError("Reanudar no debe volver a enviar una propuesta")

    transporte.local_only = transporte.ficticio = True
    with conexion_real.conectado(Path(directorio) / "perfiles", user=titular, transporte=transporte, fondo=ficha,
                                 servicios=conexion_real._servicios(pid, titular)) as trabajador:
        check.assertEqual(_alta_fondo(), alta)
        _comprobar_reanudacion(pid, titular, corte, ayuda, {hoja}, trabajador.paso, privado=True)
        check.assertTrue(trabajador.estados["presencia"]["ready"], trabajador.estados)
        check.assertEqual(llamadas, [])
        _comprobar_libro(pid, proyecto.root_id, ayuda, hoja)


def _respuesta(contexto, modelo, raiz, preguntas, indice):
    """Material de prueba para P02. Solo la decisión de P1 divide el trabajo."""
    pregunta = contexto["question"]
    if pregunta != raiz and pregunta not in preguntas:
        raise AssertionError("La petición no corresponde a la división ficticia")
    if "proposals" not in contexto:
        if pregunta == preguntas[indice]:
            return {"human_help": "¿Qué turno de la agenda del lunes debemos comprobar?"}
        cara = "anverso" if modelo == "deepseek-v4-flash" else "reverso"
        return dict(schema_version=2, general_objective=f"Leer el {cara} de la ficha",
                    specific_objectives=["Comprobar los turnos de la agenda"],
                    activities=[dict(objective_index=0, text="Consultar la ficha de la sala",
                                     criterion="Anotar el turno del lunes")],
                    assumptions=[], sources=[])
    target = contexto["proposals"][0]["sequence"]
    if "own_sequence" in contexto:
        return dict(target=target, action="refutar", reason="Solo se consultó una cara de la ficha.",
                    evidence=f"Propuesta {target}, objetivo general: Leer el anverso de la ficha.")
    decision = dict(selected=target, scope="Agenda del lunes", closure_criteria=["Registrar el turno"],
                    dissent=["El reverso podría indicar otro turno."])
    if pregunta == raiz:
        decision.update(reason="Las dos salas tienen agendas independientes.",
                        children=[dict(text=texto, scope=f"Agenda de la sala {sala}",
                                       contribution=f"Identificar el turno de la sala {sala}",
                                       general_objective=f"Verificar la agenda de la sala {sala}",
                                       specific_objectives=["Consultar la ficha"], assumptions=[],
                                       closure_criteria=["Anotar el turno del lunes"])
                                  for sala, texto in zip(("Norte", "Sur"), preguntas, strict=True)])
    else:
        decision.update(reason="La sala solo tiene un turno el lunes.",
                        assessment=dict(bounded=True, independent_check=True, little_gain=True),
                        assessment_reasons=dict(bounded="Una sola sala y un solo día",
                                                independent_check="La ficha se puede volver a leer",
                                                little_gain="Dividir duplicaría la lectura"))
    return decision


def _base_privada(root):
    """Usar la misma base SQLite del portal en los dos intérpretes."""
    from pathlib import Path
    import sqlite3
    from django.db import connection, connections

    check = unittest.TestCase()
    check.assertEqual(connection.vendor, "sqlite")
    if not connection.is_in_memory_db():
        nombre = str(connection.settings_dict["NAME"])
        if nombre.startswith("file:"):
            nombre = nombre.removeprefix("file:").split("?", 1)[0]
        base = Path(nombre).resolve()
        check.assertTrue(base.is_relative_to(root.resolve()))
        connection.ensure_connection()
        check.assertTrue(base.is_file())
        return base

    # Si el portal se configuró en memoria, trasladar el esquema privado
    # antes de crear el proyecto. Desde ahí todo el recorrido usa el archivo.
    base = root / "ramas.sqlite3"
    connection.ensure_connection()
    destino = sqlite3.connect(base)
    try:
        connection.connection.backup(destino)
    finally:
        destino.close()
    connections.databases["default"]["NAME"] = str(base)
    del connections["default"]
    return base


def _aceptacion(directorio, indice):
    import json
    from pathlib import Path
    from time import time

    from pruebas.test_portal_investigacion import Casos, _configurar

    root = Path(directorio)
    _configurar(root)
    from django.db import transaction
    from servidor.agentes import conexion_real
    from kit.nucleo import instalar
    from servidor.investigacion.grafo import snapshot

    class Portal(Casos, unittest.TestCase):
        pass

    base = _base_privada(root)
    c = Portal()
    c.setUpClass()
    c.setUp()
    proyecto = c.create()
    pid = proyecto.pk
    directory = instalar.private(root / "perfiles")
    ahora = int(time())
    inicio, fin = ahora - 100, ahora + 3600
    ficha = _ficha_ficticia(inicio, fin)

    raiz = snapshot(pid).nodes["P1"]["text"]
    preguntas = ("¿Qué turno tiene la sala Norte el lunes?", "¿Qué turno tiene la sala Sur el lunes?")
    llamadas = []
    origen = transaction.get_connection()

    def transporte(request):
        c.assertFalse(origen.in_atomic_block)
        c.assertFalse(transaction.get_connection().in_atomic_block)
        contexto = json.loads(request["messages"][1]["content"])
        llamadas.append((request["model"], contexto))
        datos = _respuesta(contexto, request["model"], raiz, preguntas, indice)
        return dict(model=request["model"], content=json.dumps(datos),
                    usage=dict(input_tokens=10, cache_tokens=1, output_tokens=60))

    transporte.local_only = transporte.ficticio = True

    def conectar():
        return conexion_real.conectado(directory, user=c.owner, transporte=transporte, fondo=ficha,
                                       servicios=conexion_real._servicios(pid, c.owner))

    with conectar() as trabajador:
        alta = _alta_fondo()
        _autorizar(c, proyecto, trabajador, llamadas, ficha)
        corte, ayuda, hoja = _recorrido(c, proyecto, trabajador, indice)
        c.assertEqual(len(llamadas), 9)
        esperadas = [raiz] * 4 + [preguntas[0]] * (1 if indice == 0 else 4)
        esperadas += [preguntas[1]] * (1 if indice == 1 else 4)
        c.assertEqual([ctx["question"] for _, ctx in llamadas], esperadas)
        _comprobar_libro(pid, proyecto.root_id, ayuda, hoja)

    args = (directorio, str(base), inicio, fin, pid, c.owner.pk, corte, ayuda, hoja)
    _en_hijo(f"from pruebas.test_ramas_15 import _reanudar; _reanudar(*{args!r})")
    with conectar() as trabajador:
        c.assertEqual(_alta_fondo(), alta)
        _comprobar_reanudacion(pid, c.owner, corte, ayuda, {hoja}, trabajador.paso, privado=True)
        _comprobar_revocacion(c, proyecto, corte, ayuda)
        c.assertEqual(len(llamadas), 9)
        _comprobar_libro(pid, proyecto.root_id, ayuda, hoja)


def _comprobar_revocacion(c, proyecto, corte, ayuda):
    from django.core.exceptions import PermissionDenied
    from servidor.administracion import activacion_real
    from servidor.agentes import mercado
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.grafo import snapshot

    pid = proyecto.pk
    c.assertEqual(snapshot(pid).cut, corte)
    solicitud = timeline(pid).get(kind="real.human_help")
    c.assertEqual(solicitud.event_id, ayuda)
    c.assertIsNotNone(activacion_real.permiso(pid, proyecto.root_id, user=c.owner))
    campos = c.form(c.manage(proyecto), "revoke_real", proyecto)
    c.assertIsNotNone(campos)
    c.assertEqual(c.client.post(c.url("revoke_real", proyecto), campos).status_code, 302)
    nuevo = snapshot(pid).cut
    c.assertGreater(nuevo, corte)
    c.assertIsNone(activacion_real.permiso(pid, proyecto.root_id, user=c.owner))
    with c.assertRaises(PermissionDenied):
        mercado.publish_real_tasks(pid, user=c.owner, cut=nuevo, work={}, reuse_published=True)
    c.assertEqual(snapshot(pid).cut, nuevo)
    c.assertEqual(timeline(pid).get(kind="market.publish", data__role="check").sequence, corte)
    c.assertEqual(timeline(pid).get(kind="real.human_help").sequence, solicitud.sequence)


def _autorizar(c, proyecto, trabajador, llamadas, ficha):
    from servidor.investigacion.acciones import timeline

    def esperar():
        resultado = trabajador.paso()
        c.assertEqual(resultado["state"], "waiting", (resultado, trabajador.estados))
        c.assertEqual(llamadas, [])

    esperar()
    c.assertTrue(trabajador.estados["presencia"]["ready"], trabajador.estados)
    campos = c.form(c.manage(proyecto), "connect_real", proyecto)
    c.assertIsNotNone(campos)
    campos["real_daily_tokens"] = str(ficha["daily_tokens"])
    for nombre, limite in ficha["individual"].items():
        campos[f"real_limit_{nombre}"] = str(limite)
    c.assertEqual(c.client.post(c.url("connect_real", proyecto), campos).status_code, 302)
    campos = c.form(c.manage(proyecto), "prepare_real", proyecto)
    c.assertIsNotNone(campos)
    campos.update(real_minutes="10", real_tokens="30000", real_margin="100", real_children="1")
    html = c.html(c.client.post(c.url("prepare_real", proyecto), campos))
    confirmacion = c.form(html, "start_real", proyecto)
    c.assertIsNotNone(confirmacion)
    inicio = c.url("start_real", proyecto)
    c.assertEqual(c.client.post(inicio, {}).status_code, 403)
    esperar()
    c.assertEqual(c.client.post(inicio, confirmacion).status_code, 302)
    c.assertEqual(timeline(proyecto.pk, event_id=proyecto.root_id).filter(kind="real.permit").count(), 1)
    c.assertEqual(llamadas, [])


def _recorrido(check, proyecto, trabajador, indice):
    from servidor.agentes import ejecucion, investigacion_real as real, mercado
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.grafo import snapshot

    titular = check.owner
    pid = proyecto.pk
    check.assertEqual(set(snapshot(pid).nodes), {"P1"})
    rows = timeline(pid)
    fases = ("round.initial", "planning.receipt", "round.reveal", "round.comment",
             "tree.decision", "planning.action", "real.human_help")
    check.assertFalse(rows.filter(kind__in=fases).exists())

    def avanzar(*estados):
        for estado in estados:
            resultado = trabajador.paso()
            check.assertEqual(set(resultado), {"state", "reason"})
            check.assertEqual(resultado["state"], estado, (estado, resultado, trabajador.estados))
            if estado == "waiting":
                check.assertEqual(resultado["reason"], "Consulta el detalle en el portal")

    def comprobar_ronda(evento, decision):
        rama = rows.filter(event_id=evento)
        originales = list(rama.filter(kind="round.initial"))
        check.assertEqual(len(originales), 2)
        check.assertNotEqual(originales[0].actor_id, originales[1].actor_id)
        check.assertCountEqual(rama.filter(kind="planning.receipt").values_list("actor_id", "data__sequence"),
                               [(r.actor_id, r.sequence) for r in originales])
        apertura = rama.get(kind="round.reveal")
        critica = rama.get(kind="round.comment")
        acuerdo = rama.get(kind="tree.decision")
        check.assertLess(originales[1].sequence, apertura.sequence)
        check.assertLess(apertura.sequence, critica.sequence)
        check.assertLess(critica.sequence, acuerdo.sequence)
        check.assertEqual((critica.actor_id, critica.data["target"]),
                          (originales[1].actor_id, originales[0].sequence))
        check.assertEqual(acuerdo.data["decision"], decision)
        check.assertEqual(list(rama.filter(kind="planning.action").values_list("data__phase", flat=True)),
                          ["criticar", "decidir"])
        return acuerdo

    ronda = ("proposed", "proposed", "revealed", "discussed")
    avanzar(*ronda, "split")
    division = comprobar_ronda(proyecto.root_id, "split")
    hijas = [h["event_id"] for h in division.data["children"]]
    check.assertEqual(len(hijas), 2)
    check.assertEqual(len(set(hijas)), 2)
    ayuda, hoja = hijas[indice], hijas[1 - indice]
    # El titular ya autorizó las dos hijas en la intención de P1.
    check.assertFalse(rows.filter(event_id__in=hijas, kind__in=fases).exists())
    with real._bloquear(pid) as actual:
        graph = snapshot(pid)
        permisos = {evento: ejecucion.alcance_real(actual, graph, evento, user=titular) for evento in hijas}
        for evento, permiso in permisos.items():
            check.assertIsNotNone(permiso)
            check.assertEqual(permiso["event_id"], evento)
            check.assertEqual(permiso["origin"],
                              dict(kind="division", depth=1, parent_event_id=proyecto.root_id))
    if indice == 1:
        avanzar(*ronda, "atomic")
    avanzar("waiting")
    solicitud = rows.get(kind="real.human_help")
    check.assertEqual((solicitud.event_id, solicitud.data["phase"]), (ayuda, "proponer"))
    for campo in ("execution_id", "permission_sequence"):
        check.assertEqual(solicitud.data[campo], permisos[ayuda][campo])
    if indice == 0:
        avanzar(*ronda, "atomic")
    check.assertEqual(rows.get(kind="real.human_help").sequence, solicitud.sequence)
    atomica = comprobar_ronda(hoja, "atomic")
    check.assertEqual(solicitud.sequence < atomica.sequence, indice == 0)
    check.assertFalse(rows.filter(event_id=ayuda, kind__in=fases).exclude(kind="real.human_help").exists())
    check.assertFalse(rows.filter(kind="market.publish", data__role="check").exists())
    corte = snapshot(pid).cut
    avanzar("published")
    oferta = rows.get(kind="market.publish", data__role="check")
    check.assertEqual((oferta.event_id, oferta.sequence, oferta.data["leaf_cut"], oferta.data["visible_from"]),
                      (hoja, corte + 1, corte, corte + 1))
    check.assertEqual(oferta.data["target_version"], permisos[hoja]["target_version"])
    for campo in ("estimated_minutes", "estimated_tokens"):
        check.assertEqual(oferta.data[campo], permisos[hoja]["limits"][campo])
    check.assertEqual(snapshot(pid).cut, oferta.sequence)
    # Repetir el lote con el corte de origen, como si se hubiera perdido
    # la respuesta. El nuevo intérprete usará el corte ya avanzado.
    trabajo = mercado.LeafWork(oferta.data["skill"], oferta.data["estimated_minutes"],
                               oferta.data["estimated_tokens"], oferta.data["priority"])
    repetidas = mercado.publish_real_tasks(pid, user=titular, cut=corte, work={hoja: trabajo},
                                           reuse_published=True)
    check.assertEqual([row.sequence for row in repetidas.values()], [oferta.sequence])
    check.assertEqual(snapshot(pid).cut, oferta.sequence)
    avanzar("waiting")
    check.assertEqual(snapshot(pid).cut, oferta.sequence)
    check.assertEqual(rows.get(kind="market.publish", data__role="check").sequence, oferta.sequence)
    check.assertEqual(rows.get(kind="real.human_help").sequence, solicitud.sequence)
    return oferta.sequence, ayuda, hoja


def escenario(orden, base=":memory:", *, anterior=False, comprobar_reuso=False, dividir_lote=False,
              ocultar_hoja=False):
    from contextlib import contextmanager
    from time import time
    from types import SimpleNamespace as Datos
    from unittest.mock import patch

    import django
    from django.conf import settings

    settings.configure(
        DATABASES={"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": base}},
        INSTALLED_APPS=["django.contrib.contenttypes", "django.contrib.auth", "servidor.telemetria",
                        "servidor.administracion", "servidor.investigacion", "servidor.agentes"],
        USE_TZ=True,
    )
    django.setup()
    from django.core.exceptions import PermissionDenied
    from django.db import connection, models, transaction
    from servidor import administracion
    from servidor.administracion import proyectos
    from servidor.agentes import ejecucion, investigacion_real as real, mercado, planificacion, turno_fundador
    from servidor.investigacion import acciones

    class Asiento(models.Model):
        sequence = models.AutoField(primary_key=True)
        event_id = models.CharField(max_length=64)
        actor_id = models.CharField(max_length=64)
        kind = models.CharField(max_length=64)
        data = models.JSONField()

        class Meta:
            app_label = "ramas_ficticias"

    reinicio = orden is None
    if not reinicio:
        with connection.schema_editor() as editor:
            editor.create_model(Asiento)

    check = unittest.TestCase()
    pid, owner = "proyecto-ficticio", "titular-ficticio"
    user = Datos(is_active=True, refresh_from_db=lambda: None, get_session_auth_hash=lambda: "ficticio")
    project = Datos(pk=pid, root_id="evento-P1", root=Datos(author_id=owner, project_id=pid),
                    settings_snapshot=dict(template="ficticia", autonomy=dict(mode="prueba"),
                                           tree=dict(initial_depth=1), deliberation=dict(participation_threshold=2)))
    pair = (("atlas-ficticio", "deepseek-v4-flash"), ("nara-ficticia", "qwen4-max"))

    def timeline(project_id, *, event_id=None, until=None):
        check.assertEqual(project_id, pid)
        rows = Asiento.objects.order_by("sequence")
        if event_id is not None:
            rows = rows.filter(event_id=event_id)
        if until is not None:
            rows = rows.filter(sequence__lte=until)
        return rows

    def snapshot(project_id, *, until=None):
        rows = timeline(project_id, until=until)
        nodes, children = {}, {}
        for row in rows.filter(kind__in=("round.start", "tree.decision")):
            if row.kind == "round.start":
                node = row.data["node"]
                nodes[node["question_id"]] = node
            else:
                q = row.data["question_id"]
                nodes[q]["decision"] = row.data["decision"]
                children[q] = [child["question_id"] for child in row.data["children"]]
        return Datos(project_id=pid, cut=rows.last().sequence, root="P1",
                     nodes=nodes, children=children, changes=[])

    def add(event, kind, data, actor=owner):
        return Asiento.objects.create(event_id=event, kind=kind, data=data, actor_id=actor)

    def append(project, event_id, *, kind, data, actor_id, **kwargs):
        return add(event_id, kind, data, actor_id)

    def rama(q, division=None):
        event = "evento-" + q
        decision = "split" if q == "P1" else None if q == "P2" else "atomic"
        node = dict(question_id=q, event_id=event, version=1, decision=None,
                    text="¿Qué color tiene la ficha?", closure_criteria=["Anotar el color"])
        inicio = dict(node=node, criteria="Anotar el color", background="Juego ficticio")
        if division:
            inicio["visible_from"] = division
        opening = add(event, "round.start", inicio)
        permit = add(event, "real.permit", {})
        origin = (dict(kind="division", depth=1, parent_event_id=project.root_id) if division
                  else dict(kind="owner", depth=0))
        limits = dict(estimated_minutes=10, estimated_tokens=9000, margin=100)
        scope = dict(project_id=pid, event_id=event, question_id=q, target_version="V1",
                     execution_id="ejecucion-" + q, permission_sequence=permit.sequence,
                     mode="real", allow_children=True, origin=origin, expires_at=int(time()) + 600,
                     settings_sha256=ejecucion._digest(project.settings_snapshot), limits=limits,
                     identities={"Atlas": pair[0][0], "Nara": pair[1][0]},
                     models={"Atlas": pair[0][1], "Nara": pair[1][1]})
        if q == "P4":
            # El mismo permiso también admite límites en el nivel superior.
            permit.data = {k: v for k, v in scope.items() if k != "limits"} | limits
        else:
            permit.data = scope
        permit.save(update_fields=["data"])
        add(event, "market.publish", dict(task_id="ronda-" + q, task_version="t1", role="round_proposal",
                                          question_id=q, event_id=event, target_version="V1",
                                          planning_start=opening.sequence, estimated_minutes=10,
                                          estimated_tokens=9000))
        if not decision:
            return
        children = [dict(question_id=c, event_id="evento-" + c) for c in orden] if not division else []
        row = add(event, "tree.decision", dict(question_id=q, decision=decision, children=children), pair[0][0])
        turn = real._turno(scope, pair[0], "decidir", row.sequence)
        result = dict(sequence=row.sequence, kind=row.kind, decision=decision, request_id=turn["request_id"])
        add(event, "planning.action", dict(turn, result=result, reservation_id="reserva-" + q), pair[0][0])
        return row.sequence

    if not reinicio:
        split = rama("P1")
        for question in orden:
            rama(question, split)
    graph = snapshot(pid)
    nodes, orden = graph.nodes, graph.children["P1"]
    grants = {row.event_id: row.data for row in timeline(pid).filter(kind="real.permit")}
    ready = {q: dict(ready=True) for q in nodes}
    historico = {}

    def disponibilidad(project_id, *, graph, until=None):
        check.assertEqual(project_id, pid)
        if until is not None:
            check.assertEqual(until, graph.cut)
        return historico.get(graph.cut, ready)

    @contextmanager
    def bloquear(project_id):
        check.assertEqual(project_id, pid)
        with transaction.atomic():
            yield project

    @contextmanager
    def lote(proyecto, eventos):
        check.assertIs(proyecto, project)
        check.assertTrue(connection.in_atomic_block)
        check.assertTrue(eventos, "Recuperar ofertas no debe abrir otro lote")
        escritos = []

        def escribir(proyecto, event, *, kind, data, actor_id, reason):
            escritos.append(event)
            return add(event, kind, data, actor_id)

        yield escribir
        check.assertCountEqual(escritos, eventos)

    # Dobles de las fronteras de esta unidad. Se recorren alcance_real, los
    # acuses, la estimación, la validación del lote y la publicación de mercado.
    activation = Datos(permiso=lambda p, e, *, user: grants.get(e))
    for module, name, value in (
        (administracion, "activacion_real", activation),
        (acciones, "timeline", timeline),
        (acciones, "append", append),
        (turno_fundador, "perfiles_reales", lambda *a, **kw: pair),
        (real, "_bloquear", bloquear), (real, "project_state", lambda *a, **kw: "active"),
        (mercado, "require_active", lambda p: check.assertEqual(p, pid)),
        (proyectos, "require_owner", lambda u, p: check.assertIs(u, user)),
        (mercado, "append_batch", lote),
        (mercado, "open_leaves", lambda graph: {q: graph.nodes[q] for q in graph.children["P1"]}),
    ):
        patch.object(module, name, value, create=True).start()
    for module in (real, ejecucion, proyectos):
        patch.object(module, "require_administrator", lambda u: owner).start()
    for module in (real, ejecucion, mercado, planificacion):
        patch.object(module, "timeline", timeline).start()
        patch.object(module, "snapshot", snapshot).start()
    for module in (real, mercado):
        patch.object(module, "availability", disponibilidad).start()

    def paso():
        return real.paso(pid, user=user, transporte=None)

    eventos = {nodes[q]["event_id"] for q in orden if q != "P2"}
    work = {event: mercado.LeafWork("verificación", 10, 9000) for event in eventos}
    if reinicio:
        if anterior:
            _recuperar_anterior(pid, user, graph.cut - len(eventos), work)
        _comprobar_reanudacion(pid, user, graph.cut, "evento-P2", eventos, paso)
        return

    with bloquear(pid):
        step = real._elegir(project, graph, user)
        check.assertIsInstance(step, real._Paso)
        check.assertEqual((step.turn["event_id"], step.turn["phase"]), ("evento-P2", "proponer"))
        ayuda = dict(human_help={"question": "¿Qué cara de la ficha debe observarse?"})
        check.assertEqual(real._guardar(project, step, "reserva-P2", None, ayuda)["state"], "waiting")
    cut = snapshot(pid).cut
    espera = real._elegir(project, snapshot(pid), user)
    check.assertEqual(espera["state"], "waiting")
    check.assertIn("ayuda", espera["reason"])
    check.assertEqual(snapshot(pid).cut, cut)

    if dividir_lote:
        check.assertEqual(paso(), dict(state="published", reason=""))
        _rechazar_lote_dividido(pid, user, cut, paso, work)
        return

    if ocultar_hoja:
        check.assertEqual(paso(), dict(state="published", reason=""))
        actual = snapshot(pid)
        check.assertEqual(actual.cut, cut + 1)
        contexto = dict(state="active", branches=ready, real_limits={"evento-P3": grants["evento-P3"]["limits"]})
        check.assertEqual(mercado.estimates_required(actual, user=user, context=contexto), [])
        rows = timeline(pid)
        oferta = rows.get(kind="market.publish", data__role="check")
        check.assertEqual(oferta.data["leaf_cut"], cut)
        original = oferta.data
        # Sin otra alta ni reservas, solo las marcas restantes permiten
        # distinguir esta hoja de una comprobación interna ordinaria.
        for quitar in ((), ("leaf_batch_sha256",), ("visible_from",)):
            oferta.data = dict(original, task_id="comprobacion-interna")
            del oferta.data["leaf_cut"]
            for campo in quitar:
                del oferta.data[campo]
            oferta.save(update_fields=["data"])
            antes = _historial(rows)
            with check.assertRaises(ValueError, msg=quitar):
                mercado.estimates_required(actual, user=user, context=contexto)
            with check.assertRaises(ValueError, msg=quitar):
                mercado.publish_real_tasks(pid, user=user, cut=actual.cut, work=work, reuse_published=True)
            check.assertEqual(paso()["state"], "blocked", quitar)
            check.assertEqual(_historial(rows), antes, quitar)
        return

    if comprobar_reuso:
        # P4 recibe sus insumos tras publicarse P3. Su lugar al principio
        # del recorrido obliga a validar P3 antes de intentar escribir P4.
        if "P4" in nodes:
            historico[cut] = ready | {"P4": dict(ready=False)}
        check.assertEqual(paso(), dict(state="published", reason=""))
        check.assertEqual(snapshot(pid).cut, cut + 1)
        pendiente = {eid: item for eid, item in work.items() if eid != "evento-P3"}
        _rechazar_reuso(pid, user, paso, pendiente)
        if pendiente:
            check.assertEqual(paso(), dict(state="published", reason=""))
        check.assertEqual(paso(), espera)
        check.assertEqual(snapshot(pid).cut, cut + len(eventos))
        check.assertCountEqual(timeline(pid).filter(kind="market.publish", data__role="check")
                               .values_list("event_id", flat=True), eventos)
        return

    if anterior:
        # Construir directamente el formato histórico, independiente del
        # escritor actual. La espera de P2 no formaba parte de este lote.
        for q in ("P3", "P4"):
            evento = nodes[q]["event_id"]
            add(evento, "market.publish", dict(
                task_id=mercado._leaf_id(pid, q), task_version="t1", previous_version=None,
                question_id=q, event_id=evento, role="check", target_version="V1",
                skill="verificación", priority=1, slots=1, reason="Comprobar la pregunta atómica",
                estimated_minutes=10, estimated_tokens=9000, leaf_cut=cut, visible_from=cut + 2))
        _recuperar_anterior(pid, user, cut, work)
        check.assertEqual(paso(), espera)
        check.assertEqual(snapshot(pid).cut, cut + 2)
        return

    # Sin permiso para una hoja requerida tampoco se publica medio lote.
    permiso = grants.pop("evento-P3")
    check.assertEqual(paso(), espera)
    check.assertEqual(snapshot(pid).cut, cut)
    with check.assertRaises(PermissionDenied):
        mercado.publish_real_tasks(pid, user=user, cut=cut, work=work)
    grants["evento-P3"] = permiso
    with check.assertRaises(ValueError):
        mercado.publish_real_tasks(pid, user=user, cut=cut - 1, work=work)
    with check.assertRaises(ValueError):
        mercado.publish_real_tasks(pid, user=user, cut=cut, work={})
    ready["P3"]["ready"] = False
    with check.assertRaises(ValueError):
        mercado.publish_real_tasks(pid, user=user, cut=cut, work=work)
    if "P4" not in nodes:
        check.assertEqual(paso(), espera)
    ready["P3"]["ready"] = True
    check.assertEqual(snapshot(pid).cut, cut)

    def rechazar_fuera_de_alcance(corte, estimaciones):
        # Conservar el permiso individual de P3 al cerrar la división en P1.
        # Ninguno de estos cambios debe permitir publicar parte del lote.
        raiz = grants[project.root_id]
        for minutos, tokens in ((11, 9000), (10, 9001)):
            exceso = {"evento-P3": mercado.LeafWork("verificación", minutos, tokens)}
            with check.assertRaises(PermissionDenied):
                mercado.publish_real_tasks(pid, user=user, cut=corte, work=estimaciones | exceso,
                                           reuse_published=True)
            check.assertEqual(snapshot(pid).cut, corte)
        for grant, cambio in (
            (raiz, dict(allow_children=False)),
            (raiz, dict(active=False)),
            (permiso, dict(inference_authorized=False)),
            (permiso, dict(settings_sha256="configuración-ajena")),
            (permiso, dict(estimated_tokens=permiso["limits"]["estimated_tokens"] + 1)),
            (permiso, dict(origin=dict(kind="division", depth=1, parent_event_id="otra-división"))),
        ):
            with patch.dict(grant, cambio):
                with check.assertRaises(PermissionDenied):
                    mercado.publish_real_tasks(pid, user=user, cut=corte, work=estimaciones, reuse_published=True)
                check.assertEqual(snapshot(pid).cut, corte)
        # Una referencia reutilizada no incorpora la hoja al recorrido.
        # El permiso individual y la decisión de P3 siguen siendo válidos.
        with transaction.atomic():
            division = timeline(pid, event_id=project.root_id).get(kind="tree.decision")
            hija = next(h for h in division.data["children"] if h["question_id"] == "P3")
            hija["reused"] = True
            division.save(update_fields=["data"])
            actual = snapshot(pid)
            check.assertIsNotNone(ejecucion.alcance_real(project, actual, "evento-P3", user=user))
            with check.assertRaises(PermissionDenied):
                mercado.publish_real_tasks(pid, user=user, cut=corte, work=estimaciones, reuse_published=True)
            check.assertEqual(snapshot(pid).cut, corte)
            transaction.set_rollback(True)

    rechazar_fuera_de_alcance(cut, work)
    # El permiso de la raíz vence al completar el lote. Las hojas aún tienen
    # permiso propio, pero la transacción debe revertir todas las ofertas.
    vence = grants["evento-P3"]["expires_at"] - 60
    with (patch.dict(grants[project.root_id], expires_at=vence),
          patch.object(mercado, "time", return_value=vence),
          check.assertRaises(PermissionDenied)):
        mercado.publish_real_tasks(pid, user=user, cut=cut, work=work)
    check.assertEqual(snapshot(pid).cut, cut)
    if "P4" in nodes:
        # Con una segunda hoja sin insumos, solo P3 entra en el primer
        # lote. Recuperar P4 requiere el corte nuevo y conserva la oferta
        # de P3. El historial se restaura antes de probar el lote conjunto.
        with bloquear(pid), patch.dict(historico):
            with patch.dict(ready["P4"], ready=False):
                check.assertEqual(real._elegir(project, snapshot(pid), user, actuar=True),
                                  dict(state="published", reason=""))
                check.assertEqual(real._elegir(project, snapshot(pid), user, actuar=True), espera)
            ofertas = timeline(pid).filter(kind="market.publish", data__role="check")
            primera = ofertas.get()
            check.assertEqual((primera.event_id, primera.sequence), ("evento-P3", cut + 1))
            with check.assertRaises(ValueError):
                mercado.publish_real_tasks(pid, user=user, cut=cut, work=work, reuse_published=True)
            check.assertEqual(snapshot(pid).cut, primera.sequence)
            historico[cut] = ready | {"P4": dict(ready=False)}
            check.assertEqual(real._elegir(project, snapshot(pid), user, actuar=True),
                              dict(state="published", reason=""))
            check.assertEqual(list(ofertas.values_list("event_id", "sequence", "data__leaf_cut")),
                              [("evento-P3", cut + 1, cut), ("evento-P4", cut + 2, cut + 1)])
            # El segundo barrido solo estima P4, pero también devuelve P3.
            # Repetir exactamente la petición debe exigir las dos hojas.
            antes = list(ofertas.values_list("sequence", "event_id", "data"))
            solo_p4 = {"evento-P4": work["evento-P4"]}
            repetidas = mercado.publish_real_tasks(pid, user=user, cut=primera.sequence,
                                                    work=solo_p4, reuse_published=True)
            check.assertEqual({q: row.sequence for q, row in repetidas.items()},
                              {"P3": cut + 1, "P4": cut + 2})
            with patch.dict(ready["P3"], ready=False), check.assertRaises(ValueError):
                mercado.publish_real_tasks(pid, user=user, cut=primera.sequence,
                                           work=solo_p4, reuse_published=True)
            check.assertEqual(snapshot(pid).cut, cut + 2)
            check.assertEqual(list(ofertas.values_list("sequence", "event_id", "data")), antes)
            check.assertEqual(real._elegir(project, snapshot(pid), user, actuar=True), espera)
            transaction.set_rollback(True)
    check.assertEqual(paso(), dict(state="published", reason=""))
    nuevas = timeline(pid).filter(sequence__gt=cut)
    check.assertCountEqual(nuevas.values_list("event_id", flat=True), eventos)
    for row in nuevas:
        check.assertEqual((row.kind, row.data["role"], row.data["target_version"]), ("market.publish", "check", "V1"))
        check.assertEqual((row.data["leaf_cut"], row.data["visible_from"]), (cut, cut + len(eventos)))
    # Reintento del mismo corte y nuevos pasos con el corte ya avanzado.
    recuperadas = mercado.publish_real_tasks(pid, user=user, cut=cut, work=work, reuse_published=True)
    check.assertCountEqual([row.sequence for row in recuperadas.values()],
                           nuevas.values_list("sequence", flat=True))
    if "P4" in nodes:
        with patch.dict(ready["P4"], ready=False), check.assertRaises(ValueError):
            mercado.publish_real_tasks(pid, user=user, cut=cut, work={"evento-P3": work["evento-P3"]},
                                       reuse_published=True)
    rechazar_fuera_de_alcance(cut + len(eventos), {})
    check.assertEqual(paso(), espera)
    check.assertEqual(paso(), espera)
    ready["P2"]["ready"] = False
    check.assertEqual(paso()["state"], "waiting")
    check.assertEqual(snapshot(pid).cut, cut + len(eventos))
    check.assertEqual(timeline(pid).filter(kind="real.human_help").count(), 1)

    # Aislar el rechazo para que el segundo proceso recupere el lote original.
    with transaction.atomic():
        ayuda = add("evento-P3", "real.human_help", dict(execution_id=permiso["execution_id"],
                                                        permission_sequence=permiso["permission_sequence"],
                                                        phase="decidir"), pair[0][0])
        with check.assertRaises(PermissionDenied):
            mercado.publish_real_tasks(pid, user=user, cut=ayuda.sequence, work={}, reuse_published=True)
        check.assertEqual(snapshot(pid).cut, ayuda.sequence)
        transaction.set_rollback(True)


def _rechazar_lote_dividido(pid, user, corte, paso, trabajo):
    """Conservar las dos huellas y hacer que cada alta parezca un lote completo."""
    from django.db import transaction
    from servidor.agentes import mercado

    check = unittest.TestCase()
    rows = mercado.timeline(pid)
    primera, segunda = rows.filter(sequence__gt=corte)
    hojas = {q: dict(event_id="evento-" + q, version=1) for q in ("P3", "P4")}
    huella = mercado._leaf_batch_digest(hojas)
    for fila in (primera, segunda):
        check.assertEqual(fila.data["leaf_batch_sha256"], huella)
        check.assertEqual((fila.data["leaf_cut"], fila.data["visible_from"]), (corte, corte + 2))
    with transaction.atomic():
        primera.data["visible_from"] = primera.sequence
        segunda.data["leaf_cut"] = primera.sequence
        primera.save(update_fields=["data"])
        segunda.save(update_fields=["data"])

    def historial():
        return list(rows.values_list("sequence", "event_id", "kind", "data"))

    antes = historial()
    # Ni la recuperación del segundo envío ni el corte final pueden dar
    # por cubierta en el primer corte la hoja que se publicó después.
    with check.assertRaises(ValueError):
        mercado.publish_real_tasks(pid, user=user, cut=primera.sequence,
                                   work={segunda.event_id: trabajo[segunda.event_id]}, reuse_published=True)
    with check.assertRaises(ValueError):
        mercado.publish_real_tasks(pid, user=user, cut=segunda.sequence, work={}, reuse_published=True)
    check.assertEqual(paso()["state"], "blocked")
    check.assertEqual(historial(), antes)


def _historial(rows):
    """La comparación de diccionarios por sí sola equipara True y 1."""
    import json

    return json.dumps(list(rows.values_list("sequence", "event_id", "actor_id", "kind", "data")),
                      sort_keys=True)


def _rechazar_reuso(pid, user, paso, pendiente):
    """Alterar solo la base ficticia. El paso debe entrar con autocommit."""
    from unittest.mock import patch
    from django.core.exceptions import PermissionDenied
    from servidor.agentes import mercado

    check = unittest.TestCase()
    rows = mercado.timeline(pid)
    oferta = rows.get(kind="market.publish", data__role="check")
    check.assertEqual(oferta.event_id, "evento-P3")
    corte = oferta.sequence
    original = oferta.data

    cambios = (dict(slots=True), dict(slots=1.0), dict(priority=True), dict(estimated_minutes=10.0),
               dict(estimated_tokens=False), dict(leaf_cut=True), dict(visible_from=float(corte)),
               dict(target_version="V2"), dict(task_version="t2"), dict(previous_version="t1"),
               dict(role="otra"), dict(event_id="evento-P2"), dict(estimated_tokens=9001),
               dict(question_id="P2", task_id=mercado._leaf_id(pid, "P2")),
               dict(leaf_batch_sha256=None), dict(leaf_batch_sha256="0" * 64))
    with patch.object(mercado, "append_batch", side_effect=AssertionError("Se abrió un lote con una oferta inválida")):
        for cambio in cambios:
            oferta.data = original | cambio
            oferta.save(update_fields=["data"])
            antes = _historial(rows)
            error = PermissionDenied if cambio == {"estimated_tokens": 9001} else ValueError
            # Incluso con una estimación completa para P3, su evento no
            # puede ocultarse bajo la pregunta y la clave de P2.
            trabajo = pendiente
            if "question_id" in cambio:
                trabajo = pendiente | {"evento-P3": mercado.LeafWork("verificación", 10, 9000)}
            with check.assertRaises(error, msg=cambio):
                mercado.publish_real_tasks(pid, user=user, cut=corte, work=trabajo, reuse_published=True)
            resultado = paso()
            check.assertEqual(resultado["state"], "blocked", (cambio, resultado))
            check.assertEqual(_historial(rows), antes, cambio)
    oferta.data = original
    oferta.save(update_fields=["data"])


def _recuperar_anterior(pid, user, corte, trabajo):
    from unittest.mock import patch
    from django.db import transaction
    from servidor.agentes import mercado

    check = unittest.TestCase()
    altas = mercado.timeline(pid).filter(sequence__gt=corte)
    anteriores = list(altas.values_list("sequence", "event_id", "data"))
    check.assertEqual(len(anteriores), 2)
    check.assertTrue(all("leaf_batch_sha256" not in data for _, _, data in anteriores))

    def repetir(work):
        return mercado.publish_real_tasks(pid, user=user, cut=corte, work=work, reuse_published=True)

    with patch.object(mercado, "append_batch", side_effect=AssertionError("Se intentó abrir otro lote")):
        recuperadas = repetir(trabajo)
        check.assertCountEqual([(r.sequence, r.event_id, r.data) for r in recuperadas.values()], anteriores)
        with check.assertRaises(ValueError):
            repetir(trabajo | {"evento-P3": mercado.LeafWork("verificación", 9, 9000)})
        hojas = {q: dict(event_id="evento-" + q, version=1) for q in ("P3", "P4")}
        for cambio in (dict(visible_from=corte + 1), dict(task_version="t2"), dict(slots=True),
                       dict(leaf_batch_sha256=None), dict(leaf_batch_sha256=mercado._leaf_batch_digest(hojas))):
            with transaction.atomic():
                fila = altas.get(event_id="evento-P3")
                fila.data.update(cambio)
                fila.save(update_fields=["data"])
                with check.assertRaises(ValueError):
                    repetir(trabajo)
                with check.assertRaises(ValueError):
                    mercado.publish_real_tasks(pid, user=user, cut=corte + len(anteriores),
                                               work={}, reuse_published=True)
                transaction.set_rollback(True)
    check.assertEqual(list(altas.values_list("sequence", "event_id", "data")), anteriores)
