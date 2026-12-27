"""Restaurar una copia ficticia y rechazar pérdidas o sustituciones."""

from hashlib import sha256
from importlib.util import find_spec
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from pruebas.relevo import DELIVERY, step
from pruebas.restauracion import inventory, linked_inventory, make_backup, rehearse, restore


@unittest.skipUnless(find_spec("django"), "Falta Django")
class RecoveryTests(unittest.TestCase):
    def backup(self):
        temp = tempfile.TemporaryDirectory(prefix="copia-")
        self.addCleanup(temp.cleanup)
        self.copy = Path(temp.name) / "copia"
        self.destination = Path(temp.name) / "destino"
        self.original, self.pending = make_backup(self.copy)

    def test_two_versions_same_file_keep_links_and_check_each_size(self):
        with tempfile.TemporaryDirectory(prefix="versiones-") as tmp:
            files = Path(tmp)
            content = b"abc"
            digest = sha256(content).hexdigest()
            (files / digest).write_bytes(content)
            events = [{"event_id": "E1"}, {"event_id": "E2"}]
            evidence = [
                {"artifact_id": "F1", "version": 1, "event_id": "E1", "digest": digest, "size": 3},
                {"artifact_id": "F1", "version": 2, "event_id": "E2", "digest": digest, "size": 3},
            ]
            result = linked_inventory(files, events, evidence, [], [])
            self.assertEqual(result["archivos"], {digest: 3})
            self.assertEqual(result["enlaces"]["evidencia_evento"], [["F1", 1, "E1"], ["F1", 2, "E2"]])
            for index in (0, 1):
                wrong = [dict(row) for row in evidence]
                wrong[index]["size"] = 4
                with self.subTest(version=wrong[index]["version"]), self.assertRaisesRegex(ValueError, "almacén"):
                    linked_inventory(files, events, wrong, [], [])

    def test_two_restores_are_independent(self):
        self.backup()
        second = self.destination.with_name("segundo")
        for target in (self.destination, second):
            restore(self.copy, target, self.original)
            self.assertEqual(inventory(target), self.original)
        completed = dict(self.pending, resultado=DELIVERY["content"], resultados=1)
        self.assertEqual(step(self.destination, "sqlite3", "trabajador", "retomar")["datos"], completed)
        self.assertEqual(step(self.destination, "sqlite3", "web", "reenviar")["datos"], completed)
        self.assertEqual(inventory(self.destination)["pendientes"], [])
        self.assertEqual(inventory(second), self.original)
        self.assertEqual(inventory(self.copy), self.original)

    def test_restore_without_source(self):
        report = rehearse()
        original = report["inventario_origen"]
        self.assertEqual([(e["event_id"], e["version"], e["author_id"])
                          for e in original["eventos"]], [("E1", 1, "Ana"), ("E2", 2, "Ana")])
        self.assertEqual([(e["artifact_id"], e["version"], e["event_id"])
                          for e in original["evidencias"]], [("F1", 1, "E1"), ("F1", 2, "E2")])
        delivery, = original["entregas"]
        task, = original["tareas"]
        self.assertEqual((delivery["agent_id"], delivery["event_id"], delivery["tokens"]),
                         ("Vega", "E1", 420))
        self.assertEqual(task["receipt_id"], delivery["receipt_id"])
        self.assertEqual(original["pendientes"], [task["task_id"]])
        self.assertEqual(original["enlaces"], {
            "evidencia_evento": [["F1", 1, "E1"], ["F1", 2, "E2"]],
            "entrega_evento": [[delivery["receipt_id"], "E1"]],
            "tarea_entrega": [[task["task_id"], delivery["receipt_id"]]],
        })
        self.assertEqual(original["archivos"], {e["digest"]: e["size"] for e in original["evidencias"]})
        self.assertEqual(report["final"]["resultados"], 1)

    def test_pending_and_confirmed_survive_restore_without_reopen(self):
        # El proceso de ensayo configura su propio Django sobre el directorio vacío.
        process = subprocess.run([sys.executable, "-B", "-W", "error", "-m", "pruebas.restauracion", "--mixta"],
                                 cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, timeout=30)
        self.assertEqual(process.returncode, 0, process.stderr)
        report = json.loads(process.stdout)
        original, final = report["inventario_origen"], report["final"]
        self.assertCountEqual([d["delivery_id"] for d in original["entregas"]], ["D1", "D2"])
        confirmed, = [task for task in original["tareas"] if task["result"] is not None]
        self.assertEqual(confirmed["result"], "15 por hora")
        self.assertIn(confirmed, final["tareas"])
        self.assertCountEqual([t["result"] for t in final["tareas"]], ["15 por hora", "Otro cálculo ficticio"])

    def test_damaged_or_missing_evidence(self):
        self.backup()
        path = self.copy / "files" / self.original["evidencias"][1]["digest"]
        path.write_bytes(b"x" * path.stat().st_size)
        with self.assertRaisesRegex(ValueError, "Huella"):
            restore(self.copy, self.destination, self.original)
        self.assertFalse(self.destination.exists())
        path.unlink()
        with self.assertRaisesRegex(ValueError, "almacén"):
            restore(self.copy, self.destination, self.original)
        self.assertFalse(self.destination.exists())

    def test_mismatched_inventory(self):
        self.backup()
        self.original["entregas"][0]["tokens"] += 1
        with self.assertRaisesRegex(ValueError, "inventario"):
            restore(self.copy, self.destination, self.original)
        self.assertFalse(self.destination.exists())

    def test_reject_visible_evidence(self):
        self.backup()
        files = self.copy / "files"
        for path, mode in ((next(files.iterdir()), 0o644), (files, 0o755)):
            with self.subTest(path=path):
                previous = path.stat().st_mode & 0o777
                path.chmod(mode)
                with self.assertRaises(PermissionError):
                    restore(self.copy, self.destination, self.original)
                self.assertFalse(self.destination.exists())
                path.chmod(previous)

    def test_damaged_database(self):
        self.backup()
        (self.copy / "history.db").write_bytes(b"base truncada")
        with self.assertRaisesRegex(ValueError, "Huella de la base"):
            restore(self.copy, self.destination, self.original)
        self.assertFalse(self.destination.exists())

    def test_sqlite_auxiliary_files_are_rejected(self):
        self.backup()
        for suffix in ("-journal", "-wal", "-shm"):
            with self.subTest(suffix=suffix):
                auxiliary = self.copy / ("history.db" + suffix)
                auxiliary.write_bytes(b"escritura pendiente")
                with self.assertRaisesRegex(ValueError, "solo la base cerrada"):
                    inventory(self.copy)
                with self.assertRaisesRegex(ValueError, "solo la base cerrada"):
                    restore(self.copy, self.destination, self.original)
                self.assertFalse(self.destination.exists())
                auxiliary.unlink()
                restore(self.copy, self.destination, self.original)
                self.assertEqual(inventory(self.destination), self.original)
                self.assertEqual(inventory(self.copy), self.original)
                shutil.rmtree(self.destination)

    def test_destination_exists(self):
        self.backup()
        self.destination.mkdir()
        marker = self.destination / "history.db"
        marker.write_bytes(b"conservar")
        with self.assertRaises(FileExistsError):
            restore(self.copy, self.destination, self.original)
        self.assertEqual(list(self.destination.iterdir()), [marker])
        self.assertEqual(marker.read_bytes(), b"conservar")

    def test_destination_cannot_overlap_backup(self):
        self.backup()
        alias = self.destination.with_name("alias")
        alias.symlink_to(self.copy, target_is_directory=True)
        # Ni siquiera se debe preparar el directorio temporal dentro del origen.
        with patch("pruebas.restauracion.tempfile.TemporaryDirectory",
                   side_effect=AssertionError("Preparación dentro de la copia")):
            for root in (self.copy, alias):
                with self.subTest(target=root), self.assertRaises(FileExistsError):
                    restore(self.copy, root, self.original)
                for parent in (root, root / "files"):
                    with self.subTest(parent=parent), self.assertRaisesRegex(ValueError, "dentro"):
                        restore(self.copy, parent / "destino", self.original)
        self.assertEqual(inventory(self.copy), self.original)
        restore(self.copy, self.destination, self.original)
        self.assertEqual(inventory(self.destination), self.original)

    def test_interrupted_restore_is_not_published(self):
        self.backup()

        def interrupt(source, target):
            target.mkdir()
            (target / "history.db").write_bytes((source / "history.db").read_bytes())
            self.assertFalse(self.destination.exists())
            raise KeyboardInterrupt

        with patch("pruebas.restauracion.shutil.copytree", side_effect=interrupt):
            with self.assertRaises(KeyboardInterrupt):
                restore(self.copy, self.destination, self.original)
        self.assertEqual(list(self.destination.parent.iterdir()), [self.copy])
        restore(self.copy, self.destination, self.original)
        self.assertEqual(inventory(self.destination), self.original)

    def test_interrupted_publication_is_cleaned_and_retryable(self):
        self.backup()
        with patch.object(Path, "rename", autospec=True, side_effect=KeyboardInterrupt) as publish:
            with self.assertRaises(KeyboardInterrupt):
                restore(self.copy, self.destination, self.original)
        publish.assert_called_once()
        staged, target = publish.call_args.args
        self.assertEqual(target, self.destination)
        self.assertFalse(staged.parent.exists())
        self.assertEqual(list(self.destination.parent.iterdir()), [self.copy])
        self.assertEqual(inventory(self.copy), self.original)
        restore(self.copy, self.destination, self.original)
        self.assertEqual(inventory(self.destination), self.original)
        self.assertEqual(step(self.destination, "sqlite3", "web", "consultar")["datos"], self.pending)
        completed = dict(self.pending, resultado=DELIVERY["content"], resultados=1)
        self.assertEqual(step(self.destination, "sqlite3", "trabajador", "retomar")["datos"], completed)

    def test_interruption_after_rename_preserves_published_copy(self):
        self.backup()
        rename = Path.rename

        def publish_then_interrupt(staged, target):
            rename(staged, target)
            raise KeyboardInterrupt

        with patch.object(Path, "rename", publish_then_interrupt), self.assertRaises(KeyboardInterrupt):
            restore(self.copy, self.destination, self.original)
        self.assertCountEqual(self.destination.parent.iterdir(), [self.copy, self.destination])
        self.assertEqual(inventory(self.destination), self.original)
        completed = dict(self.pending, resultado=DELIVERY["content"], resultados=1)
        self.assertEqual(step(self.destination, "sqlite3", "trabajador", "retomar")["datos"], completed)
        # Un reintento tardío de la restauración debe preservar el trabajo ya realizado.
        with self.assertRaises(FileExistsError):
            restore(self.copy, self.destination, self.original)
        self.assertEqual(step(self.destination, "sqlite3", "web", "reenviar")["datos"], completed)
        self.assertEqual(inventory(self.destination)["pendientes"], [])
        self.assertEqual(inventory(self.copy), self.original)

    def test_incomplete_destination_is_not_valid(self):
        self.backup()
        self.destination.mkdir()
        database = self.destination / "history.db"
        database.write_bytes((self.copy / "history.db").read_bytes())
        with self.assertRaisesRegex(ValueError, "almacén"):
            inventory(self.destination, self.original["sha256_base"])
        with self.assertRaises(FileExistsError):
            restore(self.copy, self.destination, self.original)
        self.assertEqual(list(self.destination.iterdir()), [database])

    def test_corruption_during_copy_is_not_published(self):
        self.backup()
        copy = shutil.copytree

        def damage(source, target, *args, **kwargs):
            result = copy(source, target, *args, **kwargs)
            if source == self.copy:
                (target / "history.db").write_bytes(b"copia truncada")
            return result

        with patch("pruebas.restauracion.shutil.copytree", side_effect=damage):
            with self.assertRaisesRegex(ValueError, "Huella de la base"):
                restore(self.copy, self.destination, self.original)
        self.assertEqual(list(self.destination.parent.iterdir()), [self.copy])
        self.assertEqual(inventory(self.copy), self.original)

    def test_destination_created_during_restore_is_preserved(self):
        self.backup()

        def verify(root, digest):
            result = inventory(root, digest)
            if root != self.copy:
                self.destination.mkdir()
            return result

        with patch("pruebas.restauracion.inventory", side_effect=verify), self.assertRaises(FileExistsError):
            restore(self.copy, self.destination, self.original)
        self.assertEqual(list(self.destination.iterdir()), [])
        self.assertCountEqual(self.destination.parent.iterdir(), [self.copy, self.destination])
