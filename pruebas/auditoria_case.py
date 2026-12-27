"""T034–T035. Comparar una recepción completa, una ausencia, un cambio y una cifra incorrecta."""

from base64 import b64encode
import json

from kit.nucleo.paquetes import approval, encode, prepare
from pruebas.paquete_case import approved_tariff, tariff
from servidor.integridad.auditoria import report

AT = "2030-06-05T19:00:00Z"


def selection(preview):
    return dict(expected_target=json.loads(preview.manifest)["document"]["target"],
                confirmed_sha256=preview.sha256, as_of=AT, decisive_ids=frozenset(["c1"]))


def changes():
    first = approved_tariff()
    raw = first.release(confirmed_sha256=first.sha256)
    yield "original", first, raw
    missing = json.loads(raw)
    del missing["files"]["TAB"]
    yield "ausencia", first, encode(missing)
    changed = json.loads(raw)
    altered = dict(first.files)["TAB"].replace(b"240", b"244")
    changed["files"]["TAB"] = b64encode(altered).decode("ascii")
    yield "alteracion", first, encode(changed)
    document, files = tariff(previous=first.sha256)
    document["claims"][0]["value"] = "61"
    approved = frozenset(approval(document["target"], item) for item in files)
    second = prepare(document, files, approved=approved)
    yield "cifra", second, second.release(confirmed_sha256=second.sha256)


def exercise():
    for name, preview, raw in changes():
        result = json.loads(report(raw, **selection(preview)))
        receipt = result["receipt"]
        item = next(row for row in receipt["rows"] if row["artifact_id"] == "TAB")
        claim = result["claims"][0]
        yield dict(caso=name, manifiesto=receipt["manifest_sha256"], sobre=receipt["packet_sha256"],
                   version=receipt["manifest"]["document"]["target"]["version"],
                   archivo=item["availability"], integridad=item["integrity"],
                   declarado=claim["value"], obtenido=claim["obtenido"], estado=claim["estado"],
                   pendientes=[row["action"] for row in receipt["pending"]],
                   decisivas=result["decisive"])


if __name__ == "__main__":
    print("La Horda · P30 · Ensayo de integridad · EUR por hora")
    print(f"{'Caso':<12} {'Archivo':<12} {'Huella':<12} {'Cifra':>6} {'Cálculo':>8}  Respaldo")
    availability = {"available": "presente", "missing": "ausente"}
    integrity = {"match": "coincide", "mismatch": "difiere", "unchecked": "pendiente"}
    for row in exercise():
        print(f"{row['caso']:<12} {availability[row['archivo']]:<12} {integrity[row['integridad']]:<12} "
              f"{row['declarado']:>6} {row['obtenido'] or '—':>8}  {row['estado']}")
    print("El dictamen científico y la revisión independiente siguen pendientes.")
