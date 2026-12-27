"""PostgreSQL privado de La Horda para ensayos locales en Linux."""

from contextlib import contextmanager
import errno
import fcntl
import json
import os
from pathlib import Path
import pwd
import secrets
import shutil
import socket
import stat
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]


class Unavailable(RuntimeError):
    """Falta un requisito local. Los errores de PostgreSQL se propagan aparte."""


def require(*names):
    if os.geteuid() == 0:
        raise Unavailable("PostgreSQL requiere un usuario sin privilegios")
    missing = [name for name in names if not shutil.which(name)]
    if missing:
        raise Unavailable("Faltan ejecutables locales · " + ", ".join(missing))


def check_socket(directory):
    if len(os.fsencode(directory / ".s.PGSQL.65535")) >= 108:
        raise Unavailable("La ruta del socket Unix es demasiado larga")
    try:
        with tempfile.TemporaryDirectory(dir=directory, prefix="s") as tmp:
            with socket.socket(socket.AF_UNIX) as probe:
                probe.bind(str(Path(tmp) / "s"))
                probe.listen()
    except OSError as exc:
        if exc.errno in (errno.EACCES, errno.EPERM, errno.EAFNOSUPPORT):
            raise Unavailable(f"El entorno impide usar sockets Unix · {exc}") from exc
        raise


def private_directory(path):
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) != 0o700):
        raise RuntimeError(f"Se requiere un directorio propio con modo 0700 · {path}")


class Cluster:
    def __init__(self, root=ROOT):
        self.home = Path(root).resolve() / ".postgresql-ensayo"
        if any(char in str(self.home) for char in (',', '"', '\n', '\r', '\\')):
            raise ValueError("Ruta incompatible con el nombre del socket PostgreSQL")
        self.data = self.home / "datos"
        self.marker = self.data / "la-horda"
        self.user = pwd.getpwuid(os.geteuid()).pw_name

    @contextmanager
    def _locked(self):
        self.home.mkdir(mode=0o700, exist_ok=True)
        private_directory(self.home)
        directory = os.open(self.home, os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fcntl.flock(directory, fcntl.LOCK_EX)
            yield
        finally:
            os.close(directory)

    def _run(self, name, *args, **kwargs):
        require(name)
        # No heredar PGHOST, PGDATA, servicios, contraseñas ni archivos del usuario.
        env = {"PATH": os.environ.get("PATH", os.defpath),
               "HOME": str(self.home), "LC_ALL": "C", "PGPASSFILE": os.devnull}
        result = subprocess.run([shutil.which(name), *args], cwd=self.home,
                                env=env, text=True, capture_output=True, **kwargs)
        if result.returncode:
            raise RuntimeError(f"{name} ({result.returncode}) · {result.stderr or result.stdout}")
        return result.stdout.strip()

    def _identity(self):
        # El número de dispositivo puede cambiar al volver a montar el
        # mismo volumen. Vincular las dos carpetas a su ruta y titular.
        return "La Horda v2 " + json.dumps([str(self.home), os.geteuid(), self.user,
                                           self.home.stat().st_ino, self.data.stat().st_ino])

    def _check_legacy(self, identity, params):
        """Leer la marca anterior sin migrarla ni escribir en la base."""
        info = self.home.stat()
        prefix, _, rest = identity.removeprefix("La Horda ").partition(" ")
        if (not identity.startswith("La Horda ") or not prefix.isascii() or not prefix.isdecimal()
                or rest != f"{info.st_ino} {self.data.stat().st_ino} {self.user}"):
            raise RuntimeError("La base no corresponde a esta copia")
        if prefix != str(info.st_dev):
            # La marca antigua no guardaba la ruta. Verificar además los
            # valores de initdb (incluidos socket y puerto) antes de aceptar.
            self._check_settings(params)

    def connection(self):
        """Parámetros explícitos para clientes del clúster ya preparado."""
        private_directory(self.home)
        private_directory(self.data)
        if self.marker.is_symlink() or not self.marker.is_file():
            raise RuntimeError("Datos sin marca de ensayo de La Horda")
        lines = self.marker.read_text().splitlines()
        if (len(lines) != 2 or len(lines[1]) != 5 or not lines[1].isascii()
                or not lines[1].isdecimal() or not 49152 <= int(lines[1]) <= 65535):
            raise RuntimeError("La base no corresponde a esta copia")
        identity, port = lines
        params = dict(host=str(self.home), port=int(port), user=self.user, dbname="postgres")
        if identity != self._identity():
            self._check_legacy(identity, params)
        return params

    def _prepare(self):
        if not any(self.home.iterdir()):
            port = 49152 + secrets.randbelow(16384)
            self._run("initdb", "-D", self.data, "-U", self.user, "--locale=C",
                      "-E", "UTF8", "--auth-local=peer", "--auth-host=reject",
                      "-c", "listen_addresses=", "-c", "unix_socket_permissions=0700",
                      "-c", f"port={port}", "-c", f'unix_socket_directories="{self.home}"')
            self.marker.write_text(f"{self._identity()}\n{port}\n")
        return self.connection()

    def prepare(self):
        with self._locked():
            return self._prepare()

    def _pid(self, params):
        pidfile = self.data / "postmaster.pid"
        if not pidfile.exists():
            return None
        lines = pidfile.read_text().splitlines()
        if (len(lines) < 6 or lines[1] != str(self.data)
                or lines[3:6] != [str(params["port"]), params["host"], ""]):
            raise RuntimeError("Identidad del servidor de ensayo inesperada")
        pid = int(lines[0])
        proc = Path("/proc") / str(pid)
        if (pid <= 1 or (proc / "cwd").resolve(strict=True) != self.data
                or (proc / "exe").resolve(strict=True).name != "postgres"):
            raise RuntimeError("El proceso no corresponde al clúster de ensayo")
        return pid

    def query(self, sql):
        params = self.connection()
        if not self._pid(params):
            raise RuntimeError("Clúster de ensayo detenido")
        return self._run("psql", "-X", "-w", "-At", "-v", "ON_ERROR_STOP=1",
                         "-h", params["host"], "-p", str(params["port"]),
                         "-U", self.user, "-d", params["dbname"], "-c", sql, timeout=15)

    def _check_settings(self, params):
        expected = {"listen_addresses": "", "unix_socket_directories": f'"{self.home}"',
                    "port": str(params["port"]), "data_directory": str(self.data),
                    "unix_socket_permissions": str(0o700)}
        for name, value in expected.items():
            if self._run("postgres", "-D", self.data, "-C", name) != value:
                raise RuntimeError(f"Configuración de ensayo inesperada · {name}")

    def _verify_server(self, params):
        actual = self.query("""
            SELECT json_build_array(current_setting('data_directory'),
                current_setting('listen_addresses'), current_setting('port'),
                current_setting('unix_socket_directories'), inet_server_addr() IS NULL,
                current_database(), current_user)
        """)
        expected = [str(self.data), "", str(params["port"]), f'"{self.home}"',
                    True, params["dbname"], self.user]
        if json.loads(actual) != expected:
            raise RuntimeError("Conexión ajena al servidor de ensayo")

    def _stop(self):
        self._run("pg_ctl", "-D", self.data, "-w", "-t", "30", "-m", "fast", "stop")

    def _instance(self):
        # PID, directorio y segundo de arranque. Las líneas posteriores
        # pueden cambiar durante la vida del servidor.
        return self._validate_identity((self.data / "postmaster.pid").read_text().splitlines()[:3])

    def _validate_identity(self, identity):
        if not (isinstance(identity, list) and len(identity) == 3
                and all(isinstance(item, str) for item in identity)
                and identity[0].isdecimal() and identity[1] == str(self.data)
                and identity[2].isdecimal()):
            raise RuntimeError("Recuperación pendiente · arranque sin identidad confirmada")
        return identity

    def _managed_instance(self, marker):
        if marker.is_symlink() or not marker.is_file():
            raise RuntimeError("Recuperación pendiente · registro de instancia no válido")
        try:
            identity = json.loads(marker.read_text())
        except ValueError:
            identity = None
        return self._validate_identity(identity)

    def _check_instance(self, expected):
        if expected != self._instance():
            raise RuntimeError("La instancia de PostgreSQL cambió durante el arranque")

    def start(self, *, managed=False):
        """Devuelve True solo cuando esta llamada arrancó el servidor."""
        with self._locked():
            require("postgres", "pg_ctl", "psql")
            params = self._prepare()
            if self._pid(params):
                self._verify_server(params)
                return False
            self._check_settings(params)
            check_socket(self.home)
            log = self.home / "postgres.log"
            if log.is_symlink():
                raise RuntimeError("Registro de ensayo no válido")
            marker = self.home / "instancia"
            if managed:
                # Una interrupción antes de publicar la identidad queda visible.
                marker.touch(mode=0o600, exist_ok=False)
            identity = None
            try:
                self._run("pg_ctl", "-D", self.data, "-l", log, "-w", "-t", "30", "start")
                identity = self._instance()
                self._verify_server(params)
                self._check_instance(identity)
                if managed:
                    with tempfile.TemporaryDirectory(dir=self.home) as tmp:
                        ready = Path(tmp) / "instancia"
                        ready.write_text(json.dumps(identity))
                        ready.replace(marker)
            except BaseException as original:
                try:
                    active = self._pid(params)
                    # Incluso sin PID visible, pg_ctl puede dejar un hijo en arranque.
                    if identity is None and (active or managed):
                        raise RuntimeError("Origen del servidor sin confirmar")
                    if active:
                        self._check_instance(identity)
                        self._stop()
                    if managed:
                        marker.unlink(missing_ok=True)
                except Exception as cleanup:
                    raise RuntimeError(
                        f"{original} · Recuperación pendiente · {cleanup}"
                    ) from original
                raise
            return True

    def stop(self, *, managed=False):
        """Con managed solo se detiene la instancia que arrancó el supervisor."""
        with self._locked():
            marca = self.home / "instancia"
            if managed:
                if not marca.exists() and not marca.is_symlink():
                    return False
                self.connection()
                identity = self._managed_instance(marca)
            if not any(self.home.iterdir()) or not self._pid(self.connection()):
                marca.unlink(missing_ok=True)
                return False
            if managed and identity != self._instance():
                raise RuntimeError("La instancia activa no coincide con la del supervisor")
            self._stop()
            marca.unlink(missing_ok=True)
            return True
