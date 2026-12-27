"""Persistencia de auditorías del paquete común de T032."""
import json
from pathlib import Path
import sys

from pruebas.auditoria_case import changes, selection
from pruebas.portal_case import check, setup
from servidor.integridad.auditoria import archive


def exercise(root):
    from servidor.conocimiento.evidence import read_evidence
    from servidor.conocimiento.models import Evidence
    from servidor.investigacion.history import record_version

    record_version(event_id="E30", project_id="01", question_id="P30", version=1,
                   text="¿Cuánto cuesta la hora de B?", author_id="Sede", origin="Ensayo",
                   rule_id="R", rule_version=1, reason="Ejemplo de auditoría")
    root = root / "evidencias"
    recorded = []
    for scenario, preview, data in changes():
        audit_id = "revisor-1" if scenario in ("original", "cifra") else scenario
        options = dict(audit_id=audit_id, **selection(preview))
        saved = archive(root, data, **options)
        repeated = archive(root, data, **options)
        check.assertEqual((saved.pk, saved.digest), (repeated.pk, repeated.digest))
        recorded.append((saved, preview))
        if scenario == "alteracion":
            with check.assertRaises(ValueError):
                archive(root, data, **(options | dict(audit_id="revisor-1")))
    check.assertEqual(Evidence.objects.count(), 4)
    check.assertEqual(recorded[0][0].artifact_id, recorded[-1][0].artifact_id)
    for row, preview in recorded:
        saved = json.loads(read_evidence(root, artifact_id=row.artifact_id, version=row.version))
        receipt = saved["receipt"]
        check.assertEqual(receipt["manifest"], json.loads(preview.manifest))
        check.assertEqual(receipt["manifest_sha256"], preview.sha256)
        if row.version == 2:
            check.assertEqual(receipt["manifest"]["document"]["target"]["previous_sha256"],
                              recorded[0][1].sha256)
            check.assertEqual(saved["decisive"]["discrepant"], 1)
    print("4 comprobantes · 2 versiones · 4 reintentos sin duplicar")


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    setup(folder)
    exercise(folder)
