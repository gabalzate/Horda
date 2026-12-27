"""Circuito de Astra 3. Solo talleres temporales y respuestas ficticias."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from herramientas import jornada, ronda
from herramientas.undecima import bloques, clientes, dictamen, integrar, publicar, revisar, taller


GRAFO = "servidor/investigacion/grafo.py"
PRUEBA = "pruebas/graph_case.py"
CONTEXTO = "servidor/administracion/templates/portal/nueva.html"
ALTA = "pruebas/test_propuestas.py"
MIGRACION = "servidor/agentes/migrations/0009_founder_attempt.py"
EJECUTOR = "herramientas/publicacion10/ensayo.py"


class OrdinariosTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.registro = self.root / taller.BASE / "registro.json"
        self.rutas = (GRAFO, PRUEBA, CONTEXTO, ALTA, MIGRACION)
        jobs = {"opus": [(k, "Grafo", self.rutas) for k in ("F12A", "F12B")] +
                        [("J12", "Grafo", (GRAFO, PRUEBA))]}
        self.enterContext(patch.object(bloques, "JOBS", jobs))
        self.enterContext(patch.dict(bloques.TASKS, {k: bloques.TASKS["J12"] for k in ("F12A", "F12B")}))
        self.enterContext(patch.object(bloques, "NEW", frozenset((ALTA, MIGRACION))))
        nombres = (GRAFO, PRUEBA, CONTEXTO, EJECUTOR)
        self.enterContext(patch.object(taller, "names", return_value=nombres))
        for n in nombres:
            path = self.root / n
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("valor = 0\n")
        self.meta = dict(done={}, queue={}, decisions={}, seen={}, reviews={}, omitted={},
                         integrations={}, published=taller.snapshot(self.root))

    def original(self, key="F12A", *, cambios=(GRAFO,), goal="T014 · Grafo"):
        version = self.meta["published"]
        refs = {n: version[n] for n in ((GRAFO, PRUEBA) if key == "J12" else self.rutas)}
        work = taller.workshop(self.root, "opus", key, version, refs)
        for n in cambios:
            (work/n).write_text(f"valor = {key!r}\n")
        item = taller.complete(self.root, "opus", key, "Cambio en el grafo", {}, refs)
        if key != "J12":
            item["componente"] = "J12"
        self.meta["done"][key] = dict(item, goal=goal, time=len(self.meta["done"]))
        return self.meta["done"][key]

    def contraste(self):
        ticket, _ = revisar.choose(self.meta)
        casos = {k: dict(archivo=GRAFO, motivo="Conserva las ramas compartidas.",
                         comprobacion="Contrastar los nodos compartidos.") for k in ticket["review_ids"]}
        self.meta["reviews"][ticket["job"]] = revisar.complete(self.root, self.meta, ticket, json.dumps(casos), {})

    def consolidar(self, cambios=(GRAFO,), *, anterior=False):
        self.contraste()
        ticket, _ = integrar.choose(self.meta)
        if anterior:
            ticket.pop("alcance")
            ticket["refs"] = dict(self.meta["done"]["J12"]["refs"])
        work, _ = integrar.prepare(self.root, self.meta, ticket)
        for n in cambios:
            (work/n).write_text("valor = 3\n")
        grupo = integrar.complete(self.root, self.meta, ticket, "Cambios contrastados", {})
        self.meta["integrations"][ticket["job"]] = grupo
        return grupo

    def decidir(self, objecion=None):
        self.assertIsNone(publicar.siguiente(self.meta))
        c = publicar.siguiente(self.meta, lectura=True)
        dictamen.instructions(self.root, self.meta, c)
        casos = {k: dict(dictamen="ESCALAR" if objecion == k else "PUBLICAR",
                         motivo="Revisión de los cambios de grafo.", prueba="Probar los nodos compartidos.")
                 for k in c["review_ids"]}
        respuesta = json.dumps(dict(huella=c["huella"], originales=casos))
        self.meta["dictamenes"] = {c["job"]: dictamen.complete(self.root, self.meta, c, respuesta, {})}
        return publicar.siguiente(self.meta)

    def ensayar(self, ticket, **extra):
        self.meta["queue"][clientes.INTEGRATOR] = ticket
        ronda.save(self.registro, self.meta)

        def cliente(work, prompt):
            self.assertNotEqual(work, self.root)
            self.assertIn("probar_lote.py pruebas.graph_case", prompt)
            version = {n: taller.digest((work/n).read_bytes()) for n in (GRAFO, PRUEBA)}
            datos = dict(modulos=["pruebas.graph_case"], antes=version, despues=version,
                         ejecutadas=1, errores=0, fallos=0, omisiones=0)
            (work/"resultado.json").write_text(json.dumps(datos | extra))
            return "PUBLICAR U0001", {}

        return publicar.probar(self.root, self.meta, ticket, cliente)

    def test_solo_cambios_con_pruebas_existentes_y_contexto_intacto(self):
        self.original()
        self.original("F12B")
        grupo = self.consolidar()
        self.assertEqual(grupo["merge_ids"], ["F12A", "F12B"])
        self.assertEqual(set(grupo["refs"]), {GRAFO})
        self.assertEqual(set(grupo["merge_basis"]["F12A"]["published"]), set(self.rutas))
        ticket = self.decidir()
        record = self.ensayar(ticket)
        self.assertEqual(record["estado"], "PUBLICADO")
        self.assertEqual((self.root/GRAFO).read_text(), "valor = 0\n")
        publicar.guardar(self.root, self.meta, ticket, record)
        saved = ronda.read(self.registro)
        self.assertEqual(set(saved["decisions"]), {"F12A", "F12B"})
        self.assertEqual(publicar.verificar(self.root, saved, ticket["job"], record), {GRAFO: b"valor = 3\n"})
        self.assertFalse((self.root/ALTA).exists())
        self.assertFalse((self.root/MIGRACION).exists())
        self.assertEqual((self.root/CONTEXTO).read_text(), "valor = 0\n")
        self.assertEqual((self.root/PRUEBA).read_text(), "valor = 0\n")

    def test_el_contexto_invalida_pero_no_permite_editar(self):
        self.original()
        ticket, _ = integrar.choose(self.meta)
        falso = deepcopy(ticket)
        falso["refs"][PRUEBA] = self.meta["published"][PRUEBA]
        self.assertFalse(integrar.valid(self.meta, falso))
        work, _ = integrar.prepare(self.root, self.meta, ticket)
        (work/PRUEBA).parent.mkdir(parents=True, exist_ok=True)
        (work/PRUEBA).write_text("valor = 8\n")
        with self.assertRaises(jornada.Halt):
            integrar.complete(self.root, self.meta, ticket, "Escritura de contexto", {})
        self.meta["published"][CONTEXTO] = "9"*64
        self.assertFalse(integrar.valid(self.meta, ticket))

    def test_clasificar_antes_de_agrupar_y_no_omitir_archivos(self):
        self.original("J12", goal="T025 · Fondo")
        self.original(cambios=(GRAFO, PRUEBA))
        self.original("F12B")["provisional"] = {"origen": "J09"}
        grupo = self.consolidar()
        self.assertEqual(grupo["merge_ids"], ["F12A"])
        self.assertFalse(publicar.ordinario(self.meta, "U0001"))
        self.assertIsNone(publicar.siguiente(self.meta, lectura=True))
        self.meta["decisions"].update(J12={}, F12A={})
        self.assertIsNone(integrar.choose(self.meta)[0])

    def test_exclusiones_y_prueba_no_declarada(self):
        item = self.original()
        self.assertTrue(publicar.apto(item))
        for flag in ("heredada", "anterior", "parcial", "provisional"):
            self.assertFalse(publicar.apto(dict(item, **{flag: {"origen":"F12B"}})))
        for clave in ("J07", "J08", "J10", "J11", "J17", "J20", "J25"):
            self.assertFalse(publicar.apto(dict(item, componente=clave)))
        for nombre in (ALTA, MIGRACION, CONTEXTO):
            self.assertFalse(publicar.apto(dict(item, changed={nombre:item["refs"][nombre]})))
        item["refs"].pop(PRUEBA)
        self.assertFalse(publicar.apto(item))

    def test_una_objecion_impide_publicar(self):
        self.original()
        self.original("F12B")
        self.consolidar()
        self.assertIsNone(self.decidir("F12B"))
        self.assertEqual(self.meta["dictamenes"]["C0001"]["dictamen"], "ESCALAR")

    def test_prueba_incompleta_y_escritor_exclusivo(self):
        self.original()
        grupo = self.consolidar()
        ticket = self.decidir()
        for error in (dict(omisiones=1), dict(fallos=1), dict(modulos=[]), dict(ejecutadas=0)):
            self.assertEqual(self.ensayar(ticket, **error)["estado"], "ESCALAR")
        record = self.ensayar(ticket)
        self.meta["queue"][clientes.LEAD] = {"busy": False}
        with self.assertRaises(jornada.Halt):
            publicar.guardar(self.root, self.meta, ticket, record)
        del self.meta["queue"][clientes.LEAD]
        self.meta["published"][CONTEXTO] = "9"*64
        self.assertEqual(integrar.verify(self.root, self.meta, "U0001", grupo), [CONTEXTO])
        with self.assertRaises(jornada.Halt):
            publicar.guardar(self.root, self.meta, ticket, record)
        self.assertEqual((self.root/GRAFO).read_text(), "valor = 0\n")

    def test_verificacion_historica_sin_marca_de_alcance(self):
        self.original("J12", cambios=(PRUEBA,))
        grupo = self.consolidar((PRUEBA,), anterior=True)
        self.assertNotIn("alcance", grupo)
        ticket = self.decidir()
        record = self.ensayar(ticket)
        publicar.guardar(self.root, self.meta, ticket, record)
        self.assertEqual(publicar.verificar(self.root, self.meta, ticket["job"], record), {PRUEBA: b"valor = 3\n"})
