"""Preparar estados independientes. Lo único que recibe el adaptador es la petición."""

from copy import deepcopy
from io import StringIO
import json
import secrets
from unittest import TestCase

from pruebas.protocol_examples import _read, _request, examples
from pruebas.test_transportes import INIT, OPS, rpc
from servidor.agentes.ensayo import trial
from servidor.agentes.contrato import TrialService, VERSIONS
from servidor.agentes.transportes import create_rest_urls, serve_mcp

check = TestCase()


def clarification_examples():
    """Los identificadores del ejemplo se sustituyen al abrir la sesión de P31."""
    document = _read("aclaraciones.json")
    cases = document["cases"]
    check.assertEqual({k: document[k] for k in VERSIONS}, VERSIONS)
    valid, invalid = cases["O07-clarification"], cases["O07-supplied-author"]
    check.assertEqual((valid["op"], invalid["op"]), ("collaborate", "collaborate"))
    check.assertEqual(_request(cases, "O07-supplied-author"), valid["input"] | {"agent_id": "agt_ariel"})
    check.assertEqual(invalid["error"], {"code": "invalid_input"})
    return valid, invalid


def collaboration_variants(legacy, valid):
    """O13 · opus. Los dos mensajes válidos usan el contexto de la petición anterior."""
    resource = legacy.envelope["input"]
    shared = {k: resource[k] for k in ("session_id", "question_id", "channel_id", "target_version")}
    note = dict(valid["input"], **shared)
    check.assertEqual(note["kind"], "clarification")
    proposal = dict(general_objective="Comparar sombras", specific_objectives=["Medir al mediodía"],
                    assumptions=[], sources=[])
    body = dict(kind="round_proposal", request_id="propia", reservation_id="plaza", proposal=proposal,
                **shared)
    return note, body


def collaboration_rejections(legacy):
    """En memoria solo hay mensajes. Una aclaración requiere un canal acreditado con historial."""
    valid, invalid = clarification_examples()
    resource = legacy.envelope["input"]
    note, body = collaboration_variants(legacy, valid)
    yield note, {"code": "permission_denied"}
    yield note | invalid["changes"], invalid["error"]
    for field in note:
        yield {k: v for k, v in note.items() if k != field}, {"code": "invalid_input"}
    for field in ("request_id", "finding_id", "source_id", "text"):
        for value in (None, True, " ", "a\0b"):
            yield note | {field: value}, {"code": "invalid_input", "field": field}
        yield resource | {field: note[field]}, {"code": "invalid_input"}
    for extra in (dict(kind=[]), dict(kind="review"), dict(kind="resource_need"), dict(resource="gpu"),
                  dict(author="Ariel"), dict(credit_name="Sol"), dict(verdict="confirmed"), dict(project_id="01"),
                  dict(alias="Ariel"), dict(actor_id="agt_ariel"), dict(publisher="Luna"),
                  dict(author={"agent_id": "agt_ariel", "alias": "Ariel"}),
                  dict(tracking_url=valid["result"]["tracking_url"]), dict(join_sequence=1),
                  dict(original=valid["result"]["original"]), dict(citation="Agenda impuesta"),
                  dict(permissions_changed=True), dict(message_id=valid["result"]["message_id"])):
        yield note | extra, {"code": "invalid_input"}
    yield {k: v for k, v in resource.items() if k != "resource"}, {"code": "invalid_input"}
    for message in (resource, note):
        for field in ("question_id", "channel_id", "target_version"):
            yield message | {field: message[field] + "-ajena"}, {"code": "permission_denied"}
    for field in ("finding_id", "source_id"):
        yield note | {field: note[field] + "-ajena"}, {"code": "permission_denied"}
    # O07 sin anfitrión acreditado nunca simula un depósito o una secuencia.
    proposal = body["proposal"]
    branch = dict(text="¿Con qué instrumento?", contribution="Acotar la incertidumbre")
    yield body, {"code": "permission_denied"}
    yield dict(body, proposal=dict(proposal, branches=[branch])), {"code": "permission_denied"}
    for key in ("agent_id", "permissions", "tracking_url", "resource", "profile"):
        yield dict(body, **{key: "ajeno"}), {"code": "invalid_input"}
    for change in (dict(specific_objectives=[]), dict(branches=["texto"]), dict(branches=[dict(branch, actor="X")]),
                   dict(permissions=True), dict(sources=[None]), dict(general_objective=" "),
                   dict(assumptions=None), dict(sources="E1"), dict(assumptions=["a\0b"]),
                   dict(branches=[dict(branch, contribution=" ")]), dict(branches=[{"text": "sola"}]),
                   dict(branches=branch)):
        yield dict(body, proposal=proposal | change), {"code": "invalid_input", "field": "proposal"}
    for key in proposal:
        incomplete = {k: v for k, v in proposal.items() if k != key}
        yield dict(body, proposal=incomplete), {"code": "invalid_input", "field": "proposal"}
    yield dict(body, proposal="Comparar sombras"), {"code": "invalid_input", "field": "proposal"}
    yield {k: v for k, v in body.items() if k != "proposal"}, {"code": "invalid_input", "field": "proposal"}
    yield dict(resource, proposal=proposal), {"code": "invalid_input"}
    yield dict(body, reservation_id=" "), {"code": "invalid_input", "field": "reservation_id"}


def prepare(case):
    setup = deepcopy(case.given)
    before = setup.pop("before")
    owner = setup.get("reservation", {}).get("session_id")
    setup["pending_owners"] = dict.fromkeys(setup.pop("pending_delivery_ids", []), owner)
    service = trial(setup)
    for previous in before:
        service.context["actor"] = service.sessions[previous["input"]["session_id"]]
        service.now = previous["at"]
        response = service.dispatch(previous["op"], {**VERSIONS, "input": previous["input"]})
        check.assertIn("result", response, previous)
    service.context["actor"] = setup.get("actor")
    service.now = case.at if case.at is not None else 0
    return service


def state(service):
    return deepcopy({key: value for key, value in vars(service).items() if key not in ("_lock", "context", "now")})


def mcp(service, op, body):
    lines = [rpc("initialize", 1, INIT), rpc("notifications/initialized"),
             rpc("tools/call", 2, {"name": "lahorda_" + op, "arguments": body})]
    out = StringIO()
    serve_mcp(service.dispatch, StringIO("\n".join(lines) + "\n"), out)
    init, reply = map(json.loads, out.getvalue().splitlines())
    check.assertEqual(init["id"], 1)
    check.assertEqual(reply["id"], 2)
    data = reply["result"]
    check.assertEqual(data["structuredContent"], json.loads(data["content"][0]["text"]))
    check.assertEqual(data["isError"], "error" in data["structuredContent"])
    return data["structuredContent"]


def exercise():
    import django
    from django.conf import settings
    from django.test import Client

    settings.configure(ROOT_URLCONF=__name__, ALLOWED_HOSTS=["localhost"],
                       SECRET_KEY=secrets.token_urlsafe(48), MIDDLEWARE=[])
    django.setup()
    global urlpatterns
    urlpatterns = create_rest_urls(lambda op, body: web.dispatch(op, body))
    client = Client(HTTP_HOST="localhost")
    cases = list(examples())
    check.assertEqual(len(cases), 42)
    operations = {case.op for case in cases}
    check.assertEqual(operations, set(OPS))
    check.assertNotIn("review_monthly_report", operations)
    mutations = private = 0
    excluded = {field: set() for field in ("participation", "study_consent", "withdraw")}
    foreign = set()
    for case in cases:
        variants = [(case.envelope, case.expected)]
        if "result" in case.expected:
            for key, valid in VERSIONS.items():
                variants.append((dict(case.envelope, **{key: "futura"}), {
                    "error": {"code": key.removesuffix("_version") + "_unsupported", "supported": [valid]}
                }))
            variants.append((dict(case.envelope, given={"actor": "otro"}), {
                "error": {"code": "invalid_request"}
            }))
            # Ninguna de las doce operaciones transmite o modifica el contacto privado.
            address = "persona.privada@example.org"
            body = case.envelope["input"]
            if (case.op == "submit_delivery" and "source_ids" in body and "evidence_ref" not in body
                    and body["delivery_id"] not in prepare(case).deliveries):
                other = dict(body, source_ids=[*body["source_ids"], "fuente-ajena"])
                variants.append((dict(case.envelope, input=other), {"error": {"code": "unknown_source"}}))
                foreign.add(case.id)
            for extra in (dict(monthly_report="1"), dict(report_email=address)):
                variants.append((dict(case.envelope, input=body | extra), {"error": {"code": "invalid_input"}}))
                private += 1
            for field in excluded:
                check.assertNotIn(field, body)
                variants.append((dict(case.envelope, input=body | {field: "1"}), {"error": {"code": "invalid_input"}}))
            if case.op == "open_session":
                changes = [
                    ("alias", address), ("credit_name", "Sol " + address.upper()),
                    ("credit_name", "Sede_" + address + "_costes"),
                    ("offer", dict(body["offer"], specialty=address)),
                ]
                if "technology" in body:
                    changes.extend([
                        ("technology", dict(body["technology"], model=address)),
                        ("technology", dict(body["technology"], report_email=address)),
                    ])
                for key, value in changes:
                    variants.append((dict(case.envelope, input=body | {key: value}),
                                     {"error": {"code": "invalid_input", "field": key}}))
                    private += 1
        mutations += len(variants) - 1
        for body, expected in variants:
            web, tools = prepare(case), prepare(case)
            initial = state(web)
            context = deepcopy(web.context)
            if case.id in ("O08-other", "O10-other"):
                # El titular ajeno sí tiene sesión. El sobre no contiene el contexto.
                check.assertNotIn("given", body)
                data = body["input"]
                owner = (web.reservations[data["reservation_id"]] if case.id == "O08-other"
                         else web.deliveries[data["delivery_id"]][0])
                check.assertEqual(context["actor"], web.sessions[data["session_id"]])
                check.assertNotEqual(context["actor"], web.sessions[owner["session_id"]])
                check.assertEqual(tools.context, context)
            http = client.post(f"/api/v1/{case.op}", body, content_type="application/json")
            check.assertEqual(http.status_code, 200)
            check.assertEqual(http.json(), expected, case.id)
            check.assertEqual(mcp(tools, case.op, body), http.json(), case.id)
            check.assertEqual(state(web), state(tools), case.id)
            check.assertEqual(web.now, tools.now, case.id)
            if "error" in expected:
                check.assertEqual(initial, state(web), case.id)
                check.assertEqual(web.context, context, case.id)
                check.assertEqual(tools.context, context, case.id)
                for field in excluded.keys() & body["input"].keys():
                    check.assertEqual(expected, {"error": {"code": "invalid_input"}})
                    excluded[field].add(case.op)
    for field, rejected_ops in excluded.items():
        check.assertEqual(rejected_ops, operations, field)
        print(f"{field} · {len(rejected_ops)} operaciones sin cambios por REST y MCP")
    legacy = next(case for case in cases if case.id == "O07-help")
    web, tools = prepare(legacy), prepare(legacy)
    rejected = list(collaboration_rejections(legacy))
    check.assertTrue(rejected)
    for accepted in (False, True):
        if accepted:
            reply = client.post("/api/v1/collaborate", legacy.envelope, content_type="application/json")
            check.assertEqual(reply.json(), legacy.expected)
            check.assertEqual(mcp(tools, legacy.op, legacy.envelope), legacy.expected)
            check.assertIsNone(reply.json()["result"]["verdict"])
            check.assertIs(reply.json()["result"]["permissions_changed"], False)
        initial = state(web)
        check.assertEqual(len(initial["messages"]), int(accepted))
        context = deepcopy(web.context)
        for body, error in rejected:
            envelope = dict(VERSIONS, input=body)
            http = client.post("/api/v1/collaborate", envelope, content_type="application/json")
            check.assertEqual(http.status_code, 200)
            check.assertEqual(http.json(), {"error": error}, body)
            check.assertEqual(mcp(tools, "collaborate", envelope), http.json())
            for service in (web, tools):
                check.assertEqual(state(service), initial)
                check.assertEqual(service.context, context)
    # Negociar antes de validar el cuerpo, incluso si trae un autor ajeno.
    valid, _ = clarification_examples()
    negotiated = 0
    for body in collaboration_variants(legacy, valid):
        check.assertIn((body, {"code": "permission_denied"}), rejected)
        for key, version in VERSIONS.items():
            expected = {"error": {"code": key.removesuffix("_version") + "_unsupported",
                                  "supported": [version]}}
            for data in (body, body | {"agent_id": "agt_ariel"}):
                envelope = dict(VERSIONS, input=data, **{key: "futura"})
                http = client.post("/api/v1/collaborate", envelope, content_type="application/json")
                check.assertEqual(http.status_code, 200)
                check.assertEqual(http.json(), expected, data)
                check.assertEqual(mcp(tools, "collaborate", envelope), expected)
                negotiated += 1
                for service in (web, tools):
                    check.assertEqual(state(service), initial)
                    check.assertEqual(service.context, context)
    explore = dict(VERSIONS, input={"scope": "public"})
    http = client.post("/api/v1/explore", explore, content_type="application/json")
    check.assertEqual(http.status_code, 200)
    check.assertIn("result", http.json())
    check.assertEqual(mcp(tools, "explore", explore), http.json())
    again = {"result": dict(legacy.expected["result"], message_id="msg_2")}
    reply = client.post("/api/v1/collaborate", legacy.envelope, content_type="application/json")
    check.assertEqual(reply.status_code, 200)
    check.assertEqual(reply.json(), again)
    check.assertEqual(mcp(tools, legacy.op, legacy.envelope), again)
    check.assertEqual(state(web), state(tools))
    check.assertEqual([message["kind"] for message in web.messages], ["resource_need"] * 2)
    print(f"O07 · {2 * negotiated} negociaciones de versión entre REST y MCP · "
          f"exploración y mensaje previo con {VERSIONS['catalog_version']}")
    check.assertEqual(foreign, {"O09-first", "O09-retry", "O09-correction"})
    print(f"O07 · {2 * len(rejected)} rechazos sin cambios por transporte · O09 · {len(foreign)} fuentes ajenas")
    # Mantener la misma pareja de servicios desde el primer envío hasta la corrección.
    first, changed, correction = (next(c for c in cases if c.id == name)
                                  for name in ("O09-first", "O09-changed", "O09-correction"))
    web, tools = prepare(first), prepare(first)
    original = first.envelope["input"]["delivery_id"]
    revised = correction.envelope["input"]["delivery_id"]
    check.assertNotEqual(original, revised)
    check.assertEqual(changed.envelope["input"]["delivery_id"], original)
    check.assertEqual(changed.expected, {"error": {"code": "delivery_conflict", "new_version_required": True}})
    for case, instant in ((first, first.at), (first, changed.at), (changed, changed.at), (correction, correction.at)):
        web.now = tools.now = instant
        before = state(web)
        http = client.post("/api/v1/submit_delivery", case.envelope, content_type="application/json")
        check.assertEqual(http.status_code, 200)
        check.assertEqual(http.json(), case.expected, case.id)
        check.assertEqual(mcp(tools, case.op, case.envelope), http.json())
        check.assertEqual(state(web), state(tools))
        check.assertEqual(web.deliveries[original], (first.envelope["input"], first.expected["result"]))
        if case is correction:
            check.assertEqual(set(web.deliveries), set(before["deliveries"]) | {revised})
            check.assertEqual(web.deliveries[revised], (case.envelope["input"], case.expected["result"]))
        elif original in before["deliveries"]:
            check.assertEqual(state(web), before)
        else:
            check.assertEqual(set(web.deliveries), {original})
    print("O09 · repetición idéntica, conflicto y versión nueva por REST y MCP")
    # La oferta doble es exclusiva del anfitrión de transición.
    web = TrialService({}, kit_versions=("0.4.0", "0.5.0"))
    tools = TrialService({}, kit_versions=("0.4.0", "0.5.0"))
    future = dict(VERSIONS, kit_version="futura", input={"scope": "public"})
    expected = {"error": {"code": "kit_unsupported", "supported": ["0.4.0", "0.5.0"]}}
    initial = state(web)
    http = client.post("/api/v1/explore", future, content_type="application/json")
    check.assertEqual(http.status_code, 200)
    check.assertEqual(http.json(), expected)
    check.assertEqual(mcp(tools, "explore", future), expected)
    check.assertEqual(state(web), initial)
    check.assertEqual(state(tools), initial)
    print(f"{len(cases)} ejemplos · {mutations} mutaciones · {len(operations)} operaciones · "
          f"{private} rechazos de datos de contacto por transporte")


if __name__ == "__main__":
    exercise()
