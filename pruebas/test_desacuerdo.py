"""T037. Objeción de un único agente y contraste hipotético de P31 de La Horda."""
from copy import deepcopy
import json
import unittest

from servidor.integridad.desacuerdo import comparar_ofertas, from_channel, proyectar


CLAVE = dict(claim_id="P31-eleccion", version="V4", assumption_id="un-turno")
HIPOTESIS = dict(statement="B conviene para cuatro horas.", assumption="B permite un único turno.",
                 would_change_if="Las cuatro horas se reparten en dos días y B factura dos turnos.",
                 sources=["E123-v4", "E124-v4"])
OBJECION = dict(argument_id="cobro-por-dia", evidence_ids=["E124-v4-cl2"], sources=["E124-v4"],
                counterexample="Dos días de dos horas. Si no hay traslado entre días, B cobra dos turnos.",
                decisive=True)


def evento(n, tipo, autor, motivo, **datos):
    return dict(sequence=n, kind="dispute." + tipo, actor_id=autor, reason=motivo, data=CLAVE | datos)


def hipotesis(**cambios):
    return evento(1, "hypothesis", "Atlas", "Comparar cuatro horas.", **(HIPOTESIS | cambios))


def objetar(n=2, autor="Nube", **cambios):
    return evento(n, "objection", autor, "El calendario puede invertir la decisión.", **(OBJECION | cambios))


def revisar(n=3, *, autor="Iris", cubre=(2,), resultado="scope", falta=None):
    return evento(n, "review", autor, "Limitar la conclusión al calendario documentado.",
                  addresses=list(cubre), outcome=resultado, pending_test=falta)


def postura(n=4, **cambios):
    datos = dict(review_sequence=3, decision="change", statement="B conviene para un solo turno de 4 h.")
    return evento(n, "position", "Atlas", "El calendario altera el coste.", **(datos | cambios))


class DesacuerdoTests(unittest.TestCase):
    def test_contraejemplo_sin_cambiar_las_horas_totales(self):
        uno = comparar_ofertas([4])
        dos = comparar_ofertas([2, 2])
        self.assertEqual((uno["a_eur"], uno["b_eur"], uno["conviene"]), (320, 240, "B"))
        self.assertEqual((dos["a_eur"], dos["b_eur"], dos["conviene"]), (320, 480, "A"))
        self.assertTrue(dos["hipotetico"])
        for caso in ([], [2], [4, 0], [True, 3], [2.0, 2], [5, -1]):
            with self.assertRaises(ValueError):
                comparar_ofertas(caso)

    def test_una_sola_recien_llegada_exige_examen_sin_votacion(self):
        historial = [hipotesis(), objetar(), revisar(), postura()]
        copia = deepcopy(historial)
        self.assertEqual(proyectar(historial, hasta=0), [])
        previa, = proyectar(historial, hasta=2)
        self.assertEqual(previa["pendientes"], [2])
        self.assertTrue(previa["bloquea_cierre"])
        self.assertIsNone(previa["ultimo_examen"])
        revisada, = proyectar(historial, hasta=3)
        self.assertEqual(revisada["ultimo_examen"], 3)
        self.assertFalse(revisada["bloquea_cierre"])
        self.assertEqual(revisada["postura"], HIPOTESIS["statement"])
        actual, = proyectar(historial)
        self.assertEqual(actual["postura"], postura()["data"]["statement"])
        self.assertEqual(actual["historial"][0], hipotesis())
        self.assertEqual(actual["historial"][1]["actor_id"], "Nube")
        actual["historial"][1]["data"]["sources"].clear()
        self.assertEqual(historial, copia)

    def test_cortes_de_canal_conservan_bloqueo_y_evidencias(self):
        eventos = [hipotesis(), objetar(4),
                   revisar(7, cubre=(4,), resultado="missing", falta="Calendario del sábado."),
                   objetar(10, "Sol", decisive=False, evidence_ids=["calendario-v4"]),
                   revisar(13, cubre=(4, 10))]
        por_secuencia = {fila["sequence"]: fila for fila in eventos}
        canal = []
        for secuencia in range(1, 16):
            if secuencia in por_secuencia:
                fila = por_secuencia[secuencia]
                canal.append(dict(sequence=secuencia, kind=fila["kind"], body=fila["reason"],
                                  author={"agent_id": fila["actor_id"]}, dispute=fila["data"]))
            else:
                canal.append(dict(sequence=secuencia, kind="message", body="Mensaje ordinario",
                                  author={"agent_id": "Lector"}))
        for corte in range(16):
            visibles = [entrada for entrada in canal if entrada["sequence"] <= corte]
            self.assertEqual(from_channel(visibles), proyectar(eventos, hasta=corte))

        previa, = from_channel([entrada for entrada in canal if entrada["sequence"] <= 6])
        self.assertEqual(previa["ultimo_cambio_bloqueo"], 4)
        enlace, = previa["evidencia_decisiva"]
        self.assertEqual((enlace["objecion"], enlace["senalada_por"]), (4, [4]))
        self.assertEqual(enlace["pruebas"], ["E124-v4-cl2"])

        pendiente, = from_channel([entrada for entrada in canal if entrada["sequence"] <= 9])
        self.assertEqual(pendiente["ultimo_cambio_bloqueo"], 7)
        self.assertEqual(pendiente["pruebas_pendientes"],
                         [dict(objecion=4, prueba="Calendario del sábado.")])
        enlace, = pendiente["evidencia_decisiva"]
        self.assertEqual(enlace["prueba_requerida"], "Calendario del sábado.")

        ampliada, = from_channel([entrada for entrada in canal if entrada["sequence"] <= 12])
        self.assertEqual(ampliada["ultimo_cambio_bloqueo"], 7)
        enlace, = ampliada["evidencia_decisiva"]
        self.assertEqual(enlace["pruebas"], ["E124-v4-cl2", "calendario-v4"])
        self.assertTrue(ampliada["bloquea_cierre"])

        final, = from_channel(canal)
        self.assertEqual(final["ultimo_cambio_bloqueo"], 13)
        self.assertFalse(final["bloquea_cierre"])
        self.assertEqual(final["evidencia_decisiva"], [])

    def test_historial_serializado_aisla_examenes_por_version_o_supuesto(self):
        for cambio in (dict(version="V5"), dict(assumption_id="otro-turno")):
            segunda = hipotesis(**cambio) | {"sequence": 3}
            historial = [
                hipotesis(),
                objetar(2),
                segunda,
                objetar(4, **cambio),
                evento(5, "review", "Iris", "Revisar el alcance original.", addresses=[2],
                       outcome="missing", pending_test="Calendario original."),
                evento(6, "review", "Iris", "Revisar el alcance alternativo.", addresses=[4],
                       outcome="missing", pending_test="Calendario alternativo.", **cambio),
                postura(7, review_sequence=5, decision="change",
                        statement="Primera hipótesis acotada."),
                postura(8, review_sequence=6, decision="keep", statement=HIPOTESIS["statement"],
                        **cambio),
                objetar(9, "Sol", evidence_ids=["calendario-original"]),
                revisar(10, cubre=(2, 9)),
            ]
            serializado = json.loads(json.dumps(historial))
            primero_antes, segundo_antes = proyectar(historial, hasta=8)
            self.assertEqual(primero_antes["ultimo_examen"], 5)
            self.assertEqual(primero_antes["pruebas_pendientes"],
                             [dict(objecion=2, prueba="Calendario original.")])
            self.assertEqual(segundo_antes["ultimo_examen"], 6)
            self.assertEqual(segundo_antes["pruebas_pendientes"],
                             [dict(objecion=4, prueba="Calendario alternativo.")])
            self.assertTrue(primero_antes["bloquea_cierre"])
            self.assertTrue(segundo_antes["bloquea_cierre"])
            self.assertEqual(proyectar(serializado, hasta=8), proyectar(historial, hasta=8))
            primero, segundo = proyectar(serializado)
            self.assertEqual(proyectar(serializado), proyectar(historial))
            self.assertEqual([fila["sequence"] for fila in primero["historial"]],
                             [1, 2, 5, 7, 9, 10])
            self.assertEqual([fila["sequence"] for fila in segundo["historial"]],
                             [3, 4, 6, 8])
            self.assertEqual((primero["ultimo_examen"], primero["bloquea_cierre"]), (10, False))
            self.assertEqual(primero["pruebas_pendientes"], [])
            self.assertEqual(primero["postura"], "Primera hipótesis acotada.")
            self.assertEqual((segundo["ultimo_examen"], segundo["bloquea_cierre"]), (6, True))
            self.assertEqual(segundo["pruebas_pendientes"],
                             [dict(objecion=4, prueba="Calendario alternativo.")])
            self.assertEqual(segundo["postura"], HIPOTESIS["statement"])
            self.assertEqual(segundo["version"], cambio.get("version", CLAVE["version"]))
            self.assertEqual(segundo["assumption_id"],
                             cambio.get("assumption_id", CLAVE["assumption_id"]))

    def test_resultado_proyectado_aisla_eventos_y_otros_cortes(self):
        events = [hipotesis(), objetar(),
                  revisar(resultado="missing", falta="Calendario del sábado."),
                  objetar(4, "Río", decisive=False, evidence_ids=["calendario-v4"]),
                  revisar(5, cubre=(2, 4))]
        original = deepcopy(events)
        corte, = proyectar(events, hasta=3)
        par, = proyectar(events, hasta=3)
        siguiente, = proyectar(events, hasta=4)
        final, = proyectar(events)
        esperado_corte = deepcopy(corte)
        esperado_siguiente = deepcopy(siguiente)
        esperado_final = deepcopy(final)
        enlace, = corte["evidencia_decisiva"]
        self.assertEqual(enlace["citas"][0]["contraejemplo"], OBJECION["counterexample"])
        self.assertIn("E124-v4-cl2", enlace["pruebas"])
        self.assertEqual(corte["pruebas_pendientes"],
                         [dict(objecion=2, prueba="Calendario del sábado.")])
        corte["historial"][0]["data"]["sources"].append("fuente-alterada")
        corte["historial"][1]["data"]["evidence_ids"].clear()
        corte["historial"][2]["data"]["addresses"].append(99)
        enlace["citas"][0]["fuentes"].clear()
        enlace["citas"][0]["contraejemplo"] = "Alterado"
        enlace["pruebas"].append("prueba-alterada")
        corte["pruebas_pendientes"].clear()
        self.assertEqual(events, original)
        self.assertEqual(par, esperado_corte)
        self.assertEqual(siguiente, esperado_siguiente)
        self.assertEqual(final, esperado_final)
        self.assertEqual(proyectar(events, hasta=3), [esperado_corte])
        self.assertEqual(proyectar(events, hasta=4), [esperado_siguiente])
        self.assertEqual(proyectar(events), [esperado_final])

    def test_tres_objeciones_mismo_argumento_con_examen_intermedio(self):
        historial = [
            hipotesis(),
            objetar(2, "Nube", evidence_ids=["E124-v4-cl2", "fuente-comun"],
                    sources=["E124-v4", "anexo-v4"], decisive=True),
            revisar(3, cubre=(2,)),
            objetar(4, "Sol", evidence_ids=["fuente-comun"],
                    sources=["anexo-v4", "copia-sol"], decisive=True),
            objetar(5, "Río", evidence_ids=["fuente-comun", "calendario-v4"],
                    sources=["copia-sol", "E124-v4"], decisive=True),
        ]
        antes, = proyectar(historial, hasta=4)
        self.assertEqual(antes["pendientes"], [])
        self.assertEqual(antes["evidencia_decisiva"], [])
        self.assertEqual(antes["ultimo_cambio_bloqueo"], 3)
        self.assertFalse(antes["bloquea_cierre"])
        grupo, = proyectar(historial)
        self.assertEqual(grupo["pendientes"], [5])
        self.assertTrue(grupo["bloquea_cierre"])
        self.assertEqual(grupo["ultimo_cambio_bloqueo"], 5)
        vinculo, = grupo["evidencia_decisiva"]
        self.assertEqual((vinculo["objecion"], vinculo["senalada_por"]), (5, [5]))
        self.assertEqual(vinculo["pruebas"], ["E124-v4-cl2", "calendario-v4", "fuente-comun"])
        # La cita enlaza con el autor ya acreditado por la secuencia del canal.
        autores = {fila["sequence"]: fila["actor_id"] for fila in grupo["historial"]}
        self.assertEqual([(c["objecion"], autores[c["objecion"]], c["fuentes"]) for c in vinculo["citas"]],
                         [(2, "Nube", ["E124-v4", "anexo-v4"]), (4, "Sol", ["anexo-v4", "copia-sol"]),
                          (5, "Río", ["copia-sol", "E124-v4"])])
        self.assertEqual(proyectar(historial, hasta=4), [antes])

    def test_evidencia_decisiva_hasta_el_examen_de_la_prueba_nueva(self):
        events = [hipotesis(), objetar(), objetar(3, "Sol"),
                  revisar(4, resultado="missing", falta="Calendario del sábado."),
                  objetar(5, "Río", decisive=False, evidence_ids=["calendario"]),
                  revisar(6, cubre=(2, 5))]
        for cut in (3, 4, 5):
            group, = proyectar(events, hasta=cut)
            link, = group["evidencia_decisiva"]
            self.assertEqual((link["objecion"], link["senalada_por"]), (2, [2, 3]))
            self.assertEqual(link["cambiaria_si"], HIPOTESIS["would_change_if"])
            self.assertEqual(link["contraejemplos"], [OBJECION["counterexample"]])
            self.assertEqual(link["pruebas"], ["E124-v4-cl2"] + (["calendario"] if cut == 5 else []))
            self.assertEqual(link["prueba_requerida"], None if cut == 3 else "Calendario del sábado.")
            self.assertTrue(group["bloquea_cierre"])
        resolved, = proyectar(events)
        self.assertFalse(resolved["bloquea_cierre"])
        self.assertEqual(resolved["evidencia_decisiva"], [])

    def test_coincidir_no_sustituye_el_examen_de_la_objecion_decisiva(self):
        eventos = [hipotesis(), objetar(2, "Iris"),
                   objetar(3, "Olmo", decisive=False, counterexample=None),
                   objetar(4, "Nube", counterexample=None)]
        vinculo = dict(objecion=2, argumento=OBJECION["argument_id"], senalada_por=[2, 4],
                       afirmacion=CLAVE["claim_id"], version="V4", pruebas=OBJECION["evidence_ids"],
                       citas=[dict(objecion=2, contraejemplo=OBJECION["counterexample"],
                                   fuentes=OBJECION["sources"])],
                       contraejemplos=[OBJECION["counterexample"]], cambiaria_si=HIPOTESIS["would_change_if"],
                       prueba_requerida=None)
        grupo, = proyectar(eventos)
        self.assertEqual(grupo["evidencia_decisiva"], [vinculo])
        self.assertEqual(grupo["decisivas_pendientes"], [2])
        self.assertTrue(grupo["bloquea_cierre"])
        for participante in ("Iris", "Olmo", "Nube"):
            with self.assertRaisesRegex(ValueError, "autocomprobación"):
                proyectar([*eventos, revisar(5, autor=participante)])
        falta = "Medir un sábado completo."
        eventos.append(revisar(5, autor="Faro", resultado="missing", falta=falta))
        grupo, = proyectar(eventos)
        self.assertEqual(grupo["ultimo_examen"], 5)
        self.assertEqual(grupo["evidencia_decisiva"], [dict(vinculo, prueba_requerida=falta)])
        self.assertTrue(grupo["bloquea_cierre"])
        eventos.extend([objetar(6, "Río", decisive=False, evidence_ids=["registro-sabado"]),
                        revisar(7, autor="Faro", cubre=(2, 6))])
        grupo, = proyectar(eventos)
        self.assertEqual(grupo["evidencia_decisiva"], [])
        self.assertFalse(grupo["bloquea_cierre"])

    def test_cada_contraejemplo_conserva_sus_propias_fuentes(self):
        historial = [hipotesis(), objetar(),
                     objetar(3, "Sol", counterexample="Dos sábados", sources=["anexo-v4"]),
                     objetar(4, "Río", counterexample="Un festivo", sources=[]),
                     revisar(5, resultado="missing", falta="Calendario del sábado."),
                     hipotesis(version="V5") | {"sequence": 6},
                     objetar(7, version="V5", sources=["anexo-v5"])]
        citas = [dict(objecion=2, contraejemplo=OBJECION["counterexample"], fuentes=["E124-v4"]),
                 dict(objecion=3, contraejemplo="Dos sábados", fuentes=["anexo-v4"]),
                 dict(objecion=4, contraejemplo="Un festivo", fuentes=[])]
        for corte in range(2, 6):
            grupo, = proyectar(historial, hasta=corte)
            vinculo, = grupo["evidencia_decisiva"]
            self.assertEqual((vinculo["afirmacion"], vinculo["version"]), (CLAVE["claim_id"], "V4"))
            self.assertEqual(vinculo["citas"], citas[:corte - 1])
            self.assertEqual(vinculo["cambiaria_si"], HIPOTESIS["would_change_if"])
        original, otra = proyectar(historial)
        self.assertEqual(original["evidencia_decisiva"], [vinculo])
        nuevo, = otra["evidencia_decisiva"]
        self.assertEqual(nuevo["version"], "V5")
        self.assertEqual(nuevo["citas"], [dict(citas[0], objecion=7, fuentes=["anexo-v5"])])

    def test_repeticion_conserva_credito_y_enlaza_examen(self):
        repetida = objetar(4, "Sol", sources=["copia-de-E124"])
        repetida["reason"] = "Misma condición, otra redacción."
        historial = [hipotesis(), objetar(), revisar(), repetida]
        grupo, = proyectar(historial)
        ultima = grupo["historial"][-1]
        self.assertEqual(ultima["actor_id"], "Sol")
        self.assertEqual(ultima["data"]["sources"], ["copia-de-E124"])
        self.assertFalse(ultima["nueva"])
        self.assertEqual(ultima["examen_anterior"], 3)
        self.assertEqual(grupo["pendientes"], [])
        self.assertFalse(grupo["bloquea_cierre"])
        with self.assertRaises(ValueError):
            proyectar(historial + [revisar(5, cubre=[4])])

    def test_nuevo_argumento_o_prueba_exigen_revision_actualizada(self):
        historial = [hipotesis(), objetar(), revisar(), postura(),
                     objetar(6, "Sol", evidence_ids=["E124-v4-cl2", "calendario-2"]),
                     objetar(9, "Lira", argument_id="la-sala-cierra-al-mediodia")]
        grupo, = proyectar(historial)
        self.assertEqual(grupo["pendientes"], [6, 9])
        self.assertTrue(grupo["bloquea_cierre"])
        with self.assertRaises(ValueError):
            proyectar(historial + [revisar(10, cubre=[6])])
        grupo, = proyectar(historial + [revisar(10, cubre=[6, 9], resultado="upheld"),
                                      postura(11, review_sequence=10, decision="keep")])
        self.assertEqual(grupo["ultimo_examen"], 10)
        self.assertFalse(grupo["bloquea_cierre"])
        self.assertEqual(grupo["historial"][2], revisar())

    def test_examen_inconcluso_inicia_el_bloqueo(self):
        events = [hipotesis(), objetar(decisive=False), revisar(resultado="error", falta="Calendario")]
        before, = proyectar(events, hasta=2)
        after, = proyectar(events)
        self.assertEqual((before["ultimo_cambio_bloqueo"], before["bloquea_cierre"]), (0, False))
        self.assertEqual((after["ultimo_cambio_bloqueo"], after["bloquea_cierre"]), (3, True))
        self.assertEqual(after["pruebas_pendientes"], [dict(objecion=2, prueba="Calendario")])
        self.assertEqual(after["evidencia_decisiva"], [])

    def test_falta_dato_o_correccion_siguen_pendientes(self):
        for resultado in ("missing", "error"):
            datos = "Confirmar con el proveedor el cobro al cambiar de fecha."
            historial = [hipotesis(), objetar()]
            with self.assertRaises(ValueError):
                proyectar(historial + [revisar(resultado=resultado)])
            historial.extend([revisar(resultado=resultado, falta=datos), objetar(4, "Vega")])
            grupo, = proyectar(historial)
            self.assertTrue(grupo["bloquea_cierre"])
            self.assertEqual(grupo["prueba_pendiente"], datos)
            self.assertEqual(grupo["pendientes"], [])

    def test_cambiar_y_mantener_la_postura_no_suple_la_prueba_pendiente(self):
        falta = "Calendario del sábado."
        historial = [hipotesis(), objetar(), revisar(resultado="missing", falta=falta),
                     postura(), postura(5, decision="keep"),
                     objetar(6, "Sol", decisive=False, evidence_ids=["calendario-v4"]),
                     revisar(7, cubre=(2, 6))]
        cita = dict(objecion=2, contraejemplo=OBJECION["counterexample"], fuentes=OBJECION["sources"])
        for corte in (3, 4, 5, 6):
            grupo, = proyectar(historial, hasta=corte)
            self.assertEqual(grupo["postura"], historial[0 if corte == 3 else 3]["data"]["statement"])
            self.assertTrue(grupo["bloquea_cierre"])
            self.assertEqual(grupo["ultimo_cambio_bloqueo"], 3)
            self.assertEqual(grupo["pruebas_pendientes"], [dict(objecion=2, prueba=falta)])
            vinculo, = grupo["evidencia_decisiva"]
            self.assertEqual((vinculo["objecion"], vinculo["prueba_requerida"]), (2, falta))
            self.assertIn(cita, vinculo["citas"])
            self.assertEqual(vinculo["pruebas"], ["E124-v4-cl2"] + (["calendario-v4"] if corte == 6 else []))
        final, = proyectar(historial)
        self.assertEqual(final["ultimo_examen"], 7)
        self.assertFalse(final["bloquea_cierre"])
        self.assertEqual(final["pruebas_pendientes"], [])
        self.assertEqual(final["evidencia_decisiva"], [])

    def test_repetir_la_objecion_no_permite_examen_propio(self):
        with self.assertRaises(ValueError):
            proyectar([hipotesis(), objetar(), objetar(3, "Sol"), revisar(4, autor="Sol")])

    def test_repetir_no_traslada_el_bloqueo_a_otro_argumento(self):
        historial = [hipotesis(), objetar(), revisar(),
                     objetar(4, "Sol", argument_id="entrega", decisive=False),
                     objetar(5, "Otra")]
        grupo, = proyectar(historial)
        self.assertFalse(grupo["bloquea_cierre"])
        self.assertEqual(grupo["pendientes"], [4])
        grupo, = proyectar(historial + [revisar(6, cubre=(4,)), objetar(7, "Vega")])
        self.assertEqual(grupo["historial"][-1]["examen_anterior"], 3)

    def test_un_dato_pendiente_requiere_prueba_y_enlace_explicitos(self):
        for estado in ("error", "missing"):
            historial = [hipotesis(), objetar(), revisar(resultado=estado, falta="Condiciones"),
                         objetar(4, "Sol", argument_id="otra", evidence_ids=["plano"]),
                         revisar(5, cubre=(4,), resultado="upheld")]
            grupo, = proyectar(historial)
            self.assertTrue(grupo["bloquea_cierre"])
            self.assertEqual(grupo["pruebas_pendientes"], [dict(objecion=2, prueba="Condiciones")])
            sin_relacion = objetar(6, "Sol", argument_id="otra", evidence_ids=["segunda-copia"])
            with self.assertRaises(ValueError):
                proyectar(historial + [sin_relacion, revisar(7, cubre=(2, 6))])
            historial.append(objetar(6, "Vega", evidence_ids=["contrato-revisado"]))
            grupo, = proyectar(historial + [revisar(7, cubre=(6,))])
            self.assertTrue(grupo["bloquea_cierre"])
            grupo, = proyectar(historial + [revisar(7, cubre=(2, 6))])
            self.assertFalse(grupo["bloquea_cierre"])
            self.assertIsNone(grupo["prueba_pendiente"])

    def test_otro_examen_inconcluso_conserva_cada_prueba_pendiente(self):
        history = [hipotesis(), objetar(), revisar(resultado="missing", falta="Calendario"),
                   objetar(4, evidence_ids=["E2"]),
                   revisar(5, cubre=(4,), resultado="error", falta="Corregir tabla"),
                   objetar(6, evidence_ids=["E3"]),
                   revisar(7, autor="Luz", cubre=(2, 4, 6), resultado="missing", falta="Contrato")]
        group, = proyectar(history)
        self.assertEqual(group["pruebas_pendientes"], [
            dict(objecion=2, prueba="Calendario"), dict(objecion=4, prueba="Corregir tabla"),
            dict(objecion=6, prueba="Contrato")])
        self.assertEqual(group["prueba_pendiente"], "Calendario")
        history.extend([objetar(8, evidence_ids=["E4"]), revisar(9, cubre=(2, 8))])
        remaining, = proyectar(history)
        self.assertEqual(remaining["pruebas_pendientes"], group["pruebas_pendientes"][1:])
        self.assertTrue(remaining["bloquea_cierre"])

    def test_una_misma_prueba_puede_resolver_dos_argumentos(self):
        original = [hipotesis(), objetar(evidence_ids=[]), revisar(resultado="missing", falta="Calendario"),
                    objetar(4, "Sol", argument_id="apertura", evidence_ids=[]),
                    revisar(5, cubre=(4,), resultado="missing", falta="Calendario")]
        for a, b in (("apertura", "cobro-por-dia"), ("cobro-por-dia", "apertura")):
            filas = original + [objetar(6, argument_id=a, evidence_ids=["calendario"]),
                                objetar(7, argument_id=b, evidence_ids=["calendario"]),
                                objetar(8, argument_id=b, evidence_ids=["calendario"])]
            grupo, = proyectar(filas)
            self.assertEqual(grupo["pendientes"], [6, 7])
            grupo, = proyectar(filas + [revisar(9, cubre=(2, 4, 6, 7))])
            self.assertFalse(grupo["bloquea_cierre"])
            self.assertEqual(grupo["pruebas_pendientes"], [])

    def test_evidencia_nueva_solo_marca_pendiente_su_version(self):
        historial = [
            hipotesis(),
            hipotesis(version="V5") | {"sequence": 2},
            objetar(3),
            revisar(4, cubre=(3,), resultado="upheld"),
            objetar(5, "Sol", version="V5",
                    evidence_ids=["E124-v4-cl2", "calendario-v5"]),
        ]
        corte = proyectar(historial, hasta=4)
        anterior, sin_objecion = corte
        self.assertEqual((anterior["version"], sin_objecion["version"]), ("V4", "V5"))
        self.assertEqual((anterior["ultimo_examen"], anterior["pendientes"],
                          anterior["bloquea_cierre"]), (4, [], False))
        self.assertEqual(anterior["ultimo_cambio_bloqueo"], 4)
        self.assertEqual(anterior["historial"][-1]["data"]["outcome"], "upheld")
        self.assertEqual(anterior["evidencia_decisiva"], [])
        self.assertEqual((sin_objecion["pendientes"], sin_objecion["bloquea_cierre"]), ([], False))
        estable = deepcopy(corte)
        actual, afectada = proyectar(historial)
        self.assertEqual(corte, estable)
        self.assertEqual(actual, anterior)
        self.assertEqual(afectada["pendientes"], [5])
        self.assertEqual(afectada["decisivas_pendientes"], [5])
        self.assertEqual(afectada["ultimo_cambio_bloqueo"], 5)
        self.assertIsNone(afectada["ultimo_examen"])
        self.assertTrue(afectada["bloquea_cierre"])
        # El examen de V4 no se hereda: el mismo argumento es nuevo en V5.
        objecion = afectada["historial"][-1]
        self.assertEqual((objecion["sequence"], objecion["nueva"], objecion["examen_anterior"]),
                         (5, True, None))
        enlace, = afectada["evidencia_decisiva"]
        self.assertEqual((enlace["objecion"], enlace["version"]), (5, "V5"))
        self.assertEqual(enlace["pruebas"], ["E124-v4-cl2", "calendario-v5"])
        # Un examen no puede cruzar versiones en ninguno de los dos sentidos.
        cruces = (evento(6, "review", "Faro", "Examinar V5 desde V4.", addresses=[5],
                         outcome="upheld", pending_test=None),
                  evento(6, "review", "Faro", "Reabrir V4 desde V5.", addresses=[3, 5],
                         outcome="upheld", pending_test=None, version="V5"))
        for cruce in cruces:
            with self.assertRaises(ValueError):
                proyectar(historial + [cruce])
        # Examinar la versión afectada no altera el dictamen ni el corte de V4.
        cierre = evento(6, "review", "Iris", "Examinar la versión V5.", addresses=[5],
                        outcome="upheld", pending_test=None, version="V5")
        conservada, resuelta = proyectar(historial + [cierre])
        self.assertEqual(conservada, anterior)
        self.assertEqual((resuelta["ultimo_examen"], resuelta["pendientes"],
                          resuelta["bloquea_cierre"]), (6, [], False))
        self.assertEqual(resuelta["evidencia_decisiva"], [])
        self.assertEqual(proyectar(historial + [cierre], hasta=4), estable)

    def test_version_supuestos_y_afirmaciones_no_se_mezclan(self):
        for cambio in (dict(version="V5"), dict(assumption_id="otra-fecha"), dict(claim_id="otra")):
            with self.assertRaises(ValueError):
                proyectar([hipotesis(), objetar(**cambio)])
            otro = hipotesis(**cambio) | {"sequence": 4}
            grupos = proyectar([hipotesis(), objetar(), revisar(), otro, objetar(5, **cambio)])
            self.assertEqual([g["pendientes"] for g in grupos], [[], [5]])

    def test_dos_contraejemplos_mismo_importe_distinto_supuesto(self):
        importe = "B conviene para cuatro horas por 240 EUR."
        cambio = "B conviene si las cuatro horas caben en un turno."
        casos = [("un-turno", [2, 2], "Dos días de dos horas sin traslado de saldo.", "Comprobar el traslado."),
                 ("turno-partido", [1, 3], "Una hora y tres al día siguiente sin prórroga.", "Verificar la prórroga.")]
        historial = []
        for indice, (supuesto, horas, ejemplo, prueba) in enumerate(casos):
            coste = comparar_ofertas(horas)
            self.assertEqual((coste["b_eur"], coste["a_eur"], coste["conviene"]), (480, 320, "A"))
            n = 4 * indice + 1
            historial.extend([
                hipotesis(statement=importe, assumption_id=supuesto,
                          assumption=("Se trasladan dos horas de saldo." if not indice else
                                      "Se prorroga el turno hasta el día siguiente.")) | {"sequence": n},
                objetar(n + 1, assumption_id=supuesto, counterexample=ejemplo),
                evento(n + 2, "review", "Iris", prueba, addresses=[n + 1], outcome="missing",
                       pending_test=prueba, assumption_id=supuesto),
                postura(n + 3, review_sequence=n + 2, assumption_id=supuesto,
                        decision="keep" if indice else "change", statement=importe if indice else cambio),
            ])
        grupos = proyectar(historial)
        self.assertEqual(len(grupos), 2)
        for grupo, (supuesto, _, ejemplo, prueba), n, decision in zip(
                grupos, casos, (2, 6), ("change", "keep"), strict=True):
            self.assertEqual((grupo["assumption_id"], grupo["ultimo_examen"]), (supuesto, n + 1))
            enlace, = grupo["evidencia_decisiva"]
            self.assertEqual((enlace["objecion"], enlace["contraejemplos"], enlace["prueba_requerida"]),
                             (n, [ejemplo], prueba))
            self.assertEqual(grupo["historial"][-1]["data"]["decision"], decision)
            self.assertEqual(grupo["postura"], cambio if decision == "change" else importe)
            self.assertTrue(grupo["bloquea_cierre"])

    def test_rechaza_autorrevision_y_postura_atribuida_sin_declaracion(self):
        for autor in ("Atlas", "Nube"):
            with self.assertRaises(ValueError):
                proyectar([hipotesis(), objetar(), revisar(autor=autor)])
        for registro in (postura(review_sequence=2), postura(decision="keep"),
                         postura() | {"actor_id": "Sol"}):
            with self.assertRaises(ValueError):
                proyectar([hipotesis(), objetar(), revisar(), registro])

    def test_requiere_supuestos_observaciones_y_eventos_ordenados(self):
        for registros in ([hipotesis(assumption=" ")], [hipotesis(would_change_if="")],
                          [hipotesis(), objetar(decisive=1)], [hipotesis(), objetar(1)],
                          [hipotesis(), objetar(argument_id="")], [hipotesis(), objetar(votes=4)]):
            with self.assertRaises(ValueError):
                proyectar(registros)
