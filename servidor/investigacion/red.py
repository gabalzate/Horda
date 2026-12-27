"""Red temporal de una pregunta o del proyecto. Solo intervenciones públicas."""
from collections import Counter, defaultdict, deque
from hashlib import sha256
from itertools import groupby
from math import ceil, cos, hypot, pi, sin, sqrt
from unicodedata import normalize

from servidor.agentes.contrato import _technology
from servidor.agentes.publicaciones import CONVERSATION, PUBLICATIONS


# Siluetas centradas en (0, 0). La fuente del sistema no siempre contiene
# los símbolos geométricos, en particular en el navegador de las pruebas.
_SYMBOLS = (
    "M0-12 11 0 0 12-11 0Z",
    "M0-12 12 9-12 9Z",
    "M-9-9H9V9H-9Z",
    "M0-12 4-4 12-4 6 2 8 11 0 6-8 11-6 2-12-4-4-4Z",
    "M0-11A11 11 0 1 1 0 11V-11Z",
    "M0-13Q2-2 13 0Q2 2 0 13Q-2 2-13 0Q-2-2 0-13Z",
    "M0-10A10 10 0 1 1 0 10A10 10 0 1 1 0-10Z",
    "M-12-9H12L0 12Z",
    "M-10-9H-3V9H-10ZM3-9H10V9H3Z",
    "M0-3C-8-17 8-17 0-3C17-11 17 7 3 2C14 15-2 15 0 4C2 15-14 15-3 2C-17 7-17-11 0-3Z",
    "M-12 0 0-10 12 0 0 10ZM-6 0 0 5 6 0 0-5Z",
    "M0-12 10-6 10 6 0 12-10 6-10-6Z",
)

# Ángulos HSL de los siete estados cromáticos de §9.5.1 y del verde menta.
# Reservar también sus vecinos. El turquesa de ayuda y un pastel de la
# primera paleta apenas se distinguían en el navegador.
_RESERVED_HUES = (3, 27, 47, 128, 158, 178, 209, 268)


def agent_mark(agent_id):
    """La marca depende solo de la identidad pública acreditada, nunca de la sesión."""
    digest = sha256(agent_id.encode()).digest()
    # Pasteles sobre grafito. Los estados usan otras variables y símbolos entre corchetes.
    hue = (digest[4] % 12 * 30 + digest[6] % 19 + 8) % 360
    saturation = 84
    for reserved in _RESERVED_HUES:
        distance = (hue - reserved + 180) % 360 - 180
        if abs(distance) < 7:
            # Alejar solo los tonos próximos y distinguirlos de los que ya
            # ocupaban ese lugar. No depende de los demás agentes del corte.
            hue = (hue + (7 if distance >= 0 else -7)) % 360
            saturation = 45 if distance >= 0 else 62
            break
    symbol = _SYMBOLS[digest[5] % len(_SYMBOLS)]
    color = f"hsl({hue} {saturation}% {73 + digest[7] % 7}%)"
    return dict(key=digest[:12].hex(), color=color, symbol=symbol)


_DIAGRAM_SIZE = 8
_GROUP_PAGE = 6
_ACTIVITY_PAGE = 24


def _layout(nodes, links):
    """Distribuir una vista acotada de la red, sin tocar sus recuentos."""
    for i, node in enumerate(nodes):
        node["short"] = node["reference"] if node["label"] != node["name"] else _short_name(node["name"])
        angle = 2 * pi * i / len(nodes) - pi / 2
        node.update(x=230 + round(170 * cos(angle)), y=142 + round(104 * sin(angle)))
        if len(nodes) == 1:
            node.update(y=142)
    for edge in links:
        a, b = edge["start"], edge["end"]
        dx, dy = b["x"] - a["x"], b["y"] - a["y"]
        length = hypot(dx, dy)
        # Desviar a la derecha del origen para separar respuestas en sentidos opuestos.
        x = (a["x"] + b["x"]) / 2 - dy * .18
        y = (a["y"] + b["y"]) / 2 + dx * .18
        end_x = b["x"] - (b["x"] - x) * 58 / length
        end_y = b["y"] - (b["y"] - y) * 58 / length
        edge["path"] = f'M{a["x"]} {a["y"]} Q{round(x)} {round(y)} {round(end_x)} {round(end_y)}'
    return nodes


def _communities(actors, links):
    """Mejora local de modularidad sobre las respuestas y citas públicas de este periodo."""
    members = {a["key"]: a for a in actors}
    neighbors = {key: Counter() for key in members}
    for link in links:
        a, b = link["start"]["key"], link["end"]["key"]
        neighbors[a][b] += link["count"]
        neighbors[b][a] += link["count"]
    degree = {k: sum(row.values()) for k, row in neighbors.items()}
    total = sum(degree.values())
    order = sorted(members, key=lambda k: (-degree[k], k))
    labels = {k: k for k in order}
    weights = degree.copy()
    # Pasadas acotadas. Solo examinar comunidades vecinas y conservar la
    # actual en caso de empate. Los alias y el orden de la consulta no influyen.
    for _ in range(8):
        moved = False
        for k in order:
            if not degree[k]:
                continue
            current = labels[k]
            weights[current] -= degree[k]
            adjacent = Counter()
            for other, count in neighbors[k].items():
                adjacent[labels[other]] += count
            # Ganancia proporcional a peso observado menos peso esperado.
            def gain(group):
                return adjacent[group] * total - degree[k] * weights[group]

            best = max(adjacent, key=lambda group: (gain(group), group))
            if gain(best) > gain(current):
                labels[k] = best
                moved = True
            weights[labels[k]] += degree[k]
        if not moved:
            break

    # Un agente puede haber abandonado un grupo que conectaba dos partes.
    # Separarlas para que siempre exista una ruta real dentro de cada comunidad.
    parts = []
    seen = set()
    for key in order:
        if key in seen or not degree[key]:
            continue
        part = []
        queue = deque([key])
        seen.add(key)
        while queue:
            k = queue.popleft()
            part.append(k)
            for other in neighbors[k]:
                if other not in seen and labels[k] == labels[other]:
                    seen.add(other)
                    queue.append(other)
        parts.append(sorted(part, key=lambda k: (-degree[k], k)))
    parts.sort(key=lambda part: (-len(part), part[0]))
    isolated = [k for k in order if not degree[k]]
    if isolated:
        parts.append(isolated)

    groups = {}
    for number, part in enumerate(parts, 1):
        key = sha256("".join(sorted(part)).encode()).hexdigest()[:24]
        page = (number - 1) // _GROUP_PAGE + 1
        groups[key] = dict(key=key, number=number, page=page if page > 1 else None, isolated=part is isolated,
                           members=[members[k] for k in part], links=[], internal=0, external=0)
        for k in part:
            members[k]["group"] = key
    for link in links:
        left, right = link["start"]["group"], link["end"]["group"]
        groups[left]["links"].append(link)
        if left == right:
            groups[left]["internal"] += 1
        else:
            groups[left]["external"] += 1
            groups[right]["external"] += 1
            groups[right]["links"].append(link)
    return groups


def _bridge_exchanges(bridges, period):
    """Una línea reúne ambos sentidos, cada acción conserva autor y destinatario."""
    def signature(entry, name):
        actor = entry["actor"]
        if actor["label"] != actor["name"]:
            return name + " · " + actor["reference"]
        return entry["label"]

    by_link = {link["key"]: bridge["exchanges"] for bridge in bridges for link in bridge["connections"]}
    histories = defaultdict(set)
    for step in period:
        # Un examen conjunto cuenta una vez por destinatario, con todos sus originales.
        targets = defaultdict(list)
        for item in step["recipients"]:
            if (key := item.get("link")) in by_link:
                targets[key, step["action"]].append(item)
        cited = step.get("cited")
        if cited and (key := cited.get("link")) in by_link:
            targets[key, "citation"].append(cited)
        for (key, action), originals in targets.items():
            # Como en _selection, la cita lleva al examen con el aporte
            # revisado y la objeción. Solo se paginan sucesos del periodo.
            history = histories[key]
            history.add(step["origin"])
            related = step["recipients"] if action == "citation" else originals
            history.update(item["sequence"] for item in related if not item["earlier"])
            if cited and not cited["earlier"]:
                history.add(cited["sequence"])
            by_link[key].append(dict(
                entry_id=f'intercambio-{step["origin"]}-{originals[0]["sequence"]}',
                link=key, action=action, author=signature(step, step["alias"]),
                name=signature(originals[0], originals[0]["name"]),
                decision=(step["dispute"] or {}).get("decision"), sequence=step["origin"],
                question=step.get("question"), language=step["language"], page=None,
                originals=[{field: item[field] for field in ("action", "sequence", "anchor", "language", "label")}
                           for item in originals],
            ))

    # El orden de revelación puede diferir del de los depósitos.
    order = {step["origin"]: i for i, step in enumerate(reversed(period))}
    pages = {key: {seq: i // _ACTIVITY_PAGE + 1 for i, seq in enumerate(sorted(ids, key=order.get))
                   if i >= _ACTIVITY_PAGE}
             for key, ids in histories.items() if len(ids) > _ACTIVITY_PAGE}
    for bridge in bridges:
        grouped = defaultdict(list)
        for item in bridge["exchanges"]:
            item["page"] = pages.get(item["link"], {}).get(item["sequence"])
            action = item["action"]
            kind = "objection" if action in ("refutar", "dispute.objection") else action
            grouped[kind].append(item)
        # Un examen conjunto mantiene sus destinos, pero cuenta una sola vez.
        bridge["actions"] = {kind: len({item["sequence"] for item in items}) for kind, items in grouped.items()}
        bridge["exchanges"] = [item for items in grouped.values() for item in items]


def _group_map(groups, links, period=()):
    """Vista completa del periodo, independiente de la página de tarjetas."""
    columns = ceil(sqrt(len(groups)))
    rows = ceil(len(groups) / columns)
    positions, previews = {}, {}
    for index, group in enumerate(groups.values()):
        row, col = divmod(index, columns)
        # Centrar la última fila cuando no esté completa.
        width = min(columns, len(groups) - row * columns)
        x = 90 * (1 + 2 * col + columns - width)
        y = 54 + 108 * row
        positions[group["key"]] = dict(group=group, x=x, y=y, page=group["page"])
        # Solo los rótulos y marcas públicos de la misma muestra que en la
        # tarjeta. No repetir todo el SVG de cada agente en cada página.
        previews[group["key"]] = [
            dict(key=a["key"], color=a["color"], symbol=a["symbol"], label=a["label"],
                 name=_short_name(a["name"]), reference=a["reference"] if a["label"] != a["name"] else "")
            for a in group["members"][:3]
        ]

    # Cada par de agentes ya cuenta una vez por sentido, independientemente
    # del número de mensajes. Una línea reúne los dos sentidos entre grupos.
    pairs = defaultdict(list)
    for link in links:
        a, b = link["start"]["group"], link["end"]["group"]
        if a != b:
            pairs[tuple(sorted((a, b)))].append(link)
    bridges = []
    for (a, b), connections in pairs.items():
        first, second = sorted((positions[a], positions[b]), key=lambda p: p["group"]["number"])
        x, y = first["x"], first["y"]
        end_x, end_y = second["x"], second["y"]
        # En tramos largos pasar por los pasillos, sin atravesar otros grupos.
        if y == end_y and end_x - x > 180:
            path = f"M{x} {y} v-47 H{end_x} V{end_y}"
        elif end_y - y > 108 or abs(end_x - x) > 180:
            aisle = x + 90 if x < end_x else x - 90
            path = f"M{x} {y} v48 H{aisle} V{end_y - 48} H{end_x} V{end_y}"
        else:
            path = f"M{x} {y} L{end_x} {end_y}"
        bridges.append(dict(group=first["group"], start=first["group"]["number"], end=second["group"]["number"],
                            count=len(connections), path=path, connections=connections, exchanges=[]))
    if bridges and period:
        _bridge_exchanges(bridges, period)
    return dict(nodes=positions.values(), previews=previews, bridges=bridges,
                width=180 * columns, height=108 * rows)


def _diagram(group, focus=()):
    """Mostrar los vecinos más próximos sin inventar relaciones ni ocultar el foco."""
    members = group["members"]
    links = group["links"]
    if len(members) <= _DIAGRAM_SIZE and all(a["group"] == group["key"] for a in focus):
        nodes = members
    else:
        # Incluir también el otro extremo al seguir un enlace entre grupos.
        nodes = list(focus) or [members[0]]
        nearby = defaultdict(Counter)
        for link in links:
            a, b = link["start"]["key"], link["end"]["key"]
            nearby[a][b] += link["count"]
            nearby[b][a] += link["count"]
        available = {a["key"]: a for a in members if a not in nodes}
        for vertex in nodes:
            if len(nodes) >= _DIAGRAM_SIZE:
                break
            for k, _ in nearby[vertex["key"]].most_common():
                if k in available:
                    nodes.append(available.pop(k))
                    if len(nodes) >= _DIAGRAM_SIZE:
                        break
        nodes.extend(list(available.values())[:_DIAGRAM_SIZE - len(nodes)])
    visible = {a["key"] for a in nodes}
    drawn = [e for e in links if e["start"]["key"] in visible and e["end"]["key"] in visible]
    return _layout(nodes, drawn), drawn


def _name_key(name):
    return normalize("NFC", " ".join(name.split())).casefold()


def _short_name(name):
    name = " ".join(name.split())
    return name if len(name) <= 8 else name[:7] + "…"


def network_declaration(author):
    """El crédito personal se publica en Seguimiento. Red solo usa la ficha técnica."""
    if not _technology(author.get("technology")):
        return None
    return {k: author[k] for k in ("agent_id", "alias", "kit_version", "technology")}


_PUBLIC_EVENTS = ("round.initial", "round.reveal", "round.comment", "channel.join", *PUBLICATIONS,
                  "trial.review", "trial.correction", "debate.answer")


def _public_events(project_id, event_id, until, debate, channel, *, rows=None):
    """Cruzar las proyecciones públicas de ronda y canal con su fecha de publicación."""
    from servidor.agentes.canales import review_effects
    from .acciones import timeline
    from .rondas import trial_corrections

    if not debate or not debate["proposals"]:
        return []
    visible, aliases = {}, {}
    proposals = {r["sequence"]: r for r in debate["proposals"]}
    comments = {r["sequence"] for r in debate["comments"]}
    corrections = debate.get("corrections")
    if corrections is None:
        corrections = trial_corrections(project_id, event_id, debate, until, rows=rows)
    posts = {r["sequence"]: r for r in channel}

    def publish(row, who, action, body, anchor, *, origin=None, targets=(),
                evidence=(), post=None, language=None, objection=None, objectives=()):
        if any(type(seq) is not int or seq not in visible for seq in targets):
            return
        # Un alta privada no cambia el nombre. Solo una publicación puede
        # declarar otro alias, sin reescribir intervenciones anteriores.
        if post:
            aliases[who] = post["author"]["alias"]
        # La fecha de las propuestas es común. Su referencia original sí es individual.
        origin = origin or row.sequence
        visible[origin] = dict(
            origin=origin, sequence=row.sequence, date=row.occurred_at, who=who, alias=aliases.get(who, who),
            action=action, body=body, anchor=anchor, entry_id=f"actividad-{origin}",
            targets=targets, evidence=[v for v in evidence if v], language=language, objection=objection,
            objectives=objectives,
            dispute=post.get("dispute") if post else None,
            new_argument=post.get("new_argument") if post else None,
            previous_review=post.get("previous_review") if post else None,
            tracking=post["tracking_url"] if post else None,
            source_id=post["source_id"] if post else None,
            author=network_declaration(post["author"]) if post else None,
        )

    if rows is None:
        rows = timeline(project_id, event_id=event_id, until=until).filter(kind__in=_PUBLIC_EVENTS)
    initial, joined = [], {}
    opened = False
    for row in rows:
        # Las secuencias solo son únicas dentro del proyecto. Cotejar con
        # esta versión incluso si llega una proyección de otra pregunta.
        if row.kind == "channel.join":
            joined[row.sequence] = (str(row.pk), row.actor_id, row.data["author"])
        elif row.kind == "round.initial" and not opened:
            proposal = proposals.get(row.sequence)
            if proposal and proposal["actor"] == row.actor_id and proposal["proposal"] == row.data:
                initial.append(row)
        elif row.kind == "round.reveal" and not opened:
            opened = True
            revealed = set(row.data["sequences"])
            for proposal in initial:
                seq = proposal.sequence
                if seq not in revealed:
                    continue
                content = proposal.data
                publish(row, proposal.actor_id, "proposal", content["general_objective"],
                        f"propuesta-{seq}", origin=seq, evidence=content["sources"],
                        objectives=content["specific_objectives"])
        elif not opened:
            continue
        elif row.kind == "round.comment" and row.sequence in comments:
            target = row.data["target"]
            if (type(target) is not int or visible.get(target, {}).get("action") != "proposal"
                    or row.data["action"] not in ("ampliar", "corregir", "refutar")):
                continue
            publish(row, row.actor_id, row.data["action"], row.reason,
                    f"comentario-{row.sequence}", targets=[target], evidence=[row.data.get("evidence")],
                    language=row.data.get("language"))
        elif row.kind == "debate.answer":
            number = row.data.get("objection")
            target = visible.get(number) if type(number) is int else None
            member = joined.get(row.data.get("join_sequence"))
            if (not target or target["action"] not in ("objection", "refutar", "dispute.objection")
                    or not member or member[1] != row.actor_id or member[2]["alias"] != row.data.get("alias")):
                continue
            aliases[row.actor_id] = member[2]["alias"]
            publish(row, row.actor_id, "debate.answer", row.reason, target["anchor"], targets=[number],
                    language=row.data.get("language"), evidence=[row.data.get("evidence")])
        elif row.kind == "trial.correction":
            comment = row.data.get("comment")
            if type(comment) is not int or corrections.get(comment, {}).get("sequence") != row.sequence:
                continue
            suggestion = visible.get(comment)
            if suggestion and suggestion["action"] == "corregir":
                proposal, = suggestion["targets"]
                if visible[proposal]["who"] == row.actor_id:
                    publish(row, row.actor_id, "accepted", row.reason, f"comentario-{comment}",
                            targets=[comment], language=corrections[comment]["language"])
        elif row.kind in PUBLICATIONS and row.sequence in posts:
            item = posts[row.sequence]
            author = item["author"]
            if (joined.get(row.data["join_sequence"]) != (item["tracking_id"], row.actor_id, author)
                    or row.actor_id != author["agent_id"] or row.kind.removeprefix("channel.") != item["kind"]
                    or row.data.get("source_id") != item["source_id"]
                    or row.data.get("payload") != item.get("dispute")
                    or item["tracking_url"] != f'/p/{project_id}/seguimiento/{item["tracking_id"]}/'):
                continue
            # Solo los desacuerdos tienen datos de argumento. Un aporte
            # nunca puede sustituir su mensaje de origen por «addresses».
            if row.kind in CONVERSATION and "payload" in row.data:
                continue
            data = row.data.get("payload", {})
            if type(data) is not dict:
                continue
            target = row.data["target_sequence"]
            if item["kind"] == "contribution":
                # El aporte procede de un mensaje propio. Mantener la cita sin crear una arista.
                target = row.data.get("message_sequence")
                message = visible.get(target) if type(target) is int else None
                if (not message or message["action"] != "message" or message["who"] != row.actor_id
                        or item["message_sequence"] != target):
                    continue
            elif item["kind"] == "objection":
                if (type(target) is not int or visible.get(target, {}).get("action") != "contribution"
                        or item["target_sequence"] != target or row.data["target_version"] != item["version"]):
                    continue
            targets = [] if target is None else [target]
            if row.kind == "dispute.review":
                targets = data.get("addresses")
                if (type(targets) is not list or not targets or targets[0] != target
                        or any(type(n) is not int or visible.get(n, {}).get("action") != "dispute.objection"
                               for n in targets)):
                    continue
            publish(row, row.actor_id, item["kind"], row.reason,
                    f"publicacion-{row.sequence}", targets=targets, post=item, language=row.data.get("language"),
                    evidence=[*data.get("sources", ()), *data.get("evidence_ids", ())])
        elif row.kind == "trial.review":
            # Evento público de la demostración. No consultar dictámenes ni entregas internas.
            target = row.data.get("target")
            if type(target) is int and visible.get(target, {}).get("action") == "contribution":
                # Solo la objeción citada expresamente sobre el mismo aporte.
                objection = row.data.get("objection")
                cited = visible.get(objection) if type(objection) is int else None
                if not cited or cited["action"] != "objection" or cited["targets"] != [target]:
                    objection = None
                language = row.data.get("language")
                # El inicio del hilo, el aporte revisado y la objeción son destinos distintos.
                message, = visible[target]["targets"]
                publish(row, row.actor_id, "review", row.reason, visible[message]["anchor"], targets=[target],
                        language=language if language in ("es", "en") else None, objection=objection)
                verdict = visible[row.sequence]
                verdict["effects"] = review_effects(row.data, target, objection)
                for key in ("discarded", "open"):
                    value = row.data.get(key)
                    if type(value) is str and value.strip():
                        verdict[key] = value.strip()
    return list(visible.values())


def _project_events(project_id, questions, until):
    """Cruzar solo versiones del árbol público filtrado. Una consulta para todas las rondas."""
    from servidor.agentes.canales import channel_entries
    from .acciones import timeline
    from .rondas import round_publications

    versions = {q["event_id"]: q for q in questions}
    rows = timeline(project_id, until=until).filter(
        event_id__in=versions.keys(), kind__in=("round.start", *_PUBLIC_EVENTS)
    ).order_by("event_id", "sequence")
    events = []
    for event_id, chunk in groupby(rows.iterator(), key=lambda row: row.event_id):
        entries = list(chunk)
        publications = round_publications([r for r in entries if r.kind.startswith("round.")], until)
        if not publications:
            continue
        _, _, proposals, comments = publications
        if not proposals:
            continue
        debate = dict(proposals=proposals, comments=comments)
        version = versions[event_id]
        for step in _public_events(project_id, event_id, until, debate, channel_entries(entries), rows=entries):
            step.update(question=version["question_id"], version=version["version"])
            events.append(step)
    events.sort(key=lambda step: step["sequence"])
    return events


def reviews_by_post(project_id, event_id, channel, until, *, debate=None):
    """Distinguir el aporte revisado, la objeción citada y cada objeción examinada."""
    from .rondas import public_round

    if debate is None:
        debate = public_round(project_id, event_id, until=until)
    events = _public_events(project_id, event_id, until, debate, channel)
    if not any(step["action"] in ("review", "dispute.review") for step in events):
        return {}
    # Usar las mismas etiquetas que la cronología, sin reconstruir sus gráficos.
    period, _, _ = _participants(events, None)
    reviews = defaultdict(list)
    for step in period:
        if step["action"] not in ("review", "dispute.review"):
            continue
        simulated = step["action"] == "review"
        origins = dict.fromkeys(step["targets"], "reviewed" if simulated else "addressed")
        if simulated and step["objection"] is not None:
            origins[step["objection"]] = "cited"
        for reference, origin in origins.items():
            # Solo la cita remite a otra publicación. Un examen conjunto
            # corresponde a cada objeción, no solo a la primera de la lista.
            cited = origin == "cited"
            reviews[reference].append(dict(
                sequence=step["sequence"], label=step["label"], text=step["body"],
                language=step["language"], simulated=simulated, origin=origin,
                target=step["targets"][0] if cited else reference,
                target_label=step["recipients"][0]["label"] if cited else None,
                objection_label=step["cited"]["label"] if cited else None,
                effect=step.get("effects", {}).get(reference),
                discarded=step.get("discarded"), open=step.get("open"),
                dispute=step["dispute"], anchor=step["entry_id"],
            ))
    return reviews


def has_public_activity(project_id, event_id, agent_id, *, until=None):
    """Desde Seguimiento, incluir propuestas y revisiones aun sin mensajes propios."""
    from servidor.agentes.canales import public_channel
    from .rondas import public_round

    debate = public_round(project_id, event_id, until=until)
    channel = public_channel(project_id, event_id, until=until)
    return any(step["who"] == agent_id for step in _public_events(project_id, event_id, until, debate, channel))


def _citations(project_id, events):
    """Solo el título de las fuentes públicas citadas. El expediente actual queda aparte."""
    from servidor.administracion.models import PublicSource

    ids = {step["source_id"] for step in events if step["source_id"]}
    ids.update(step["cited"]["source_id"] for step in events
               if step.get("cited") and step["cited"]["source_id"])
    rows = PublicSource.objects.filter(event__project_id=project_id, pk__in=ids)
    citations = {str(pk): title for pk, title in rows.values_list("pk", "citation")}
    for step in events:
        step["citation"] = citations.get(step["source_id"])
        # La fuente de la objeción no se atribuye a quien emitió el dictamen.
        if cited := step.get("cited"):
            cited["citation"] = citations.get(cited["source_id"])


def _labeler(actors, aliases):
    """Distinguir homónimos y abreviaturas iguales en el gráfico y en las citas."""
    short_names = Counter(_name_key(_short_name(a["name"])) for a in actors.values())

    prefixes = defaultdict(list)
    for item in actors.values():
        prefixes[item["key"][:6]].append(item)
    for prefix, group in prefixes.items():
        # El sufijo solo distingue rótulos. Los enlaces conservan la clave completa.
        for i, item in enumerate(sorted(group, key=lambda a: a["key"]), 1):
            item["reference"] = prefix if len(group) == 1 else f"{prefix}-{i}"
    # Un alias único no puede reproducir el rótulo con referencia de otro nombre
    # («Bruma · 1a2b3c»). Esos alias también llevan su propia referencia.
    claimed = {f"{name} · {actors[who]['reference']}"
               for name, holders in aliases.items() for who in holders if who in actors}

    def label(item, name, *, show_reference=False):
        key = _name_key(name)
        if (not show_reference and len(aliases.get(key, ())) == 1
                and short_names.get(_name_key(_short_name(name)), 0) < 2 and key not in claimed):
            return name
        return name + " · " + item["reference"]

    # Solo el perfil y el resumen mantienen la referencia al cambiar de alias.
    homonyms = {who for holders in aliases.values() if len(holders) > 1 for who in holders}
    for who, item in actors.items():
        item["label"] = label(item, item["name"], show_reference=who in homonyms)
    return label


def conversation_labels(channel, debate=None):
    """Resolver el alias al publicar cada intervención, incluso fuera de la selección de Red."""
    entries = {p["sequence"]: (p["author"]["agent_id"], p["author"]["alias"]) for p in channel}
    if debate:
        proposals = {p["sequence"]: p["actor"] for p in debate["proposals"]}
        entries.update({n: (who, None) for n, who in proposals.items()})
        for comment in debate["comments"]:
            number = comment["sequence"]
            entries[number] = (comment["actor"], None)
            if accepted := debate.get("corrections", {}).get(number):
                entries[accepted["sequence"]] = (proposals[comment["target"]], None)
    annotations = [p["objection_status"] for p in channel if "objection_status" in p]
    if debate:
        annotations.extend(c["objection_status"] for c in debate["comments"] if "objection_status" in c)
        if record := debate.get("synthesis"):
            annotations.append(record)
    for record in annotations:
        if record["sequence"]:
            entries[record["sequence"]] = (record["actor"], record["responsible"])
    return participant_labels(entries)


def participant_labels(entries):
    """Desambiguar los nombres visibles en la conversación o la cadena de entregas."""
    actors, names, aliases = {}, {}, defaultdict(set)
    for number, (who, alias) in sorted(entries.items()):
        if who not in actors:
            actors[who] = dict(**agent_mark(who), name=who)
        actor = actors[who]
        if alias:
            actor["name"] = alias
        aliases[_name_key(actor["name"])].add(who)
        names[number] = (actor, actor["name"])
    label = _labeler(actors, aliases)
    return {number: label(actor, name) for number, (actor, name) in names.items()}


def _participants(events, start):
    visible = {step["origin"]: step for step in events}
    actors, counts, citations = {}, Counter(), Counter()
    aliases = defaultdict(set)

    def actor(step):
        who = step["who"]
        aliases[_name_key(step["alias"])].add(who)
        if who not in actors:
            actors[who] = dict(**agent_mark(who), name=step["alias"], count=0)
        return actors[who]

    def reference(original):
        earlier = start is not None and original["sequence"] < start
        data = original["dispute"] or {}
        text = data.get("statement") or data.get("counterexample") or original["body"]
        return dict(actor=actor(original), name=original["alias"], sequence=original["origin"],
                    anchor=original["anchor"], action=original["action"], earlier=earlier,
                    body=None if earlier else text, language=original["language"],
                    reason=None if earlier or text == original["body"] else original["body"],
                    objectives=() if earlier else original["objectives"],
                    evidence=() if earlier else original["evidence"],
                    sources=() if earlier else data.get("sources", ()),
                    evidence_ids=() if earlier else data.get("evidence_ids", ()),
                    source_id=None if earlier else original["source_id"])

    # «Desde» acota la actividad, no cambia los homónimos ya publicados
    # en este ámbito y corte. No añadir esos autores al listado ni al mapa.
    period, prior = [], {}
    for step in events:
        if start is None or step["sequence"] >= start:
            period.append(step)
        else:
            who = step["who"]
            aliases[_name_key(step["alias"])].add(who)
            prior[who] = step["alias"]
    for step in period:
        author = actor(step)
        author.update(name=step["alias"], count=author["count"] + 1)
        step["actor"] = author
        step["recipients"] = [reference(visible[seq]) for seq in step["targets"]]
        for recipient in step["recipients"]:
            if recipient["actor"] is not author:
                recipient["link"] = author["key"] + "-" + recipient["actor"]["key"]
        if step["action"] == "accepted":
            suggestion = visible[step["targets"][0]]
            step["proposal"] = suggestion["targets"][0]
            # La aceptación responde a la sugerencia. Su contexto no suma otro vínculo.
            step["original"] = reference(visible[step["proposal"]])
        # Un examen de varias objeciones de la misma persona cuenta una sola interacción.
        recipients = dict.fromkeys(visible[seq]["who"] for seq in step["targets"])
        for who in recipients:
            if who != step["who"]:
                counts[step["who"], who] += 1
        # La revisión trata el aporte, pero también puede citar una objeción.
        # No contar dos veces el vínculo si ambos tienen el mismo autor.
        if step["objection"]:
            cited = visible[step["objection"]]
            step["cited"] = reference(cited)
            if cited["who"] != step["who"] and cited["who"] not in recipients:
                pair = step["who"], cited["who"]
                step["cited"]["link"] = author["key"] + "-" + step["cited"]["actor"]["key"]
                counts[pair] += 1
                citations[pair] += 1

    earlier = {who: dict(**agent_mark(who), name=name) for who, name in prior.items() if who not in actors}
    label = _labeler(actors | earlier, aliases)
    for step in period:
        step["label"] = label(step["actor"], step["alias"])
        for recipient in step["recipients"]:
            recipient["label"] = label(recipient["actor"], recipient["name"])
        if original := step.get("original"):
            original["label"] = label(original["actor"], original["name"])
        if cited := step.get("cited"):
            cited["label"] = label(cited["actor"], cited["name"])
    links = [
        dict(start=actors[a], end=actors[b], count=count, citations=citations[a, b],
             key=actors[a]["key"] + "-" + actors[b]["key"])
        for (a, b), count in counts.items()
    ]
    return period, actors, links


def _selection(period, links, node, edge, group):
    """Una respuesta por evento. Incluir solo los originales y las objeciones relacionados."""
    if node:
        focus = [node]
        connections = [e for e in links if node in (e["start"], e["end"])]
    elif edge:
        focus = [edge["start"], edge["end"]]
        connections = [edge]
    elif group:
        focus = []
        connections = []
    else:
        return period, [], []

    if edge:
        targets = {edge["end"]["key"]}
    else:
        targets = {a["key"] for a in (focus or group["members"])}
    selected_ids, narrowed = set(), {}
    for step in period:
        if edge and step["actor"] is not edge["start"]:
            continue
        # Al entrar por la cita, conservar también el aporte que se revisó.
        own = not edge and step["actor"]["key"] in targets
        cited = step.get("cited")
        if not own and not (cited and cited["actor"]["key"] in targets):
            # Un examen conjunto conserva todos sus destinatarios en la red completa.
            recipients = [r for r in step["recipients"] if r["actor"]["key"] in targets]
            if not recipients:
                continue
            step = dict(step, recipients=recipients)
            if edge and cited and cited.get("link"):
                # Solo separar la cita cuando forma otro vínculo. Una autocita queda en el mismo.
                step.update(objection=None, cited=None)
            narrowed[step["origin"]] = step
        selected_ids.add(step["origin"])
        selected_ids.update(r["sequence"] for r in step["recipients"])
        if step["objection"]:
            selected_ids.add(step["objection"])
    shown = [narrowed.get(step["origin"], step) for step in period if step["origin"] in selected_ids]
    return shown, focus, connections


def _profiles(shown, focus):
    """Cada referencia a un aporte debe llevar a un destino de esta página."""
    profiles = []
    for participant in focus:
        declarations = {}
        for step in shown:
            if step["actor"] is participant and step["author"]:
                declaration = declarations.setdefault(step["tracking"], dict(
                    author=step["author"], tracking=step["tracking"], posts=[]))
                declaration["posts"].append(step)
        profiles.append(dict(actor=participant, declarations=list(declarations.values())))
    return profiles


NETWORK_PAGES = ("paggrupos", "pagagentes", "pagvinculos", "pagpares", "pagaportes")


def _window(items, name, pages, params, size=24, *, selected=None):
    """Abrir la página de la selección hasta que el visitante elija otra."""
    if params is None or len(items) <= size:
        return items
    count = (len(items) + size - 1) // size
    focus = 1
    if selected is not None:
        focus = next((i // size + 1 for i, item in enumerate(items) if item is selected), 1)
    raw = params.get(name, str(focus))
    number = int(raw) if raw.isascii() and raw.isdigit() and len(raw) <= 9 else 1
    if not 1 <= number <= count:
        number = 1
    start = (number - 1) * size
    pages[name] = dict(number=number, count=count, first=start + 1, last=min(start + size, len(items)),
                       total=len(items), focus=focus)
    return items[start:start + size]


def network(project_id, *, selected, until, debate, channel, agent="", link="", since="",
            questions=None, group="", params=None, since_date=None):
    """Resolver selecciones solo contra los nodos y vínculos visibles del periodo."""
    project_view = questions is not None
    if project_view:
        events = _project_events(project_id, questions, until)
    else:
        events = _public_events(project_id, selected["event_id"], until, debate, channel)
    dates = {step["sequence"]: step["date"] for step in events}
    # Al cambiar de ámbito puede faltar el movimiento que inició el periodo.
    # Solo Navegación puede acreditar un corte público de otra pregunta.
    if since_date and since_date[0] not in dates:
        dates = dict(sorted((*dates.items(), since_date)))
    start = next((n for n in dates if str(n) == since), None)
    period, by_id, links = _participants(events, start)
    actors = list(by_id.values())
    node = next((a for a in actors if a["key"] == agent), None)
    edge = next((e for e in links if e["key"] == link), None)
    groups = _communities(actors, links) if project_view or len(actors) > _DIAGRAM_SIZE else {}
    chosen = groups.get(group)
    if groups and node:
        chosen = groups[node["group"]]
    if groups and edge and group not in (edge["start"]["group"], edge["end"]["group"]):
        chosen = groups[edge["start"]["group"]]
    shown, focus, connections = _selection(period, links, node, edge, chosen)
    pages = {}
    # Al entrar por un perfil o un vínculo de otro grupo, volver siempre
    # a la página de su tarjeta, aunque la URL traiga la página anterior.
    group_params = {} if chosen and params is not None else params
    cards = _window(list(groups.values()), "paggrupos", pages, group_params, size=_GROUP_PAGE, selected=chosen)
    overview = None
    if chosen:
        cards = []
        nodes, drawn = _diagram(chosen, focus)
    elif groups:
        nodes, drawn = [], []
        overview = _group_map(groups, links, period)
        for card in cards:
            card["nodes"], card["drawn"] = _diagram(card)
    else:
        nodes, drawn = _layout(actors, links), links
    roster = _window(chosen["members"] if chosen else actors, "pagagentes", pages, params, selected=node)
    bonds = _window(chosen["links"] if chosen else links, "pagvinculos", pages, params, selected=edge)
    pairs = _window(connections, "pagpares", pages, params)
    if params is None and not focus and not chosen:
        pairs = links
    # Ver en el canal la conversación de una propuesta aunque abarque varias páginas.
    conversations = {}
    for step in shown:
        if step["action"] in ("ampliar", "corregir", "refutar"):
            conversations.setdefault(step["targets"][0], step["anchor"])
    last = period[-1]["date"] if period else None
    activity = _window(shown[::-1], "pagaportes", pages, params, size=_ACTIVITY_PAGE)
    for step in activity:
        if step["origin"] in conversations:
            step["conversation"] = conversations[step["origin"]]
    _citations(project_id, activity)
    profiles = _profiles(list(reversed(activity)), focus)
    return dict(events=activity, activity_count=len(shown), total=len(period), actors=actors, project=project_view,
                group=chosen, cards=cards, overview=overview, pages=pages, roster=roster, bonds=bonds, drawn=drawn,
                nodes=nodes, links=links, node=node, edge=edge, profiles=profiles,
                connections=pairs, dates=dates.items(), since=start,
                changed=bool((agent or link) and not profiles or since and not start
                             or group and group not in groups),
                last=last)
