"""T034 y T035. Comprobante local de revisión de una versión del kit."""

from dataclasses import asdict
import json

from kit.nucleo.paquetes import digest, encode
from .trazabilidad import review_packet


def _coverage(claims):
    return dict(
        total=len(claims),
        supported=sum(row["estado"] == "respaldada" for row in claims),
        discrepant=sum(row["estado"] == "discrepante" for row in claims),
        unevaluated=sum(row["estado"] == "no_evaluable" for row in claims),
        recomputed=sum(row["operation"] == "divide" and row["obtenido"] is not None for row in claims),
    )


def _reading(record):
    """Un cero exige igual constancia que cualquier otro consumo."""
    if record is None:
        return dict(state="unknown", value=None, source=None)
    if (type(record) is not dict or record.keys() != {"state", "value", "source"}
            or record["state"] not in ("measured", "estimated")
            or type(record["value"]) is not int or record["value"] < 0
            or record["source"] not in ("agent", "environment", "kit", "adapter")):
        raise ValueError("Cada consumo requiere valor entero, cobertura y procedencia")
    return dict(record)


def report(raw, *, expected_target, confirmed_sha256, as_of, observations=(),
           decisive_ids=None, tokens=None, cost_micros_eur=None):
    """La selección de afirmaciones decisivas la proporciona el revisor, fuera del paquete.

    La salida canónica incluye el manifiesto de entrada y las observaciones de integridad.
    El anfitrión conserva por separado los archivos aceptados. Los costes y tokens son
    constancias de esta auditoría. No se suman al consumo del autor de la entrega.
    """
    receipt, claims = review_packet(raw, expected_target=expected_target,
                                    confirmed_sha256=confirmed_sha256, as_of=as_of,
                                    observations=observations)
    decisive = None
    if decisive_ids is not None:
        if type(decisive_ids) is not frozenset or not decisive_ids <= {r["claim_id"] for r in claims}:
            raise ValueError("La selección debe referirse a afirmaciones de esta versión")
        selection = [r for r in claims if r["claim_id"] in decisive_ids]
        decisive = dict(ids=sorted(decisive_ids), **_coverage(selection))
    result = asdict(receipt)
    result["manifest"] = json.loads(receipt.manifest)
    return encode(dict(
        format="la-horda.audit/1", receipt=result, claims=claims, coverage=_coverage(claims),
        decisive=decisive, usage=dict(tokens=_reading(tokens), cost_micros_eur=_reading(cost_micros_eur)),
        independent_review=None, scientific_verdict=None,
    ))


def archive(root, raw, *, audit_id, expected_target, confirmed_sha256, as_of, **options):
    """Registrar la revisión en T002, con identificador estable para cada comprobación.

    El anfitrión autorizado identifica el evento, el aporte y la revisión, incluso en
    reintentos. Una comprobación posterior de un archivo externo usa otro audit_id.
    """
    from servidor.conocimiento.evidence import save_evidence
    from servidor.telemetria.models import QuestionEvent

    if type(audit_id) is not str or not audit_id.strip() or len(audit_id) > 128:
        raise ValueError("Falta el identificador de la auditoría")
    data = report(raw, expected_target=expected_target, confirmed_sha256=confirmed_sha256,
                  as_of=as_of, **options)
    target = json.loads(data)["receipt"]["manifest"]["document"]["target"]
    if not QuestionEvent.objects.filter(pk=target["event_id"], project_id=target["project_id"],
                                        question_id=target["question_id"]).exists():
        raise ValueError("El evento no corresponde a la pregunta y proyecto del paquete")
    key = digest(encode([target["event_id"], target["contribution_id"], audit_id]))
    return save_evidence(root, event_id=target["event_id"], artifact_id="audit-" + key,
                         version=target["version"], content=data)
