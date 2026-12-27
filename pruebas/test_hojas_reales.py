"""Publicación de hojas del titular con Django y SQLite locales, sin transporte."""
import os
from pathlib import Path
import subprocess
import sys
import unittest


class HojasReales(unittest.TestCase):
    def test_publicacion_aislada(self):
        runner = subprocess.run(
            [sys.executable, "-B", "-m", "pruebas.test_hojas_reales", "--local"],
            cwd=Path(__file__).resolve().parents[1], env=dict(os.environ, LA_HORDA_SOLO_FICTICIOS="1"),
            capture_output=True, text=True, timeout=180)
        self.assertEqual(runner.returncode, 0, runner.stdout[-1500:] + runner.stderr[-5000:])


def _local():
    from datetime import UTC, datetime
    from hashlib import sha256
    import django
    from django.conf import settings
    from django.core.management import call_command
    from django.core.exceptions import PermissionDenied
    from django.db import transaction
    from unittest.mock import patch

    settings.configure(
        INSTALLED_APPS=["django.contrib.contenttypes", "django.contrib.auth", "servidor.telemetria",
                        "servidor.investigacion", "servidor.administracion", "servidor.agentes"],
        DATABASES={"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}},
        USE_TZ=True, SECRET_KEY="solo-prueba-local-ficticia")
    django.setup()
    call_command("migrate", verbosity=0, interactive=False)

    from pruebas import test_activacion_real
    from servidor.administracion import activacion_real as real
    from servidor.agentes import investigacion_real, mercado
    from servidor.agentes.models import FounderEvent
    from servidor.investigacion import estructura, motor, rondas
    from servidor.investigacion.acciones import editing, timeline

    class Escenario(test_activacion_real._casos()):
        def verificar(self):
            # P04 conserva su libro ficticio. Las identidades, la concesión,
            # los originales, la decisión y el acuse sí se leen de la base.
            # Con el fondo registrado se acreditan las cinco huellas del kit.
            self.identidades = {name: sha256(f"prueba-hojas-{name}".encode()).hexdigest()
                                for name in self.identidades}
            self.libro.config.update(identities=self.identidades.copy(),
                                     individual={uid: 4000 for uid in self.identidades.values()})
            FounderEvent.objects.create(sequence=1, kind="connect", actor_id="titular",
                                        reason="Datos ficticios", data=dict(identities=self.identidades))
            # Cuando hay fondo, P04 verifica los latidos de este proyecto
            # en el libro e ignora fichas de caché de otra ejecución.
            models = test_activacion_real.PERFILES
            self.libro.models_for = lambda binding: binding["models"]
            stamp = datetime.fromtimestamp(self.libro.now, UTC).isoformat()
            cards = {name: dict(agent_id=self.identidades[name], model=model,
                                last_seen=stamp, capacity=1) for name, model in models.items()}
            self.libro.real_presence = {self.pid: (cards, set(models))}
            topes = dict(daily_tokens=10_000, individual={self.identidades[n]: 4000 for n in models})

            def conectar():
                return real.conectar(self.pid, user=self.titular, config=topes, now=self.libro.now + 1)

            self.assertEqual(conectar().rejected, "connection_changed")
            self.assertFalse(self.filas(real.CONFIG))
            self.libro.config["included_micros"] = 100_000_000
            self.assertTrue(conectar()["ready"])
            self.autorizar()
            permiso = real.permiso(self.pid, self.p1, user=self.titular)
            self.assertTrue(self.project.settings_snapshot["trial"]["simulated_agents"])
            atlas, nara = (self.identidades[n] for n in ("Atlas", "Nara"))
            propuesta = dict(schema_version=2, general_objective="Examinar la ficha",
                             specific_objectives=["Verificar el color"], assumptions=[], sources=[],
                             activities=[dict(objective_index=0, text="Observar", criterion="Registrar el color")])
            originales = []
            for autor in (atlas, nara):
                fila = rondas.propose(self.pid, self.p1, actor_id=autor, proposal=propuesta)
                originales.append(dict(sequence=fila.sequence, proposal=fila.data))
            rondas.reveal(self.pid, self.p1, actor_id="titular", reason="Apertura conjunta")
            rondas.discuss(self.pid, self.p1, actor_id=nara, target=originales[0]["sequence"],
                           action="ampliar", comment="Falta el reverso", evidence="Tiene dos caras")
            corte = timeline(self.pid).last().sequence
            datos = dict(selected=originales[0]["sequence"], scope="Una ficha", reason="Una sola lectura",
                         closure_criteria=["Anotar el color"], dissent=[],
                         assessment=dict(bounded=True, independent_check=True, little_gain=True),
                         assessment_reasons=dict(bounded="Una ficha", independent_check="Repetible",
                                                 little_gain="Duplicaría la lectura"))
            trabajo = {self.p1: mercado.LeafWork("verificación", 10, 1000)}

            def publicar(usuario, hasta, *, repetir=False):
                return mercado.publish_real_tasks(self.pid, user=usuario, cut=hasta,
                                                  work={} if repetir else trabajo, reuse_published=repetir)

            for autor, error in ((nara, PermissionDenied), (atlas, PermissionError)):
                with self.subTest(autor=autor), self.assertRaises(error), transaction.atomic():
                    fila = estructura.decide(self.pid, self.p1, actor_id=autor, **datos)
                    publicar(self.titular, fila.sequence)
            self.assertEqual(timeline(self.pid).last().sequence, corte)
            def decidir(execution_id):
                alcance = dict(permiso, execution_id=execution_id, limits=permiso)
                turno = investigacion_real._turno(alcance, (atlas, permiso["models"]["Atlas"]), "decidir", corte)
                with editing(self.pid) as proyecto:
                    motor.registrar_debate(proyecto, turno, "reserva-ficticia",
                                            dict(proposals=originales, comments=[dict(action="ampliar")]), datos)
                return timeline(self.pid).last().sequence

            with self.assertRaises(PermissionError), transaction.atomic():
                publicar(self.titular, decidir("otra-ejecucion"))
            corte = decidir(permiso["execution_id"])
            with self.assertRaises(ValueError):
                publicar(self.titular, corte - 1)
            with self.assertRaises(PermissionDenied), patch.object(mercado, "time", return_value=permiso["expires_at"]):
                publicar(self.titular, corte)
            with self.assertRaises(PermissionDenied):
                publicar(self.otro, corte)
            self.assertFalse(self.filas("market.publish"))
            publicada = publicar(self.titular, corte)["P1"]
            self.assertEqual(publicada.actor_id, self.project.root.author_id)
            self.assertEqual(publicada.data["role"], "check")
            self.assertEqual(publicar(self.titular, corte)["P1"], publicada)
            self.assertEqual(publicar(self.titular, publicada.sequence, repetir=True)["P1"], publicada)
            real.revocar(self.pid, user=self.titular, execution_id=permiso["execution_id"])
            with self.assertRaises(PermissionDenied):
                publicar(self.titular, timeline(self.pid).last().sequence, repetir=True)
            self.assertEqual(len(self.filas("market.publish")), 1)

    with patch("time.time", return_value=1_900_000_003), patch.object(mercado, "time", return_value=1_900_000_003):
        result = unittest.TextTestRunner().run(Escenario("verificar"))
        return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    if sys.argv[1:] == ["--local"]:
        raise SystemExit(_local())
    unittest.main()
