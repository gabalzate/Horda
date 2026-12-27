"""Adaptadores de la octava jornada. Solo archivos y respuestas ficticios."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from herramientas import clientes8 as client, jornada
from herramientas.clientes_tercera import Retry


class ClientsTests(unittest.TestCase):
    def setUp(self):
        area = TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.root = Path(area.name).resolve()
        self.work = self.root / "taller"
        self.work.mkdir()
        self.env = {"PATH": str(self.root), "HOME": str(self.root),
                    "NAN_API_KEY": "dato-de-prueba", "OTRO": "ficticio"}
        self.enterContext(patch.dict(os.environ, self.env, clear=True))

    def prepare(self, role, files=()):
        tmp = self.root / role
        tmp.mkdir()
        return client.prepare(role, "Ensayo", self.work, tmp, files)

    def test_availability(self):
        for role in client.MODELS:
            self.assertIn("Falta", client.available(role))
        for tool in ("codex", "opencode", "pi", "claude"):
            path = self.root / tool
            path.touch(mode=0o700)
        self.assertIn("extensión", client.available("deepseek"))
        extension = jornada.pi_extension()
        extension.parent.mkdir(parents=True)
        extension.touch()
        for role in client.MODELS:
            self.assertEqual("", client.available(role))
        self.assertTrue(client.available("neon"))
        with self.assertRaises(jornada.Halt):
            self.prepare("neon")
        with self.assertRaises(jornada.Halt):
            client.parse("neon", b"texto", b"", 0)

    def test_astras(self):
        for i in range(1, 6):
            role = f"astra-{i}"
            args, env, data = self.prepare(role)
            self.assertEqual("codex", args[0])
            self.assertEqual("gpt-6.3-astra", args[args.index("--model")+1])
            self.assertEqual("workspace-write", args[args.index("--sandbox")+1])
            self.assertIn('model_reasoning_effort="xhigh"', args)
            self.assertIn("--ephemeral", args)
            self.assertEqual(str(self.root / role), env["TMPDIR"])
            self.assertNotIn("NAN_API_KEY", env)
            self.assertEqual(data, b"Ensayo")
            self.assertEqual(client.parse(role, b"Prueba de permisos", b"", 0),
                             ("Prueba de permisos", {}))

    def test_pi_without_tools(self):
        args, env, data = self.prepare("deepseek")
        self.assertEqual("pi", args[0])
        self.assertEqual("nan/deepseek-v4-flash", args[args.index("--model")+1])
        for flag in ("--no-tools", "--no-session", "--no-mcp", "--no-context-files", "--no-skills"):
            self.assertIn(flag, args)
        self.assertEqual(args[args.index("--extension")+1], str(jornada.pi_extension()))
        self.assertNotIn("NAN_API_KEY", env)
        self.assertEqual(data, b"Ensayo")

    def test_opus_isolated(self):
        (self.work / "x.py").touch()
        args, env, data = self.prepare("opus", ("x.py",))
        self.assertIn(b"x.py", data)
        self.assertNotIn("NAN_API_KEY", env)
        self.assertEqual("claude", args[0])
        self.assertEqual("Read,Edit,Write", args[args.index("--tools")+1])
        for flag in ("--restricted", "--safe-mode", "--strict-mcp-config", "--no-session-persistence"):
            self.assertIn(flag, args)
        result = {"subtype": "success", "result": "Informe", "modelUsage": {"claude-opus": {}},
                  "usage": {"input_tokens": 5, "output_tokens": 8}}
        def parse(**kw):
            return client.parse("opus", json.dumps(result | kw).encode(), b"", 0)
        self.assertEqual(parse(), ("Informe", {"total_tokens": 13}))
        with self.assertRaises(jornada.Halt):
            parse(permission_denials=[{"tool": "Write"}])
        with self.assertRaises(jornada.Halt):
            parse(modelUsage={"sonnet": {}})

    def test_reject_wrong_files_and_temporary_paths(self):
        temp = self.root / "temp"
        temp.mkdir()
        def reject(*names):
            with self.assertRaises(jornada.Halt):
                client.prepare("opus", "Ensayo", self.work, temp, names)
        reject()
        reject("a.py")
        reject("../a.py")
        reject(str(self.work / "a.py"))
        (self.work / "a.py").touch()
        (self.work / "otro").symlink_to("a.py")
        reject("a.py", "otro")
        (self.work / "otro").unlink()
        (self.work / "otro").hardlink_to(self.work / "a.py")
        reject("a.py", "otro")
        (self.work / "otro").unlink()
        (self.work / "otro").touch()
        reject("a.py")
        (self.work / "otro").unlink()
        (temp / "estado").touch()
        reject("a.py")
        with self.assertRaises(jornada.Halt):
            client.prepare("astra-2", "Ensayo", self.work, Path("."), ())

    def test_qwen_profiles(self):
        configs = []
        for role, model in (("qwen4", "qwen4-35b-a3b"), ("qwen4-max", "qwen4-max")):
            args, env, data = self.prepare(role)
            self.assertIn("--standalone", args)
            self.assertIn("--archived", args)
            self.assertNotIn("--continue", args)
            self.assertNotIn("--auto", args)
            self.assertEqual("nan/"+model, args[args.index("--model")+1])
            self.assertEqual(str(self.root / role), env["HOME"])
            self.assertEqual(env["HOME"], env["TMPDIR"])
            self.assertNotIn("NAN_API_KEY", env)
            self.assertNotIn("OTRO", env)
            self.assertEqual(data, b"Ensayo")
            config = Path(env["XDG_CONFIG_HOME"]) / "opencode/opencode.json"
            configs.append(config)
            profile = json.loads(config.read_text())
            self.assertEqual("nan/"+model, profile["model"])
            self.assertEqual([model], list(profile["provider"]["nan"]["models"]))
            for action in ("tool.use", "plugin.use", "mcp.use", "skill.use", "websearch.use"):
                self.assertIn({"action": action, "resource": "*", "effect": "deny"}, profile["policies"])
        self.assertNotEqual(*configs)
        configs[0].unlink()
        self.assertTrue(configs[1].is_file())

    def stream(self, first_model="nan/qwen4-max", **fields):
        rows = [{"type": "step_start", "sessionID": "uno", "model": first_model},
                {"type": "text", "part": {"text": "Informe", "messageID": "m1"}},
                {"type": "step_finish", "part": {"reason": "stop", "tokens": {"total": 0}, **fields}}]
        return "\n".join(map(json.dumps, rows)).encode()

    def test_qwen_response_is_bound_to_its_model_and_session(self):
        for role, other in (("qwen4", "qwen4-max"), ("qwen4-max", "qwen4")):
            model = client.QWEN[role]
            result = self.stream(model, modelID=model.split("/")[-1], providerID="nan")
            self.assertEqual(client.parse(role, result, b"", 0), ("Informe", {"total_tokens": 0}))
            with self.assertRaises(jornada.Halt):
                client.parse(other, result, b"", 0)
            for bad in (dict(providerID="otro"), dict(messageID="otro"), dict(sessionID="dos"),
                        dict(modelID=client.QWEN[other]), dict(model="nan/gemma4")):
                with self.assertRaises(jornada.Halt):
                    client.parse(role, self.stream(model, **bad), b"", 0)

    def test_qwen_partial_or_tool(self):
        for data in (self.stream(reason="length"), self.stream().splitlines()[0], b"{"):
            with self.assertRaises(Retry):
                client.parse("qwen4-max", data, b"", 0)
        with self.assertRaises(jornada.Halt):
            client.parse("qwen4-max", self.stream().replace(b'"type": "text"', b'"type": "tool_use"'), b"", 0)

    def test_quota_and_congestion(self):
        for error in ("429 Too many requests", "HTTP 429 rate limit", "rate_limit_exceeded"):
            with self.assertRaisesRegex(Retry, "temporal"):
                client.parse("deepseek", b"", error.encode(), 1)
        for error in ("429 individual quota reached", "quota_reached", "429 You have reached your quota",
                      "HTTP 402 Payment Required", "429 QUOTA_EXCEEDED", "insufficient balance"):
            data = json.dumps({"type": "error", "error": error + " no-publicar"}).encode()
            with self.assertRaisesRegex(jornada.Halt, "Cuota") as ctx:
                client.parse("qwen4-max", data, b"", 0)
            self.assertNotIn("no-publicar", str(ctx.exception))
            with self.assertRaises(jornada.Halt):
                client.parse("astra-1", b"", data, 1)
            with self.assertRaisesRegex(jornada.Halt, "Cuota"):
                client.parse("deepseek", error.encode(), b"", 0)

    def test_local_errors_are_not_answer_or_retry(self):
        for msg in (b"Sandbox initialization failed", b"Permission denied", b"No space left on device",
                    b"error: bwrap: creating new namespace failed: Operation not permitted",
                    b"error: Disk quota exceeded", b"error: Sandbox(LandlockRestrict)"):
            with self.assertRaisesRegex(jornada.Halt, "local"):
                client.parse("astra-1", b"", msg, 1)
            with self.assertRaisesRegex(jornada.Halt, "local"):
                client.parse("astra-1", msg, b"", 0)
        report = "Informe de permisos y 429. La prueba reproduce «Permission denied»."
        self.assertEqual(client.parse("deepseek", report.encode(), b"", 0), (report, {}))
        with self.assertRaisesRegex(jornada.Halt, "autenticación"):
            client.parse("deepseek", b"", b"401 Unauthorized", 1)
