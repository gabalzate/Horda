"""Evidencia ficticia del ejemplo de tarifas de §16.5."""
from kit.nucleo.paquetes import Artifact, approval, digest, prepare


def tariff(project_id="01", event_id="E30", *, previous=None, table_id="TAB"):
    """P30 sobre la oferta B. Cada revisión produce otro manifiesto y otra autorización."""
    version = 2 if previous else 1
    target = dict(project_id=project_id, event_id=event_id, question_id="P30",
                  contribution_id="tarifas", version=version, previous_sha256=previous)
    plan = dict(question="¿Cuánto cuesta la hora utilizada en la oferta B?",
                hypothesis="Un turno completo cubre cuatro horas de uso.",
                criterion="Conservar el precio por turno y dividirlo entre las horas utilizadas.",
                deadline="2030-06-05T22:00:00Z", registered_at="2030-06-04T12:00:00Z",
                provenance="declared")
    inputs = [
        dict(artifact_id="E124", reference="Cláusula de cobro de B", units="EUR por turno",
             version="4", provenance="declared"),
        dict(artifact_id=table_id, reference="Oferta B y contraste A", units="EUR, horas",
             version="4", provenance="observed"),
    ]
    method = dict(description="Dividir el importe del turno entre el tiempo utilizado.",
                  parameters="Usos de 4 horas y 2 horas", environment="Aritmética decimal",
                  code_version="formula-1", provenance="declared")
    run = dict(origin="kit", project="sede-ensayo", experiment="unidades", run_id="calculo-01",
               started_at="2030-06-04T14:00:00Z", finished_at="2030-06-04T14:02:00Z",
               status="completed", attempts=2, analysis="planned", history="declared")
    incidents = [
        dict(kind="failed_attempt", reason="La primera tabla no indicaba la moneda.",
             effect="Se repitió el cálculo con la tabla que la especificaba."),
        dict(kind="negative_result", reason="Al reducir el uso a dos horas aumenta el precio efectivo.",
             effect="El precio de 60 EUR por hora solo corresponde a cuatro horas."),
    ]
    claims = [
        dict(claim_id="c1", kind="number", artifact_id=table_id, locator="B/importe,B/horas",
             value="60", unit="EUR/h", operation="divide", rounding="exact"),
        dict(claim_id="c2", kind="passage", artifact_id="E124", locator="cláusula 2",
             value="Se factura el turno completo.", unit="texto", operation="quote", rounding="none"),
    ]
    document = dict(target=target, plan=plan, inputs=inputs, method=method, run=run,
                    incidents=incidents, claims=claims)
    files = [
        Artifact("E124", "document", "4", "oferta-B.txt", "declared", True,
                 "Cláusula 2. Se factura el turno completo.\n".encode()),
        Artifact(table_id, "input", "4", "tarifas.csv", "observed", True,
                 b"oferta,importe,horas,unidad\nA,80,1,EUR\nB,240,4,EUR\n"),
        Artifact("OUT", "result", str(version), "resultado.csv", "observed", True,
                 b"horas,EUR_por_hora\n4,60\n2,120\n"),
    ]
    return document, files


def review_tariff(project_id, event_id, *, previous=None, supplied=True):
    """La reproducción de las dos ofertas necesita también la fuente horaria de A."""
    doc, files = tariff(project_id, event_id, previous=previous)
    doc["inputs"].append(dict(artifact_id="E123", reference="Cláusula horaria de A", units="EUR por hora",
                              version="4", provenance="declared"))
    files.append(Artifact("E123", "document", "4", "oferta-A.txt", "declared", True,
                          "Cláusula 1. Se facturan 80 EUR por hora.\n".encode() if supplied else None,
                          "not_supplied"))
    return doc, files


def approved_tariff(*args, **kwargs):
    document, files = tariff(*args, **kwargs)
    approved = frozenset(approval(document["target"], artifact) for artifact in files)
    return prepare(document, files, approved=approved)


def handoff_tariff(project_id, event_id, source_id, *, previous=None, contribution_id="tarifas", question_id="P30"):
    """Solo la tabla del destino está autorizada. La segunda versión cambia la cifra declarada."""
    doc, files = tariff(project_id, event_id, previous=previous, table_id=source_id)
    doc["target"].update(contribution_id=contribution_id, question_id=question_id)
    table, = (item for item in files if item.artifact_id == source_id)
    doc["inputs"] = [entry for entry in doc["inputs"] if entry["artifact_id"] == source_id]
    doc["claims"] = [claim for claim in doc["claims"] if claim["artifact_id"] == source_id]
    if previous:
        doc["claims"][0]["value"] = "61"
    preview = prepare(doc, [table], approved=frozenset({approval(doc["target"], table)}))
    return doc["target"], preview


def trial_tariff(source):
    return Artifact(str(source.pk), "document", "2029-v4", "turnos.txt", "declared", True,
                    source.passage.encode())


def trial_packet(source, *, contribution_id):
    """Versión documental anterior a la incorporación del anexo de H04."""
    event = source.event
    target = dict(project_id=event.project_id, event_id=event.pk, question_id=event.question_id,
                  contribution_id=contribution_id, version=1, previous_sha256=None)
    tariff = trial_tariff(source)
    document = dict(
        target=target,
        plan=dict(question=event.text, hypothesis="Se cobra por turno.", criterion="Identificar la unidad.",
                  deadline=None, registered_at=None, provenance="declared"),
        inputs=[dict(artifact_id=tariff.artifact_id, reference=source.citation, units="EUR por turno",
                     version=tariff.version, provenance="declared")],
        method=dict(description="Cotejar la unidad.", parameters="Tarifa de 2029", environment="Lectura",
                    code_version=None, provenance="declared"),
        run=dict(origin="kit", project=None, experiment=None, run_id=None, started_at=None, finished_at=None,
                 status="documentary", attempts=None, analysis="documentary", history="declared"),
        incidents=[], claims=[])
    return prepare(document, [tariff], approved=frozenset({approval(target, tariff)}))


def trial_reference(source):
    """Entrada documental de ensayo. En O09 solo se autoriza citar esta versión."""
    preview = trial_packet(source, contribution_id="tarifa-ensayo")
    return preview.source_reference(str(source.pk), confirmed_sha256=preview.sha256)


def exercise():
    from tempfile import TemporaryDirectory
    from pathlib import Path
    from servidor.conocimiento.evidence import save_evidence, read_evidence
    from servidor.investigacion.history import record_version

    record_version(event_id="E30", project_id="01", question_id="P30", version=1,
                   text="¿Cuánto cuesta la hora utilizada en la oferta B?", author_id="Sede",
                   origin="Demostración", rule_id="R", rule_version=1, reason="Ensayo")
    with TemporaryDirectory() as folder:
        root = Path(folder) / "evidencias"
        first = approved_tariff()
        second = approved_tariff(previous=first.sha256)
        for i, item in enumerate([first, second], 1):
            data = item.release(confirmed_sha256=item.sha256)
            key = dict(artifact_id="demo-tarifas", version=i)
            row = save_evidence(root, **key, event_id="E30", content=data)
            if row.digest != digest(data):
                raise AssertionError("Huella de almacenamiento incorrecta")
        for i, item in enumerate([first, second], 1):
            if read_evidence(root, artifact_id="demo-tarifas", version=i) != item.release(
                    confirmed_sha256=item.sha256):
                raise AssertionError("No se conservó la publicación original")
    print("2 versiones · 3 archivos por versión · 2 afirmaciones")


if __name__ == "__main__":
    import sys
    from pathlib import Path
    from pruebas.portal_case import setup
    setup(Path(sys.argv[1]))
    exercise()
