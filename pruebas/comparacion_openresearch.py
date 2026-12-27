"""I06. Dos entregas ficticias de P30. No se invoca orx ni se consulta un almacén."""
from dataclasses import asdict
import json

from kit.adaptadores.openresearch import Selection, _table, compare, import_completed
from kit.nucleo.paquetes import Artifact, approval, prepare
from pruebas.paquete_case import review_tariff
from servidor.integridad.trazabilidad import review_packet


HEADER = b"ID         STATUS     EXPERIMENT     COMMIT    DURATION    UPDATED\n"
ROW = b"r2         done       Sala oeste     1a2b3c4   2m          3h ago\n"
SCOPE = Selection("demo", "exp-7", "r2", "1a2b3c4" + "a" * 33)
CUT = "2030-06-05T19:00:00Z"


def selection(project="01", event="E30", *, supplied=False, claim="60", previous=None, record=None):
    doc, files = review_tariff(project, event, supplied=supplied, previous=previous)
    doc["method"]["code_version"] = SCOPE.commit
    doc["run"].update(project=SCOPE.project, experiment=SCOPE.experiment, run_id=SCOPE.run_id)
    doc["claims"][0]["value"] = claim
    files.extend([
        Artifact("AP", "table", "1", "anexo", "observed", False, b"anexo no autorizado"),
        Artifact("BIT", "log", "1", "personal", "declared", False, b"registro privado"),
    ])
    allowed = {"E124", "TAB", "OUT"}
    if supplied:
        allowed.add("E123")
    approvals = frozenset(approval(doc["target"], item) for item in files if item.artifact_id in allowed)
    if record is None:
        record = _table(SCOPE, (HEADER + ROW).decode())
    universal = prepare(doc, files, approved=approvals)
    imported = import_completed(record, doc, files, approved=approvals)
    return doc["target"], universal, imported


def packet(target, preview):
    return dict(raw=preview.release(confirmed_sha256=preview.sha256), expected_target=target,
                confirmed_sha256=preview.sha256, as_of=CUT)


def comparison():
    record = _table(SCOPE, (HEADER + ROW).decode())
    target, universal, imported = selection(record=record)
    result = compare(universal, imported)
    deliveries = {}
    for name, preview in (("universal", universal), ("openresearch_simulated", imported)):
        receipt, claims = review_packet(**packet(target, preview))
        manifest = json.loads(receipt.manifest)
        document = manifest["document"]
        deliveries[name] = dict(
            run=document["run"], method=document["method"],
            manifest_sha256=receipt.manifest_sha256, packet_sha256=receipt.packet_sha256,
            limitations=[i for i in document["incidents"] if i["kind"] == "limitation"],
            inventory=manifest["inventory"], omissions=manifest["omissions"],
            pending=[asdict(p) for p in receipt.pending], claims=claims,
            checks=[dict(artifact_id=r.artifact_id, availability=r.availability, integrity=r.integrity,
                         observed_size=r.observed_size, observed_sha256=r.observed_sha256)
                    for r in receipt.rows if r.storage != "omitted"])
    for section in ("checks", "pending", "claims", "method"):
        result[section + "_equal"] = deliveries["universal"][section] == deliveries["openresearch_simulated"][section]
    return dict(simulated=True, native_query=False, target=target, as_of=CUT, declared=asdict(SCOPE),
                observed_prefix=record.observed_prefix, source=record.source,
                comparison=result, deliveries=deliveries)


if __name__ == "__main__":
    print(json.dumps(comparison(), sort_keys=True, ensure_ascii=False, indent=2))
