"""Identidades ficticias sin red ni credenciales externas."""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from kit.nucleo import identidad as identity


class IdentityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.directory = self.root / "agente ficticio"
        self.private = self.directory / "agente.pem"

    def test_concurrent_creation_and_reuse(self):
        with ThreadPoolExecutor(8) as pool:
            keys = list(pool.map(identity.keypair, [self.directory] * 16))
        self.assertEqual(set(keys), {identity.keypair(self.directory)})
        self.assertTrue(keys[0].startswith(b"-----BEGIN PUBLIC KEY-----"))
        self.assertEqual(identity.fingerprint(keys[0]), sha256(keys[0]).hexdigest())
        self.assertEqual(list(self.directory.iterdir()), [self.private])
        self.assertEqual(stat.S_IMODE(self.directory.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(self.private.stat().st_mode), 0o600)
        self.assertEqual(self.private.stat().st_nlink, 1)

    def test_binary_signatures_and_separate_agents(self):
        public = identity.keypair(self.directory)
        other = identity.keypair(self.root / "otro")
        for data in (b"", b"ensayo\0\xff", b"abc" * 50000):
            sig = identity.sign(self.directory, data)
            self.assertEqual(len(sig), 64)
            self.assertTrue(identity.verify(public, data, sig))
            self.assertFalse(identity.verify(other, data, sig))
            self.assertFalse(identity.verify(public, data + b"!", sig))
            self.assertFalse(identity.verify(public, data, sig[:-1]))
            self.assertFalse(identity.verify(public, data, bytes([sig[0] ^ 1]) + sig[1:]))
            self.assertFalse(identity.verify(public + b"extra", data, sig))
        with self.assertRaises(ValueError):
            identity.fingerprint(b"desconocida")

    def test_reopening_a_known_identity_never_creates_or_replaces_it(self):
        other = identity.fingerprint(identity.keypair(self.root / "otro"))
        with self.assertRaises(RuntimeError):
            identity.keypair(self.directory, expected_agent_id=other)
        self.assertFalse(self.directory.exists())
        public = identity.keypair(self.directory)
        with self.assertRaises(PermissionError):
            identity.keypair(self.directory, expected_agent_id=other)
        self.assertEqual(identity.keypair(self.directory, expected_agent_id=identity.fingerprint(public)), public)
        self.assertEqual(list(self.directory.iterdir()), [self.private])

    def test_sign_cannot_create_or_replace(self):
        with self.assertRaises(RuntimeError):
            identity.sign(self.directory, b"prueba")
        self.assertFalse(self.directory.exists())
        self.directory.mkdir(mode=0o700)
        with self.assertRaises(RuntimeError):
            identity.sign(self.directory, b"prueba")
        self.assertFalse(self.private.exists())
        self.private.write_bytes(b"contenido ficticio")
        self.private.chmod(0o600)
        with self.assertRaises(RuntimeError) as error:
            identity.keypair(self.directory)
        self.assertNotIn("contenido ficticio", str(error.exception))
        self.assertEqual(self.private.read_bytes(), b"contenido ficticio")

    def test_permissions_and_hard_links(self):
        public = identity.keypair(self.directory)
        for path, mode in ((self.directory, 0o755), (self.private, 0o640)):
            initial = stat.S_IMODE(path.stat().st_mode)
            path.chmod(mode)
            with self.assertRaises(RuntimeError):
                identity.keypair(self.directory)
            with self.assertRaises(RuntimeError):
                identity.sign(self.directory, b"ensayo")
            path.chmod(initial)
        link = self.root / "enlace"
        link.hardlink_to(self.private)
        with self.assertRaises(RuntimeError):
            identity.keypair(self.directory)
        link.unlink()
        self.assertEqual(identity.keypair(self.directory), public)

    def test_symlinks_never_followed(self):
        self.directory.symlink_to(self.root)
        for directory in (self.directory, self.directory / "subdirectorio"):
            with self.assertRaises(RuntimeError):
                identity.keypair(directory)
        self.directory.unlink()
        self.directory.mkdir(mode=0o700)
        target = self.root / "externa"
        self.private.symlink_to(target)
        with self.assertRaises(RuntimeError):
            identity.keypair(self.directory)
        self.assertFalse(target.exists())
        self.assertEqual(list(self.root.iterdir()), [self.directory])

    def test_failed_generation_leaves_no_file(self):
        error = subprocess.CalledProcessError(1, "ejemplo", stderr=b"dato ficticio")
        with patch.object(identity.subprocess, "run", side_effect=error):
            with self.assertRaises(RuntimeError) as failure:
                identity.keypair(self.directory)
        self.assertNotIn("dato ficticio", str(failure.exception))
        self.assertEqual(list(self.directory.iterdir()), [])
        with patch.dict(os.environ, {"PATH": "", "OPENSSL_CONF": "/ficticio"}):
            public = identity.keypair(self.directory)
            signature = identity.sign(self.directory, b"ensayo")
            self.assertTrue(identity.verify(public, b"ensayo", signature))
