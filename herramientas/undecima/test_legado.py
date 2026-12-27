"""Pruebas locales del relevo de la décima, sin clientes ni servicios."""
import fcntl
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from herramientas import jornada, ronda, turnos8
from herramientas.ampliacion10 import paquetes, plazo
from herramientas.decima import taller as anterior, turnos as decima
from herramientas.undecima import legado, taller


class LegadoTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.base = self.root / anterior.BASE
        self.dest = self.root / taller.BASE
        self.meta = dict(done={}, attempts={}, seen={}, reviews={}, decisions={})

    def iniciar(self):
        self.path = "pruebas/demo.py"
        source = self.root / self.path
        source.parent.mkdir()
        source.write_text("n = 1\n")
        key = anterior.digest(source.read_bytes())
        self.blob = anterior.directory(self.base / "objetos") / key
        self.blob.write_bytes(source.read_bytes())
        refs = {self.path: key}
        jobs = {"opus": [(k, "Prueba", (self.path,)) for k in ("O01", "O02", "O03", "O04")],
                "qwen4-max": [("M30", "Diferida", (self.path,))]}
        self.enterContext(patch.object(anterior.bloques, "JOBS", jobs))
        self.enterContext(patch.object(anterior.anterior.bloques, "JOBS", jobs))
        self.enterContext(patch.object(decima, "signature", return_value="firma"))
        self.enterContext(patch.dict(paquetes.PASOS, {"M30": ("Primera", "Segunda")}))
        self.reader = "deepseek-" + anterior.digest(json.dumps(refs, sort_keys=True).encode())[:16]
        done = {}
        for job, role in (("O01", "opus"), ("O02", "opus"), ("N9-O03", "opus"),
                          (self.reader, "deepseek"), ("Z03", "astra-1")):
            selection = {} if role == "astra-1" else refs
            work = anterior.workshop(self.root, role, job, refs, selection)
            if role == "opus":
                (work / self.path).write_text("n = 2\n")
            entry = anterior.complete(self.root, role, job, "Ficticio", {"total_tokens": 12}, selection)
            entry.update(goal="Objetivo", time=2)
            done[job] = entry
        role = "qwen4-max"
        anterior.workshop(self.root, role, "M30", refs, refs)
        ticket = dict(job="M30", refs=refs)
        answer = json.dumps(dict(resumen="Edición", ediciones=[
            dict(archivo=self.path, antes="n = 1", despues="n = 4")]))
        step, _ = paquetes.paso(self.root, role, ticket, answer, {"total_tokens": 20})
        ticket["etapas"] = [step]
        self.response = step["respuesta"]
        partial = paquetes.entregar(self.root, role, ticket, "Límite de entrada")
        original = dict(start=1, end=1+decima.DURATION, signature="firma",
                        roles=list(decima.ROLES), published=refs, done=done, omitted={},
                        attempts=dict.fromkeys([*done, "M30"], 2), decisions={"O02": {"state": "ACEPTO"}},
                        queue={}, reviews={})
        closing = done.pop("Z03")
        self.original = plazo.ampliar(original, 7201)
        done["Z03"] = closing
        partial.update(goal="Diferida", time=original["end"] - decima.FINISH + 1)
        self.original["diferidas"]["M30"] = partial
        self.save()
        source.write_text("n = 3\n")
        (self.base / "opus/O01/no-trasladar.txt").write_text("Solo para la décima")

    def save(self):
        path = self.base / "registro.json"
        ronda.save(path, self.original)
        self.enterContext(patch.object(legado, "REGISTRO10", anterior.digest(path.read_bytes())))

    def test_sin_decima(self):
        self.assertEqual(legado.pendientes(self.root), [])
        self.assertEqual(legado.cargar(self.root, self.meta), 0)
        self.assertFalse(self.dest.exists())

    def test_importa_pendientes_y_diferidas_sin_decisiones_ni_consumo(self):
        self.iniciar()
        before = {p: p.read_bytes() for p in self.base.rglob("*") if p.is_file()}
        keys = ["O01", "N9-O03", self.reader, "M30"]
        self.assertEqual(legado.pendientes(self.root), keys)
        self.assertFalse(self.dest.exists())
        self.assertEqual(legado.cargar(self.root, self.meta), 4)
        with patch.object(decima, "signature", return_value="edición posterior"):
            self.assertEqual(legado.verificar(self.root, self.meta), 4)
        self.assertEqual(turnos8.backlog(self.meta), ["N10-" + k for k in keys])
        self.assertFalse(self.meta["reviews"] or self.meta["decisions"] or self.meta["relevo_omitidas"])
        for key, entry in self.meta["done"].items():
            self.assertTrue(entry["heredada"])
            self.assertEqual(entry["usage"], {})
            self.assertEqual(self.meta["attempts"][key], 1)
            self.assertEqual(self.meta["seen"][key], 1)
            self.assertEqual(taller.verify(self.root, key, entry), [self.path] if entry["changed"] else [])
        self.assertFalse((self.dest / "opus/N10-O01/no-trasladar.txt").exists())
        self.assertEqual(before, {p: p.read_bytes() for p in self.base.rglob("*") if p.is_file()})
        self.assertNotEqual(self.blob.stat().st_ino, (self.dest / "objetos" / self.blob.name).stat().st_ino)
        self.assertEqual((self.root / self.path).read_text(), "n = 3\n")
        entry = self.meta["done"]["N10-M30"]
        self.assertEqual(entry["parcial"], "Límite de entrada")
        history = entry["origen"]
        self.assertEqual(history["grupo"], "diferidas")
        self.assertEqual(history["usage"], {"total_tokens": 20})
        self.assertEqual(history["total_etapas"], 2)
        self.assertEqual(history["etapas"][0]["respuesta"], self.response)
        (self.dest / "objetos" / self.response).write_text("Ajena")
        with self.assertRaises(jornada.Halt):
            legado.verificar(self.root, self.meta)

    def test_distingue_antecedente_pendiente_y_decidido(self):
        self.iniciar()
        item = self.original["done"]["O01"]
        item.update(anterior="N9-O03", consolidado="U0019", lectura="V0020")
        entry = legado._entradas(self.original)["O01"]
        self.assertEqual(entry["depende_de"], "N10-N9-O03")
        self.assertNotIn("anterior", entry)
        item.update(anterior="O02")
        entry = legado._entradas(self.original)["O01"]
        self.assertNotIn("depende_de", entry)
        self.assertEqual(entry["origen"]["decision_anterior"], {"state": "ACEPTO"})
        self.assertEqual(entry["origen"]["consolidado"], "U0019")

    def test_repetir_tras_corte_y_rechazar_destino_modificado(self):
        self.iniciar()
        copy = legado._copiar

        def interruption(root, key, item):
            if key == self.reader:
                raise InterruptedError()
            copy(root, key, item)

        with patch.object(legado, "_copiar", side_effect=interruption), self.assertRaises(InterruptedError):
            legado.cargar(self.root, self.meta)
        self.assertFalse(self.meta["done"] or self.meta["attempts"] or self.meta["seen"])
        self.assertEqual(legado.cargar(self.root, self.meta), 4)
        self.meta["seen"]["N10-O01"] = 3
        self.assertEqual(legado.cargar(self.root, self.meta), 4)
        self.assertEqual(self.meta["seen"]["N10-O01"], 3)
        (self.dest / "opus/N10-O01/informe.md").write_text("Modificado")
        with self.assertRaises(jornada.Halt):
            legado.cargar(self.root, self.meta)

    def test_rechaza_jornada_activa_firma_ajena_o_cierre_ausente(self):
        self.iniciar()
        with (self.base / "opus/.activo.lock").open("wb") as fd:
            fcntl.flock(fd, fcntl.LOCK_EX)
            with self.assertRaisesRegex(jornada.Halt, "activa"):
                legado.cargar(self.root, self.meta)
        with patch.object(decima, "signature", return_value="otra"), self.assertRaises(jornada.Halt):
            legado.cargar(self.root, self.meta)
        with patch.object(legado, "REGISTRO10", "otra"), self.assertRaisesRegex(jornada.Halt, "registro"):
            legado.cargar(self.root, self.meta)
        del self.original["done"]["Z03"]
        self.save()
        with self.assertRaisesRegex(jornada.Halt, "cierre"):
            legado.cargar(self.root, self.meta)
        self.assertFalse(self.dest.exists())

    def test_aisla_originales_con_archivos_faltantes_alterados_o_enlazados(self):
        self.iniciar()
        path = self.base / "opus/O01/informe.md"
        alias = self.root / "externo"
        path.rename(alias)
        for link in (path.symlink_to, path.hardlink_to):
            link(alias)
            omitted = {}
            self.assertNotIn("O01", legado.pendientes(self.root, omitted))
            self.assertEqual(set(omitted), {"N10-O01"})
            path.unlink()
        path.write_text("Contenido ajeno")
        (self.base / "objetos" / self.response).unlink()
        self.assertEqual(legado.cargar(self.root, self.meta), 2)
        self.assertEqual(set(self.meta["relevo_omitidas"]), {"N10-O01", "N10-M30"})
        self.assertEqual(legado.verificar(self.root, self.meta), 2)
        self.meta["done"]["N10-N9-O03"]["origen"]["id"] = "otra"
        with self.assertRaises(jornada.Halt):
            legado.verificar(self.root, self.meta)


if __name__ == "__main__":
    unittest.main()
