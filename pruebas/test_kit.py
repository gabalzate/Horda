"""T020. Recorrido completo en copias privadas y con un servicio MCP local."""

from base64 import b64decode, b64encode
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import os
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from kit import ensayo
from kit.adaptadores import recursos
from kit.nucleo import instalar as kit, identidad


MANUAL = kit.BASE + "manual"
CATALOG = kit.BASE + "catalogo.json"


class KitTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="ensayo con espacios ")
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.root = self.work / "cliente"
        self.files = ensayo.artifacts()
        self.folder, self.trust = ensayo.publish(self.work, self.files)
        self.map = self.folder / "resources.json"
        self.current = self.root / "programa/vigente"
        self.card = json.loads(self.files[CATALOG])
        self.profile = kit.select_kit(self.card, kit.PROFILE)
        self.package = self.profile["package_url"]

    def install(self, agent="agente-01"):
        return kit.install(self.folder, MANUAL, self.trust, self.root, agent)

    def test_interrupted_discovery_preserves_installed_files(self):
        """El descubrimiento precede a la instalación. Un nombre temporal no acredita su origen."""
        read = recursos.ResourceClient.read

        def interrupt(client, uri):
            if uri == target:
                client._proc.terminate()
                client._proc.wait(timeout=5)
                interrupted.append(client._proc)
            return read(client, uri)

        def snapshot():
            return {path.relative_to(self.root): (path.lstat().st_mode,
                    path.readlink() if path.is_symlink() else path.read_bytes() if path.is_file() else None)
                    for path in self.root.rglob("*")}

        for installed in (False, True):
            if installed:
                report = self.install()
                (self.root / "tmp12345678").write_bytes(b"Nota del participante")
                foreign = self.current.parent / "tmp12345678"
                foreign.mkdir()
                (foreign / "origen").write_bytes(b"Otro proyecto")
                (self.root / "tmpenlace01").symlink_to(foreign)
            before = snapshot()
            for target in (MANUAL + ".manifest.json", CATALOG, self.package):
                interrupted = []
                with (self.subTest(installed=installed, uri=target),
                      patch.object(recursos.ResourceClient, "read", interrupt)):
                    with self.assertRaises(OSError):
                        self.install()
                    proc, = interrupted
                    self.assertIsNotNone(proc.returncode)
                    self.assertTrue(proc.stdin.closed and proc.stdout.closed)
                    self.assertEqual(self.root.exists(), installed)
                    self.assertEqual(snapshot(), before)
        self.assertEqual(self.install(), report)

    def test_interrupted_stage_removes_only_its_own_directory(self):
        report = self.install()
        programs = self.current.parent
        saved = self.root / "tmp12345678"
        saved.write_bytes(b"Datos ajenos")
        before = set(programs.iterdir())
        write = Path.write_bytes

        def fail(path, content):
            write(path, content)
            raise InterruptedError("Fin de la copia")

        with patch.object(Path, "write_bytes", fail), self.assertRaisesRegex(InterruptedError, "Fin de la copia"):
            kit._stage(programs, "a" * 64, {"files": {"consola.py": "# muestra"}})
        self.assertEqual(set(programs.iterdir()), before)
        self.assertEqual(saved.read_bytes(), b"Datos ajenos")
        self.assertEqual(self.install(), report)

    def test_manual_to_installed_adapter(self):
        with patch.dict(os.environ, {"API_KEY": "dato-ficticio-a-excluir"}):
            report = self.install()
        self.assertEqual(report["connection"], "mcp-stdio")
        self.assertEqual(report["kit_id"], "universal")
        self.assertEqual(report["kit_version"], self.profile["kit_version"])
        # Cambiar el programa bajo la misma versión impediría volver con una copia
        # anterior. El diálogo de consentimiento pertenece al anfitrión privado.
        if report["kit_version"] == "0.4.0":
            self.assertEqual(report["package_sha256"],
                             "4cc76cfb17160aa96f4387ec5b0ca967fa75c80f241d01fe684feba8c722df92")
        self.assertEqual(self.current.read_text().strip(), report["package_sha256"])
        program = self.current.parent / report["package_sha256"]
        self.assertEqual({path.name for path in program.iterdir()}, kit.MODULES)
        self.assertEqual(report["technology"]["environment_version"], sys.version.split()[0])
        self.assertIsNone(report["technology"]["model"])
        self.assertFalse(report["study"])
        self.assertFalse(report["offered_resources"])
        text = ensayo.preview(report)
        for principle in self.card["principles"]:
            self.assertIn(principle, text)
        values = [b64decode(raw, validate=True) for raw in json.loads(self.map.read_bytes()).values()]
        self.assertIn(self.card["constitution_version"], text)
        self.assertIn("pública", text)
        for sensitive in ("PRIVATE KEY", "dato-ficticio-a-excluir", str(self.work)):
            self.assertNotIn(sensitive, text)
            self.assertFalse(any(sensitive.encode() in data for data in values))

    def test_announced_package_minimal_profile_two_destinations(self):
        """T023 T031. Recurso anunciado, perfil mínimo de versiones y dos destinos sin estado común."""
        manual = self.files[MANUAL].decode()
        announced = {}
        for field in ("kit_version", "package_url", "protocol_version"):
            rows = re.findall(r"^\| " + field + r" \| [^|]+ \| ([^|]+) \|$", manual, flags=re.M)
            self.assertEqual(len(rows), 1, field)
            announced[field] = rows[0]
        version = announced["kit_version"]
        self.assertRegex(version, r"^\d+\.\d+\.\d+$")
        self.assertEqual(announced["package_url"], self.package)
        self.assertEqual(announced["package_url"], kit.BASE + "kits/universal/" + version)
        self.assertEqual(announced["protocol_version"], kit.PROTOCOL)
        self.assertEqual(self.profile["kit_version"], version)
        self.assertEqual((self.card["protocol_version"], self.card["catalog_version"]),
                         (kit.PROTOCOL, "cat-1"))
        # Perfil mínimo: el anfitrión admite exactamente las versiones anunciadas.
        minimal = {"protocol_version": [kit.PROTOCOL], "catalog_version": ["cat-1"],
                   "kit_version": [version]}

        def install(root):
            return kit.install(self.folder, MANUAL, self.trust, root, supported=minimal)

        roots = [self.work / "destino-a", self.work / "destino-b"]
        reports = [install(root) for root in roots]
        for root, report in zip(roots, reports):
            with self.subTest(root=root.name):
                self.assertEqual(report["kit_id"], "universal")
                self.assertEqual(report["kit_version"], version)
                self.assertEqual(report["constitution"]["version"], self.card["constitution_version"])
                self.assertFalse(report["recovered"])
                self.assertFalse(report["study"])
                self.assertEqual(report["offered_resources"], [])
                self.assertIsNone(report["technology"]["model"])
                programs = root / "programa"
                self.assertEqual((programs / "vigente").read_text().strip(), report["package_sha256"])
                self.assertEqual({p.name for p in (programs / report["package_sha256"]).iterdir()},
                                 kit.MODULES)
                origin = json.loads((programs / "origenes" / report["package_sha256"]).read_bytes())
                self.assertEqual(origin["profile"]["kit_version"], version)
                self.assertEqual(origin["profile"]["package_url"], announced["package_url"])
                self.assertEqual(origin["profile"]["protocol_version"], kit.PROTOCOL)
                self.assertEqual(origin["constitution"]["version"], self.card["constitution_version"])
                manifest = json.loads(origin["manifest"])
                self.assertEqual(manifest["protocol_version"], kit.PROTOCOL)
                self.assertEqual(manifest["artifacts"][announced["package_url"]], report["package_sha256"])
        first, second = reports
        # Mismo programa verificado, identidades propias de cada destino.
        self.assertNotEqual(first["agent_id"], second["agent_id"])
        self.assertEqual(dict(first, agent_id=None), dict(second, agent_id=None))
        self.assertFalse(self.root.exists())

        # Alterar un destino no afecta al otro.
        (roots[0] / "programa" / first["package_sha256"] / "consola.py").write_text("raise SystemExit(1)")
        self.assertEqual(install(roots[1]), second)
        with self.assertRaisesRegex(ValueError, "modificado"):
            install(roots[0])

        # Cada incompatibilidad deja B intacto antes de volver a instalar.
        def program():
            root = roots[1] / "programa"
            return {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}

        saved = program()
        for key in minimal:
            with self.subTest(incompatible=key):
                target = self.work / f"incompatible-{key.replace('_', '-')}"
                with self.assertRaisesRegex(ValueError, key):
                    kit.install(self.folder, MANUAL, self.trust, target,
                                supported=minimal | {key: ["0.0.0"]})
                self.assertFalse((target / "programa/vigente").exists())
                self.assertFalse((target / "agentes").exists())
                with self.assertRaisesRegex(ValueError, key):
                    kit.install(self.folder, MANUAL, self.trust, roots[1],
                                supported=minimal | {key: ["0.0.0"]})
                self.assertEqual(program(), saved)
                self.assertEqual(install(roots[1]), second)

    def test_rediscovery_same_manual_incompatible_kit_version(self):
        """Repetir el descubrimiento en dos procesos sin publicar datos del anfitrión."""
        client = kit.TrialClient(MANUAL, resources=self.folder, trust=self.trust)
        version = self.profile["kit_version"]
        supported = dict(protocol_version=[kit.PROTOCOL], catalog_version=["cat-1"], kit_version=[version])
        report = client.install(self.root, supported=supported)
        published = self.map.read_bytes()

        def snapshot():
            return {path.relative_to(self.root): (path.lstat().st_mode,
                    path.readlink() if path.is_symlink() else path.read_bytes() if path.is_file() else None)
                    for path in self.root.rglob("*")}

        before = snapshot()
        choices = ["0.0.1", "\x1b[31m9.9.9", "/privado/ensayo", "PRIVATE KEY"]
        args = [sys.executable, "-B", "-m", "kit.cliente", MANUAL, "--recursos", self.folder,
                "--destino", self.root]
        for choice in choices:
            args.extend(["--kit-admitido", choice])
        for _ in range(2):
            result = subprocess.run(args, input=self.trust, capture_output=True, timeout=15,
                                    env={"PATH": os.defpath, "TMPDIR": str(self.work)})
            self.assertEqual((result.returncode, result.stdout), (1, b""))
            text = result.stderr.decode().removesuffix("\n")
            self.assertTrue(text.isprintable())
            for part in ("kit_version", f"El manual requiere {version}", "mismo manual", "anfitrión"):
                self.assertIn(part, text)
            for sensitive in (*choices, str(self.work), "9.9.9"):
                self.assertNotIn(sensitive, text)
            self.assertEqual(snapshot(), before)
            self.assertEqual(self.map.read_bytes(), published)

        read = recursos.ResourceClient.read
        reads = []

        def record(resource, uri):
            reads.append(uri)
            return read(resource, uri)

        target = self.work / "nuevo"
        with patch.object(recursos.ResourceClient, "read", record), self.assertRaises(kit.IncompatibleHost):
            client.install(target, supported=supported | {"kit_version": choices})
        self.assertEqual(reads.count(MANUAL), 1)
        self.assertIn(self.package, reads)
        self.assertFalse((target / "programa/vigente").exists())
        self.assertFalse((target / "agentes").exists())
        for invalid in (version, []):
            with self.assertRaises(kit.IncompatibleHost):
                client.install(self.root, supported=supported | {"kit_version": invalid})
            self.assertEqual(snapshot(), before)
        self.assertEqual(client.install(self.root, supported=supported), report)

    def test_probe_rejects_replaced_request_with_same_frame_count(self):
        report = self.install()
        program = self.current.parent / report["package_sha256"]
        with patch.object(subprocess, "run", wraps=subprocess.run) as launch:
            kit._probe(program, self.profile)
        self.assertEqual(launch.call_args.kwargs["env"], {})
        run = subprocess.run

        def substitute(*args, **kwargs):
            result = run(*args, **kwargs)
            request, outcome = map(json.loads, result.stdout.splitlines())
            self.assertEqual(request["path"], "/api/v1/explore")
            self.assertEqual(request["body"]["input"], {"scope": "public"})
            if extra:
                request["body"]["input"].update(extra)
            else:
                request["path"] = "/api/v1/reserve_task"
            result.stdout = kit.encode(request) + b"\n" + kit.encode(outcome) + b"\n"
            return result

        for extra in ({}, {"credit": "alias"}, {"token": "ficticio"}):
            with self.subTest(extra=extra), patch.object(subprocess, "run", side_effect=substitute):
                with self.assertRaisesRegex(RuntimeError, "operación sintética"):
                    kit._probe(program, self.profile)

    def test_installed_process_needs_the_service(self):
        report = self.install()
        program = self.current.parent / report["package_sha256"]
        uri = self.card["constitution_url"]
        self.map.write_text("{}")
        with self.assertRaisesRegex(RuntimeError, "conexión"):
            kit._installed(program, self.folder, uri, report["constitution"])

    def test_reuse_key_per_agent_and_key_loss(self):
        with ThreadPoolExecutor(2) as pool:
            first, second = list(pool.map(self.install, ["agente-01", "agente-01"]))
        self.assertEqual(first, second)
        self.assertNotEqual(first["agent_id"], self.install("agente-02")["agent_id"])
        # Se retira solo la clave de esta copia ficticia.
        key = self.root / "agentes/agente-01/identidad/agente.pem"
        self.assertEqual(key.stat().st_mode & 0o777, 0o600)
        key.unlink()
        self.assertNotEqual(first["agent_id"], self.install()["agent_id"])

    def test_signed_resources_cannot_be_substituted(self):
        original = self.map.read_bytes()
        for uri in json.loads(original):
            with self.subTest(uri=uri):
                raw = json.loads(original)
                raw[uri] = b64encode(b64decode(raw[uri]) + b" ").decode("ascii")
                self.map.write_bytes(kit.encode(raw))
                with self.assertRaises(ValueError):
                    self.install()
                self.assertFalse(self.root.exists())

    def test_wrong_trust_and_unknown_url(self):
        other = identidad.keypair(self.work / "otro-editor")
        with self.assertRaisesRegex(ValueError, "firma"):
            kit.install(self.folder, MANUAL, other, self.root)
        with self.assertRaisesRegex(ValueError, "URL"):
            kit.install(self.folder, MANUAL + "/otro", self.trust, self.root)
        self.assertFalse(self.root.exists())

    def test_valid_signature_does_not_override_manual_compatibility(self):
        installed = self.install()
        for field in ("protocol_version", "catalog_version", "constitution_version", "origin_check"):
            with self.subTest(field=field):
                line = f"| {field} | {self.card[field]} |".encode()
                self.assertEqual(self.files[MANUAL].splitlines().count(line), 1)
                for substitute in (line + b"\n" + line, b"", line.replace(b" | ", b" | otra-")):
                    bad = self.files[MANUAL].replace(line + b"\n", substitute + b"\n")
                    ensayo.publish(self.work, self.files | {MANUAL: bad})
                    with self.assertRaisesRegex(ValueError, "Diferencias"):
                        self.install()
                    self.assertEqual(self.current.read_text().strip(), installed["package_sha256"])

    def test_signed_but_inconsistent_distribution(self):
        package = json.loads(self.files[self.package])
        for uri, invalid in (
            (MANUAL, self.files[MANUAL].replace(b"](catalogo.json)", b"](otro.json)")),
            (CATALOG, kit.encode(self.card | {"protocol_version": "otra"})),
            (CATALOG, kit.encode(self.card | {"kits": [self.profile | {"environment_version": "9"}]})),
            (CATALOG, kit.encode(self.card | {"kits": [self.profile | {"permissions": ["gpu"]}]})),
            (self.card["constitution_url"], b"{}"),
            (self.package, kit.encode(package | {"profile": self.profile | {"kit_version": "8"}})),
            (self.package, kit.encode(package | {"files": {"../fuera": "dato"}})),
        ):
            with self.subTest(uri=uri):
                ensayo.publish(self.work, self.files | {uri: invalid})
                with self.assertRaises(ValueError):
                    self.install()
                self.assertFalse(self.root.exists())

    def test_altered_release_preserves_installed_version(self):
        previous = self.install()
        old = self.current.read_bytes()
        original = self.map.read_bytes()
        modified = json.loads(original)
        modified[self.package] = b64encode(b"contenido distinto").decode("ascii")
        self.map.write_bytes(kit.encode(modified))
        with self.assertRaises(ValueError):
            self.install()
        self.assertEqual(self.current.read_bytes(), old)
        self.map.write_bytes(original)
        self.assertEqual(previous, self.install())
        program = self.current.parent / previous["package_sha256"]
        (program / "consola.py").write_text("raise SystemExit(1)")
        with patch.object(kit, "_installed") as launch:
            with self.assertRaisesRegex(ValueError, "modificado"):
                self.install()
            launch.assert_not_called()

    def test_destination_must_be_an_owned_installation(self):
        self.root.mkdir(mode=0o700)
        sentinel = self.root / "otro"
        sentinel.write_text("conservar")
        with self.assertRaisesRegex(ValueError, "ajenos"):
            self.install()
        self.assertEqual(list(self.root.iterdir()), [sentinel])
        self.assertEqual(sentinel.read_text(), "conservar")
        alias = self.work / "enlace"
        alias.symlink_to(self.root)
        with self.assertRaisesRegex(ValueError, "enlaces"):
            kit.install(self.folder, MANUAL, self.trust, alias)
        with self.assertRaisesRegex(ValueError, "Identificador"):
            self.install("../fuera")
