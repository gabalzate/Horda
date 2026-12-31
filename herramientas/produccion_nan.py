"""Sesión de cuenta del ejecutor. No admite transportes proporcionados por la web."""
from contextlib import ExitStack
from dataclasses import dataclass
from threading import Event, Lock, local
from inspect import getattr_static
from weakref import WeakKeyDictionary
from time import monotonic, time

from herramientas import capacidades_nan, saldo_nan
from herramientas.acreditacion_nan import acreditar, comprobar_saldo
from herramientas.canal_nan import crear_canal
from kit.adaptadores import nan_fundadores as nan
from servidor.agentes.precios_nan import VERSION


class _Pase:
    """Identidad efímera emitida tras verificar saldo y capacidades."""


_pases = WeakKeyDictionary()
_cerrojo = Lock()
_envio = local()


def _evidencia(canal, solicitud=None):
    """Ninguna autorización global: solo el canal exacto del envío en curso."""
    actual = getattr(_envio, 'actual', None)
    if (not actual or actual[0] is not canal or type(canal) is not nan.AdaptadorPrivado
            or not actual[1] <= time() <= actual[1] + 30
            or (solicitud is not None and solicitud.request_id != actual[2])):
        return ()
    from herramientas import credencial_nan, https_nan
    from kit.adaptadores.esquema_nan import EsquemaNaN
    if (getattr_static(canal, '_abrir') is not https_nan.abrir
            or getattr_static(canal, '_credencial') is not credencial_nan.credencial
            or type(getattr_static(canal, '_esquema')) is not EsquemaNaN):
        return ()
    # EsquemaNaN exige fin y desglose sin inferir caché ausente (NaN docs/api,
    # UsageRow). Toda condición futura o distinta sigue pendiente.
    return (
        'Envío privado al destino acreditado sin seguir redirecciones',
        'Transporte privado con plazo de red, sin reintentos ni herramientas',
        'Indicador verificado de fin de respuesta sin truncamiento',
        'Credencial guardada solo en el proceso privado del ejecutor',
        (nan.REQUISITO_TOKENS if len(actual) == 4 and actual[3] is True else
         'Tarifa y versión del proveedor verificadas'),
        'Formato de medición del proveedor con caché separada',
        'Presencia del titular para el primer proyecto y el primer envío',
    )


@dataclass(frozen=True, slots=True, repr=False)
class Cuenta:
    titular: int
    periodo: tuple
    limite: int
    contraste: int
    solicitud_tokens: tuple | None = None

    def comprobar(self, user, book, turno, *, step=None):
        from servidor.administracion.models import ModelRateConfirmation, RateConfirmation
        from servidor.administracion import activacion_real
        from servidor.agentes import conexion_real, presupuesto_real
        pid = turno['project_id']
        cfg = book.config
        grant = activacion_real.permiso(pid, turno['event_id'], user=user)
        presupuesto_real._vigencia_permiso(grant, turno, book.now, cfg['period_end'], step=step)
        from servidor.administracion.activacion_real import _proyecto
        trial = _proyecto(pid, user).settings_snapshot.get('trial', {}).get('simulated_agents', False)
        expected = 'tokens-v1' if self.solicitud_tokens else 'launch-v1'
        if trial is not False and (not nan.solo_ficticios() or grant.get('cost_consent') == 'tokens-v2'):
            from servidor.agentes import prueba_tokens as prueba
            if (trial is not True or not self.solicitud_tokens
                    or not prueba.permiso_explicito(grant, user, book.now)
                    or grant['requested_at'] != self.solicitud_tokens[1].isoformat()):
                raise PermissionError('Falta la nueva confirmación real del titular')
            expected = 'tokens-v2'
        if grant.get('session_budget') is True and expected != 'tokens-v2':
            raise PermissionError('Falta la autorización de sesión')
        if grant.get('cost_consent') != expected:
            raise PermissionError('Falta la aprobación de coste del lanzamiento')
        binding = book.project_profiles[pid]
        if not any(uid == turno['agent_id'] and binding['models'].get(name) == turno['model']
                   for name, uid in cfg['identities'].items()):
            raise PermissionError('Identidad ajena al perfil')
        presupuesto_real._contrastar_fondo(grant, cfg, binding=binding)
        cards = activacion_real.presencia(pid, user=user)
        if not conexion_real.estado_presencia(cards, cfg['identities'], now=book.now,
                                               models=binding['models'])['ready']:
            raise PermissionError('Falta la pareja del titular')
        if (self.titular != user.pk or self.periodo != (cfg['period_start'], cfg['period_end'])
                or cfg['included_micros'] != self.limite):
            raise PermissionError('Cambió la acreditación del fondo')
        if self.solicitud_tokens is not None:
            from servidor.agentes import prueba_tokens as prueba
            proyecto, solicitada = self.solicitud_tokens
            if (pid != proyecto or not prueba.solicitud_vigente(
                    pid, binding['models'], book.now, *self.periodo, owner=user,
                    requested_at=solicitada, state='ready', session_budget=grant.get('session_budget', False))):
                raise PermissionError('Solicitud de prueba no vigente')
            prueba.contrastar(pid, binding['models'], binding['rates'], book.now, *self.periodo)
            return grant.get('session_budget') is True
        for model in binding['models'].values():
            version = binding['rates'][model]['version']
            rows = (RateConfirmation.objects if version == VERSION else
                    ModelRateConfirmation.objects.filter(model_id=model, limite=self.limite))
            if not rows.filter(version=version, operator=user, checked_at=self.contraste,
                               period_start=self.periodo[0], period_end=self.periodo[1]).exists():
                raise PermissionError('Cambió la acreditación del fondo')

    def previo(self, request, step, *, user, auth, hermano=None):
        from servidor.agentes import fundadores, intentos, investigacion_real as flujo
        turno = step.turn
        with fundadores._locked_project(turno['project_id']) as (book, project):
            flujo._titular(user, auth)
            if hermano is not None:
                flujo._releer(project, user, auth, hermano.primero, hermano.rid, hermano.plaza)
            if flujo._elegir(project, flujo.snapshot(project.pk), user, **({'hermano': hermano} if hermano else {})) != step:
                raise PermissionError('Cambió el paso antes de consultar NaN')
            self.comprobar(user, book, turno, step=step)
            if intentos.reserva_previa(book, turno) is not None:
                raise PermissionError('Turno ya reservado')
        if request['request_id'] != turno['request_id'] or request['model'] != turno['model']:
            raise PermissionError('Petición ajena al turno')
        capacidad = capacidades_nan.consultar(models=(request['model'],))[request['model']]
        salida = request['max_tokens']
        try:
            capacidad.exigir(request.get('effort'), salida, turno['estimated_tokens'] - salida)
        except PermissionError as error:
            if error.args == ('Límites de chat no acreditados',):
                from servidor.agentes import diagnostico_real
                clave = diagnostico_real.clave_contexto(turno, request.get('effort'), salida)
                diagnostico_real.registrar(turno['project_id'], clave, 'contexto', turno['phase'],
                                           None, None, None, 0)
            raise
        saldo = saldo_nan.consultar()
        comprobar_saldo(saldo, self.limite, int(time()))
        if self.periodo != (saldo.period_start, saldo.period_end):
            raise PermissionError('El periodo ha cambiado')
        pase = _Pase()
        with _cerrojo:
            _pases[pase] = (self, step, nan.validar_peticion(request), saldo.observed_at)
        return pase


def preparar(user, fondo, panel, *, referencias=None):
    from servidor.administracion.proyectos import require_administrator
    require_administrator(user)
    return _preparar(user, fondo, panel, saldo_nan.consultar(), referencias)


def preparar_prueba(user, pid, r, propia):
    from servidor.agentes import prueba_tokens as prueba
    from servidor.agentes.conexion_real import _ficha
    from servidor.administracion.proyectos import require_administrator
    require_administrator(user)
    sesion = r.session_budget is True
    if (not prueba.habilitado(pid) or r.token_test is not True or r.owner_id != user.pk
            or r.project_id != pid or not prueba.modelos_validos(r.models)
            or (not sesion and r.models != prueba.MODELOS)):
        raise PermissionError
    saldo = saldo_nan.consultar()
    limite = 140_000_000
    instante = int(time())
    comprobar_saldo(saldo, limite, instante)
    inicio, fin = saldo.period_start, saldo.period_end
    if propia.filter(pk=r.pk, owner=user, project_id=pid, models=r.models, individual=r.individual,
                     session_budget=sesion, state='checking', token_test=True, observed_period_start__isnull=True,
                     observed_period_end__isnull=True).update(observed_period_start=inicio,
                                                              observed_period_end=fin) != 1:
        raise PermissionError('Cambió la solicitud de prueba')
    datos = dict(period_start=inicio, period_end=fin, included_micros=limite, included_only=True,
                 individual=r.individual, versions=dict.fromkeys(r.models.values(), prueba.PREFIJO+pid))
    if sesion:
        datos['solicitud_sesion_id'] = r.requested_at
    return _ficha(datos, r.models), Cuenta(user.pk, (inicio, fin), limite, instante, (pid, r.requested_at))


def _preparar_portal(user, datos, panel, modelos):
    from servidor.administracion.proyectos import require_administrator
    from servidor.agentes.conexion_real import _ficha
    require_administrator(user)
    saldo = saldo_nan.consultar()
    fondo = dict(datos)
    for campo in ('period_start', 'period_end'):
        actual = getattr(saldo, campo)
        if campo in fondo and (type(fondo[campo]) is not int or fondo[campo] != actual):
            raise PermissionError('Periodo distinto del declarado')
        fondo[campo] = actual
    fondo.setdefault('included_micros', 140_000_000)
    ficha = _ficha(fondo, modelos)
    return ficha, _preparar(user, ficha, panel, saldo, None)


def _preparar(user, fondo, panel, saldo, referencias):
    periodo = (saldo.period_start, saldo.period_end)
    if periodo != (fondo['period_start'], fondo['period_end']) or fondo['included_only'] is not True:
        raise PermissionError('Periodo o exclusión de recargas sin acreditar')
    limite = fondo['included_micros']
    instante = int(time())
    modelos = fondo['versions']
    if referencias is not None:
        from servidor.agentes.precios_nan import PRECIOS
        expected = dict.fromkeys(PRECIOS, VERSION) | {m:v for m,(v,_) in referencias.items()}
        if modelos != expected:
            raise PermissionError('Versiones distintas del fondo')
    fondo['versions'] = acreditar(user, saldo, panel, limite, now=instante, referencias=referencias)
    return Cuenta(user.pk, periodo, limite, instante)


def enviar(cuenta, request, *, user, auth, step, rid, lease, vinculo, observado, hermano=None, enviado=None):
    """Una sola apertura tras relectura de la reserva. Ignorar resultados tardíos."""
    from django.db import connections
    if type(cuenta) is not Cuenta:
        raise PermissionError('Falta la cuenta del titular')
    peticion = nan.validar_peticion(request)
    limite = monotonic() + nan.PLAZO_SEGUNDOS
    fin = Event()
    respuestas = []

    def ejecutar():
        try:
            canal = crear_canal()
            from servidor.agentes import fundadores, investigacion_real as flujo, turno_fundador
            from herramientas import https_nan
            with ExitStack() as locks:
                book, project = locks.enter_context(fundadores._locked_project(step.turn['project_id']))
                flujo._releer(project, user, auth, step, rid, lease, **({'hermano': hermano} if hermano else {}))
                sesion = cuenta.comprobar(user, book, step.turn, step=step) is True
                if sesion != (step.scope.get('session_budget') is True):
                    return
                if sesion:
                    from servidor.agentes.presupuesto_sesion import exigir
                    t = step.turn
                    exigir(t['project_id'], t['execution_id'], t['agent_id'],
                           t['estimated_tokens'] + t['margin'], run_id=t['run_id'])
                turno = flujo._para_peticion(step.scope, step.turn)
                if vinculo is not cuenta or turno_fundador.peticion_real(turno, step.context) != peticion:
                    return
                if type(observado) is not _Pase:
                    return
                with _cerrojo:
                    prueba = _pases.pop(observado, None)
                if (not prueba or prueba[0] is not cuenta or prueba[1] is not step
                        or prueba[2] != peticion or not prueba[3] <= time() <= prueba[3] + 30):
                    return
                if not sesion or step.turn['phase'] != 'proponer':
                    locks.close()  # Mantener la frontera histórica.
                _envio.actual = canal, prueba[3], peticion['request_id'], cuenta.solicitud_tokens is not None
                try:
                    if canal.pendientes() or monotonic() >= limite:
                        return
                    def liberar():
                        locks.close()
                        if enviado is not None:
                            enviado.set()
                    with https_nan._al_enviar(liberar):
                        respuestas.append(nan._enviar_privado(canal, peticion, limite))
                finally:
                    del _envio.actual
        except nan.SalidaInvalida as error:
            if error.usage is not None:
                respuestas.append(dict(model=peticion['model'], content=None, usage=error.usage))
        except Exception:
            pass  # Sin trazas privadas. La ausencia de resultado mantiene la reserva.
        finally:
            fin.set()
            connections.close_all()

    nan._lanzar(ejecutar)
    if not fin.wait(max(0, limite - monotonic())) or monotonic() >= limite or not respuestas:
        raise nan.ResultadoIncierto('Sin respuesta del canal acreditado')
    return respuestas[0]
