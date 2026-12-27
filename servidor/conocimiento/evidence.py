"""Evidencias de La Horda. El almacén privado local se comparte por ruta."""

from contextlib import contextmanager
from hashlib import sha256
import os
from pathlib import Path
import re
import stat

from django.db import transaction

from servidor.telemetria.models import QuestionEvent
from .models import Evidence


PROJECT = Path(__file__).resolve().parents[2]


def _identifier(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 128 or "\x00" in value:
        raise ValueError("Identificador no válido")


def _key(artifact_id, version):
    _identifier(artifact_id)
    if type(version) is not int or not 1 <= version <= 2**31 - 1:
        raise ValueError("Versión no válida")
    return dict(artifact_id=artifact_id, version=version)


@contextmanager
def _directory(root, *, create=False):
    # Abrir cada componente sin seguir enlaces y fijar el directorio por descriptor.
    root = Path(root).absolute()
    if root.anchor != "/" or ".." in root.parts or root.is_relative_to(PROJECT):
        raise ValueError("Se requiere un almacén fuera del proyecto")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open("/", flags)
    try:
        for index, part in enumerate(root.parts[1:], 1):
            if create and index == len(root.parts) - 1:
                try:
                    os.mkdir(part, 0o700, dir_fd=fd)
                except FileExistsError:
                    pass
                else:
                    os.fsync(fd)
            parent, fd = fd, os.open(part, flags, dir_fd=fd)
            os.close(parent)
        info = os.fstat(fd)
        if info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise PermissionError("Se requiere un almacén privado")
        yield fd
    finally:
        os.close(fd)


def _verified(directory, row):
    if not re.fullmatch("[0-9a-f]{64}", row.digest):
        raise ValueError("Huella no válida")
    flags = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW
    with os.fdopen(os.open(row.digest, flags, dir_fd=directory), "rb") as source:
        info = os.fstat(source.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_mode & 0o077 or info.st_nlink != 1):
            raise PermissionError("El archivo debe ser privado, regular y sin enlaces")
        if info.st_size != row.size:
            raise ValueError("Tamaño de evidencia incorrecto")
        data = source.read(row.size + 1)
    if len(data) != row.size or sha256(data).hexdigest() != row.digest:
        raise ValueError("Contenido de evidencia alterado")
    return data


def _publish(directory, digest, content):
    # Al publicar desde un descriptor anónimo nunca quedan dos nombres
    # para los mismos bytes, incluso si el escritor se interrumpe.
    fd = os.open(".", os.O_RDWR | os.O_TMPFILE, 0o600, dir_fd=directory)
    with os.fdopen(fd, "wb") as target:
        target.write(content)
        target.flush()
        os.fsync(fd)
        try:
            os.link(f"/proc/self/fd/{fd}", digest, dst_dir_fd=directory, follow_symlinks=True)
        except FileExistsError:
            pass  # El llamante comprueba también los bytes de un archivo compartido.
    os.fsync(directory)


def save_evidence(root: Path, *, event_id: str, artifact_id: str,
                  version: int, content: bytes) -> Evidence:
    """Publicar antes de confirmar la fila. Un rollback puede dejar bytes reutilizables."""
    key = _key(artifact_id, version)
    _identifier(event_id)
    if not isinstance(content, bytes):
        raise TypeError("El archivo debe contener bytes")
    values = dict(event_id=event_id, digest=sha256(content).hexdigest(), size=len(content))
    QuestionEvent.objects.only("event_id").get(pk=event_id)
    with _directory(root, create=True) as directory, transaction.atomic():
        row, created = Evidence.objects.get_or_create(**key, defaults=values)
        if any(getattr(row, k) != v for k, v in values.items()):
            raise ValueError("La versión ya corresponde a otro contenido o evento")
        try:
            _verified(directory, row)
        except FileNotFoundError:
            if not created:
                raise
            _publish(directory, row.digest, content)
            _verified(directory, row)
        return row


def read_evidence(root: Path, *, artifact_id: str, version: int) -> bytes:
    row = Evidence.objects.get(**_key(artifact_id, version))
    with _directory(root) as directory:
        return _verified(directory, row)
