"""T020. Cliente y servicio MCP locales con recursos ficticios."""

import base64
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from kit.adaptadores import recursos


URI = "https://lahorda.example/manual"


class ResourceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.index = self.folder / "resources.json"
        self.publish({URI: b"manual de ensayo"})

    def publish(self, data):
        blobs = {key: base64.b64encode(value).decode("ascii") for key, value in data.items()}
        self.index.write_text(json.dumps(blobs), encoding="utf-8")

    def test_binary_snapshot_and_shutdown(self):
        expected = {URI: bytes(range(256)) * 4096, "lahorda://vacio": b""}
        self.publish(expected)
        with recursos.ResourceClient(self.folder) as client:
            proc = client._proc
            self.assertNotEqual(proc.pid, os.getpid())
            self.index.unlink()
            self.assertIsNone(client.ping())
            self.assertCountEqual(client.list(), expected)
            for uri, payload in expected.items():
                self.assertEqual(client.read(uri), payload)
        self.assertEqual(proc.returncode, 0)
        self.assertTrue(proc.stdin.closed and proc.stdout.closed)
        with self.assertRaises(RuntimeError):
            client.ping()

    def test_only_literal_keys(self):
        other = self.folder / "privado"
        other.write_bytes(b"secreto ficticio")
        with recursos.ResourceClient(self.folder) as client:
            for uri in (other.as_uri(), str(other), "privado", "../privado",
                        URI + "?otro=1", "https://externo.invalid"):
                with self.subTest(uri=uri), self.assertRaises(FileNotFoundError):
                    client.read(uri)
            with self.assertRaises(ValueError):
                client.read(URI + "\n")
            self.assertEqual(client.read(URI), b"manual de ensayo")

    def test_reject_invalid_map(self):
        for raw in ('[]', '{"a":"","a":""}', '{"a":"?"}', '{"a":null}'):
            self.index.write_text(raw, encoding="utf-8")
            with self.subTest(raw=raw), self.assertRaises(OSError):
                with recursos.ResourceClient(self.folder):
                    self.fail("Aceptó un mapa inválido")
        self.publish({URI: bytes(1 + (1 << 20))})
        with self.assertRaises(OSError), recursos.ResourceClient(self.folder):
            self.fail("Aceptó un recurso de más de 1 MiB")
        self.publish({URI: b"normal"})
        original = self.index.rename(self.folder / "otro")
        self.index.symlink_to(original)
        with self.assertRaises(OSError), recursos.ResourceClient(self.folder):
            self.fail("Aceptó un enlace simbólico")

    def test_stdio_frames_and_permissions(self):
        init = {"protocolVersion": "2025-11-25", "capabilities": {},
                "clientInfo": {"name": "ensayo", "version": "1"}}
        frames = [
            {"id": 1, "method": "resources/list"},
            {"id": 2, "method": "initialize", "params": init},
            {"id": 3, "method": "resources/read", "params": {"uri": URI}},
            {"method": "notifications/initialized"},
            {"id": "p", "method": "ping"},
            {"id": 4, "method": "tools/call", "params": {"name": "escribir"}},
            {"id": 5, "method": "resources/read", "params": {"uri": URI}},
            {"id": 6, "method": "resources/read", "params": {"uri": []}},
        ]
        denied = ("tasks/reserve", "tasks/claim", "credits/select", "resources/write", "auth/login")
        frames.extend({"id": i, "method": name} for i, name in enumerate(denied, 7))
        before = self.index.read_bytes()
        lines = [json.dumps({"jsonrpc": "2.0", **frame}) + "\n" for frame in frames]
        result = subprocess.run(
            [sys.executable, "-I", "-S", "-B", str(Path(recursos.__file__).resolve()), "--stdio"],
            cwd=self.folder, env={}, input="".join(lines), capture_output=True,
            text=True, encoding="utf-8", timeout=5, check=True,
        )
        replies = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertTrue(all(reply["jsonrpc"] == "2.0" for reply in replies))
        self.assertEqual([reply["id"] for reply in replies], [f["id"] for f in frames if "id" in f])
        self.assertEqual(list(self.folder.iterdir()), [self.index])
        self.assertEqual(self.index.read_bytes(), before)
        self.assertEqual(replies[1]["result"]["protocolVersion"], "2025-11-25")
        self.assertEqual(replies[1]["result"]["capabilities"], {"resources": {}})
        self.assertEqual(replies[3]["result"], {})
        self.assertEqual(replies[5]["result"]["contents"],
                         [{"uri": URI, "blob": "bWFudWFsIGRlIGVuc2F5bw=="}])
        self.assertEqual([reply["error"]["code"] for reply in replies if "error" in reply],
                         [-32600, -32600, -32601, -32602] + [-32601] * len(denied))

    def test_isolated_environment_and_exception(self):
        with patch.dict(os.environ, {"PROVEEDOR_FICTICIO": "valor de prueba"}):
            with patch.object(subprocess, "Popen", wraps=subprocess.Popen) as launch:
                with self.assertRaisesRegex(RuntimeError, "interrupción"):
                    with recursos.ResourceClient(self.folder) as client:
                        proc = client._proc
                        raise RuntimeError("interrupción")
        self.assertEqual(launch.call_args.kwargs["env"], {})
        self.assertIn("-I", launch.call_args.args[0])
        self.assertEqual(proc.returncode, 0)

    def test_premature_close_during_list(self):
        # Terminar el proceso local tras recibir la consulta, antes del fin de la trama.
        start = subprocess.Popen
        script = """
import json, sys
for frame in sys.stdin:
    request = json.loads(frame)
    if request["method"] == "initialize":
        hello = dict(protocolVersion=request["params"]["protocolVersion"], capabilities=dict(resources={}))
        print(json.dumps(dict(jsonrpc="2.0", id=request["id"], result=hello)), flush=True)
    if request["method"] == "resources/list":
        sys.stdout.write(sys.argv[1])
        sys.exit(7)
"""
        for prefix in ("", '{"jsonrpc":"2.0","result":'):
            def launch(args, **options):
                return start([sys.executable, "-I", "-B", "-S", "-c", script, prefix], **options)

            before = self.index.read_bytes()
            with self.subTest(prefix=prefix), patch.object(subprocess, "Popen", launch):
                with self.assertRaisesRegex(OSError, "interrumpido"), recursos.ResourceClient(self.folder) as client:
                    proc = client._proc
                    client.list()
                self.assertEqual(proc.returncode, 7)
                self.assertTrue(proc.stdin.closed and proc.stdout.closed)
                self.assertEqual(self.index.read_bytes(), before)
                self.assertEqual(list(self.folder.iterdir()), [self.index])

    def test_timeout_kills_stalled_process(self):
        with self.assertRaises(TimeoutError):
            with recursos.ResourceClient(self.folder) as client:
                proc = client._proc
                proc.send_signal(signal.SIGSTOP)
                with patch.object(recursos, "TIMEOUT", 0.1):
                    client.ping()
        self.assertIsNotNone(proc.returncode)
        self.assertTrue(proc.stdin.closed and proc.stdout.closed)


if __name__ == "__main__":
    unittest.main()
