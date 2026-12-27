"""I15. Sobres privados de Sol para la misma P1 del recorrido de §17.2."""
from kit.adaptadores.openresearch import Selection, _table, import_completed
from kit.nucleo.paquetes import Artifact, approval, prepare
from pruebas.comparacion_openresearch import HEADER, packet
from pruebas.paquete_case import trial_packet, trial_tariff
from servidor.integridad.trazabilidad import review_packet


def room_selection(price, annex, run_id, *, claim="6"):
    """a1 documenta el precio. a2 añade la duración validada y el cálculo de 2029."""
    event = price.event
    if (event.question_id != "P1" or annex.event_id != event.pk or price.pk == annex.pk
            or price.passage != "12 euros por turno" or annex.passage != "Cada turno dura dos horas."
            or "2029" not in price.citation or "2029" not in annex.citation):
        raise ValueError("Faltan la tarifa y el anexo de 2029 de esta sala")
    first = trial_packet(price, contribution_id="aporte")
    target = dict(project_id=event.project_id, event_id=event.pk, question_id="P1",
                  contribution_id="aporte", version=2, previous_sha256=first.sha256)
    scope = Selection(event.project_id, "unidades", run_id, "1a2b3c4" + "a" * 33)
    record = _table(scope, HEADER.decode() + f"{run_id}  done  Sala de ensayo  1a2b3c4  1s  1h ago\n")
    tariff = trial_tariff(price)
    duration = Artifact(str(annex.pk), "document", "2029", "anexo.txt", "declared", True,
                        annex.passage.encode())
    table = Artifact("TAB", "input", "1", "turno.csv", "declared", True,
                     b"oferta,importe,horas,unidad\nB,12,2,EUR\n")
    document = dict(
        target=target,
        plan=dict(question=event.text, hypothesis="Se cobra por turno.", criterion="Contrastar la duración con H04.",
                  registered_at=None, deadline=None, provenance="declared"),
        inputs=[dict(artifact_id=item.artifact_id, reference=reference, units=unit,
                     version=item.version, provenance=item.origin)
                for item, reference, unit in ((tariff, price.citation, "EUR por turno"),
                                              (duration, annex.citation, "horas"),
                                              (table, f"{price.pk} y H04 {annex.pk}", "EUR, horas"))],
        method=dict(description="Dividir el importe por las horas del turno.", parameters="Fila B, 2029",
                    environment="Ensayo local", code_version=scope.commit, provenance="declared"),
        run=dict(origin="kit", project=scope.project, experiment=scope.experiment, run_id=scope.run_id,
                 started_at=None, finished_at=None, status="completed", attempts=1,
                 analysis="exploratory", history="declared"),
        incidents=[],
        claims=[dict(claim_id="coste", kind="number", artifact_id="TAB", locator="B/importe,B/horas",
                     value=claim, unit="EUR/h", operation="divide", rounding="exact")])
    files = [tariff, duration, table]
    approved = frozenset(approval(target, item) for item in files)
    universal = prepare(document, files, approved=approved)
    imported = import_completed(record, document, files, approved=approved)
    return first, target, universal, imported


def room_key(directory, project_id, version):
    return dict(root=directory / "evidencias-p1", artifact_id=f"sala-{project_id}-aporte", version=version)


def store_room_packets(directory, price, annex, run_id):
    """Confirmar antes de O09. Guardar los dos sobres fuera de la bandeja del cliente."""
    from servidor.conocimiento.evidence import save_evidence

    first, target, universal, imported = room_selection(price, annex, run_id)
    receipt, (claim,) = review_packet(**packet(target, imported))
    if receipt.pending or claim["estado"] != "respaldada" or universal.files != imported.files:
        raise ValueError("El paquete no respalda el cálculo de la sala")
    refs = []
    for version, preview in enumerate((first, imported), 1):
        ref = preview.source_reference(str(price.pk), confirmed_sha256=preview.sha256)
        raw = preview.release(confirmed_sha256=ref["manifest_sha256"])
        save_evidence(**room_key(directory, target["project_id"], version), event_id=price.event_id, content=raw)
        refs.append(ref)
    return tuple(refs)
