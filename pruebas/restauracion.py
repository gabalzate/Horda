"""T005 de La Horda. Ensayo SQLite en frío y sin rutas de entrada externas."""

from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
from unittest import TestCase

from pruebas.relevo import DELIVERY, step

check = TestCase()


def _digest(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1:
        raise ValueError("Se requiere un archivo regular independiente")
    return sha256(path.read_bytes()).hexdigest()


def inventory(root, expected_digest=None):
    """Leer los datos persistidos sin consultar el proceso web ni crear una base."""
    database, files = root / "history.db", root / "files"
    # El proceso de ensayo debe haber terminado, sin diarios ni WAL pendientes.
    if (root.is_symlink() or files.is_symlink() or not files.is_dir()
            or set(root.iterdir()) != {database, files}):
        raise ValueError("La copia debe contener solo la base cerrada y su almacén")
    for path in (root, files, *files.iterdir()):
        info = path.lstat()
        if info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise PermissionError("El almacén y las evidencias deben ser privados")

    digest = _digest(database)
    if expected_digest is not None and digest != expected_digest:
        raise ValueError("Huella de la base incorrecta")
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
        if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise ValueError("Base dañada")
        if db.execute("PRAGMA foreign_key_check").fetchall():
            raise ValueError("Enlaces rotos en la base")
        db.row_factory = sqlite3.Row

        def rows(query):
            return [dict(row) for row in db.execute(query)]

        events = rows("SELECT * FROM telemetria_questionevent ORDER BY event_id")
        evidence = rows("SELECT * FROM conocimiento_evidence ORDER BY artifact_id, version")
        deliveries = rows("SELECT * FROM investigacion_delivery ORDER BY receipt_id")
        tasks = rows("SELECT * FROM investigacion_task ORDER BY task_id")

    return {"sha256_base": digest, "eventos": events, "evidencias": evidence,
            "entregas": deliveries, "tareas": tasks,
            **linked_inventory(files, events, evidence, deliveries, tasks)}


def linked_inventory(files, events, evidence, deliveries, tasks):
    """Misma verificación del almacén y de los vínculos en los dos motores."""
    event_ids = {row["event_id"] for row in events}
    receipt_ids = {row["receipt_id"] for row in deliveries}
    if (any(row["event_id"] not in event_ids for row in evidence + deliveries)
            or any(row["receipt_id"] not in receipt_ids for row in tasks)):
        raise ValueError("Enlaces rotos en la base")
    if files.is_symlink() or not files.is_dir():
        raise ValueError("El almacén debe ser un directorio independiente")
    # Leer cada archivo, incluida la versión que la entrega D1 no utiliza.
    blobs = {}
    for path in files.iterdir():
        if _digest(path) != path.name:
            raise ValueError("Huella de evidencia incorrecta")
        blobs[path.name] = path.stat().st_size
    if (set(blobs) != {row["digest"] for row in evidence}
            or any(blobs[row["digest"]] != row["size"] for row in evidence)):
        raise ValueError("El almacén difiere del inventario de evidencias")

    links = {
        "evidencia_evento": [[r["artifact_id"], r["version"], r["event_id"]] for r in evidence],
        "entrega_evento": [[r["receipt_id"], r["event_id"]] for r in deliveries],
        "tarea_entrega": [[r["task_id"], r["receipt_id"]] for r in tasks],
    }
    return {"archivos": blobs, "enlaces": links,
            "pendientes": [row["task_id"] for row in tasks if row["result"] is None]}


def make_backup(backup):
    """Conservar el inventario de referencia separado de la copia y del origen."""
    with tempfile.TemporaryDirectory(prefix="origen-", dir=backup.parent) as tmp:
        source = Path(tmp)
        pending = step(source, "sqlite3", "web", "crear")["datos"]
        # step espera la salida del escritor. Todo queda detenido hasta restaurar.
        original = inventory(source)
        check.assertEqual(original["pendientes"], [pending["tarea"].replace("-", "")])
        shutil.copytree(source, backup)
        check.assertEqual(inventory(backup), original)
    check.assertFalse(source.exists())
    return original, pending


def restore(backup, destination, original):
    """Rechazar la copia alterada antes de crear el destino de ensayo."""
    if inventory(backup, original["sha256_base"]) != original:
        raise ValueError("El inventario de la copia difiere del origen")
    # Preparar en el mismo volumen privado y publicar solo tras validar la copia completa.
    if os.path.lexists(destination):
        raise FileExistsError(destination)
    if destination.parent.resolve().is_relative_to(backup.resolve()):
        raise ValueError("El destino no puede estar dentro de la copia de origen")
    with tempfile.TemporaryDirectory(prefix=".restauracion-", dir=destination.parent) as tmp:
        staged = Path(tmp) / "copia"
        shutil.copytree(backup, staged)
        if inventory(staged, original["sha256_base"]) != original:
            raise ValueError("El inventario restaurado difiere del origen")
        if os.path.lexists(destination):
            raise FileExistsError(destination)
        staged.rename(destination)


def rehearse():
    with tempfile.TemporaryDirectory(prefix="restauracion-") as tmp:
        backup = Path(tmp) / "copia"
        destination = Path(tmp) / "destino"
        original, pending = make_backup(backup)
        restore(backup, destination, original)

        def run(role, action):
            return step(destination, "sqlite3", role, action)["datos"]

        check.assertEqual(run("web", "consultar"), pending)
        check.assertEqual(run("trabajador", "observar"), pending)
        completed = dict(pending, resultado=DELIVERY["content"], resultados=1)
        check.assertEqual(run("trabajador", "retomar"), completed)
        check.assertEqual(run("web", "reenviar"), completed)
        check.assertEqual(inventory(backup), original)
        return {"motor": "sqlite3", "inventario_origen": original,
                "inventario_restaurado_igual": True, "final": completed}


def rehearse_mixed():
    """T005. Una entrega confirmada y otra en cola en el mismo corte en frío."""
    from unittest.mock import patch
    from django.db import connection
    from pruebas.history_case import configure
    from pruebas.relevo import prepare

    with tempfile.TemporaryDirectory(prefix="restauracion-mixta-") as tmp:
        backup, destination = Path(tmp) / "copia", Path(tmp) / "destino"
        with tempfile.TemporaryDirectory(dir=tmp) as origin:
            source = Path(origin)
            configure("sqlite3", source, additional_apps=["servidor.conocimiento"])
            from servidor.investigacion.models import Task
            from servidor.investigacion.queue import accept_delivery, claim, finish

            def complete(task_id):
                lease = claim(task_id, worker_id="trabajador")
                check.assertIsNotNone(lease)
                result = lease.receipt.content
                check.assertEqual(finish(task_id, worker_id=lease.worker_id, lease_id=lease.lease_id,
                                         result=result), result)

            prepare(source / "files")
            first = accept_delivery(**DELIVERY)
            complete(first.task_id)
            second = dict(DELIVERY, delivery_id="D2", content="Otro cálculo ficticio", tokens=200)
            pending = accept_delivery(**second)
            connection.close()
            original = inventory(source)
            check.assertEqual(original["pendientes"], [pending.task_id.hex])
            shutil.copytree(source, backup)
        check.assertFalse(source.exists())
        restore(backup, destination, original)
        check.assertEqual(inventory(destination), original)
        connection.settings_dict["NAME"] = destination / "history.db"
        try:
            check.assertIsNone(claim(first.task_id, worker_id="otro"))
            # claim abre su propia transacción duradera. Interrumpir tras
            # leer la reserva recién escrita y antes de su confirmación.
            get_task = Task.objects.get

            def interrupt(**query):
                lease = get_task(**query)
                check.assertEqual((lease.pk, lease.worker_id), (pending.task_id, "trabajador"))
                check.assertIsNotNone(lease.lease_id)
                raise InterruptedError("Reserva sin confirmar")

            with patch.object(Task.objects, "get", side_effect=interrupt):
                with check.assertRaisesRegex(InterruptedError, "Reserva sin confirmar"):
                    claim(pending.task_id, worker_id="trabajador")
            connection.close()
            check.assertEqual(inventory(destination)["tareas"], original["tareas"])
            complete(pending.task_id)
            for delivery, receipt in ((DELIVERY, first), (second, pending)):
                check.assertEqual(accept_delivery(**delivery).pk, receipt.pk)
        finally:
            connection.close()
        final = inventory(destination)
        check.assertEqual(inventory(backup), original)
        check.assertEqual(final["pendientes"], [])
        check.assertEqual(final["entregas"], original["entregas"])
        check.assertEqual(final["enlaces"], original["enlaces"])
        confirmed, = [row for row in original["tareas"] if row["task_id"] == first.task_id.hex]
        check.assertIn(confirmed, final["tareas"])
        return {"inventario_origen": original, "final": final}


if __name__ == "__main__":
    report = rehearse_mixed() if sys.argv[1:] == ["--mixta"] else rehearse()
    print(json.dumps(report, indent=2, ensure_ascii=False))
