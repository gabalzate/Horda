"""T033. Preparación sin red del extracto documental de T009. No consulta orx."""
import json

from kit.adaptadores.openresearch import extract_metrics
from kit.nucleo.paquetes import Artifact, approval, prepare

SOURCE = ("https://github.com/alphaXiv/OpenResearch/blob/main/"
          "demo/nanochat/evidence/evaluation-metrics.json")
DATE = "2026-12-15"
FIELDS = ("/baseEvaluation/validationBpb", "/final/baseValidationBpb", "/final/sftValidationBpb")
# Tres valores transcritos. El documento completo y su huella no están disponibles.
SELECTED = (b'{"baseEvaluation":{"validationBpb":1.119301},'
            b'"final":{"baseValidationBpb":1.165758,"sftValidationBpb":0.7389}}')


def documentary():
    excerpt = extract_metrics(SELECTED, paths=FIELDS, source_url=SOURCE, consulted_at=DATE,
                              authorized=True)
    target = dict(project_id="documentacion", event_id="lectura-1", question_id="T009",
                  contribution_id="extracto", version=1, previous_sha256=None)
    plan = dict(question="¿Qué valores de validación constan en el ejemplo público?",
                hypothesis="La salida contiene varias medidas de validación.",
                criterion="Conservar cada ruta y su valor en bits por byte.",
                registered_at=None, deadline=None, provenance="declared")
    method = dict(description="Transcripción y lectura de tres campos del documento publicado.",
                  parameters="Rutas recogidas en el inventario T009", environment="Lectura local",
                  code_version=None, provenance="declared")
    run = dict(origin="documentary", project=None, experiment=None, run_id=None, started_at=None,
               finished_at=None, status="documentary", analysis="documentary", attempts=None,
               history="unavailable")
    sources = [dict(artifact_id="extracto", reference=SOURCE, units="BPB", version=DATE,
                    provenance="observed")]
    incidents = [
        dict(kind="limitation", reason="La rama de origen puede cambiar. Se transcribieron tres campos.",
             effect="La huella identifica solo el extracto. No se recalculó ninguna métrica."),
        dict(kind="missing_history", reason="Se desconocen revisión, manifiesto original e intentos.",
             effect="No se puede vincular esta lectura a un registro nativo verificado."),
    ]
    values = json.loads(excerpt)["values"]
    claims = [dict(claim_id=f"bpb-{i}", kind="number", artifact_id="extracto",
                   locator=field, value=values[field], unit="BPB", operation="lookup",
                   rounding="none") for i, field in enumerate(FIELDS, 1)]
    document = dict(target=target, plan=plan, inputs=sources, method=method, run=run,
                    incidents=incidents, claims=claims)
    files = [
        Artifact("extracto", "document", DATE, "extracto.json", "observed", True, excerpt),
        Artifact("manifiesto", "document", "unknown", "manifiesto", "unavailable", False,
                 None, "not_supplied"),
        Artifact("original", "result", "unknown", "salida", "unavailable", False,
                 None, "not_supplied"),
    ]
    return prepare(document, files, approved=frozenset([approval(target, files[0])]))


if __name__ == "__main__":
    preview = documentary()
    print(json.dumps(dict(manifest=json.loads(preview.manifest), manifest_sha256=preview.sha256),
                     ensure_ascii=False, indent=2))
