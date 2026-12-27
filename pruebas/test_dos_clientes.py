"""I03 · Dos terminales de ensayo. Solo se ejecutan las consolas locales del kit."""

from concurrent.futures import ThreadPoolExecutor
import fcntl
from hashlib import sha256
from importlib.util import find_spec
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(find_spec("django"), "Falta Django")
class PublicErrorTests(unittest.TestCase):
    def test_rejection_before_opening_profile(self):
        from pruebas import dos_clientes
        from servidor.agentes.contrato import Rejected

        error = dict(code="protocol_unsupported", supported=["1.0.0"])
        for client, via in dos_clientes.CLIENTS.items():
            with self.subTest(transport=via), patch.object(
                    dos_clientes, "public_" + via, return_value=([], {"error": error})) as request:
                with self.assertRaises(Rejected) as failure:
                    dos_clientes.preview(None, client, None, {}, {"kit_version": "0.4.0"}, None)
                self.assertEqual(failure.exception.error, error)
                request.assert_called_once()


def inventory(root):
    return {p.relative_to(root): (p.stat().st_mode, p.stat().st_mtime_ns,
                                  sha256(p.read_bytes()).digest() if p.is_file() else None)
            for p in root.rglob("*")}


@unittest.skipUnless(find_spec("django"), "Falta Django")
class TwoClientsTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(TemporaryDirectory(prefix="salas de La Horda # "))
        self.env = {"PATH": os.defpath, "TMPDIR": tmp}
        result = subprocess.run([sys.executable, "-B", "-W", "error", "-m", "pruebas.dos_clientes",
                                 "preparar", "--json"], cwd=ROOT, env=self.env, timeout=30,
                                text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        info = json.loads(result.stdout)
        self.project = info["project_id"]
        self.room = Path(info["directory"])
        self.database = self.room / "proyecto/history.db"
        self.assertEqual(self.room.parent, Path(tmp))
        self.assertEqual(info["manual"], (ROOT / "docs/protocolo/manual.md").as_uri())
        self.assertEqual(info["clients"], ["claude", "pi"])
        for path in (self.room, self.room / "proyecto", self.room / "claude", self.room / "pi"):
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(self.database.stat().st_mode), 0o600)

    def invoke(self, client, *args):
        result = subprocess.run(["./ensayo", *args, "--json"], cwd=self.room / client, env=self.env,
                                text=True, capture_output=True, timeout=35)
        for private in (str(self.room), "PRIVATE KEY", "PUBLIC KEY", "session_id", "signature",
                        "Avance privado", "progress_id", "Traceback"):
            self.assertNotIn(private, result.stdout + result.stderr)
        return result

    def call(self, client, *args, status=0):
        result = self.invoke(client, *args)
        self.assertEqual(result.returncode, status, result.stderr)
        if status:
            self.assertFalse(result.stdout)
            return result.stderr
        self.assertFalse(result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(data["project_id"], self.project)
        return data

    def follow(self, client, turn, deliveries):
        page = self.call(client, "seguimiento", turn["tracking_url"])
        self.assertEqual((page["access"], page.get("deliveries", 0)), ("read_only", deliveries))
        for field in ("tracking_url", "question_id", "version", "alias"):
            self.assertEqual(page[field], turn[field])

    def test_busy_room_and_concurrent_first_turn(self):
        fd = os.open(self.room, os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fcntl.flock(fd, fcntl.LOCK_SH)
            before = inventory(self.room)
            self.assertIn("La sala está ocupada", self.call("claude", "participar", "P2", status=1))
            self.assertEqual(inventory(self.room), before)
        finally:
            os.close(fd)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: self.invoke("claude", "participar", "P2"), range(2)))
        winner, loser = sorted(results, key=lambda r: r.returncode)
        self.assertEqual((winner.returncode, loser.returncode), (0, 1))
        self.assertEqual((winner.stderr, loser.stdout), ("", ""))
        self.assertRegex(loser.stderr, "La sala está ocupada|Este turno ya se inició")
        first = json.loads(winner.stdout)
        self.assertEqual((first["project_id"], first["status"]), (self.project, "closed"))
        for pattern in ("identidad/agente.pem", "recibos/*.txt"):
            self.assertEqual(len(list((self.room / "kit-claude").glob("agentes/*/" + pattern))), 1)
        before = inventory(self.room)
        self.assertIn("Este turno ya se inició", self.call("claude", "participar", "P2", status=1))
        self.assertEqual(inventory(self.room), before)
        second = self.call("pi", "participar", "P2")
        self.assertEqual(second["previous"], first["tracking_url"])
        self.assertNotEqual(first["agent_id"], second["agent_id"])
        self.follow("pi", first, 0)

    def test_read_without_profile_then_handoff_and_receipt(self):
        before = inventory(self.room)
        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = pool.map(lambda name: self.call(name, "ver"), ("claude", "pi"))
        catalog = json.loads((ROOT / "docs/protocolo/catalogo.json").read_bytes())
        for view, via in ((first, "mcp"), (second, "rest")):
            self.assertEqual((view["transport"], view["account"], view["session"]), (via, False, False))
            self.assertEqual(view["executed"], ["explore"])
            self.assertNotIn("agent_id", view)
            self.assertEqual(len(view["advertised"]), 12)
            self.assertEqual(view["advertised"], [catalog[via].format(op=r["op"]) for r in catalog["operations"]])
        self.assertEqual(first["principles"], catalog["principles"])
        for field in ("leaves", "public", "manual", "package_sha256", "constitution", "principles",
                      "kit", "catalog", "protocol"):
            self.assertEqual(first[field], second[field])
        leaves = {item["question_id"]: item for item in first["leaves"]}
        self.assertEqual(set(leaves), {"P2", "P3"})
        self.assertEqual(first["public"], dict(project_id=self.project, question_id="P2", source_ids=[],
                                               open_task_ids=[leaves["P2"]["task_id"]]))
        self.assertEqual(before, inventory(self.room))
        self.assertFalse(list(self.room.glob("kit-*")))
        self.assertIn("primer cliente", self.call("pi", "participar", "P2", status=1))
        self.call("claude", "participar", "P3", status=2)
        self.assertEqual(before, inventory(self.room))

        mcp = self.call("claude", "participar", "P2")
        self.assertFalse((self.room / "kit-pi").exists())
        between = inventory(self.room)
        self.follow("claude", mcp, 0)
        with ThreadPoolExecutor(max_workers=2) as pool:
            previews = list(pool.map(lambda name: self.call(name, "ver"), ("claude", "pi")))
        self.assertEqual(previews, [first, second])
        self.assertEqual(inventory(self.room), between)
        previous = inventory(self.room / "kit-claude")
        shared = self.room / "kit-pi"
        shared.symlink_to(self.room / "kit-claude")
        self.assertIn("Este turno ya se inició", self.call("pi", "participar", "P2", status=1))
        self.assertEqual(previous, inventory(self.room / "kit-claude"))
        shared.unlink()
        rest = self.call("pi", "participar", "P2")
        self.assertEqual(previous, inventory(self.room / "kit-claude"))
        guide = (ROOT / "docs/protocolo/dos-clientes.md").read_text()
        rows = re.findall(r"^\| (O\d+) \| `([a-z_]+)` \| ([\d—]+) \| ([\d—]+) \|$", guide, re.M)
        self.assertEqual([(uid, op) for uid, op, *_ in rows], [(r["id"], r["op"]) for r in catalog["operations"]])
        for column, client in ((2, mcp), (3, rest)):
            order = sorted((int(r[column]), r[1]) for r in rows if r[column] != "—")
            self.assertEqual(order, list(enumerate(client["executed"], 1)))
        self.assertNotEqual(mcp["agent_id"], rest["agent_id"])
        self.assertNotEqual(mcp["tracking_url"], rest["tracking_url"])
        self.assertEqual(rest["previous"], mcp["tracking_url"])
        self.assertEqual((mcp["tokens"], rest["tokens"], rest["reception"]), (0, 1234, "recorded"))
        for name, result in (("claude", mcp), ("pi", rest)):
            self.assertEqual((result["alias"], result["status"], result["question_id"]), ("Nube", "closed", "P2"))
            self.assertFalse(result["account"] or result["in_sample"])
            kit = self.room / ("kit-" + name)
            self.assertEqual(stat.S_IMODE(kit.stat().st_mode), 0o700)
            self.assertEqual((kit / "programa/vigente").read_text().strip(), first["package_sha256"])
            key, = kit.glob("agentes/*/identidad/agente.pem")
            self.assertEqual(stat.S_IMODE(key.stat().st_mode), 0o600)
            saved, = kit.glob("agentes/*/recibos/*.txt")
            self.assertEqual(saved.read_text().strip(), result["tracking_url"])
            self.assertEqual(stat.S_IMODE(saved.stat().st_mode), 0o600)

        after = inventory(self.room)
        queries = (("claude", mcp, 0), ("pi", rest, 1))
        with ThreadPoolExecutor(max_workers=2) as pool:
            for job in [pool.submit(self.follow, *args) for args in queries]:
                job.result()
        self.assertEqual(inventory(self.room), after)
        for name, result, deliveries in reversed(queries):
            self.follow(name, result, deliveries)
            self.follow("pi" if name == "claude" else "claude", result, deliveries)
            self.call(name, "participar", "P2", status=1)
        self.call("pi", "seguimiento", mcp["tracking_url"].replace(self.project, "otra"), status=1)
        self.assertEqual(after, inventory(self.room))
        db = sqlite3.connect(self.database.as_uri() + "?mode=ro", uri=True)
        self.addCleanup(db.close)
        self.assertEqual(db.execute("SELECT count(*) FROM administracion_project").fetchone(), (1,))
        self.assertEqual(db.execute("SELECT count(*) FROM auth_user").fetchone(), (0,))
        self.assertEqual(db.execute("SELECT count(*) FROM agentes_founderevent").fetchone(), (0,))
        self.assertEqual(db.execute("SELECT count(*) FROM agentes_agentreportconsent").fetchone(), (0,))
        self.assertEqual(db.execute("SELECT agent_id,tokens FROM agentes_usagereport").fetchall(),
                         [(rest["agent_id"], 1234)])
        self.assertEqual(db.execute("SELECT agent_id,receipt_id,acknowledged FROM agentes_deliverybinding").fetchall(),
                         [(rest["agent_id"], rest["receipt_id"].replace("-", ""), 1)])

    def test_modified_manual_catalog_or_permissions_block_participation(self):
        desk = self.room / "claude"
        before = inventory(self.database.parent)
        for filename in ("catalogo.json", "manual.md"):
            path = desk / filename
            original = path.read_bytes()
            path.write_bytes(original + b" ")
            self.assertIn("Ha cambiado", self.call("claude", "participar", "P2", status=1))
            path.write_bytes(original)
        desk.chmod(0o755)
        self.call("claude", "participar", "P2", status=1)
        desk.chmod(0o700)
        (self.room / "kit-claude").symlink_to(self.room / "pi")
        self.call("claude", "participar", "P2", status=1)
        self.assertEqual(before, inventory(self.database.parent))
        self.assertFalse(list(self.room.rglob("agente.pem")))
