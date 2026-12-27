"""T035. Cálculos y citas de La Horda sobre entradas de ensayo ya seleccionadas."""
from base64 import b64decode, b64encode
from copy import deepcopy
import json
import os
import unittest

from kit.nucleo.paquetes import Artifact, approval, digest, encode, prepare
from pruebas.openresearch_case import documentary, FIELDS
from pruebas.paquete_case import approved_tariff, handoff_tariff, tariff
from servidor.integridad import trazabilidad
from servidor.integridad.trazabilidad import comprobar, review_tariff_citation


def muestra(preview):
    return json.loads(preview.manifest)["document"], dict(preview.files)


class TarifasTests(unittest.TestCase):
    def setUp(self):
        self.documento, self.archivos = muestra(approved_tariff())

    def evaluar(self):
        return comprobar(self.documento, self.archivos)

    def test_preserva_la_afirmacion_y_su_enlace(self):
        copia = deepcopy(self.documento)
        cifra, cita = self.evaluar()
        self.assertEqual(self.documento, copia)
        for registro, original in zip((cifra, cita), copia["claims"], strict=True):
            self.assertEqual({k: registro[k] for k in original}, original)
            self.assertEqual(registro["estado"], "respaldada")
            self.assertEqual(registro["version"], "4")
            self.assertTrue(registro["motivo"])
        self.assertEqual(cifra["obtenido"], "60")
        self.assertEqual(cita["obtenido"], "Se factura el turno completo.")

    def test_archivo_intacto_cifra_sin_respaldo(self):
        original = dict(self.archivos)
        self.documento["claims"][0]["value"] = "61"
        cifra, cita = self.evaluar()
        self.assertEqual((cifra["estado"], cifra["obtenido"]), ("discrepante", "60"))
        self.assertEqual(cita["estado"], "respaldada")
        self.assertEqual(self.archivos, original)
        self.documento["claims"][0]["value"] = "60.000000000000000000000000000001"
        self.assertEqual(self.evaluar()[0]["estado"], "discrepante")

    def test_recalcula_segun_la_fila_sin_usar_la_salida(self):
        self.archivos["TAB"] = self.archivos["TAB"].replace(b"240,4", b"240,2")
        self.documento["claims"][0]["value"] = "120.00"
        self.assertEqual(self.evaluar()[0]["obtenido"], "120")
        self.assertEqual(self.evaluar()[0]["estado"], "respaldada")

    def test_cociente_periodico_y_ceros_finales(self):
        original = self.archivos["TAB"]
        self.archivos["TAB"] = original.replace(b"240,4", b"10,3")
        for valor in ("3.33", "3.333333333333333333333333333333", "3.34"):
            with self.subTest(valor=valor):
                self.documento["claims"][0]["value"] = valor
                cifra, cita = self.evaluar()
                self.assertEqual((cifra["estado"], cifra["obtenido"]), ("discrepante", "10/3"))
                self.assertEqual(cita["estado"], "respaldada")
        self.documento["claims"][0]["value"] = "10/3"
        cifra, _ = self.evaluar()
        self.assertEqual((cifra["estado"], cifra["obtenido"]), ("no_evaluable", None))
        self.assertIn("cifra decimal", cifra["motivo"])
        self.archivos["TAB"] = original.replace(b"240,4", b"240.00,4.00")
        self.documento["claims"][0]["value"] = "60.000"
        cifra, _ = self.evaluar()
        self.assertEqual((cifra["estado"], cifra["obtenido"]), ("respaldada", "60"))

    def test_indice_equivale_al_barrido_con_entradas_ausentes_y_repetidas(self):
        cifra, cita = self.documento["claims"]
        entradas = self.documento["inputs"]
        tabla = next(f for f in entradas if f["artifact_id"] == "TAB")
        ausente = dict(cifra, artifact_id="otra")
        self.archivos["otra"] = self.archivos["TAB"]
        self.documento["claims"] = [
            dict(claim, claim_id=f"lote-{i}-{j}") for i in range(9)
            for j, claim in enumerate((cifra, ausente, cita, dict(cifra, value="61")))
        ]
        for repeticiones in range(3):
            with self.subTest(repeticiones=repeticiones):
                if repeticiones:
                    entradas.append(dict(tabla, version=str(4 + repeticiones)))
                copia = deepcopy(self.documento)
                indice = trazabilidad._indice_entradas(iter(entradas))
                esperado = []
                for claim in copia["claims"]:
                    clave = claim["artifact_id"]
                    entrada = trazabilidad._entrada(entradas, clave)
                    self.assertIs(indice.get(clave), entrada)
                    esperado.append(trazabilidad._evaluar(claim, entrada, self.archivos, clave))
                filas = self.evaluar()
                self.assertEqual(filas, esperado)
                self.assertEqual(self.documento, copia)
                self.assertIsNone(filas[1]["version"])
                self.assertIn("única entrada", filas[1]["motivo"])
                self.assertEqual(filas[2]["estado"], "respaldada")
                self.assertEqual(filas[3]["estado"], "no_evaluable" if repeticiones else "discrepante")

    def test_utf8_ilegible_conserva_version_y_no_altera_otras_citas(self):
        cifra, cita = self.documento["claims"]
        self.documento["claims"] = [cifra, cita, dict(cifra, claim_id="c3", value="61")]
        integra = self.evaluar()
        self.assertEqual(integra[2]["estado"], "discrepante")
        self.assertIn("difiere del obtenido", integra[2]["motivo"])
        self.archivos["TAB"] += b"\x80"
        filas = self.evaluar()
        self.assertEqual(filas[1], integra[1])
        for fila in filas[::2]:
            self.assertEqual((fila["estado"], fila["version"], fila["obtenido"]), ("no_evaluable", "4", None))
            self.assertIn("Formato de archivo", fila["motivo"])
        del self.archivos["E124"]
        sin_cita = self.evaluar()
        self.assertEqual(sin_cita[::2], filas[::2])
        self.assertEqual(sin_cita[1]["version"], "4")
        self.assertIn("Faltan bytes", sin_cita[1]["motivo"])

    def test_pasaje_literal_entre_terminadores_distintos(self):
        frase = self.documento["claims"][1]["value"]
        for literal, estado in ((frase, "respaldada"), (frase[:-1] + ";", "discrepante"),
                                (frase + " ", "discrepante")):
            texto = f"Cláusula 1. Inicio.\r\nCláusula 2. {literal}\u2028Cláusula 3. Fin.\r"
            self.archivos["E124"] = texto.encode()
            _, cita = self.evaluar()
            self.assertEqual((cita["estado"], cita["obtenido"], cita["value"]), (estado, literal, frase))
        self.archivos["E124"] += f"Cláusula 2. {frase}\n".encode()
        _, cita = self.evaluar()
        self.assertEqual((cita["estado"], cita["obtenido"]), ("no_evaluable", None))
        self.assertIn("única", cita["motivo"])

    def test_misma_metrica_ficticia_en_tres_rutas(self):
        entrada = dict(artifact_id="extracto", reference="mediciones ficticias", units="BPB",
                       version="2030-06-02", provenance="observed")
        self.documento["inputs"].append(entrada)
        self.documento["claims"] = [
            dict(claim_id=f"bpb-{i}", kind="number", artifact_id="extracto", locator=ruta,
                 value="2.5", unit="BPB", operation="lookup", rounding="none")
            for i, ruta in enumerate(FIELDS)
        ]
        datos = dict(source=entrada["reference"], consulted_at=entrada["version"], values=dict.fromkeys(FIELDS, "2.5"))
        self.archivos["extracto"] = encode(datos)
        self.assertEqual([r["estado"] for r in self.evaluar()], ["respaldada"] * 3)
        for ausente in FIELDS:
            valores = datos["values"].copy()
            del valores[ausente]
            self.archivos["extracto"] = encode(dict(datos, values=valores))
            for fila in self.evaluar():
                if fila["locator"] == ausente:
                    self.assertEqual((fila["estado"], fila["obtenido"]), ("no_evaluable", None))
                    self.assertIn("ruta citada", fila["motivo"])
                else:
                    self.assertEqual(fila["estado"], "respaldada")
        self.archivos["extracto"] = encode(dict(datos, consulted_at="2030-06-01"))
        for fila in self.evaluar():
            self.assertEqual((fila["estado"], fila["version"]), ("no_evaluable", entrada["version"]))
            self.assertIn("origen o la fecha", fila["motivo"])

    def test_falta_archivo_comprobado_o_entrada_univoca(self):
        del self.archivos["TAB"]
        self.assertEqual([r["estado"] for r in self.evaluar()], ["no_evaluable", "respaldada"])
        self.documento["inputs"].append(self.documento["inputs"][0].copy())
        self.assertEqual(self.evaluar()[1]["estado"], "no_evaluable")
        with self.assertRaises(ValueError):
            comprobar(self.documento, {"TAB": "tarifas.csv"})

    def test_tabla_no_interpretable(self):
        original = self.archivos["TAB"]
        for contenido in (original + b"B,240,4,EUR\n", original.replace(b"B,", b"C,"),
                          original.replace(b"horas", b"importe"), original.replace(b",4,", b",0,"),
                          original.replace(b",4,", b",-2,"), original.replace(b"240", b"=120*2"),
                          original.replace(b"240", b"1e999999999"), original.replace(b"EUR", b"USD"),
                          b"\xff", original + b'"campo', original + b"B,240\n"):
            with self.subTest(tabla=contenido):
                self.archivos["TAB"] = contenido
                self.assertEqual(self.evaluar()[0]["estado"], "no_evaluable")

    def test_operacion_redondeo_unidad_y_campos(self):
        claim = self.documento["claims"][0].copy()
        for cambio in (dict(locator="B/importe,A/horas"), dict(operation="240/4"),
                       dict(rounding="aproximado"), dict(artifact_id="E124")):
            with self.subTest(cambio=cambio):
                self.documento["claims"][0] = claim | cambio
                self.assertEqual(self.evaluar()[0]["estado"], "no_evaluable")
        self.documento["claims"][0] = claim | dict(unit="EUR")
        self.assertEqual(self.evaluar()[0]["estado"], "discrepante")
        self.documento["claims"][0] = claim
        self.documento["inputs"][1]["units"] = "USD, horas"
        self.assertEqual(self.evaluar()[0]["estado"], "no_evaluable")

    def test_cita_completa_en_la_clausula_correcta(self):
        original = self.archivos["E124"]
        otra = "Cláusula 12. Importe 240.4.\n".encode()
        self.archivos["E124"] = original + otra
        self.assertEqual(self.evaluar()[1]["estado"], "respaldada")
        self.archivos["E124"] = self.archivos["E124"].replace(
            "Cláusula 2.".encode(), "Cláusula 1.".encode(), 1)
        self.assertTrue(self.archivos["E124"].endswith(otra))
        self.assertEqual(self.evaluar()[1]["estado"], "no_evaluable")
        self.archivos["E124"] += "Cláusula 2. Se factura según uso.\n".encode()
        self.assertEqual(self.evaluar()[1]["estado"], "discrepante")
        self.archivos["E124"] = original * 2
        self.assertEqual(self.evaluar()[1]["estado"], "no_evaluable")
        self.archivos["E124"] = original
        self.documento["claims"][1]["value"] = "turno completo."
        self.assertEqual(self.evaluar()[1]["estado"], "discrepante")


    def test_misma_frase_en_dos_clausulas(self):
        frase = "Se factura el turno completo."
        claims = self.documento["claims"]
        claims.append(dict(claims[1], claim_id="c3", locator="cláusula 3"))
        self.archivos["E124"] += f"\nCláusula 3. {frase}\n".encode()
        _, cita, otra = self.evaluar()
        self.assertEqual((cita["estado"], cita["obtenido"]), ("respaldada", frase))
        self.assertEqual((otra["estado"], otra["obtenido"]), ("no_evaluable", None))
        self.assertIn("Solo se admite", otra["motivo"])
        self.archivos["E124"] = f"Cláusula 1. {frase}\n".encode()
        _, ausente, _ = self.evaluar()
        self.assertEqual(ausente["estado"], "no_evaluable")
        self.assertIn("Falta una cláusula 2", ausente["motivo"])
        self.archivos["E124"] += "Cláusula 2. Se factura según uso.\n".encode()
        _, distinta, _ = self.evaluar()
        self.assertEqual((distinta["estado"], distinta["obtenido"]), ("discrepante", "Se factura según uso."))


class CitaDeRelevoTests(unittest.TestCase):
    source = "41641903-e80f-42db-b0ca-c6a80124b035"

    def setUp(self):
        self.doc, self.files = tariff(table_id=self.source)

    def paquete(self, source=None):
        target = self.doc["target"]
        approved = frozenset(approval(target, item) for item in self.files)
        preview = prepare(self.doc, self.files, approved=approved)
        ref = preview.source_reference(source or self.source, confirmed_sha256=preview.sha256)
        return dict(raw=preview.release(confirmed_sha256=preview.sha256), reference=ref,
                    expected_target=target, confirmed_sha256=preview.sha256, as_of="2030-06-05T19:00:00Z")

    def test_solo_se_contrasta_la_tabla_citada(self):
        # La regla de la tabla no se aplica a otra entrada ni a cualquier identificador.
        packet = self.paquete()
        review = review_tariff_citation(**packet)
        claim, = review["claims"]
        self.assertEqual(claim["artifact_id"], self.source)
        self.assertEqual((claim["claim_id"], claim["estado"], claim["obtenido"]), ("c1", "respaldada", "60"))
        self.assertEqual(review["pending_claims"], [])
        files = {item.artifact_id: item.content for item in self.files}
        self.assertEqual(comprobar(self.doc, files)[0]["estado"], "no_evaluable")
        self.doc["claims"] = self.doc["claims"][1:]
        with self.assertRaisesRegex(ValueError, "Falta una afirmación"):
            review_tariff_citation(**self.paquete())

    def test_mismo_localizador_en_tablas_con_distinta_unidad(self):
        otra = "9f2c7a10-5b3e-4d68-8a41-0c7e5d92b6f3"
        self.doc["inputs"].append(dict(self.doc["inputs"][1], artifact_id=otra,
                                       reference="Oferta B en minutos", units="EUR, minutos"))
        self.doc["claims"].append(dict(self.doc["claims"][0], artifact_id=otra, claim_id="c3"))
        tabla, = (item for item in self.files if item.artifact_id == self.source)
        self.files.append(Artifact(otra, "input", "4", "minutos.csv", "observed", True,
                                   tabla.content.replace(b"240,4", b"320,4")))
        for invertido in (False, True):
            if invertido:
                self.doc["inputs"].reverse()
                self.files.reverse()
            with self.subTest(invertido=invertido):
                horas = review_tariff_citation(**self.paquete())
                minutos = review_tariff_citation(**self.paquete(otra))
                self.assertEqual(horas["receipt"], minutos["receipt"])
                self.assertEqual(horas["receipt"].pending, ())
                filas = {row.artifact_id: row.integrity for row in horas["receipt"].rows}
                self.assertEqual((filas[self.source], filas[otra]), ("match", "match"))
                for cita, fuente, unidad, clave, estado, valor, pendientes in (
                        (horas, self.source, "EUR, horas", "c1", "respaldada", "60", []),
                        (minutos, otra, "EUR, minutos", "c3", "no_evaluable", None, ["c3"])):
                    fila, = cita["claims"]
                    self.assertEqual((cita["input_units"], cita["pending_claims"]), (unidad, pendientes))
                    self.assertEqual((fila["artifact_id"], fila["claim_id"], fila["estado"], fila["obtenido"]),
                                     (fuente, clave, estado, valor))
                self.assertIn("Unidad de entrada", minutos["claims"][0]["motivo"])

    def test_una_cita_exige_una_entrada_univoca(self):
        entry = self.doc["inputs"][1]
        self.doc["inputs"].append(dict(entry, units="EUR, minutos"))
        packet = self.paquete()
        with self.assertRaises(PermissionError):
            review_tariff_citation(**packet)

    def test_entrada_de_otra_version_aun_con_manifiesto_confirmado(self):
        packet = self.paquete()
        envelope = json.loads(packet["raw"])
        manifest = envelope["manifest"]
        entry, = (row for row in manifest["document"]["inputs"] if row["artifact_id"] == self.source)
        self.assertEqual(entry["version"], packet["reference"]["version"])
        entry["version"] = "3"
        # La cita y el inventario siguen indicando v4. Confirmar el sobre alterado
        # para comprobar que es la recepción la que impide evaluar la mezcla.
        sha = digest(encode(manifest))
        envelope["manifest_sha256"] = sha
        packet["reference"]["manifest_sha256"] = sha
        packet.update(raw=encode(envelope), confirmed_sha256=sha)
        with self.assertRaisesRegex(ValueError, "inventario"):
            review_tariff_citation(**packet)

    def test_cita_incompatible_o_sin_confirmacion(self):
        packet = self.paquete()
        ref = packet["reference"]
        for field, value in (("project_id", "02"), ("question_id", "P31"), ("event_id", "otro"),
                             ("version", "5"), ("source_id", "otra"), ("sha256", "0" * 64),
                             ("manifest_sha256", "1" * 64)):
            with self.subTest(campo=field), self.assertRaises(PermissionError):
                review_tariff_citation(**(packet | {"reference": ref | {field: value}}))
        with self.assertRaises(PermissionError):
            review_tariff_citation(**(packet | {"confirmed_sha256": None}))

    def test_misma_tabla_y_evento_en_dos_proyectos(self):
        first = self.paquete()
        self.doc, self.files = tariff("02", "E30", table_id=self.source)
        second = self.paquete()
        self.assertEqual(second["expected_target"], dict(first["expected_target"], project_id="02"))
        self.assertEqual(first["reference"]["sha256"], second["reference"]["sha256"])
        self.assertNotEqual(first["confirmed_sha256"], second["confirmed_sha256"])
        for own, other in ((first, second), (second, first)):
            with self.subTest(proyecto=own["expected_target"]["project_id"]):
                claim, = review_tariff_citation(**own)["claims"]
                self.assertEqual((claim["estado"], claim["obtenido"]), ("respaldada", "60"))
                with self.assertRaisesRegex(PermissionError, "manifiesto confirmado"):
                    review_tariff_citation(**dict(own, reference=other["reference"]))
                # La cita, el sobre y la confirmación concuerdan. Solo cambia el destino externo.
                with self.assertRaisesRegex(PermissionError, "destino esperado"):
                    review_tariff_citation(**dict(own, expected_target=other["expected_target"]))

    def test_misma_tabla_no_intercambia_aportes_ni_antecesores(self):
        target, first = handoff_tariff("01", "E30", self.source)
        _, other = handoff_tariff("01", "E30", self.source, contribution_id="otra")
        _, foreign = handoff_tariff("02", "E30", self.source)
        # El anfitrión reconstruye el destino a partir de a1, sin copiarlo del sobre recibido.
        expected = dict(target, version=2, previous_sha256=first.sha256)

        def packet(preview):
            sha = preview.sha256
            return dict(raw=preview.release(confirmed_sha256=sha), expected_target=expected,
                        reference=preview.source_reference(self.source, confirmed_sha256=sha),
                        confirmed_sha256=sha, as_of="2030-06-05T19:00:00Z")

        _, second = handoff_tariff("01", "E30", self.source, previous=first.sha256)
        valid = packet(second)
        review = review_tariff_citation(**valid)
        self.assertEqual(review["receipt"].pending, ())
        self.assertEqual(review["pending_claims"], ["c1"])
        claim, = review["claims"]
        self.assertEqual((claim["value"], claim["obtenido"], claim["estado"]), ("61", "60", "discrepante"))
        for origin in (first, other, foreign):
            ref = origin.source_reference(self.source, confirmed_sha256=origin.sha256)
            with self.subTest(cita=origin.sha256), self.assertRaises(PermissionError):
                review_tariff_citation(**dict(valid, reference=ref))
        for change in (dict(previous=other.sha256), dict(previous=foreign.sha256),
                       dict(previous=first.sha256, contribution_id="otra")):
            with self.subTest(cambio=change):
                _, crossed = handoff_tariff("01", "E30", self.source, **change)
                self.assertEqual(crossed.files, second.files)
                with self.assertRaisesRegex(PermissionError, "destino esperado"):
                    review_tariff_citation(**packet(crossed))

    def test_pendientes_por_cifra_con_la_misma_tabla_integra(self):
        original = self.doc["claims"][0]
        self.doc["claims"].extend([
            dict(original, claim_id="c3", value="61"),
            dict(original, claim_id="c4", locator="B/importe,B/turnos"),
            dict(original, claim_id="c5", unit="EUR"),
            dict(original, claim_id="c6", operation="sum"),
        ])
        review = review_tariff_citation(**self.paquete())
        self.assertEqual(review["receipt"].pending, ())
        self.assertEqual(review["pending_claims"], ["c3", "c4", "c5", "c6"])
        self.assertEqual([(row["estado"], row["obtenido"]) for row in review["claims"]],
                         [("respaldada", "60"), ("discrepante", "60"), ("no_evaluable", None),
                          ("discrepante", None), ("no_evaluable", None)])

    def test_divisor_cambiado_con_tabla_integra_o_alterada(self):
        self.doc["claims"][0]["value"] = "120"
        packet = self.paquete()
        review = review_tariff_citation(**packet)
        self.assertEqual(review["receipt"].pending, ())
        claim, = review["claims"]
        self.assertEqual((claim["estado"], claim["obtenido"]), ("discrepante", "60"))
        self.assertEqual(review["pending_claims"], ["c1"])
        envelope = json.loads(packet["raw"])
        original = b64decode(envelope["files"][self.source], validate=True)
        self.assertEqual(original.count(b"B,240,4,"), 1)
        changed = original.replace(b"B,240,4,", b"B,240,2,")
        envelope["files"][self.source] = b64encode(changed).decode("ascii")
        altered = review_tariff_citation(**dict(packet, raw=encode(envelope)))
        self.assertEqual(altered["receipt"].manifest, review["receipt"].manifest)
        pending, = altered["receipt"].pending
        self.assertEqual((pending.artifact_id, pending.action), (self.source, "clarify_mismatch"))
        claim, = altered["claims"]
        self.assertEqual((claim["estado"], claim["obtenido"]), ("no_evaluable", None))
        self.assertEqual(altered["pending_claims"], ["c1"])

    def test_no_se_sustituye_la_tabla_por_el_resultado(self):
        packet = self.paquete()
        envelope = json.loads(packet["raw"])
        del envelope["files"][self.source]
        review = review_tariff_citation(**(packet | {"raw": encode(envelope)}))
        pending, = review["receipt"].pending
        self.assertEqual((pending.artifact_id, pending.action), (self.source, "recover_file"))
        self.assertEqual(review["pending_claims"], ["c1"])
        claim, = review["claims"]
        self.assertEqual((claim["estado"], claim["obtenido"]), ("no_evaluable", None))


@unittest.skipIf(os.environ.get("LA_HORDA_SOLO_FICTICIOS") == "1", "Transcripción documental de T009")
class ExtractoTests(unittest.TestCase):
    def setUp(self):
        self.documento, self.archivos = muestra(documentary())

    def evaluar(self):
        return comprobar(self.documento, self.archivos)

    def test_solo_transcripcion_bpb(self):
        filas = self.evaluar()
        self.assertEqual([r["locator"] for r in filas], list(FIELDS))
        self.assertEqual([r["obtenido"] for r in filas], ["1.119301", "1.165758", "0.7389"])
        for r in filas:
            self.assertEqual((r["estado"], r["unit"]), ("respaldada", "BPB"))
            self.assertIn("transcrito", r["motivo"])

    def test_contraste_por_ruta(self):
        self.documento["claims"][0]["value"] = "1.165758"
        self.documento["claims"][1]["unit"] = "porcentaje"
        self.documento["claims"][2]["locator"] = "/final/desconocida"
        self.assertEqual([r["estado"] for r in self.evaluar()],
                         ["discrepante", "discrepante", "no_evaluable"])

    def test_exige_fecha_origen_y_valores_del_extracto(self):
        original = json.loads(self.archivos["extracto"])
        for cambio in (dict(source="otra"), dict(consulted_at="2025-01-01"), dict(values=[])):
            self.archivos["extracto"] = encode(original | cambio)
            self.assertTrue(all(r["estado"] == "no_evaluable" for r in self.evaluar()))
        valores = original["values"]
        del valores[FIELDS[0]]
        valores[FIELDS[1]] = True
        self.archivos["extracto"] = encode(original)
        self.assertEqual([r["estado"] for r in self.evaluar()],
                         ["no_evaluable", "no_evaluable", "respaldada"])
        self.archivos["extracto"] = b'{"values":{},' + self.archivos["extracto"][1:]
        self.assertTrue(all(r["estado"] == "no_evaluable" for r in self.evaluar()))
