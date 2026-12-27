"""Clientes ficticios. No se invocan procesos ni se consulta la cuenta."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from herramientas import clientes8, jornada
from herramientas.clientes_tercera import Retry
from herramientas.decima import clientes as c


def stream(selected, *, text="Entrega", stop="stop", **fields):
    rows = [{"type": "step_start", "sessionID": "s", "model": selected},
            {"type": "text", "part": {"text": text, "messageID": "m"}},
            {"type": "step_finish", "part": {"reason": stop, **fields}}]
    return "\n".join(map(json.dumps, rows)).encode()


class ClientesDécima(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.work = self.root / "taller"
        self.work.mkdir()
        self.enterContext(patch.dict(os.environ, {"PATH": str(self.root), "HOME": str(self.root),
                                                 "NAN_API_KEY": "ficticia"}, clear=True))

    def prepare(self, role, files=()):
        tmp = self.root / ("prueba-" + role)
        tmp.mkdir()
        args, env, payload = c.prepare(role, "Ensayo", self.work, tmp, files)
        self.assertEqual(args[0], c.EXECUTABLES[role])
        self.assertEqual(args[args.index("--model") + 1], c.MODELS[role])
        self.assertEqual(env["TMPDIR"], str(tmp))
        self.assertNotIn("NAN_API_KEY", env)
        self.assertTrue(payload.endswith(b"Ensayo"))
        return args, env

    def test_roles(self):
        self.assertEqual(len(c.ROLES), 12)
        self.assertEqual(len(set(c.ROLES)), 12)
        self.assertEqual(set(c.ROLES), set(c.MODELS))
        self.assertEqual(set(c.ROLES), set(c.EXECUTABLES))
        self.assertEqual(len(c.NAN), 6)
        self.assertEqual(set(c.NAN), set(c.EDITORS) | set(c.READERS))
        self.assertEqual(c.READERS, ("qwen4", "deepseek"))
        self.assertEqual([r for r in c.ROLES if c.EXECUTABLES[r] == "codex"], ["astra-1", "astra-2", "astra-3"])
        self.assertIn("read-only", self.prepare("astra-2")[0])
        self.assertIn("--ephemeral", self.prepare("astra-1")[0])
        self.assertNotIn("kimi", clientes8.MODELS)
        for role in ("neon", "glm54", "astra-4", "astra-5"):
            self.assertTrue(c.available(role))
            with self.assertRaises(jornada.Halt):
                self.prepare(role)
            with self.assertRaises(jornada.Halt):
                c.parse(role, b"ok", b"", 0)

    def test_integrator_requires_isolation(self):
        with self.assertRaises(jornada.Halt):
            self.prepare("astra-3")

    def test_local_tools_only(self):
        for role in c.ROLES:
            self.assertIn("Falta", c.available(role))
        for binary in set(c.EXECUTABLES.values()):
            (self.root / binary).touch(mode=0o700)
        for role in ("deepseek", "deepseek-datos"):
            self.assertIn("extensión", c.available(role))
        extension = jornada.pi_extension()
        extension.parent.mkdir(parents=True)
        extension.touch()
        for role in c.ROLES:
            self.assertEqual(c.available(role), "")

    def test_three_opus(self):
        (self.work / "muestra.py").touch()
        self.assertEqual(set(c.CLAUDE), {"claude-kit", "claude-autonomia", "opus"})
        for role in c.CLAUDE:
            args, _ = self.prepare(role, ("muestra.py",))
            self.assertEqual(args[0], "claude")
            self.assertEqual(args[args.index("--tools") + 1], "Read,Edit,Write")
            self.assertIn("opus", args)
            self.assertIn("--restricted", args)
            self.assertIn("--no-session-persistence", args)
            with self.assertRaises(jornada.Halt):
                c.prepare(role, "Ensayo", self.work, self.root / ("prueba-" + role), ("../otro.py",))
            result = {"subtype": "success", "result": "Parche", "modelUsage": {"claude-opus": {}},
                      "usage": {"input_tokens": 3, "output_tokens": 2}}
            self.assertEqual(c.parse(role, json.dumps(result).encode(), b"", 0),
                             ("Parche", {"total_tokens": 5}))
            result["permission_denials"] = [{"tool": "Write"}]
            with self.assertRaises(jornada.Halt):
                c.parse(role, json.dumps(result).encode(), b"", 0)

    def test_pi(self):
        for role in ("deepseek-datos", "deepseek"):
            args, _ = self.prepare(role)
            self.assertEqual(args[0], "pi")
            self.assertIn("nan/deepseek-v4-flash", args)
            for flag in ("--no-tools", "--no-session", "--no-mcp", "--no-context-files", "--no-skills"):
                self.assertIn(flag, args)
            self.assertEqual(c.parse(role, b"Texto", b"", 0), ("Texto", {}))

    def test_opencode_profiles(self):
        for role, name in (("kimi", "kimi-k3.1-pro"), ("qwen4-max", "qwen4-max"),
                           ("max-integridad", "qwen4-max"), ("qwen4", "qwen4-35b-a3b")):
            args, env = self.prepare(role)
            self.assertEqual(args[0], "opencode")
            self.assertIn("nan/" + name, args)
            self.assertIn("--standalone", args)
            self.assertEqual(env["HOME"], env["TMPDIR"])
            config = Path(env["XDG_CONFIG_HOME"]) / "opencode/opencode.json"
            profile = json.loads(config.read_text())
            self.assertEqual(profile["model"], "nan/" + name)
            self.assertEqual(list(profile["provider"]["nan"]["models"]), [name])
            for action in ("tool.use", "plugin.use", "mcp.use", "skill.use", "websearch.use"):
                self.assertIn(dict(action=action, resource="*", effect="deny"), profile["policies"])
            self.assertEqual(c.parse(role, stream(name, providerID="nan", modelID=name,
                                                  tokens={"total": 18}), b"", 0),
                             ("Entrega", {"total_tokens": 18}))

    def test_no_mixing(self):
        model = "nan/kimi-k3.1-pro"
        for bad in (dict(modelID="nan/qwen4-max"), dict(providerID="otro"), dict(messageID="n"),
                    dict(sessionID="t"), dict(model="glm5.3")):
            with self.assertRaises(jornada.Halt):
                c.parse("kimi", stream(model, **bad), b"", 0)
        with self.assertRaises(jornada.Halt):
            c.parse("kimi", stream("nan/qwen4-max"), b"", 0)
        with self.assertRaises(jornada.Halt):
            c.parse("qwen4-max", stream(model), b"", 0)
        for n in (True, None, -1, "10"):
            self.assertEqual(c.parse("kimi", stream(model, tokens={"total": n}), b"", 0),
                             ("Entrega", {}))
        with self.assertRaises(jornada.Halt):
            c.parse("kimi", stream(model).replace(b'"type": "text"', b'"type": "tool_use"'), b"", 0)
        with self.assertRaises(Retry):
            c.parse("kimi", stream(model, stop="length"), b"", 0)
        with self.assertRaises(Retry):
            c.parse("kimi", b"{", b"", 0)

    def test_opencode_usage(self):
        for role in ("qwen4", "qwen4-max", "max-integridad", "kimi"):
            counts = {"input": 4, "output": 1}
            result = stream(c.MODELS[role], tokens=counts)
            self.assertEqual(c.parse(role, result, b"", 0)[1],
                             {"input_tokens": 4, "output_tokens": 1, "total_tokens": 5})
            result = stream(c.MODELS[role], tokens=dict(counts, total=7))
            self.assertEqual(c.parse(role, result, b"", 0)[1], {"total_tokens": 7})
            for incomplete in ({"input": 4}, {"output": 1}, dict(counts, input=True)):
                result = stream(c.MODELS[role], tokens=incomplete)
                self.assertEqual(c.parse(role, result, b"", 0)[1], {})

    def test_quota(self):
        for role in c.NAN:
            with self.assertRaisesRegex(Retry, "temporal"):
                c.parse(role, b"", b"429 Too many requests", 1)
            with self.assertRaisesRegex(jornada.Halt, "Cuota") as exc:
                c.parse(role, b"", b"402 no-publicar", 1)
            self.assertNotIn("no-publicar", str(exc.exception))
