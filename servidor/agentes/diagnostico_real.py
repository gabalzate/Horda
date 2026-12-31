"""Evidencia local opcional de La Horda; nunca escribe en la investigación."""
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
from uuid import uuid4
from time import time


_CODIGOS = {'transporte': 'sin_respuesta', 'reserva': 'fuera_de_reserva',
            'interpretacion': 'aporte_invalido', 'relectura': 'turno_no_vigente',
            'deposito': 'deposito_rechazado', 'acuse': 'acuse_invalido',
            'vigencia': 'permiso_vencido', 'contexto': 'contexto'}
_ADAPTADOR = frozenset({'texto_invalido', 'json_invalido', 'truncada', 'incompleta'})
_RECUPERACION = frozenset({'servicios', 'permiso', 'perfiles', 'cuenta', 'conexion', 'vigencia',
                           'presupuesto', 'paso', 'cierre'})
_ERRORES = frozenset({'recovery_failed', 'recovery_denied'})
_TTL = 86400
_DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


@contextmanager
def _directorio(crear=False):
    path = Path(os.environ.get('LA_HORDA_DIAGNOSTICOS', ''))
    app = Path(__file__).resolve().parents[2]
    if (not path.is_absolute() or len(path.parts) < 2 or '..' in path.parts
            or path.is_relative_to(app) or app.is_relative_to(path)):
        raise ValueError('directorio_no_admitido')
    fd = os.open('/', _DIR)
    try:
        for index, part in enumerate(path.parts[1:], 2):
            if crear and index == len(path.parts):
                try:
                    os.mkdir(part, 0o700, dir_fd=fd)
                except FileExistsError:
                    pass
            next_fd = os.open(part, _DIR, dir_fd=fd)
            os.close(fd)
            fd = next_fd
        info = os.fstat(fd)
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise PermissionError
        yield fd
    finally:
        os.close(fd)


def _nombre(project_id, run_id):
    key = json.dumps([str(project_id), str(run_id)]).encode()
    return 'diag-' + sha256(key).hexdigest() + '.json'


def clave_contexto(turno, effort, salida):
    """El identificador del intento no cambia al redimensionar su reserva."""
    return ['contexto', turno['request_id'], turno.get('cut'), turno['model'], effort,
            turno['estimated_tokens'], turno['margin'], salida]


def _privado(info):
    return (stat.S_ISREG(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o600
            and info.st_uid == os.getuid() and info.st_nlink == 1)


def purgar():
    try:
        with _directorio() as fd:
            for name in os.listdir(fd):
                if re.fullmatch(r'diag-[0-9a-f]{64}\.json', name):
                    info = os.stat(name, dir_fd=fd, follow_symlinks=False)
                    if _privado(info) and info.st_mtime <= time() - _TTL:
                        os.unlink(name, dir_fd=fd)
    except (ValueError, OSError):
        pass


def registrar(project_id, run_id, stage, phase, content, context, usage, elapsed_ms, *, adapter_code=None):
    try:
        recuperacion = stage == 'recuperacion'
        if (not os.environ.get('LA_HORDA_DIAGNOSTICOS') or
                (not recuperacion and stage not in _CODIGOS)):
            return
        purgar()
        with _directorio(crear=True) as fd:
            nombre = _nombre(project_id, run_id)
            if recuperacion:
                if phase not in _RECUPERACION or adapter_code not in _ERRORES:
                    return
                # Solo esta evidencia admite reemplazo: un rearme conserva la solicitud.
                try:
                    if not _privado(os.stat(nombre, dir_fd=fd, follow_symlinks=False)):
                        return
                except FileNotFoundError:
                    pass
                temporal = '.recuperacion-' + uuid4().hex
                file = os.open(temporal, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600, dir_fd=fd)
                try:
                    with os.fdopen(file, 'w', encoding='utf-8') as stream:
                        json.dump(dict(stage=stage, phase=phase, code=adapter_code), stream)
                    os.replace(temporal, nombre, src_dir_fd=fd, dst_dir_fd=fd)
                except Exception:
                    os.unlink(temporal, dir_fd=fd)
                    raise
                return
            payload = json.dumps(dict(stage=stage, phase=phase, content=content, context=context,
                                      usage=usage, elapsed_ms=elapsed_ms, at=time(),
                                      adapter_code=adapter_code if adapter_code in _ADAPTADOR else None))
            file = os.open(nombre, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW,
                           0o600, dir_fd=fd)
            with os.fdopen(file, 'w', encoding='utf-8') as stream:
                stream.write(payload)
    except Exception:
        pass  # El fallo del soporte privado no cambia el resultado del paso.


def resumen(project_id, run_id):
    try:
        with _directorio() as fd:
            file = os.open(_nombre(project_id, run_id), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
            with os.fdopen(file, encoding='utf-8') as stream:
                info = os.fstat(stream.fileno())
                if not _privado(info) or info.st_mtime <= time() - _TTL:
                    return {}
                row = json.load(stream)
        stage = row['stage']
        if stage == 'recuperacion':
            if row['phase'] in _RECUPERACION and row['code'] in _ERRORES:
                return dict(stage=row['phase'], code=row['code'], replay='sin_contenido')
            return {}
        code = _CODIGOS[stage]
        if row.get('adapter_code') in _ADAPTADOR:
            stage, code = 'adaptador', row['adapter_code']
        replay = 'sin_contenido'
        if isinstance(row['content'], str):
            from servidor.investigacion.deliberacion import interpretar
            try:
                interpretar(row['phase'], row['content'], contexto=row['context'])
                replay = 'aceptado'
            except Exception:
                replay = 'rechazado'
        return dict(stage=stage, code=code, replay=replay)
    except Exception:
        return {}
