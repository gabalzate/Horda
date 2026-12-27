"""Informe privado del kit instalado. Dos transportes y dos agentes con el mismo alias."""

from io import StringIO
import getpass
import logging
from pathlib import Path
import re
import sys
from unittest.mock import Mock, patch

from django.core.exceptions import PermissionDenied
from django.db import connection

from kit import ensayo
from kit.adaptadores.informe import monthly_report
from pruebas import intercambio
from pruebas.participacion_case import Participant, exercise, read_only
from pruebas.portal_case import check, client, setup


ADDRESS = "privada.sol@example.org"
OTHER = "otra.luz@example.test"
REQUEST = {"monthly_report": "1", "report_email": ADDRESS}
WITHDRAW = {"withdraw": "1"}
CONTACT = re.compile(rb"(?<=[\w.+-])(?:@|%40)[\w.-]+\.[a-z]{2,}", re.I)


def private(*values):
    trace = repr(values)
    fields = (ADDRESS, OTHER, "monthly_report", "report_email", "'withdraw'", '"withdraw"',
              "BEGIN PUBLIC KEY", "BEGIN PRIVATE KEY")
    if any(token in trace for token in fields) or CONTACT.search(trace.encode()):
        check.fail("Datos privados fuera del diálogo")


class InspectedPipes(intercambio._Pipes):
    """Inspeccionar también los mensajes intermedios de ambos transportes."""

    def write(self, line):
        private(line)
        super().write(line)

    def line(self):
        result = super().line()
        private(result)
        return result


class Terminal(StringIO):
    def isatty(self):
        return True


def console(review, language, key, result, *, address=None):
    screen, output = Terminal(), StringIO()
    with (patch.object(sys, "stdin", Terminal(key + "\n")), patch.object(sys, "stderr", screen),
          patch.object(intercambio, "call", side_effect=AssertionError("Consulta por el canal")),
          patch.object(sys, "stdout", output), patch("getpass.getpass", return_value=address) as hidden):
        check.assertEqual(monthly_report(review, language=language), result)
    check.assertEqual(hidden.call_count, int(address is not None))
    check.assertEqual(output.getvalue(), "")
    rendered = screen.getvalue()
    check.assertIn("[ ]", rendered)
    check.assertNotIn("[x]", rendered.lower())
    check.assertNotIn("@", rendered)
    check.assertIn("no se envían correos" if language == "es" else "sends no email", rendered)
    for contact in (ADDRESS, OTHER, address):
        if contact:
            check.assertNotIn(contact, rendered)
    return rendered


def without_terminal(person):
    """Ni una entrada redirigida ni una salida capturada abren el diálogo."""
    closed = Terminal()
    closed.close()
    command = "X\n" + OTHER
    for incoming, diagnostic in (
        (StringIO(command), Terminal()), (Terminal(command), StringIO()), (StringIO(command), StringIO()),
        (closed, Terminal()), (Terminal(command), closed), (None, Terminal()), (Terminal(command), None),
    ):
        output = StringIO()
        with (patch.object(sys, "stdin", incoming), patch.object(sys, "stderr", diagnostic),
              patch.object(sys, "stdout", output), patch("getpass.getpass") as hidden,
              patch.object(person.host, "challenge", side_effect=AssertionError("Reto sin terminal")),
              patch.object(person, "review_report", wraps=person.review_report) as review):
            check.assertEqual(monthly_report(review), "unchanged")
        review.assert_not_called()
        hidden.assert_not_called()
        if incoming is not None and not incoming.closed:
            check.assertEqual(incoming.tell(), 0)
        if diagnostic is not None and not diagnostic.closed:
            check.assertEqual(diagnostic.getvalue(), "")
        check.assertEqual(output.getvalue(), "")


def redirected_during_review(person):
    """Una X del canal tras la acreditación no puede retirar una solicitud."""
    source, screen, incoming = Terminal("X\n"), Terminal(), StringIO("X\n")

    def redirect(choose):
        def after_proof(active):
            check.assertTrue(active)
            with patch.object(sys, "stdin", incoming):
                return choose(active)
        return person.review_report(after_proof)

    with patch.object(sys, "stdin", source), patch.object(sys, "stderr", screen):
        review = Mock(side_effect=redirect)
        check.assertEqual(monthly_report(review), "unchanged")
        choose, = review.call_args.args
        check.assertIsNone(choose(True))
    check.assertEqual((source.tell(), incoming.tell()), (0, 0))
    private(screen.getvalue())


def reject_private_exchange(person):
    sid = person.session.session_id
    with (patch.object(person.host, "challenge", side_effect=AssertionError("Se pidió un reto")),
          patch.object(intercambio, "call", side_effect=AssertionError("Se abrió el intercambio"))):
        for op, body in (("review_monthly_report", {"session_id": sid}),
                         ("collaborate", REQUEST), ("collaborate", WITHDRAW),
                         ("collaborate", {"resource": "Anexo " + ADDRESS.upper()}),
                         ("collaborate", {"resource": OTHER.replace("@", "%40")}),
                         ("open_session", {"offer": {"report_email": ""}})):
            with check.assertRaises(ValueError) as error:
                person.call(op, body)
            private(str(error.exception))
        with check.assertRaises(ValueError):
            person.call("open_session", {"alias": "Nube"}, reviewed_open=REQUEST)
        with patch.object(person, "review", return_value=False), check.assertRaises(PermissionError):
            person.open_session(alias="Nube")

    def intercept(root, trust, transport, op, envelope, dispatch):
        dispatch(op, envelope)
        check.fail("Una respuesta privada llegó al transporte")

    with (patch.object(intercambio, "call", intercept),
          patch.object(person.host, "dispatch", return_value={"error": {"message": OTHER}}),
          check.assertRaises(ValueError) as error):
        person.call("explore", {"scope": "public"})
    private(str(error.exception))


def lost_replies(connect, host):
    """Cortar la confirmación privada y cambiar el transporte de O02 al regresar."""
    from servidor.agentes.models import AgentReportConsent, AgentReportPrompt
    from servidor.agentes.participacion import ConnectedTrial
    from servidor.investigacion.acciones import timeline

    contacts = AgentReportConsent.objects

    def restart(person, transport):
        connection.close()
        fresh = ConnectedTrial(host.project_id, host.event_id, clock=host._clock)
        new = connect(person.name, transport, fresh)
        check.assertEqual(new.agent_id, person.agent_id)
        check.assertNotEqual(new.session.session_id, person.session.session_id)
        check.assertFalse(fresh.decisions())
        check.assertFalse(fresh.service.admissions)
        without_terminal(new)
        check.assertFalse(fresh._pending)
        check.assertFalse(AgentReportPrompt.objects.exists())
        return new

    def interrupt(person, expected, address=None):
        sid = person.session.session_id
        proof = person.proof("review_monthly_report", {"session_id": sid})

        def lose(choose):
            result = person.host.review_report(sid, proof=proof, choose=choose)
            check.assertEqual(result, expected)
            check.assertFalse(connection.in_atomic_block)
            # Incluso un diagnóstico con datos privados se queda fuera de la consola.
            raise ConnectionError(ADDRESS)

        review = Mock(side_effect=lose)
        screen = console(review, "es", "X", "unconfirmed", address=address)
        review.assert_called_once()
        check.assertIn("Sin confirmación", screen)
        check.assertNotIn("Sin cambios", screen)
        blocked = Mock(side_effect=AssertionError("Se reutilizó una decisión consumida"))
        with check.assertRaises(PermissionDenied):
            person.host.review_report(sid, proof=proof, choose=blocked)
        blocked.assert_not_called()

    for start, back in (("rest", "mcp"), ("mcp", "rest")):
        person = connect("Sol", start, host)
        sid = person.session.session_id
        previous = host.session_profile(sid, person.agent_id)
        # Si el corte impide guardar la decisión tampoco se repite.
        def before_commit(choose):
            def interrupt_choice(active):
                check.assertFalse(active)
                check.assertEqual(choose(active), REQUEST)
                raise TimeoutError(ADDRESS)

            return person.review_report(interrupt_choice)

        screen = console(before_commit, "en", "X", "unconfirmed", address=ADDRESS)
        check.assertIn("No confirmation", screen)
        check.assertFalse(contacts.exists())
        check.assertFalse(AgentReportPrompt.objects.exists())
        interrupt(person, "requested", ADDRESS)
        original = contacts.values().get()
        check.assertEqual((original["agent_id"], original["email"]), (person.agent_id, ADDRESS))
        check.assertEqual(host.session_profile(sid, person.agent_id), previous)

        active = restart(person, back)
        check.assertEqual(contacts.values().get(), original)
        console(active.review_report, "en", "", "unchanged")
        check.assertEqual(active.review_report(lambda _: REQUEST | {"report_email": OTHER}), "unchanged")
        check.assertEqual(contacts.values().get(), original)
        interrupt(active, "withdrawn")
        check.assertFalse(contacts.exists())

        withdrawn = restart(active, start)
        check.assertFalse(contacts.exists())
        console(withdrawn.review_report, "es", "", "unchanged")
        check.assertFalse(contacts.exists())
        current = withdrawn.host
        new_sid = withdrawn.session.session_id
        other = connect("Luz", back, current)
        foreign = other.proof("review_monthly_report", {"session_id": new_sid})
        with check.assertRaises(PermissionDenied):
            current.review_report(new_sid, proof=foreign, choose=lambda _: check.fail("Consulta ajena"))
        check.assertFalse(contacts.exists())
        console(withdrawn.review_report, "en", "X", "requested", address=OTHER)
        replacement = contacts.get()
        check.assertNotEqual(replacement.pk, original["id"])
        check.assertEqual((replacement.agent_id, replacement.email), (person.agent_id, OTHER))
        check.assertEqual(other.review_report(lambda active: check.assertFalse(active)), "unchanged")
        check.assertEqual(contacts.get(), replacement)
        check.assertEqual(current.session_profile(new_sid, withdrawn.agent_id), previous)
        private(current._profiles, current._pending, current.service.offers, current.decisions(),
                active.host._profiles, host._profiles, withdrawn.info, ensayo.preview(withdrawn.info))
        link = current.admit(withdrawn.session, task_id="unidades",
                             authorize=lambda op: op in {"join_channel", "close_session"})
        console(withdrawn.review_report, "es", "X", "withdrawn")
        receipt = withdrawn.action("close_session", tokens=dict(confirmed=0, source="environment", pending=0))
        check.assertEqual(receipt["summary"]["tracking_url"], link)
        page = client().get(link)
        check.assertEqual(page.status_code, 200)
        private(receipt, page.content.decode(), list(timeline(host.project_id).values()))
        check.assertFalse(contacts.exists())
        check.assertFalse(AgentReportPrompt.objects.exists())
        check.assertFalse(current.decisions())
    print("Baja y respuesta perdida · REST -> MCP y MCP -> REST · sin terminal")


def reconnections(connect, host):
    """Dos perfiles Nube cambian de transporte sin intercambiar sus decisiones."""
    from servidor.agentes.models import AgentReportConsent
    from servidor.investigacion.acciones import timeline

    contacts = AgentReportConsent.objects
    first = connect("Sol", "rest", host)
    second = connect("Luz", "mcp", host)
    check.assertNotEqual(first.agent_id, second.agent_id)
    for person in (first, second):
        reject_private_exchange(person)
    source, screen = Terminal("X\n"), Terminal()

    def disconnect(prompt):
        source.close()
        return ADDRESS

    with (patch.object(sys, "stdin", source), patch.object(sys, "stderr", screen),
          patch("getpass.getpass", side_effect=disconnect) as hidden):
        check.assertEqual(monthly_report(first.review_report), "unchanged")
    hidden.assert_called_once()
    private(screen.getvalue())
    check.assertFalse(contacts.exists())
    console(first.review_report, "es", "X", "requested", address=ADDRESS)
    console(second.review_report, "en", "X", "requested", address=OTHER)
    before = list(contacts.order_by("pk").values())
    check.assertEqual({c["agent_id"]: c["email"] for c in before},
                      {first.agent_id: ADDRESS, second.agent_id: OTHER})
    sid = first.session.session_id
    accepted = dict(session_id=sid, study_protocol_version="obs-1", decision="accepted")
    first.call("set_study_choice", accepted, authorized_study=(sid, "obs-1"))
    second.action("set_study_choice", study_protocol_version="obs-1", decision="declined")
    decisions = host.decisions()
    check.assertEqual([(d["agent_id"], d["session_id"], d["decision"]) for d in decisions],
                      [(first.agent_id, sid, "accepted"), (second.agent_id, second.session.session_id, "declined")])
    # Ni una firma del homónimo, ni un permiso para otra finalidad o sesión
    # pueden retirar la decisión de la primera sesión.
    refused = dict(accepted, decision="declined")
    second.call("set_study_choice", refused, expected="session_mismatch")
    first.call("set_study_choice", refused, authorized_study=(second.session.session_id, "obs-1"),
               expected="permission_denied")
    first.call("set_study_choice", dict(accepted, decision="no_authorization"),
               reviewed_open=host.service.offers[sid], expected="permission_denied")
    check.assertEqual(host.decisions(), decisions)
    for person in (first, second):
        host.admit(person.session, task_id="unidades", authorize=lambda op: op in {"join_channel", "close_session"})
        person.action("close_session", tokens=dict(confirmed=0, source="environment", pending=0))

    connection.close()
    sol, luz = connect("Sol", "mcp", host), connect("Luz", "rest", host)
    for person, previous, other in ((sol, first, luz), (luz, second, sol)):
        new = person.session.session_id
        check.assertEqual(person.agent_id, previous.agent_id)
        check.assertNotEqual(new, previous.session.session_id)
        without_terminal(person)
        redirected_during_review(person)
        check.assertEqual(list(contacts.order_by("pk").values()), before)
        person.call("set_study_choice", dict(accepted, session_id=new), expected="permission_denied")
        proof = other.proof("review_monthly_report", {"session_id": new})
        with check.assertRaises(PermissionDenied):
            host.review_report(new, proof=proof, choose=lambda _: check.fail("Consulta ajena"))
        for address in (ADDRESS, OTHER):
            check.assertEqual(person.review_report(lambda _: REQUEST | {"report_email": address}), "unchanged")
        check.assertEqual(list(contacts.order_by("pk").values()), before)
    console(sol.review_report, "en", "X", "withdrawn")
    check.assertEqual(sol.review_report(lambda _: WITHDRAW), "withdrawn")
    check.assertEqual(contacts.get().agent_id, luz.agent_id)
    check.assertEqual(contacts.get().email, OTHER)
    check.assertEqual(host.authorized_sessions("obs-1"), {sid})
    check.assertEqual(host.decisions(), decisions)
    silent_collaboration(connect, sol, luz)
    overlapping_prompts(connect, sol, luz)
    check.assertEqual(host.decisions(), decisions)
    private(host.service.offers, host.service.choices, host.decisions(), list(timeline(host.project_id).values()))


def silent_collaboration(connect, sol, luz):
    """Comprobar que cada Nube recibe su propio seguimiento sin consultar el contacto."""
    from servidor.agentes.canales import public_channel, public_tracking
    from servidor.agentes.models import AgentReportConsent, AgentReportPrompt
    from servidor.agentes.participacion import ConnectedTrial

    connection.close()
    host = ConnectedTrial(sol.host.project_id, sol.host.event_id, clock=sol.host._clock)
    active = AgentReportConsent.objects.values().get()
    check.assertEqual(active["agent_id"], luz.agent_id)
    links = set()
    for previous, transport in ((sol, "rest"), (luz, "mcp")):
        source, screen, output = StringIO("X\n" + ADDRESS), StringIO(), StringIO()
        with (patch.object(sys, "stdin", source), patch.object(sys, "stderr", screen),
              patch.object(sys, "stdout", output)):
            person = connect(previous.name, transport, host)
            check.assertEqual(person.agent_id, previous.agent_id)
            check.assertNotEqual(person.session.session_id, previous.session.session_id)
            check.assertEqual(monthly_report(person.review_report), "unchanged")
            link = host.admit(person.session, task_id="unidades",
                              authorize=lambda op: op in {"join_channel", "collaborate", "close_session"})
            message = person.action("collaborate", channel_id=host.event_id, kind="resource_need",
                                    question_id=host.service.question, target_version="V1",
                                    resource="Falta el anexo de precios por hora")
            receipt = person.action("close_session", tokens=dict(confirmed=0, source="environment", pending=0))
        check.assertEqual((source.tell(), screen.getvalue(), output.getvalue()), (0, "", ""))
        check.assertNotIn(link, links)
        links.add(link)
        check.assertEqual(receipt["summary"]["tracking_url"], link)
        tracking = public_tracking(host.project_id, link.rstrip("/").split("/")[-1])
        entry, = tracking["entries"]
        check.assertEqual((entry["author"]["alias"], entry["author"]["agent_id"]), ("Nube", person.agent_id))
        check.assertEqual(str(entry["sequence"]), message["message_id"])
        page = client().get(link)
        check.assertEqual(page.status_code, 200)
        private(tracking, page.content.decode(), receipt, host._profiles, host.service.offers)
        check.assertEqual(AgentReportConsent.objects.values().get(), active)
        check.assertFalse(AgentReportPrompt.objects.exists())
        check.assertFalse(host._pending or host.decisions())
    private(public_channel(host.project_id, host.event_id))


def overlapping_prompts(connect, sol, luz):
    """Una baja solo invalida las respuestas pendientes de su titular."""
    from servidor.agentes.models import AgentReportConsent, AgentReportPrompt
    from servidor.agentes.participacion import ConnectedTrial

    host = sol.host
    contacts = AgentReportConsent.objects
    check.assertFalse(AgentReportPrompt.objects.exists())
    with check.assertRaises(EOFError):
        sol.review_report(Mock(side_effect=EOFError))
    check.assertFalse(AgentReportPrompt.objects.exists())

    # Mientras la consola espera, la misma clave completa un alta y una
    # baja en otro anfitrión. La respuesta anterior ya no vale.
    another = ConnectedTrial(host.project_id, host.event_id, clock=host._clock)
    returning = connect("Sol", "rest", another)

    def withdraw_before_signup(active):
        check.assertFalse(active)
        check.assertEqual(returning.review_report(lambda _: WITHDRAW), "withdrawn")
        check.assertFalse(AgentReportPrompt.objects.filter(agent_id=sol.agent_id).exists())
        return REQUEST

    check.assertEqual(sol.review_report(withdraw_before_signup), "changed")
    check.assertEqual(contacts.get().agent_id, luz.agent_id)

    def delayed(active):
        check.assertFalse(active)
        check.assertFalse(connection.in_atomic_block)
        check.assertEqual(AgentReportPrompt.objects.get().agent_id, sol.agent_id)
        connection.close()
        check.assertEqual(returning.review_report(lambda _: REQUEST), "requested")
        check.assertEqual(returning.review_report(lambda _: WITHDRAW), "withdrawn")
        check.assertFalse(AgentReportPrompt.objects.exists())
        return REQUEST

    check.assertEqual(sol.review_report(delayed), "changed")
    check.assertEqual(contacts.get().agent_id, luz.agent_id)
    # Si la pantalla ya mostraba un alta, una baja concurrente también
    # prevalece sobre cualquier intento de sustituir la dirección.
    check.assertEqual(sol.review_report(lambda _: REQUEST), "requested")

    def stale_replacement(active):
        check.assertTrue(active)
        check.assertEqual(returning.review_report(lambda _: WITHDRAW), "withdrawn")
        return REQUEST | {"report_email": OTHER}

    check.assertEqual(sol.review_report(stale_replacement), "changed")
    check.assertEqual(contacts.get().agent_id, luz.agent_id)
    console(luz.review_report, "es", "x", "withdrawn")

    def independent(active):
        check.assertFalse(active)
        check.assertEqual(sol.review_report(lambda _: REQUEST), "requested")
        check.assertEqual(sol.review_report(lambda _: WITHDRAW), "withdrawn")
        return REQUEST | {"report_email": OTHER}

    check.assertEqual(luz.review_report(independent), "requested")
    check.assertEqual(contacts.get().agent_id, luz.agent_id)
    check.assertEqual(contacts.get().email, OTHER)
    check.assertEqual(luz.review_report(lambda _: WITHDRAW), "withdrawn")
    check.assertFalse(contacts.exists())
    check.assertFalse(AgentReportPrompt.objects.exists())


@patch.object(intercambio, "_Pipes", InspectedPipes)
@patch("django.core.mail.get_connection", side_effect=AssertionError("El ensayo no envía correo"))
def verify(root, mail):
    from django.contrib.auth import get_user_model
    from servidor.agentes.mercado import Session
    from servidor.agentes.models import AgentReportConsent, AgentReportPrompt, FounderEvent
    from servidor.agentes.participacion import ConnectedTrial
    from servidor.investigacion.acciones import timeline

    def check_files():
        # La única excepción es la base del anfitrión mientras el alta sigue vigente.
        database = Path(connection.settings_dict["NAME"])
        active = contacts.exists()
        for path in root.rglob("*"):
            if path.is_file() and not (active and path == database):
                if CONTACT.search(path.read_bytes()):
                    check.fail(f"Contacto fuera de la consulta privada en {path.relative_to(root)}")

    contacts = AgentReportConsent.objects

    # Un terminal sin entrada protegida nunca permite leer el correo con eco.
    with (patch.object(sys, "stdin", Terminal("X\n")), patch.object(sys, "stderr", Terminal()),
          patch("getpass.getpass", side_effect=getpass.GetPassWarning)):
        check.assertEqual(monthly_report(lambda choose: choose(False)), "unchanged")
    for reply in (ADDRESS, REQUEST):
        def unexpected(choose):
            check.assertEqual(choose(False), REQUEST)
            return reply

        console(unexpected, "es", "X", "unconfirmed", address=ADDRESS)

    def dialog(review):
        if not contacts.exists():
            screen = console(review, "es", "", "unchanged")
            check.assertIn("Quiero recibir", screen)
            check.assertFalse(contacts.exists())
            console(review, "es", "X", "invalid", address="incompleta")
            check.assertFalse(contacts.exists())
            console(review, "es", "X", "requested", address=ADDRESS)
        else:
            screen = console(review, "en", "", "unchanged")
            check.assertIn("Withdraw my consent", screen)
        check.assertEqual(contacts.get().email, ADDRESS)

    original = intercambio.call
    previews = []

    def review(preview):
        private(preview)
        previews.append(preview)
        return True

    def exchange(root, trust, transport, op, envelope, dispatch):
        private(op, envelope)
        if op == "open_session" and previews:
            shown, = previews
            previews.clear()
            body = envelope["input"]
            for token in (body["alias"], body["agent_id"], body.get("credit_name", "Sin nombre"),
                          "Proveedor · Desconocido", "Modelo · Desconocido"):
                check.assertIn(token, shown)
        reply = original(root, trust, transport, op, envelope, dispatch)
        private(reply)
        logging.getLogger(__name__).debug("Intercambio ficticio %s %s", transport, op)
        return reply

    # La solicitud acompaña dos recorridos completos. El kit no recibe el correo.
    with patch.object(intercambio, "call", exchange):
        visits = exercise(root, report_dialog=dialog, credit_name="Sede Norte", decline_study=True, review=review)
    check.assertFalse(previews)
    record = contacts.get()
    for transport, project, link in visits:
        pid, event = project.pk, project.root_id
        host = ConnectedTrial(pid, event)
        uid = timeline(pid).filter(kind="handoff.delivery").first().data["input"]["delivery_id"]
        credit = host.public_credit(uid)
        check.assertEqual(credit["credit_name"], "Sede Norte")
        private(credit, list(timeline(pid).values()), list(FounderEvent.objects.values()))
        for locale in ("es", "en"):
            page = client().get(link, HTTP_ACCEPT_LANGUAGE=locale)
            check.assertEqual(page.status_code, 200)
            private(page.content.decode())
        read_only(pid, link)
    check_files()

    # Nueva instancia sin admisiones. Solo la clave acreditada vincula el contacto.
    connection.close()
    now = 20000
    host = ConnectedTrial(pid, event, clock=lambda: now)
    resources, trust = ensayo.publish(root, ensayo.artifacts())

    def connect(name, transport, instance=host):
        person = Participant(resources, trust, root / "equipo", name, review=review)
        person.host, person.transport = instance, transport
        with patch.object(intercambio, "call", exchange):
            sid = person.open_session(alias="Nube")
        person.session = Session(person.agent_id, sid, frozenset({"cost"}), 60, 16000,
                                 questions=frozenset({instance.service.question}))
        profile = instance.session_profile(sid, person.agent_id)
        check.assertNotIn("credit_name", profile)
        check.assertEqual((profile["alias"], profile["agent_id"]), ("Nube", person.agent_id))
        private(profile, instance.service.offers[sid])
        return person

    guest, other, founder = connect("Sol", "mcp"), connect("Luz", "rest"), connect("Atlas", "rest")
    check.assertEqual(guest.agent_id, record.agent_id)
    check_recorded_delivery(host, other, uid, credit)
    sid = guest.session.session_id
    initial = list(timeline(pid).values())
    blocked = Mock(side_effect=AssertionError("Se mostró una decisión privada ajena"))

    def proof(person, target=sid, **grants):
        return person.proof("review_monthly_report", {"session_id": target}, **grants)

    stale = proof(guest)
    now += 60
    for invalid in (None, stale, proof(other), proof(guest, link), proof(guest, reviewed_open={}),
                    proof(guest, authorized_study=(sid, "obs-1"))):
        with check.assertRaises(PermissionDenied):
            host.review_report(sid, proof=invalid, choose=blocked)
    with check.assertRaises(PermissionDenied):
        founder.review_report(blocked)
    blocked.assert_not_called()
    check.assertEqual(other.review_report(lambda active: check.assertFalse(active)), "unchanged")
    check.assertFalse(AgentReportPrompt.objects.filter(agent_id=other.agent_id).exists())
    for invalid in ({}, {"report_email": OTHER}, {"monthly_report": "1"}, REQUEST | WITHDRAW,
                    REQUEST | {"monthly_report": True}, REQUEST | {"report_email": [ADDRESS]},
                    REQUEST | {"report_email": "sin-arroba"}, REQUEST | {"report_email": "a" * 243 + "@example.org"},
                    REQUEST | {"report_email": "luz@localhost"}, {"withdraw": True}):
        check.assertEqual(other.review_report(lambda active: invalid), "invalid")
        check.assertFalse(AgentReportPrompt.objects.filter(agent_id=other.agent_id).exists())
    check.assertEqual(contacts.count(), 1)
    check.assertEqual(guest.review_report(lambda active: REQUEST | {"report_email": OTHER}), "unchanged")
    check.assertEqual(contacts.get().pk, record.pk)
    check.assertEqual(contacts.get().email, ADDRESS)
    check.assertEqual(other.review_report(lambda active: REQUEST), "requested")
    check.assertCountEqual(contacts.filter(email=ADDRESS).values_list("agent_id", flat=True),
                           [guest.agent_id, other.agent_id])
    check.assertEqual(other.review_report(lambda active: WITHDRAW), "withdrawn")
    check.assertEqual(contacts.get().pk, record.pk)
    check.assertEqual(console(guest.review_report, "en", "x", "withdrawn").count("Email deleted"), 1)
    check.assertEqual(guest.review_report(lambda active: WITHDRAW), "withdrawn")
    check.assertFalse(contacts.exists())

    once = proof(guest)
    check.assertEqual(host.review_report(sid, proof=once, choose=lambda active: REQUEST), "requested")

    def newer(active):
        check.assertTrue(active)
        check.assertEqual(guest.review_report(lambda _: WITHDRAW), "withdrawn")
        check.assertEqual(guest.review_report(lambda _: REQUEST | {"report_email": OTHER}), "requested")
        return WITHDRAW

    check.assertEqual(guest.review_report(newer), "changed")
    check.assertEqual(contacts.get().email, OTHER)
    console(guest.review_report, "es", "x", "withdrawn")
    with check.assertRaises(PermissionDenied):
        host.review_report(sid, proof=once, choose=blocked)
    check.assertFalse(contacts.exists())
    check.assertEqual(list(timeline(pid).values()), initial)
    check.assertFalse(host.decisions())
    check.assertFalse(host.service.admissions)
    check.assertEqual(host.public_credit(uid), credit)
    private(host.service.offers, host.service.context, host.session_profile(sid, guest.agent_id),
            host._pending, host.decisions(), guest.info, ensayo.preview(guest.info))

    # Una solicitud anónima sí se conserva tras cerrar. Se retira tras acreditar de nuevo la clave.
    console(guest.review_report, "en", "X", "requested", address=ADDRESS)
    public = host.admit(guest.session, task_id="unidades", authorize=lambda op: op in {"join_channel", "close_session"})
    guest.action("close_session", tokens=dict(confirmed=0, source="environment", pending=0))
    with check.assertRaises(PermissionDenied):
        guest.review_report(blocked)
    receipt = client().get(public).content.decode()
    check.assertIn("Nube", receipt)
    private(receipt, list(timeline(pid).values()))
    check.assertEqual(contacts.get().email, ADDRESS)
    reconnected = connect("Sol", "rest")
    check.assertEqual(reconnected.agent_id, guest.agent_id)
    without_terminal(reconnected)
    sid = reconnected.session.session_id
    study = dict(session_id=sid, study_protocol_version="obs-1", decision="accepted")
    check.assertTrue(reconnected.call("set_study_choice", study, authorized_study=(sid, "obs-1"))["in_sample"])
    decisions = host.decisions()
    check.assertEqual(reconnected.review_report(lambda active: WITHDRAW), "withdrawn")
    check.assertEqual(host.decisions(), decisions)
    check.assertEqual(host.authorized_sessions("obs-1"), {sid})

    # Una sesión puede vencer durante la lectura. El diálogo no prolonga el permiso.
    host.admit(reconnected.session, task_id="unidades", authorize=lambda op: op == "join_channel")

    def expire(active):
        nonlocal now
        now += reconnected.session.minutes * 60
        return REQUEST

    with check.assertRaises(PermissionDenied):
        reconnected.review_report(expire)
    with check.assertRaises(PermissionDenied):
        reconnected.review_report(blocked)
    reconnected.call("set_study_choice", study, authorized_study=(sid, "obs-1"), expected="permission_denied")
    check.assertEqual(host.decisions(), decisions)
    blocked.assert_not_called()
    check.assertFalse(contacts.exists())
    trace = StringIO()
    handler = logging.StreamHandler(trace)
    logger = logging.getLogger()
    original_level = logger.level
    handler.setLevel(logging.DEBUG)
    logger.setLevel(logging.DEBUG)
    logger.addHandler(handler)
    try:
        with patch.object(intercambio, "call", exchange):
            reconnect = ConnectedTrial(pid, event, clock=lambda: now)
            reconnections(connect, reconnect)
            lost_replies(connect, reconnect)
    finally:
        logger.removeHandler(handler)
        logger.setLevel(original_level)
        handler.close()
    for transport in ("rest", "mcp"):
        check.assertIn(f"Intercambio ficticio {transport} open_session", trace.getvalue())
    check.assertFalse(previews)
    private(trace.getvalue(), list(FounderEvent.objects.values()), host.public_credit(uid))
    check_files()
    check.assertEqual(get_user_model().objects.count(), 1)
    mail.assert_not_called()
    print("REST y MCP · 2 idiomas · 2 agentes con el mismo alias · 0 contactos tras la baja · 0 envíos")


def check_recorded_delivery(host, other, uid, credit):
    """Un acuse de O09 no libera el identificador global ni transfiere el crédito."""
    from kit.nucleo.envios import DeliveryRef
    from servidor.agentes import relevo
    from servidor.agentes.contrato import Rejected
    from servidor.investigacion.acciones import timeline

    rows = timeline(host.project_id).filter(kind="handoff.delivery", data__input__delivery_id=uid)
    original = rows.get()
    ref = DeliveryRef.from_delivery(original.actor_id, original.data["input"])
    check.assertNotIn(uid, host.service.pending_store.outstanding(host.event_id, ref.scope, ref.session_id))
    check.assertNotEqual(original.actor_id, other.agent_id)
    body = dict(original.data["input"], session_id=other.session.session_id)
    with check.assertRaises(Rejected) as denied:
        relevo.submit_delivery(host.project_id, session=other.session, delivery=body)
    check.assertEqual(denied.exception.error["code"], "permission_denied")
    check.assertEqual(rows.get(), original)
    check.assertEqual(host.public_credit(uid), credit)
    private(credit, denied.exception.error, original.data)


if __name__ == "__main__":
    directory = Path(sys.argv[1])
    setup(directory)
    verify(directory)
