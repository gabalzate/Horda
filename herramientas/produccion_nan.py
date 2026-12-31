"""Sesión de cuenta del ejecutor. No admite transportes proporcionados por la web."""
from dataclasses import dataclass
from threading import Event
from time import monotonic, time

from herramientas import capacidades_nan, saldo_nan
from herramientas.acreditacion_nan import acreditar, comprobar_saldo
from herramientas.canal_nan import crear_canal
from kit.adaptadores import nan_fundadores as nan
from servidor.agentes.precios_nan import VERSION


@dataclass(frozen=True, slots=True, repr=False)
class Cuenta:
    titular: int
    periodo: tuple
    limite: int
    contraste: int

    def comprobar(self, user, book, turno):
        from servidor.administracion.models import ModelRateConfirmation, RateConfirmation
        from servidor.administracion import activacion_real
        from servidor.agentes import conexion_real, presupuesto_real
        pid = turno['project_id']
        cfg = book.config
        grant = activacion_real.permiso(pid, turno['event_id'], user=user)
        presupuesto_real._vigencia_permiso(grant, turno, book.now, cfg['period_end'])
        if grant.get('cost_consent') != 'launch-v1':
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
        rates = book.project_profiles[turno['project_id']]['rates']
        version = rates[turno['model']]['version']
        rows = (RateConfirmation.objects if version == VERSION else
                ModelRateConfirmation.objects.filter(model_id=turno['model'], limite=self.limite))
        if (self.titular != user.pk or self.periodo != (cfg['period_start'], cfg['period_end'])
                or cfg['included_micros'] != self.limite
                or not rows.filter(version=version, operator=user,
                    checked_at=self.contraste, period_start=self.periodo[0], period_end=self.periodo[1]).exists()):
            raise PermissionError('Cambió la acreditación del fondo')

    def previo(self, request, step, *, user, auth):
        from servidor.agentes import fundadores, intentos, investigacion_real as flujo
        turno = step.turn
        with fundadores._locked_project(turno['project_id']) as (book, project):
            flujo._titular(user, auth)
            if flujo._elegir(project, flujo.snapshot(project.pk), user) != step:
                raise PermissionError('Cambió el paso antes de consultar NaN')
            self.comprobar(user, book, turno)
            if intentos.reserva_previa(book, turno) is not None:
                raise PermissionError('Turno ya reservado')
        if request['request_id'] != turno['request_id'] or request['model'] != turno['model']:
            raise PermissionError('Petición ajena al turno')
        capacidades_nan.consultar(models=(request['model'],))[request['model']].exigir(
            request.get('effort'), request['max_tokens'], turno['estimated_tokens'] - request['max_tokens'])
        saldo = saldo_nan.consultar()
        comprobar_saldo(saldo, self.limite, int(time()))
        if self.periodo != (saldo.period_start, saldo.period_end):
            raise PermissionError('El periodo ha cambiado')
        return saldo.observed_at


def preparar(user, fondo, panel, *, referencias=None):
    from servidor.administracion.proyectos import require_administrator
    require_administrator(user)
    saldo = saldo_nan.consultar()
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


def enviar(cuenta, request, *, user, auth, step, rid, lease, vinculo, observado):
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
            if canal.pendientes():
                return
            from servidor.agentes import fundadores, investigacion_real as flujo, turno_fundador
            with fundadores._locked_project(step.turn['project_id']) as (book, project):
                flujo._releer(project, user, auth, step, rid, lease)
                cuenta.comprobar(user, book, step.turn)
                turno = flujo._para_peticion(step.scope, step.turn)
                if vinculo is not cuenta or turno_fundador.peticion_real(turno, step.context) != peticion:
                    return
            if not observado <= time() <= observado + 30:
                return
            if monotonic() < limite:
                respuestas.append(nan._enviar_privado(canal, peticion, limite))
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
