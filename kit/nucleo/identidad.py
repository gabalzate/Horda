"""Identidad Ed25519 de La Horda. Linux, /proc y OpenSSL locales."""

from contextlib import contextmanager, ExitStack
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
import subprocess

_KEY = "agente.pem"
# SPKI Ed25519 de RFC 8410, 32 bytes de clave y PEM canónico de OpenSSL.
_PEM = re.compile(rb"-----BEGIN PUBLIC KEY-----\nMCowBQYDK2VwAyEA"
                  rb"[A-Za-z0-9+/]{42}[AEIMQUYcgkosw048]=\n-----END PUBLIC KEY-----\n")


def _proc(fd):
    return f"/proc/self/fd/{fd}"


def _openssl(*args, fds, output=subprocess.PIPE):
    try:
        return subprocess.run(
            ["/usr/bin/openssl", *args], cwd="/", pass_fds=fds,
            env={"OPENSSL_CONF": os.devnull, "LC_ALL": "C"},
            stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.DEVNULL,
            check=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        raise RuntimeError("Falló la operación de identidad local") from None


def _public(fd):
    key = _openssl("pkey", "-in", _proc(fd), "-passin", "pass:", "-pubout", fds=(fd,))
    if not _PEM.fullmatch(key):
        raise RuntimeError("Se requiere una identidad Ed25519")
    return key


def _create(folder):
    # La privada va directamente al archivo anónimo. El enlace publica una
    # clave completa o conserva la que otro proceso haya publicado primero.
    fd = os.open(".", os.O_TMPFILE | os.O_RDWR, 0o600, dir_fd=folder)
    try:
        _openssl("genpkey", "-algorithm", "Ed25519", output=fd, fds=())
        _public(fd)
        os.fsync(fd)
        try:
            os.link(_proc(fd), _KEY, dst_dir_fd=folder, follow_symlinks=True)
        except FileExistsError:
            return
        os.fsync(folder)
    finally:
        os.close(fd)


@contextmanager
def _key(directory, *, create=False, expected_agent_id=None):
    with ExitStack() as stack:
        def opened(name, flags, parent=None):
            fd = os.open(name, flags | os.O_NOFOLLOW, dir_fd=parent)
            stack.callback(os.close, fd)
            return fd

        try:
            path = Path(directory)
            if ".." in path.parts or not path.name:
                raise RuntimeError("Directorio de identidad no válido")
            folder = opened(path.anchor or ".", os.O_DIRECTORY)
            for part in path.parent.parts[int(path.is_absolute()):]:
                folder = opened(part, os.O_DIRECTORY, folder)
            if create:
                try:
                    os.mkdir(path.name, 0o700, dir_fd=folder)
                except FileExistsError:
                    pass
            folder = opened(path.name, os.O_DIRECTORY, folder)
            info = os.fstat(folder)
            if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
                raise RuntimeError("Se requiere un directorio propio de modo 0700")
            try:
                fd = opened(_KEY, os.O_RDONLY | os.O_NONBLOCK, folder)
            except FileNotFoundError:
                if not create:
                    raise RuntimeError("Falta la identidad local") from None
                _create(folder)
                fd = opened(_KEY, os.O_RDONLY | os.O_NONBLOCK, folder)
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                    or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1):
                raise RuntimeError("Archivo de identidad no válido")
        except OSError:
            raise RuntimeError("No se pudo abrir la identidad local") from None
        public = _public(fd)
        if expected_agent_id is not None and fingerprint(public) != expected_agent_id:
            raise PermissionError("El destino privado pertenece a otra identidad")
        yield fd, public


def keypair(directory: Path, *, expected_agent_id=None) -> bytes:
    """Al exigir una huella previa nunca se crea otra clave."""
    with _key(directory, create=expected_agent_id is None, expected_agent_id=expected_agent_id) as (_, public):
        return public


@contextmanager
def _input(data):
    with os.fdopen(os.memfd_create("datos"), "wb") as stream:
        stream.write(data)
        stream.flush()
        yield stream.fileno()


def operation_payload(project_id, event_id, nonce, op, envelope):
    """T024. Firmar el ámbito, el reto y la operación completa, incluidas las versiones."""
    data = ["La Horda/T024/1", project_id, event_id, nonce, op, envelope]
    return json.dumps(data, allow_nan=False, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def sign(directory: Path, payload: bytes, *, expected_agent_id=None) -> bytes:
    """Comprueba y firma con el mismo descriptor, sin crear otra identidad."""
    with _key(directory, expected_agent_id=expected_agent_id) as (fd, _), _input(payload) as msg:
        signature = _openssl("pkeyutl", "-sign", "-rawin", "-inkey", _proc(fd),
                             "-passin", "pass:", "-in", _proc(msg), fds=(fd, msg))
    if len(signature) != 64:
        raise RuntimeError("Firma Ed25519 incompleta")
    return signature


def verify(public_key: bytes, payload: bytes, signature: bytes) -> bool:
    if not all(isinstance(item, bytes) for item in (public_key, payload, signature)):
        return False
    if not _PEM.fullmatch(public_key) or len(signature) != 64:
        return False
    try:
        with _input(public_key) as pub, _input(payload) as msg, _input(signature) as sig:
            _openssl("pkeyutl", "-verify", "-pubin", "-rawin", "-inkey", _proc(pub),
                     "-in", _proc(msg), "-sigfile", _proc(sig), fds=(pub, msg, sig))
    except (OSError, RuntimeError):
        return False
    return True


def fingerprint(public_key: bytes) -> str:
    """SHA-256 hexadecimal de la representación PEM pública canónica."""
    if not isinstance(public_key, bytes) or not _PEM.fullmatch(public_key):
        raise ValueError("Clave pública Ed25519 no válida")
    return sha256(public_key).hexdigest()
