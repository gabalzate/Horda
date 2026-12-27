"""Cgroup v2 y gestor de usuario simulados. Sin iniciar servicios ni clientes."""
from concurrent.futures import ThreadPoolExecutor
import fcntl
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Barrier, local
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from herramientas import recursos8 as r


class Reexec(Exception):
    """El ensayo interceptó la sustitución del supervisor."""


class ResourceTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cg = self.root / "cgroup"
        self.proc = self.root / "proc"
        for path in (self.proc / "self", self.proc / "pressure"):
            path.mkdir(parents=True)
        self.manager = self.cg / "user.slice" / f"user@{os.getuid()}.service"
        self.manager.mkdir(parents=True)
        self.group = self.manager / r.SLICE
        (self.manager / "cgroup.controllers").write_text("memory pids")
        for ancestor in (self.manager, self.manager.parent):
            (ancestor / "memory.high").write_text("max")
            (ancestor / "memory.max").write_text("max")
        (self.proc / "pressure/memory").write_text("some avg10=0.00 avg60=0.00")
        self.ram(8 * r.GiB)
        self.move(self.manager / "terminal.scope")
        self.argv = [sys.executable, "-B", "/proyecto $DATO/equipo", "octava", "astra-2"]
        self.commands = []
        self.execs = []
        self.tmp = SimpleNamespace(f_frsize=4096, f_bavail=2**20, f_files=100000, f_favail=66000)
        self.disk = SimpleNamespace(f_frsize=4096, f_bavail=2**24, f_files=0, f_favail=0)
        self.enterContext(patch.multiple(r, CG=self.cg, PROC=self.proc))
        self.enterContext(patch.dict(os.environ))
        os.environ.pop(r.ENTRY, None)
        self.enterContext(patch.object(r.shutil, "which", return_value="/simulado"))
        self.enterContext(patch.object(r.os, "statvfs", side_effect=lambda p: self.tmp if p == r.TMP else self.disk))
        self.enterContext(patch.object(r.subprocess, "run", side_effect=self.run_simulated))
        self.enterContext(patch.object(r.os, "execvpe", side_effect=self.reexec))

    def ram(self, available):
        (self.proc / "meminfo").write_text(
            f"MemTotal: {10*r.GiB//1024} kB\nMemAvailable: {available//1024} kB\n")

    def move(self, path):
        (self.proc / "self/cgroup").write_text(f"0::/{path.relative_to(self.cg)}\n")

    def run_simulated(self, cmd, **kwargs):
        self.commands.append(cmd)
        self.assertIn("--user", cmd)
        self.assertTrue(kwargs["check"])
        self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
        if cmd[0] == "systemctl":
            self.assertIn("--no-ask-password", cmd)
            self.assertIn("show", cmd)
            if cmd[-1] == "-.slice":
                output = f"ControlGroup=/{self.manager.relative_to(self.cg)}"
            else:
                self.assertEqual(cmd[-1], r.SLICE)
                output = (f"Description={self.title}\nTransient=yes\nActiveState=active\n"
                          f"ControlGroup=/{self.group.relative_to(self.cg)}")
        else:
            with open(r.__file__, "rb") as second_lock, self.assertRaises(BlockingIOError):
                fcntl.flock(second_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertEqual(cmd[0], "busctl")
            self.assertIn("--allow-interactive-authorization=no", cmd)
            i = cmd.index("StartTransientUnit")
            self.assertEqual(cmd[i+1], "ssa(sv)a(sa(sv))")
            anchor = cmd[i+2]
            self.assertEqual(cmd[i+3:i+15], ["fail", "2", "Slice", "s", r.SLICE, "PIDs",
                                             "au", "1", str(os.getpid()), "1", r.SLICE, "5"])
            self.assertEqual(cmd[-3:], ["StopWhenUnneeded", "b", "true"])
            self.title = cmd[cmd.index("Description")+2]
            self.group.mkdir()
            for key in ("Max", "High"):
                (self.group / ("memory." + key.lower())).write_text(cmd[cmd.index("Memory" + key)+2])
            for key, value in (("current", 512*r.MiB), ("peak", r.GiB), ("events", "oom_kill 0"),
                               ("pressure", "some avg10=0.00 avg60=0.00")):
                (self.group / ("memory." + key)).write_text(str(value))
            self.move(self.group / anchor)
            output = "o /org/freedesktop/systemd1/job/1"
        return SimpleNamespace(stdout=output)

    def reexec(self, tool, cmd, env):
        self.assertEqual(tool, "systemd-run")
        for option in ("--user", "--scope", "--same-dir", "--slice=" + r.SLICE,
                       "--no-ask-password", "--expand-environment=no"):
            self.assertIn(option, cmd)
        self.assertEqual(cmd[cmd.index("--")+1:], self.argv)
        scope = self.group / next(x.split("=")[1] for x in cmd if x.startswith("--unit="))
        scope.mkdir()
        (scope / "memory.current").write_text(str(32*r.MiB))
        (scope / "memory.peak").write_text(str(64*r.MiB))
        self.move(scope)
        self.execs.append(scope)
        os.environ[r.ENTRY] = env[r.ENTRY]
        raise Reexec

    def launch(self):
        with self.assertRaises(Reexec):
            r.enter(self.root, self.argv)
        self.assertIsNone(r.enter(self.root, self.argv))
        return r.sample(self.root)

    def test_probe_only_reads_controls(self):
        self.assertIn("5.00 GiB por verificar", r.probe(self.root))
        self.assertFalse(self.group.exists())
        self.assertFalse(self.execs)
        self.assertEqual([cmd[0] for cmd in self.commands], ["systemctl"])
        with patch.object(r.subprocess, "run", side_effect=subprocess.TimeoutExpired("systemctl", 5)):
            self.assertIn("Bloqueado", r.probe(self.root))
            with self.assertRaises(r.Unsafe):
                r.enter(self.root, self.argv)

    def test_same_budget_across_windows(self):
        self.ram(5*r.GiB)
        first = self.launch()
        self.assertEqual(first["max"], 3*r.GiB)
        self.assertLessEqual(first["high"], 3*r.GiB * 0.8)
        self.assertEqual(first["scope_current"], 32*r.MiB)
        self.assertEqual(first["peak"], r.GiB)
        self.assertIsNone(first["disk_inodes"])
        self.assertEqual(first["tmp_inodes"], 66000)
        self.assertTrue(first["calm"])
        self.assertIn("limitado", r.probe(self.root))
        os.environ.pop(r.ENTRY)
        self.move(self.manager / "otra.scope")
        self.ram(8*r.GiB)
        second = self.launch()
        self.assertNotEqual(first["scope"], second["scope"])
        self.assertEqual(first["max"], second["max"])
        self.assertEqual(sum(cmd[0] == "busctl" for cmd in self.commands), 1)

    def test_fail_closed_when_effective_limits_are_lost(self):
        self.launch()
        for item, replacement in (("max", "max"), ("high", "max"), ("pressure", "some avg10=nan"),
                                  ("peak", "-1"), ("events", "wrong")):
            path = self.group / ("memory." + item)
            original = path.read_text()
            path.write_text(replacement)
            with self.subTest(item=item), self.assertRaises(r.Unsafe):
                r.sample(self.root)
            path.write_text(original)
        # Incluso dos límites coherentes quedan invalidados si cambió el inicial.
        (self.group / "memory.max").write_text(str(4*r.GiB))
        (self.group / "memory.high").write_text(str(r._high(4*r.GiB)))
        with self.assertRaises(r.Unsafe):
            r.sample(self.root)

    def test_simultaneous_windows_share_one_transient_slice(self):
        original, started, local_state = r._current, Barrier(2, timeout=3), local()

        def current():
            group = original()
            if not getattr(local_state, "seen", False):
                local_state.seen = True
                started.wait()
            return group

        def window():
            with self.assertRaises(Reexec):
                r.enter(self.root, self.argv)

        with patch.object(r, "_current", current), ThreadPoolExecutor(2) as workers:
            results = [workers.submit(window) for _ in range(2)]
            for future in results:
                future.result(timeout=5)
        self.assertEqual(sum(cmd[0] == "busctl" for cmd in self.commands), 1)
        self.assertEqual(len(set(self.execs)), 2)

    def test_stricter_session_and_oom(self):
        self.launch()
        (self.manager / "memory.max").write_text(str(10*r.GiB))
        (self.manager / "memory.current").write_text(str(7*r.GiB))
        self.assertEqual(r.capacity(r.sample(self.root)), r.GiB)
        for amount, expected in ((80, "wait"), (85, "reduce"), (90, "stop")):
            (self.manager / "memory.current").write_text(str(amount*r.GiB//10))
            self.assertEqual(r.sample(self.root)["action"], expected)
        (self.manager / "memory.max").write_text("max")
        (self.group / "memory.events").write_text("oom_kill 1")
        self.assertEqual(r.sample(self.root)["action"], "stop")

    def test_wrong_scope_foreign_owner_or_unavailable_manager(self):
        self.launch()
        self.title = "Ajeno"
        with self.assertRaises(r.Unsafe):
            r.enter(self.root, self.argv)
        self.move(self.manager / "terminal.scope")
        with self.assertRaises(r.Unsafe):
            r.enter(self.root, self.argv)
        os.environ.pop(r.ENTRY)
        with self.assertRaises(r.Unsafe):
            r.enter(self.root, self.argv)
        self.assertEqual(len(self.execs), 1)

    def test_resource_pressure_and_capacity(self):
        s = self.launch()
        self.assertEqual(r.capacity(s), s["high"] - s["current"])
        self.assertEqual(r.capacity(s, r.GiB), r.capacity(s) - r.GiB)
        self.assertEqual(r.capacity(s, 5*r.GiB), 0)
        with self.assertRaises(ValueError):
            r.capacity(s, -1)
        for field, value, action in (("current", s["high"], "wait"),
                                     ("current", 9*r.GiB//2, "reduce"),
                                     ("current", s["max"], "stop"),
                                     ("pressure", 1, "wait"), ("group_pressure", 5, "reduce"),
                                     ("disk_free", r.DISK_MIN - 1, "stop"),
                                     ("tmp_free", r.TMP_MIN - 1, "stop"),
                                     ("tmp_inodes", 0, "stop"), ("disk_inodes", 400, "stop")):
            case = {**s, field: value}
            with self.subTest(field=field, value=value):
                self.assertEqual(r.action(case), action)
                self.assertEqual(r.capacity(case), 0)
        for used, expected in ((74, "run"), (75, "run"), (80, "wait"), (85, "reduce"), (90, "stop")):
            self.ram((100-used)*r.GiB//10)
            current = r.sample(self.root)
            self.assertEqual(current["action"], expected)
            self.assertEqual(current["calm"], used < 75)

    def test_no_start_without_space_or_hardware_margin(self):
        self.ram(2*r.GiB)
        with self.assertRaises(r.Unsafe):
            r.enter(self.root, self.argv)
        self.ram(7*r.GiB)
        self.tmp.f_bavail = 0
        with self.assertRaises(r.Unsafe):
            r.enter(self.root, self.argv)
        self.assertFalse(self.commands)
        self.assertFalse(self.execs)
