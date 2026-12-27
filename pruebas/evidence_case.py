"""Escenarios de ensayo con información ficticia y una base SQLite desechable."""

import json
import os
from pathlib import Path
import sys
from unittest import TestCase
from unittest.mock import patch

import django
from django.conf import settings
from django.core.management import call_command
from django.db import connection, IntegrityError, transaction
from django.db.models.deletion import ProtectedError


KEY = dict(artifact_id="A1", version=1)
FIRST = dict(KEY, event_id="E1", content=b"ensayo\x00\xff")
SECOND = dict(FIRST, version=2, event_id="E2", content=b"segunda muestra")

EMPTY = dict(artifact_id="A3", version=1, event_id="E1", content=b"")
PAGED = dict(artifact_id="A4", version=1, event_id="E2", content=bytes(range(256)) * 40)


def setup():
    from servidor.investigacion.history import record_version

    call_command("makemigrations", "conocimiento", check=True, dry_run=True, verbosity=0)
    call_command("migrate", verbosity=0)
    call_command("migrate", "conocimiento", "zero", verbosity=0)
    call_command("migrate", verbosity=0)
    for version in (1, 2):
        record_version(event_id=f"E{version}", project_id="01", question_id="P17",
                       version=version, text=f"Pregunta {version}", author_id="Ana",
                       origin="acta-1", rule_id="R", rule_version=1, reason="Ensayo")


def integrity(root):
    from servidor.conocimiento.evidence import save_evidence, read_evidence
    from servidor.conocimiento.models import Evidence
    from servidor.telemetria.models import QuestionEvent

    check = TestCase()
    with check.assertRaises(QuestionEvent.DoesNotExist):
        save_evidence(root, **dict(FIRST, event_id="desconocido"))
    with patch("os.link", side_effect=OSError("fallo de publicación")), check.assertRaises(OSError):
        save_evidence(root, **FIRST)
    check.assertFalse(Evidence.objects.exists())
    check.assertEqual(list(root.iterdir()), [])

    with check.assertRaises(RuntimeError), transaction.atomic():
        row = save_evidence(root, **FIRST)
        raise RuntimeError("abortar la transacción")
    check.assertFalse(Evidence.objects.exists())
    path = root / row.digest
    inode = path.stat().st_ino
    row = save_evidence(root, **FIRST)
    repeat = save_evidence(root, **FIRST)
    check.assertEqual((row.pk, row.recorded_at), (repeat.pk, repeat.recorded_at))
    save_evidence(root, **dict(SECOND, content=FIRST["content"]))
    check.assertEqual(path.stat().st_ino, inode)
    check.assertEqual((root.stat().st_mode & 0o777, path.stat().st_mode & 0o777), (0o700, 0o600))
    for change in (dict(content=b"otro"), dict(event_id="E2"), dict(version=True),
                   dict(artifact_id=" "), dict(version=0)):
        with check.assertRaises(ValueError):
            save_evidence(root, **dict(FIRST, **change))
    candidate = dict(artifact_id="A2", version=1, event_id="E1", digest=row.digest, size=row.size)
    for change in (dict(version=0), dict(size=-1), dict(digest="../otro"), dict(artifact_id=" ")):
        with check.assertRaises(IntegrityError):
            Evidence.objects.create(**dict(candidate, **change))
    with check.assertRaises(ProtectedError):
        row.event.delete()
    with check.assertRaises(IntegrityError):
        Evidence.objects.update(event_id="E2")
    with check.assertRaises(IntegrityError):
        Evidence.objects.all().delete()
    with connection.cursor() as cursor, check.assertRaises(IntegrityError):
        cursor.execute("""
            INSERT OR REPLACE INTO conocimiento_evidence (artifact_id,version,event_id,digest,size)
            VALUES ('A1',1,'E2',%s,0)
        """, [row.digest])

    for corrupt in (b"X" * row.size, b"corto"):
        path.write_bytes(corrupt)
        with check.assertRaises(ValueError):
            read_evidence(root, **KEY)
        with check.assertRaises(ValueError):
            save_evidence(root, **FIRST)
        check.assertEqual(path.read_bytes(), corrupt)
    path.write_bytes(FIRST["content"])
    with check.assertRaises(ValueError):
        read_evidence(Path(__file__).resolve().parent, **KEY)
    root.chmod(0o750)
    with check.assertRaises(PermissionError):
        read_evidence(root, **KEY)
    root.chmod(0o700)
    alias = root.parent / "alias"
    alias.symlink_to(root)
    with check.assertRaises(OSError):
        read_evidence(alias, **KEY)
    linked = path.rename(root.parent / "original")
    shared = dict(SECOND, content=FIRST["content"])
    for data in (FIRST, shared):
        with check.assertRaises(FileNotFoundError):
            save_evidence(root, **data)
        check.assertFalse(path.exists())
    for key in (KEY, dict(KEY, version=2)):
        with check.assertRaises(FileNotFoundError):
            read_evidence(root, **key)
    check.assertEqual(list(root.iterdir()), [])
    for link in (path.symlink_to, path.hardlink_to):
        link(linked)
        with check.assertRaises(OSError):
            read_evidence(root, **KEY)
        with check.assertRaises(OSError):
            save_evidence(root, **FIRST)
        path.unlink()
    linked.rename(path)
    for key in (KEY, dict(KEY, version=2)):
        check.assertEqual(read_evidence(root, **key), FIRST["content"])
    return {"versions": Evidence.objects.count(), "blobs": len(list(root.iterdir()))}


def snapshot(root):
    from servidor.conocimiento.evidence import read_evidence
    from servidor.conocimiento.models import Evidence

    rows = []
    for row in Evidence.objects.order_by("artifact_id", "version"):
        rows.append([row.pk, row.artifact_id, row.version, row.event_id, row.digest,
                     row.size, read_evidence(root, artifact_id=row.artifact_id,
                                             version=row.version).hex()])
    files = {}
    for path in root.iterdir():
        info = path.stat()
        files[path.name] = [info.st_ino, info.st_nlink, info.st_size]
    return {"rows": rows, "files": files}


def run(role, home):
    from servidor.conocimiento.evidence import save_evidence, read_evidence
    from servidor.conocimiento.models import Evidence

    root = home / "files"
    if role not in ("worker", "retry", "read_shared", "revise"):
        setup()
    if role == "crash":
        link = os.link

        def crash(*args, **kwargs):
            link(*args, **kwargs)
            os._exit(73)

        with patch("os.link", side_effect=crash):
            save_evidence(root, **FIRST)
        raise AssertionError("Se esperaba el corte al publicar")
    check = TestCase()
    if role == "rollback":
        with check.assertRaisesRegex(RuntimeError, "revertir la edición"), transaction.atomic():
            save_evidence(root, **FIRST)
            raise RuntimeError("revertir la edición")
        check.assertFalse(Evidence.objects.exists())
        blob, = root.iterdir()
        return {"rows": Evidence.objects.count(), "blob": blob.name, "inode": blob.stat().st_ino}
    if role == "sync_failure":
        save_evidence(root, **FIRST)
        previous = snapshot(root)
        with patch("os.fsync", side_effect=OSError("fallo de sincronización")) as sync, \
                patch("os.link", wraps=os.link) as link:
            with check.assertRaisesRegex(OSError, "fallo de sincronización"):
                save_evidence(root, **SECOND)
            sync.assert_called_once()
            link.assert_not_called()
        check.assertEqual(snapshot(root), previous)
        row = save_evidence(root, **SECOND)
        content = read_evidence(root, **dict(KEY, version=2))
        return {"previous": read_evidence(root, **KEY).hex(), "content": content.hex(),
                "size": row.size, "file_size": (root / row.digest).stat().st_size,
                "files": sorted(path.name for path in root.iterdir())}
    if role == "boundaries":
        saved = [save_evidence(root, **data) for data in (EMPTY, PAGED)]
        connection.close()
        before = snapshot(root)
        check.assertEqual([row[5:] for row in before["rows"]],
                          [[len(d["content"]), d["content"].hex()] for d in (EMPTY, PAGED)])
        path = root / saved[1].digest
        corrupted = PAGED["content"][:-1] + bytes([PAGED["content"][-1] ^ 1])
        path.write_bytes(corrupted)
        with check.assertRaisesRegex(ValueError, "Contenido"):
            read_evidence(root, artifact_id=PAGED["artifact_id"], version=PAGED["version"])
        check.assertEqual(read_evidence(root, artifact_id=EMPTY["artifact_id"], version=EMPTY["version"]), b"")
        path.write_bytes(PAGED["content"])
        check.assertEqual(snapshot(root), before)
        return {"sizes": [row.size for row in saved], "digests": [row.digest for row in saved],
                "last_byte": PAGED["content"][-1], "corrupt_last_byte": corrupted[-1],
                "rows": len(before["rows"])}
    if role == "shared":
        for data in (FIRST, dict(FIRST, artifact_id="A2", event_id="E2")):
            save_evidence(root, **data)
        return snapshot(root)
    if role == "read_shared":
        return snapshot(root)
    if role == "revise":
        save_evidence(root, **SECOND)
        return snapshot(root)
    if role == "retry":
        if Evidence.objects.exists():
            raise AssertionError("Se confirmó una transacción interrumpida")
        save_evidence(root, **FIRST)
    if role == "integrity":
        return integrity(root)
    if role == "web":
        for data in (FIRST, SECOND):
            save_evidence(root, **data)
    return [[row.artifact_id, row.version, row.event_id, row.digest, row.size,
             read_evidence(root, artifact_id=row.artifact_id, version=row.version).hex()]
            for row in Evidence.objects.order_by("version")]


if __name__ == "__main__":
    home = Path(sys.argv[2])
    settings.configure(
        INSTALLED_APPS=["servidor.telemetria", "servidor.conocimiento", "servidor.investigacion"],
        DATABASES={"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": home / "db"}},
        USE_TZ=True, TIME_ZONE="UTC",
    )
    django.setup()
    print(json.dumps(run(sys.argv[1], home)))
