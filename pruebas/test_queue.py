"""Recuperación y concurrencia de T003 con procesos y SQLite desechables."""

from contextlib import ExitStack
from importlib.util import find_spec
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(find_spec("django"), "Falta Django")
class QueueTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="cola-")
        self.addCleanup(tmp.cleanup)
        self.cmd = [sys.executable, "-B", "-m", "pruebas.queue_case", tmp.name]
        self.env = {"PATH": os.defpath, "TMPDIR": tmp.name}

    def step(self, action, code=0):
        child = subprocess.run([*self.cmd, action], cwd=ROOT, env=self.env, timeout=20,
                               stdin=subprocess.DEVNULL, text=True, capture_output=True)
        self.assertEqual(child.returncode, code, child.stderr)
        return child.stdout.strip()

    def test_crash_expiry_recovery(self):
        self.assertEqual(self.step("crash", 73), "")
        first = self.step("recover")
        self.assertEqual(first, self.step("read"))
        self.assertIn("resultado único", first)

    def test_rollback_and_retries(self):
        self.assertEqual(self.step("rollback"), "ok")

    def test_concurrent_processes(self):
        self.compete("race")

    def test_concurrent_recovery_at_expiry(self):
        self.compete("expiry")

    def compete(self, action):
        self.step("prepare")
        with ExitStack() as stack:
            children = [
                stack.enter_context(subprocess.Popen(
                    [*self.cmd, action, worker], cwd=ROOT, env=self.env,
                    stdin=subprocess.DEVNULL, text=True, stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE))
                for worker in ("uno", "dos")
            ]
            reports = []
            for child in children:
                out, err = child.communicate(timeout=25)
                self.assertEqual(child.returncode, 0, err)
                reports.append(json.loads(out))
        self.assertEqual(reports[0]["receipt"], reports[1]["receipt"])
        self.assertEqual(reports[0]["task"], reports[1]["task"])
        self.assertEqual(sum(r["claimed"] for r in reports), 1)
        self.assertEqual(sum(r["finished"] for r in reports), 1)
        self.assertEqual(reports[0]["result"], reports[1]["result"])
