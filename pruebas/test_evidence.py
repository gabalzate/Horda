"""Dos procesos Django locales comparten la base y el almacén privado de T002."""

from hashlib import sha256
from importlib.util import find_spec
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


@unittest.skipUnless(find_spec("django"), "Falta Django")
class EvidenceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="evidence-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def scenario(self, role, expected=0):
        result = subprocess.run(
            [sys.executable, "-B", "-m", "pruebas.evidence_case", role, self.root],
            cwd=Path(__file__).resolve().parents[1], env={"PATH": os.defpath},
            capture_output=True, text=True, timeout=20,
        )
        self.assertEqual(result.returncode, expected, result.stderr)
        return json.loads(result.stdout) if not expected else None

    def test_crash_at_publication(self):
        self.scenario("crash", 73)
        files = list((self.root / "files").iterdir())
        self.assertEqual(len(files), 1)
        info = files[0].stat()
        self.assertEqual(info.st_nlink, 1)
        retry = self.scenario("retry")
        self.assertEqual(retry, self.scenario("worker"))
        self.assertEqual(files[0].stat().st_ino, info.st_ino)
        self.assertEqual(retry[0][3], sha256(b"ensayo\x00\xff").hexdigest())

    def test_sync_failure_before_publication(self):
        previous = b"ensayo\x00\xff"
        revised = b"segunda muestra"
        result = self.scenario("sync_failure")
        self.assertEqual(result["previous"], previous.hex())
        self.assertEqual(result["content"], revised.hex())
        self.assertEqual(result["size"], len(revised))
        self.assertEqual(result["file_size"], len(revised))
        first_digest = sha256(previous).hexdigest()
        second_digest = sha256(revised).hexdigest()
        self.assertEqual(result["files"], sorted([first_digest, second_digest]))
        self.assertEqual((self.root / "files" / first_digest).read_bytes(), previous)
        self.assertEqual((self.root / "files" / second_digest).read_bytes(), revised)

    def test_external_rollback_after_save(self):
        payload = b"ensayo\x00\xff"
        digest = sha256(payload).hexdigest()
        state = self.scenario("rollback")
        self.assertEqual(state["rows"], 0)
        self.assertEqual(state["blob"], digest)
        blob = self.root / "files" / digest
        self.assertEqual(blob.read_bytes(), payload)
        info = blob.stat()
        self.assertEqual(info.st_ino, state["inode"])
        self.assertEqual(info.st_nlink, 1)
        retry = self.scenario("retry")
        self.assertEqual(retry, [["A1", 1, "E1", digest, len(payload), payload.hex()]])
        self.assertEqual(blob.stat().st_ino, info.st_ino)
        self.assertEqual(len(list((self.root / "files").iterdir())), 1)

    def test_web_worker_sqlite(self):
        web = self.scenario("web")
        worker = self.scenario("worker")
        self.assertEqual(web, worker)
        for i, payload in enumerate((b"ensayo\x00\xff", b"segunda muestra"), 1):
            digest = sha256(payload).hexdigest()
            self.assertEqual(web[i - 1], ["A1", i, f"E{i}", digest, len(payload), payload.hex()])
            self.assertEqual((self.root / "files" / digest).read_bytes(), payload)

    def test_shared_artifacts_after_reader_restart(self):
        payload = b"ensayo\x00\xff"
        newer = b"segunda muestra"
        digest = sha256(payload).hexdigest()
        new_digest = sha256(newer).hexdigest()

        initial = self.scenario("shared")
        restarted = self.scenario("read_shared")
        self.assertEqual(restarted, initial)
        rows = initial["rows"]
        self.assertEqual([row[1:6] for row in rows], [
            ["A1", 1, "E1", digest, len(payload)],
            ["A2", 1, "E2", digest, len(payload)],
        ])
        self.assertNotEqual(rows[0][0], rows[1][0])
        self.assertEqual({row[6] for row in rows}, {payload.hex()})
        self.assertEqual(list(initial["files"]), [digest])
        original = initial["files"][digest]
        self.assertEqual(original[1], 1)

        revised = self.scenario("revise")
        after = self.scenario("read_shared")
        self.assertEqual(after, revised)
        self.assertEqual(after["files"][digest], original)
        self.assertEqual(set(after["files"]), {digest, new_digest})
        by_key = {(row[1], row[2]): row for row in after["rows"]}
        self.assertEqual(by_key[("A1", 1)][3:],
                         ["E1", digest, len(payload), payload.hex()])
        self.assertEqual(by_key[("A2", 1)][3:],
                         ["E2", digest, len(payload), payload.hex()])
        self.assertEqual(by_key[("A1", 2)][3:],
                         ["E2", new_digest, len(newer), newer.hex()])

    def test_integrity_sqlite(self):
        self.assertEqual(self.scenario("integrity"), {"versions": 2, "blobs": 1})

    def test_empty_and_paged_evidence_after_reconnect(self):
        paged = bytes(range(256)) * 40
        result = self.scenario("boundaries")
        self.assertEqual(result["sizes"], [0, len(paged)])
        self.assertEqual(result["digests"],
                         [sha256(b"").hexdigest(), sha256(paged).hexdigest()])
        self.assertEqual(result["last_byte"], paged[-1])
        self.assertNotEqual(result["corrupt_last_byte"], result["last_byte"])
        self.assertEqual(result["rows"], 2)
        for payload in (b"", paged):
            path = self.root / "files" / sha256(payload).hexdigest()
            self.assertEqual(path.stat().st_size, len(payload))
            self.assertEqual(path.read_bytes(), payload)
