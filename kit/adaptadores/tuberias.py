"""Intercambios locales por tuberías con tamaño y tiempo acotados."""

import json
import os
import select
import time

from kit.adaptadores.recursos import MAX_REPLY, _unique, _wait


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def decode(line):
    value = json.loads(line, object_pairs_hook=_unique)
    # Rechazar también valores no finitos producidos por desbordamiento.
    encode(value)
    return value


class Pipes:
    """Un plazo para todo el diálogo. El anfitrión acota por separado su propio dispatch."""

    def __init__(self, child, *, timeout=10):
        self.child = child
        self.deadline = time.monotonic() + timeout
        self.buffer = bytearray()
        os.set_blocking(child.stdin.fileno(), False)

    def disconnect(self):
        """Descartar también las tramas pendientes. El dueño del proceso recoge al hijo."""
        self.child.stdin.close()
        self.child.stdout.close()
        self.buffer.clear()

    def _require_open(self):
        if self.child.stdin.closed or self.child.stdout.closed:
            raise ConnectionAbortedError("Canal de ensayo cerrado. Resultado sin confirmar")

    def write(self, line):
        self._require_open()
        raw = line.encode()
        if len(raw) > MAX_REPLY:
            raise ValueError("Mensaje excesivo")
        while raw:
            _wait(self.child.stdin, select.POLLOUT, self.deadline)
            raw = raw[os.write(self.child.stdin.fileno(), raw):]

    def flush(self):
        # write envía directamente al descriptor sin búfer.
        pass

    def send(self, item):
        self.write(encode(item).decode() + "\n")

    def line(self):
        self._require_open()
        while b"\n" not in self.buffer:
            _wait(self.child.stdout, select.POLLIN, self.deadline)
            part = os.read(self.child.stdout.fileno(), 65536)
            if not part:
                raise ConnectionAbortedError("Falta una respuesta completa del proceso")
            if len(self.buffer) + len(part) > MAX_REPLY:
                raise OSError("Falta una respuesta completa del proceso")
            self.buffer.extend(part)
        line, _, self.buffer = self.buffer.partition(b"\n")
        return line.decode("utf-8")

    def read(self):
        try:
            return decode(self.line())
        except (ValueError, RecursionError):
            raise OSError("Trama JSON no válida del proceso") from None

    def finish(self):
        self.child.stdin.close()
        code = self.child.wait(timeout=max(0, self.deadline - time.monotonic()))
        if code or self.buffer:
            raise OSError("El proceso no terminó correctamente")
        _wait(self.child.stdout, select.POLLIN, self.deadline)
        if os.read(self.child.stdout.fileno(), 1):
            raise OSError("Salida adicional del proceso")
