"""Limitar las muestras masivas al SQLite desechable de la prueba del portal."""
from contextlib import contextmanager
import os
from tempfile import TemporaryDirectory
from pathlib import Path

TMP = Path("/tmp")


@contextmanager
def portal_temporal():
    """Crear el ensayo en TMPDIR con la marca del espacio privado desechable."""
    with TemporaryDirectory(prefix="portal-") as tmp:
        root = Path(tmp).resolve() / ".tmp08" / "portal"
        root.mkdir(mode=0o700, parents=True)
        root.with_suffix(".propio").write_text(f"{root.stat().st_ino} portal")
        work = root / "ensayo"
        work.mkdir(mode=0o700)
        yield str(work)


def sqlite_de_ensayo(connection):
    if connection.vendor != "sqlite":
        return False
    file = Path(connection.settings_dict["NAME"])
    if TMP in file.resolve().parents:
        return True
    if file.name != "history.db" or file.resolve() != file.absolute() or not file.is_file():
        return False
    for root in file.parents:
        if root.parent.name != ".tmp08":
            continue
        marker = root.with_suffix(".propio")
        info = root.stat()
        return (file.parent != root and file.stat().st_nlink == 1 and
                info.st_uid == os.geteuid() and info.st_mode & 0o077 == 0 and
                not marker.is_symlink() and marker.is_file() and
                marker.read_text().partition(" ")[0] == str(info.st_ino))
    return False
