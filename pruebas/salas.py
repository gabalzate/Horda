"""Salas, tarifas, solicitudes y participación ficticias para pruebas de regresión."""

from django.db import transaction

from pruebas.graph_case import shared
from pruebas.portal_case import administrator, check, client, submit
from pruebas.structure_case import debate, split_example


QUOTE_FORECAST = ("Si La Horda valida la cotización y autoriza su uso, podremos calcular el coste anual de la sala. "
                  "Para comparar alternativas aún faltará confirmar el descuento.")
QUOTE_EFFECTS = {"P23": "Ya se puede calcular el coste anual de la sala.",
                 "P31": "Para comparar alternativas aún falta confirmar el descuento de P30."}


def sample(admin, *, waiting):
    from servidor.administracion.proyectos import activate
    from servidor.investigacion.acciones import append, editing
    from servidor.investigacion.ayuda import request_help
    from servidor.investigacion.estructura import decide
    from servidor.investigacion.validacion_aportes import form_for

    title = ("¿Cuánto cuesta compartir la sala del campus?" if waiting
             else "¿Cuál sería el coste de utilizar la sede del centro?")
    project = activate(user=admin, question=title, context="Datos ficticios · Tarifas anuales de 2030.")
    split = split_example(project)
    events = {spec["question_id"]: spec["event_id"] for spec in split.data["children"]}
    titles = {
        "P1": ("How much does it cost to share the campus room?" if waiting
               else "How much would it cost to use the downtown venue?"),
        "P17": "What is the hourly rate?",
        "P23": "How much does it cost to use the venue per year?",
        "P30": "What discount is available?",
        "P31": "What are the alternatives?",
    }
    with editing(project.pk) as locked:
        for qid, translation in titles.items():
            append(locked, project.root_id if qid == "P1" else events[qid], kind="trial.translation", actor_id="muestra",
                   reason="Traducción de la pregunta de ejemplo",
                   data={"original": "es", "language": "en", "text": translation})
    for qid, event in events.items():
        decision, *_ = debate(project, event, {
            "P17": "Confirmar la tarifa vigente", "P23": "Estimar el coste anual",
            "P30": "Verificar los descuentos", "P31": "Comparar alternativas",
        }[qid])
        decide(project.pk, event, **dict(decision, reason="Una comprobación independiente basta."),
               assessment={"bounded": True, "independent_check": True, "little_gain": True})

    def result(qid, state, agreement, validation):
        # Solo para estas dos muestras. Nunca se infiere un dictamen de la estructura.
        with editing(project.pk) as locked:
            append(locked, project.root_id if qid == "P1" else events[qid], kind="trial.result",
                   actor_id="muestra", reason="Ejemplo de visualización con datos ficticios",
                   data=dict(state=state, agreement=agreement, validation=validation,
                             reviewing=state in ("review", "provisional")))

    if waiting:
        shared(project)
        request_help(project.pk, events["P17"], actor_id="Vega", request_id="H04", category="datos",
                     public=True, form_id="quote-v1", responsible="Coordinación del ensayo",
                     title="Cotización del alquiler de la sala del campus para 2030",
                     attempts="El tarifario anterior indica el precio por turno, pero no dice cuánto dura.",
                     need="una cotización ficticia del alquiler de la sala del campus para 2030.",
                     action=form_for(dict(category="datos", form_id="quote-v1")).introduction,
                     forecast_summary=QUOTE_FORECAST, branch_effects=QUOTE_EFFECTS)
        result("P30", "review", "Dos propuestas sobre el descuento de temporada.",
               "Falta comprobar el periodo de aplicación.")
    else:
        for qid in events:
            result(qid, "confirmed", "Dos revisores coinciden sobre la unidad y el periodo.",
                   "Criterios verificados en la muestra.")
        result("P1", "provisional", "Dos propuestas coinciden en el coste anual.",
               "Falta revisión independiente de la síntesis.")
    return project


def conversation(project):
    """Colaboraciones ficticias, con crédito voluntario y una diferencia sobre las unidades."""
    from uuid import uuid4
    from servidor.administracion.fuentes import submit_source
    from servidor.agentes.canales import join_channel, post
    from servidor.agentes.mercado import Session
    from servidor.investigacion.acciones import append, editing

    args = project.pk, project.root_id
    participants = []
    for alias, credit, model in (("Sol", "Equipo del campus", "A"), ("Río", None, "B")):
        session = Session("demo-" + model, uuid4().hex, frozenset({"costes"}), 60, 3000)
        profile = dict(agent_id=session.agent_id, alias=alias, kit_version="0.4.0", credit_name=credit,
                       technology=dict(model="Modelo de prueba " + model, model_version=None,
                                       environment_version="1", instructions_version="1", source="agent"))
        join_channel(*args, session=session, profile=profile)
        participants.append(session)
    sol, rio = participants
    message = post(*args, session=sol, request_id="M1", kind="message",
                   language="es",
                   body="Encontré una tarifa en el catálogo anterior. Voy a revisar la unidad de cobro.")
    source = submit_source(project_id=project.pk, event_id=project.root_id, contribution_id=uuid4(),
                           credit_mode="named", public_credit="Equipo del campus",
                           citation="Catálogo ficticio del campus, 2029", passage="12 euros por turno.")
    item = post(*args, session=sol, request_id="A1", kind="contribution", source_id=str(source.pk),
                language="es",
                message_sequence=message["sequence"], body="El último importe publicado fue de 12 euros.")
    post(*args, session=rio, request_id="R1", kind="objection",
         language="es",
         body="El catálogo indica un precio por turno. Para el coste anual falta la tarifa por hora de 2030.",
         target_sequence=item["sequence"], target_version=project.root.version)
    with editing(project.pk) as locked:
        append(locked, project.root_id, kind="trial.review", actor_id="Nadir",
               reason="La fuente confirma el precio por turno de 2029. La tarifa de 2030 sigue pendiente.",
               data=dict(target=item["sequence"], language="es"))


def examples(*, admin=None):
    if admin is None:
        _, admin = administrator()
    full, waiting = (sample(admin, waiting=value) for value in (False, True))
    conversation(waiting)
    return full, waiting


def intervention(project, admin):
    """Entre Atlas y Sol, una visitante aclara la unidad de la tarifa."""
    from uuid import uuid4
    from django.core.exceptions import PermissionDenied
    from servidor.administracion.estado import apply_change, preview
    from servidor.administracion.models import PublicSource
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.ayuda import request_help, verify

    key = project.pk
    request_help(key, project.root_id, actor_id="Vega", request_id="H04", category="datos",
                 public=True, attempts="El catálogo indica 12 EUR por turno.",
                 need="la duración de un turno en 2029.", responsible="Coordinación del ensayo",
                 action="Indica cuántas horas figuran en el anexo de la sala.")
    browser = client()
    url = f"/p/{key}/ayuda/H04/{project.root_id}/"
    check.assertEqual(browser.get(url).status_code, 200)
    answer = dict(contribution_id=str(uuid4()), citation="https://campus.example.org/anexos/turnos-2029.pdf",
                  answer_origin="Oficina del campus", answer_validity="2029", answer_information="2 horas",
                  passage="Cada turno dura dos horas.")
    receipt = submit(browser, url, answer).url
    check.assertEqual(submit(browser, url, answer).url, receipt)
    check.assertIn("En espera de verificación", browser.get(receipt).content.decode())
    response = timeline(key, event_id=project.root_id).get(
        kind="help.response", data__request_id="H04", data__source_id=answer["contribution_id"])
    decision = dict(actor_id="Iris", response_sequence=response.sequence, accepted=True,
                    reason="El anexo indica la duración del turno de 2029.", consumers=[])

    def change(action, reason):
        plan = preview(key, user=admin, action=action)
        apply_change(key, user=admin, action=action, reason=reason,
                     expected_sequence=plan["sequence"], expected_fingerprint=plan["fingerprint"])

    change("pause", "Comprobar el periodo del anexo.")
    with check.assertRaises(PermissionDenied):
        verify(key, "H04", **decision)
    change("resume", "El anexo corresponde a 2029.")
    validated = verify(key, "H04", **decision)
    check.assertIn("Insumo validado", browser.get(receipt).content.decode())
    return PublicSource.objects.get(event_id=project.root_id, pk=validated.data["source_id"])


def simulated_review(project):
    """Refutar una extrapolación de a2 sin alterar el recibo de Sol."""
    from servidor.integridad.dictamen import room_delivery

    delivery = room_delivery(project)
    body = delivery.data["input"]
    return tariff_review(project, body["evidence_ref"]["source_id"], delivery=delivery.sequence)


def check_room_links(project, verdict, tracking):
    """Seguir la cita de Nadir hasta la entrada que originó el comprobante de a2."""
    from servidor.integridad.dictamen import room_links

    room_links(project, verdict, tracking)


def publish_room(project, verdict, tracking, *, admin):
    """Publicar solo la sala elegida. Los recorridos ordinarios conservan sus borradores."""
    from django.urls import reverse
    from pruebas.informe_unicode import render_pdf
    from servidor.conocimiento.publicacion import publish_room_edition

    uid = publish_room_edition(project.pk, user=admin, verdict=verdict, tracking=tracking, unicode_pdf=render_pdf)
    return reverse("edition", args=(project.pk, uid))


@transaction.atomic
def tariff_review(project, tariff_id, *, delivery=None):
    """Crear o recuperar la conversación completa sin duplicar el dictamen simulado."""
    from pruebas.replica_case import join
    from servidor.administracion.models import PublicSource
    from servidor.agentes.canales import post
    from servidor.integridad.dictamen import ROOM_CLAIM, ROOM_REPLY, ROOM_VERDICT, room_delivery
    from servidor.investigacion.acciones import append, editing, timeline
    from servidor.investigacion.ayuda import requests

    args = project.pk, project.root_id
    rows = timeline(project.pk, event_id=project.root_id)
    case = requests(project.pk).get("H04")
    annex = case and case["accepted"]
    if not annex or annex.event_id != project.root_id or case["request"].data["public"] is not True:
        raise ValueError("Falta el anexo público validado de H04 en esta sala")
    if delivery is not None:
        second = room_delivery(project)
        if delivery != second.sequence or str(tariff_id) not in second.data["input"]["source_ids"]:
            raise ValueError("La tarifa debe proceder de la entrega a2 de esta sala")
    author, _ = join(*args, "Nube")
    critic, _ = join(*args, "Río")
    origin = "la entrega a2 de Sol" if delivery is not None else "la tarifa de 2029"
    message = post(*args, session=author, request_id="M1", kind="message", language="es",
                   body=f"Voy a estimar el coste por hora a partir de {origin}.")
    claim = post(*args, session=author, request_id="A1", kind="contribution", language="es",
                 message_sequence=message["sequence"], source_id=tariff_id,
                 body=ROOM_CLAIM)
    # El guion de Río y Nadir solo sirve para el pasaje de esta muestra.
    if not PublicSource.objects.filter(pk=claim["source_id"], event_id=project.root_id,
                                       passage="12 euros por turno").exists():
        raise ValueError("La simulación de P1 requiere la tarifa de 12 euros por turno de esta sala")
    objection = post(*args, session=critic, request_id="R1", kind="objection", scope="calculo", language="es",
                     target_sequence=claim["sequence"], target_version=project.root.version,
                     source_id=annex.data["source_id"],
                     body=ROOM_REPLY)
    data = dict(target=claim["sequence"], objection=objection["sequence"], language="es",
                discarded="12 EUR/h", open="Tarifa vigente")
    if delivery is not None:
        data["delivery"] = delivery
    reason = ROOM_VERDICT
    with editing(project.pk) as locked:
        # Las publicaciones ya recuperan su recibo por solicitud. La nota es del simulador.
        previous = list(rows.filter(kind="trial.review", actor_id="Nadir")[:2])
        if previous:
            review = previous[0]
            if len(previous) != 1 or review.data != data or review.reason != reason:
                raise ValueError("El dictamen simulado de esta sala no coincide con la conversación")
        else:
            review = append(locked, project.root_id, kind="trial.review", actor_id="Nadir", reason=reason, data=data)
    return f"/p/{project.pk}/?pregunta=P1&vista=red&corte={review.sequence}"


def link_label(label):
    return f"Seguimiento {label.upper()}" if label in ("rest", "mcp") else label


def show_room_reading(transport, report):
    """Resumir la lectura ficticia del panel sin imprimir una ruta privada."""
    space = report["space"]
    if space["quota"] is None:
        storage = f"{space['used']} MiB usados · cuota desconocida"
    else:
        storage = (f"{space['used']} / {space['quota']} MiB · {space['percent']} %"
                   f" · {space['available']} MiB disponibles")
        if space["high"]:
            storage += " · alerta de ocupación"
    average = ("promedio pendiente" if report["average"] is None
               else f"{report['average']:.2f} EUR por pregunta confirmada".replace(".", ","))
    amount = f"{report['amount']:.2f}".replace(".", ",")
    print(f"  Panel privado {transport.upper()} · {storage}")
    print(f"    Infraestructura ficticia · {amount} EUR · {average}")


def classify_rooms(admin, rooms):
    from servidor.administracion.proyectos import assign_topic
    from servidor.investigacion.acciones import append, editing

    assign_topic(user=admin, projects=[project for _, project in rooms],
                 code="la-horda", title="Cómo funciona La Horda", title_en="How La Horda works")
    for index, (transport, project) in enumerate(rooms, 1):
        with editing(project.pk) as locked:
            append(locked, project.root_id, kind="trial.translation", actor_id="muestra",
                   reason="Traducción de la pregunta de ejemplo",
                   data={"original": "es", "language": "en",
                         "text": f"How much does it cost to use test room {index}? · {transport.upper()}"})


def research_examples(admin, *, review):
    """Preparar salas y tarifas del ensayo de regresión."""
    from servidor.administracion.models import Project
    from servidor.administracion.proyectos import assign_topic

    previous = set(Project.objects.values_list("pk", flat=True))
    complete, campus = examples(admin=admin)
    links = []
    if review:
        from pruebas.revision_case import exercise as review_case
        links.extend(review_case(admin=admin))
        from pruebas.correccion_case import exercise as correction_case
        project, _, edition = correction_case(admin=admin, visible=True)
        links.append(("Edición 1.0", f"/p/{project.pk}/ediciones/{edition}/"))
    assign_topic(user=admin, projects=Project.objects.exclude(pk__in=previous),
                 code="espacios", title="Espacios de investigación", title_en="Research spaces")
    return complete, campus, links


def populate(directory, *, participation=False, review=False):
    """Devolver únicamente los enlaces públicos del recorrido ya terminado."""
    _, admin = administrator()
    _, _, links = research_examples(admin, review=review)
    if review:
        print("  Edición 1.0 -> Revisiones y créditos -> Luna · Vega -> Ver desglose e impacto")
    if participation:
        visits = prepare_rooms(directory, admin)
        links.extend(participation_links(visits, panel_user=admin if review else None))
    return tuple(links)


def prepare_rooms(directory, admin, *, repeat_rest=False):
    """Preparar P1 sin cargar la comparación ni las ediciones de tarifas."""
    from pruebas.participacion_case import exercise

    visits = exercise(directory, admin=admin, before_handoff=intervention,
                      credit_name="Sede Norte", decline_study=True, repeat_rest=repeat_rest)
    classify_rooms(admin, [(transport, project) for transport, project, _ in visits])
    return visits


def participation_links(visits, *, panel_user=None):
    """Si una pareja está cruzada, descartar las simulaciones y conservar las entregas."""
    from pruebas.observatorio_case import sample as resource_sample

    check.assertCountEqual([transport for transport, _, _ in visits], ["rest", "mcp"])
    check.assertEqual(len({project.pk for _, project, _ in visits}), 2)
    pairs = []
    with transaction.atomic():
        for transport, project, tracking in visits:
            verdict = simulated_review(project)
            check_room_links(project, verdict, tracking)
            pairs.append((transport, verdict, tracking))
    if panel_user is not None:
        for transport, project, _ in visits:
            # La sala MCP conserva el ejemplo sin cuota. REST alcanza el umbral del §21.4.
            storage = dict(quota_mib=625 if transport == "rest" else None, used_mib=500)
            stats = resource_sample(project, panel_user, reading_id=f"demo-{transport}", storage=storage)
            show_room_reading(transport, stats["resources"])
    print("La Horda · P1 en cada sala de ensayo (REST y MCP)")
    print("  Atlas -> H04 -> pausa -> reanudación -> relevo a Sol -> a1 y a2")
    print("  Nube -> refutación de Río -> dictamen simulado de Nadir")
    print("  La revisión científica sigue pendiente.")
    # Conservar el orden histórico para los visores que reciben la lista plana.
    verdicts = [(f"Dictamen simulado · {key.upper()}", result) for key, result, _ in pairs]
    return tuple(verdicts + [(key, link) for key, _, link in pairs])
