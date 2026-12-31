"""Autorización del titular tras una crítica ficticia incompleta."""
from servidor.agentes.models import FounderEvent

from pruebas.test_portal_investigacion import Formularios


class Confirmados(Formularios):
    def handle_starttag(self, tag, attrs):
        campo = dict(attrs)
        if tag == 'input' and campo.get('name') == 'confirmar' and campo.get('type') == 'checkbox':
            attrs = [*attrs, ('checked', '')]
        super().handle_starttag(tag, attrs)


class Recuperacion:
    def __init__(self, c, proyecto, envios, modelos):
        self.c, self.proyecto = c, proyecto
        self.envios, self.modelos = envios, modelos
        self.esperas = 0
        self.autorizado = False

    def comprobar(self, nuevos, actual, filas):
        c = self.c
        identidades = FounderEvent.objects.filter(kind='connect').latest('sequence').data['identities']
        for nombre, agente in actual['agentes'].items():
            cantidad = 1 + sum(t.holder_id == identidades[nombre] for t in nuevos)
            c.assertEqual((agente['consumido'], agente['reservado']), (71 * cantidad, 0))
        fallo = nuevos[0]
        c.assertIsNotNone(fallo.reconciled_at)
        c.assertEqual(fallo.usage['state'], 'measured')
        if self.autorizado:
            if len(nuevos) > 1:
                segundo = nuevos[1]
                c.assertEqual((segundo.task_version, segundo.holder_id), ('criticar-recuperada', fallo.holder_id))
                c.assertNotEqual(segundo.run_id, fallo.run_id)
            return
        c.assertEqual(len(self.envios), 6, 'Envío sin autorización del titular')
        c.assertFalse(filas.filter(kind__in=('round.comment', 'planning.action', 'tree.decision')).exists())
        self.esperas += 1
        if self.esperas < 3:
            return
        url = c.url('control_sesion', self.proyecto)
        campos = [f for u, f in Confirmados(c.manage(self.proyecto)).forms
                  if u == url and f.get('accion') == 'recuperar_critica']
        c.assertEqual(len(campos), 1, 'Falta el formulario de recuperación de crítica')
        formulario = campos[0]
        for k, valor in dict(ejecucion=actual['ejecucion'], revision=actual['revision'],
                             intento=fallo.pk, confirmar=1).items():
            c.assertEqual(formulario.get(k), str(valor), k)
        c.assertEqual(c.client.post(url, formulario).status_code, 302)
        c.assertEqual(c.client.post(url, formulario).status_code, 409)
        self.autorizado = True
