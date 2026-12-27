"""Decisiones, reservas y trazabilidad del reparto de La Horda, con archivos ficticios."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from herramientas import jornada
from herramientas.clientes_tercera import Retry
from herramientas.undecima import bloques, clientes, integrar, paralelo, prioridad, publicar, revisar, taller, turnos


class RepartoTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.names = {p for jobs in bloques.JOBS.values() for _, _, names in jobs for p in names}
        self.m = dict(start=0, end=43200, done={}, queue={}, omitted={}, decisions={}, attempts={},
                      published={n:"a"*64 for n in self.names}, seen={}, reviews={}, integrations={})
        self.m["done"]["J04"] = dict(role=clientes.LEAD, time=4, changed={}, refs={})

    def elegir(self, role):
        return turnos.choose(self.m, role, 400, set(clientes.ROLES))[0]

    def guardar(self, key, role, *paths, **data):
        self.m["done"][key] = dict(role=role, changed={n:"a"*64 for n in paths},
                                    time=5, refs={}, **data)

    def decidir(self, key, state="ACEPTO"):
        self.m["decisions"][key] = dict(state=state, job="X1234")

    def test_aislar_archivos_heredados_sin_duplica_encargo(self):
        for role, key, path, part in (("claude-kit","J07","n/envios","F07A"),
                                      ("deepseek-datos","J06","t/test_storage_postgres","F06A"),
                                      ("opus","J16","t/portal_case","F16A")):
            if role == "opus":
                self.guardar("J08", role)
                self.decidir("J08")
            bloqueado = bloques._path(path)
            previo = "N10-" + key
            self.guardar(previo, role, bloqueado, heredada=True)
            self.m["seen"][previo] = 2
            t = self.elegir(role)
            self.assertEqual((t["job"], t["componente"]), (part, key))
            self.assertNotIn(bloqueado, t["refs"])
            taller._check(role, part, t["refs"])
            with self.assertRaises(jornada.Halt):
                taller._check(role, part, dict(t["refs"]) | {bloqueado:"a"*64})
            with self.assertRaises(jornada.Halt):
                taller._check("kimi", part, t["refs"])
            self.guardar(part, role, componente=key)
            self.decidir(previo)
            self.assertIn(key, turnos.incompletos(self.m))
            self.decidir(part)
            b = self.elegir(role)
            self.assertEqual(b["job"], part[:-1]+"B")
            self.assertIn(bloqueado, b["refs"])
            self.assertFalse(publicar.apto(dict(b, changed={bloqueado:"a"*64})))
            self.guardar(b["job"], role, componente=key)
            self.assertIn(key, turnos.incompletos(self.m))
            self.decidir(b["job"])
            self.assertNotIn(key, turnos.incompletos(self.m))
            self.assertNotIn(key, self.m["done"])

    def test_reintento_anterior_y_omision_conservan_alcance(self):
        role = "claude-kit"
        t = self.elegir(role)
        self.m["queue"][role] = dict(t, tries=3, busy=False)
        self.assertEqual(self.elegir(role), self.m["queue"][role])
        del self.m["queue"][role]
        self.m["omitted"]["J07"] = "Demasiadas fuentes"
        self.assertEqual(self.elegir(role)["job"], "F07A")
        self.assertIsNone(turnos._rescate(self.m, {"J04","J07"}))
        self.m["omitted"]["F07A"] = "Interrupción"
        self.assertEqual(turnos._rescate(self.m, {"J04","J07","F07A"})["rescate"], "F07A")
        turnos.sustituciones(self.m,"X0001","CUBIERTO F07A prueba comprobada", [], "F07A")
        self.assertEqual(self.elegir(role)["job"], "F07B")
        self.assertFalse(paralelo.cumplida(self.m, "J07"))

    def test_tres_pendientes_excluyen_heredadas_y_tienen_nueva_revision(self):
        role = "deepseek-datos"
        self.guardar("N10-D07", role, heredada=True)
        for k in ("F06A", "F20A"):
            self.guardar(k, role)
        self.assertEqual(self.elegir(role)["job"], "FR01A")
        self.guardar("FR01A", role)
        self.assertIsNone(self.elegir(role))
        libres = set(paralelo.pendientes(self.m, role))
        self.assertEqual(len(libres), 3)
        self.m["seen"] = dict.fromkeys(libres, 2)
        self.assertFalse(prioridad.elegibles(self.m, libres, 100))
        self.assertEqual(prioridad.elegibles(self.m, libres, 1000), libres)
        self.m["reviews"]["V0001"] = dict(review_ids=["F20A"], time=14)
        self.assertEqual(prioridad.elegibles(self.m, libres, 100), {"F20A"})

    def test_reserva_inactiva_de_integracion_no_congela_taller(self):
        self.guardar("J10","max-integridad")
        self.decidir("J10")
        self.m["queue"]["astra-3"] = dict(job="U0001", busy=True, merge_ids=["J10"],
                                          refs={"servidor/agentes/catalogo.py":"a"*64})
        self.assertIsNone(self.elegir("max-integridad"))
        self.m["queue"]["astra-3"]["busy"] = False
        self.assertEqual(self.elegir("max-integridad")["job"], "J17")

    def _original(self):
        role, key = "max-integridad", "J10"
        for n in self.names - bloques.NEW:
            path = self.root/n
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("valor = 1\n")
        with patch.object(taller, "names", return_value=self.names - bloques.NEW):
            self.m["published"] = taller.snapshot(self.root)
        t = self.elegir(role)
        self.assertEqual(t["job"], key)
        version, refs = self.m["published"], t["refs"]
        taller.workshop(self.root, role, key, version, refs)
        self.file = "servidor/agentes/fundadores.py"
        bodies = {n:taller.blob(self.root,h).decode() for n,h in refs.items()}
        bodies[self.file] = "valor = 2\n"
        entrega = taller.entregar_ediciones(self.root, role, key, "Cambio ficticio", {}, refs, bodies)
        self.m["done"][key] = dict(entrega, time=5, goal=t["goal"])

    def _revisar(self, permiso=None):
        t, _ = revisar.choose(self.m)
        item = dict(archivo=self.file, motivo="Prueba del contrato en el caso local",
                    comprobacion="Verificar la versión antes de publicar")
        if permiso is not None:
            item["base_provisional"] = permiso
        r = revisar.complete(self.root, self.m, t, json.dumps(dict(J10=item)), {})
        self.m["reviews"][t["job"]] = dict(r, time=6)
        return t["job"]

    def test_ninguna_continuacion_sin_permiso_expreso_y_revision_vigente(self):
        self._original()
        with self.assertRaises(Retry):
            self._revisar("true")
        for valor in (None, False, True):
            self.m["reviews"].clear()
            self._revisar(valor)
            if not valor:
                self.assertIsNone(self.elegir("max-integridad"))
        self.assertIsNotNone(self.elegir("max-integridad"))
        self.m["published"][self.file] = "d"*64
        self.assertIsNone(self.elegir("max-integridad"))

    def test_provisional_solo_en_copia_y_revalidacion_tras_descarte(self):
        self._original()
        v = self._revisar(True)
        role, key = "max-integridad", "J17"
        t = self.elegir(role)
        self.assertEqual(t["job"], key)
        self.assertEqual(t["provisional"], dict(original="J10", revision=v))
        paralelo.comprobar(self.root, self.m, role, key, t, fijar=True)
        version = self.m["published"]
        self.assertNotEqual(t["refs"][self.file], version[self.file])
        copia = taller.workshop(self.root, role, key, version | t["refs"], t["refs"])
        self.assertEqual((copia/self.file).read_text(), "valor = 2\n")
        self.assertEqual((self.root/self.file).read_text(), "valor = 1\n")
        bodies = {n:taller.blob(self.root,h).decode() for n,h in t["refs"].items()}
        bodies[self.file] = "valor = 3\n"
        entrega = taller.entregar_ediciones(self.root, role, key, "Incremento", {}, t["refs"], bodies)
        self.m["done"][key] = dict(entrega, goal=t["goal"], provisional=t["provisional"], time=7)
        self.assertIn(key, turnos.held(self.m))
        self.assertFalse(publicar.apto(self.m["done"][key]))
        self.decidir("J10", "DESCARTO")
        self.assertIn(key, turnos.held(self.m))
        self.assertIsNone(integrar.choose(self.m)[0])
        self.assertEqual(turnos._rescate(self.m, set(self.m["done"]))["rescate"], "J10")
        paralelo.comprobar(self.root, self.m, role, key, t)
        turnos.sustituciones(self.m,"X1234","CUBIERTO J10 prueba y versión", [], "J10")
        self.assertNotIn(key, turnos.held(self.m))
        ids, datos = turnos.batch(self.root, self.m)
        self.assertEqual(ids, [key])
        self.assertIn("Incremento provisional sobre J10 (DESCARTO)", datos)
        self.assertFalse(paralelo.cumplida(self.m, key))
        t["refs"][self.file] = version[self.file]
        with self.assertRaises(jornada.Halt):
            paralelo.comprobar(self.root, self.m, role, key, t)
        self.m["reviews"][v]["bases_provisionales"] = []
        with self.assertRaises(jornada.Halt):
            revisar.verify(self.root, v, self.m["reviews"][v])
