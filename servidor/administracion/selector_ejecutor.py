"""Selección privada del titular. No es un permiso de consulta ni de gasto."""
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import re
import stat

from django.conf import settings


RAIZ = Path(__file__).resolve().parents[2]


def titular():
    owner = getattr(settings, 'LA_HORDA_NAN_OWNER', None)
    if (getattr(settings, 'LA_HORDA_NAN_PROJECT', None) is None
            and getattr(settings, 'LA_HORDA_NAN_TOKEN_TEST', False) is True
            and isinstance(owner, str) and re.fullmatch('admin-[1-9][0-9]*', owner)):
        return owner
    return None


@contextmanager
def selector(*, escribir=False):
    path = Path(os.environ.get('LA_HORDA_NAN_DIRECTORIO', ''))
    if not path.is_absolute() or path.resolve(strict=True) != path or path.is_relative_to(RAIZ):
        raise PermissionError
    directory = os.open(path, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
    try:
        meta = os.fstat(directory)
        if meta.st_uid != os.geteuid() or stat.S_IMODE(meta.st_mode) != 0o700:
            raise PermissionError
        flags = os.O_NOFOLLOW | os.O_NONBLOCK | (os.O_RDWR | os.O_CREAT if escribir else os.O_RDONLY)
        fd = os.open('.seleccion-portal', flags, 0o600, dir_fd=directory)
        try:
            meta = os.fstat(fd)
            if (not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1 or meta.st_uid != os.geteuid()
                    or stat.S_IMODE(meta.st_mode) != 0o600):
                raise PermissionError
            if escribir:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield fd
        finally:
            os.close(fd)
    finally:
        os.close(directory)


def seleccionado():
    owner = titular()
    if not owner:
        return None
    try:
        with selector() as fd:
            value = os.pread(fd, 128, 0)
    except (OSError, RuntimeError):
        return None
    if re.fullmatch(owner.encode() + b':[a-f0-9]{32}', value):
        return value.split(b':')[1].decode()
    return None


def elegir(fd, project):
    owner = titular()
    if not owner or project.root.author_id != owner or not re.fullmatch('[a-f0-9]{32}', project.pk):
        raise PermissionError
    value = f'{owner}:{project.pk}'.encode()
    if os.pwrite(fd, value, 0) != len(value):
        raise OSError
    os.ftruncate(fd, len(value))
    os.fsync(fd)
