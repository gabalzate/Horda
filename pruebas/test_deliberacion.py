"""Deliberación de la ronda con datos ficticios, sin transporte, red ni Django."""

import contextlib
import copy
import json
import sys
import types
import unittest
from unittest import mock

from kit.nucleo.propuestas import validate_original, validate_proposal
from servidor.investigacion import deliberacion as d

BASE = dict(
    question="¿Cómo varía la floración del arbusto ficticio Zeta en el valle simulado?",
    general="Describir la variación de la floración de Zeta en el valle simulado.",
    specific=["Registrar fechas ficticias de floración."],
    criteria=["Cada objetivo tiene una actividad verificable."],
    background=["Cuaderno ficticio de campo A", "Mapa simulado del valle"],
)


def original(**changes):
    data = dict(
        schema_version=2,
        general_objective="Caracterizar la floración de Zeta por altitud simulada.",
        specific_objectives=["Comparar altitudes.", "Comparar laderas."],
        assumptions=["Los registros ficticios son completos."],
        sources=["[F1]"],
        activities=[dict(objective_index=0, text="Agrupar registros por altitud.", criterion="Tabla por altitud."),
                    dict(objective_index=1, text="Agrupar registros por ladera.", criterion="Tabla por ladera.")],
        branches=[dict(text="¿Influye la altitud simulada en la floración?", contribution="Aísla la altitud."),
                  dict(text="¿Influye la orientación de la ladera?", contribution="Aísla la ladera.")],
    )
    data.update(changes)
    return data


def abierto(**extra):
    ctx = dict(copy.deepcopy(BASE), proposals=[dict(sequence=1, proposal=original()),
                                               dict(sequence=2, proposal=original(branches=[]))])
    ctx.update(extra)
    return ctx


def critica(**changes):
    data = dict(target=2, action="corregir", reason="Falta separar estaciones.", evidence="Según [F2] hay dos zonas.")
    data.update(changes)
    return data


def hija(**changes):
    data = dict(scope="Zona alta simulada.", general_objective="Medir la floración en la zona alta.",
                specific_objectives=["Contar flores ficticias."], assumptions=[],
                closure_criteria=["Conteo completo."], text="¿Cuándo florece Zeta en la zona alta?",
                contribution="Delimita la zona alta.")
    data.update(changes)
    return data


def decision(**changes):
    data = dict(selected=1, scope="Valle simulado.", reason="El original 1 separa factores.", dissent=[],
                closure_criteria=["Hijas con criterios propios."],
                children=[hija(), hija(general_objective="Medir la floración en la zona baja.",
                                   text="¿Cuándo florece Zeta en la zona baja?")])
    data.update(changes)
    return data


def contexto_decidir(comments=None):
    return abierto(comments=comments if comments is not None else [critica()])


def respuesta(data):
    return json.dumps(data, ensure_ascii=False)


class Mensajes(unittest.TestCase):
    def test_proponer_aislado_sin_identidad_ni_plantilla(self):
        messages = d.proponer(copy.deepcopy(BASE))
        self.assertEqual([m["role"] for m in messages], ["system", "user"])
        self.assertTrue(all(type(m["content"]) is str and m.keys() == {"role", "content"} for m in messages))
        self.assertEqual(json.loads(messages[1]["content"]), BASE)
        text = " ".join(m["content"] for m in messages)
        for forbidden in ("Atlas", "Nara", "request_id", "execution_id", "agent_id", "proposals"):
            self.assertNotIn(forbidden, text)
        self.assertNotIn("{", messages[0]["content"])

    def test_proponer_rechaza_originales_antes_de_la_apertura(self):
        with self.assertRaises(ValueError):
            d.proponer(abierto())
        with self.assertRaises(ValueError):
            d.proponer(dict(BASE, own_sequence=1))

    def test_contexto_estricto(self):
        for bad in (dict(BASE, extra="x"), dict(BASE, specific="texto"), dict(BASE, criteria=[True]),
                    dict(BASE, question=" "), {k: v for k, v in BASE.items() if k != "background"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                d.proponer(bad)
        with self.assertRaises(ValueError):
            d.interpretar("otra", respuesta(original()), contexto=copy.deepcopy(BASE))

    def test_criticar_incluye_apertura_y_secuencia_propia(self):
        messages = d.criticar(abierto(own_sequence=1))
        data = json.loads(messages[1]["content"])
        self.assertEqual(data["own_sequence"], 1)
        self.assertEqual([p["sequence"] for p in data["proposals"]], [1, 2])
        self.assertNotIn("{", messages[0]["content"])

    def test_criticar_requiere_dos_originales_y_secuencia_propia_valida(self):
        uno = abierto(own_sequence=1)
        uno["proposals"] = uno["proposals"][:1]
        for bad in (uno, abierto(own_sequence=3), abierto(own_sequence=True), abierto(),
                    abierto(own_sequence=1, comments=[critica()])):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                d.criticar(bad)
        repetido = abierto(own_sequence=1)
        repetido["proposals"][1]["sequence"] = 1
        with self.assertRaises(ValueError):
            d.criticar(repetido)

    def test_own_sequence_solo_en_critica(self):
        with self.assertRaises(ValueError):
            d.decidir(contexto_decidir() | {"own_sequence": 1})

    def test_decidir_requiere_criticas(self):
        self.assertEqual(len(d.decidir(contexto_decidir())), 2)
        for comments in ([], [critica(target=9)], [critica(action="aprobar")], [critica(evidence="")]):
            with self.subTest(comments=comments), self.assertRaises(ValueError):
                d.decidir(contexto_decidir(comments))


class Originales(unittest.TestCase):
    def test_original_v2_valido(self):
        result = d.interpretar("proponer", respuesta(original()), contexto=copy.deepcopy(BASE))
        self.assertEqual(result["schema_version"], 2)
        texto = d.interpretar("proponer", respuesta(original(sources=["Mapa simulado del valle"])),
                              contexto=copy.deepcopy(BASE))
        self.assertEqual(texto["sources"], ["Mapa simulado del valle"])
        self.assertEqual(d.interpretar("proponer", respuesta(original(sources=[])),
                                       contexto=copy.deepcopy(BASE))["sources"], [])

    def test_v1_se_conserva_para_historicos_pero_no_como_original_nuevo(self):
        v1 = {k: v for k, v in original().items() if k not in ("schema_version", "activities")}
        self.assertNotIn("schema_version", validate_proposal(v1))
        with self.assertRaises(ValueError):
            validate_original(v1)
        with self.assertRaises(ValueError):
            d.interpretar("proponer", respuesta(v1), contexto=copy.deepcopy(BASE))

    def test_objetivo_huerfano(self):
        huerfano = original(activities=original()["activities"][:1])
        validate_proposal(huerfano)
        with self.assertRaises(ValueError):
            validate_original(huerfano)
        with self.assertRaises(ValueError):
            d.interpretar("proponer", respuesta(huerfano), contexto=copy.deepcopy(BASE))

    def test_referencias_inventadas(self):
        for bad in (original(sources=["Revista inexistente, 2031"]), original(sources=["[F3]"]),
                    original(assumptions=["Lo confirma [F0]."])):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                d.interpretar("proponer", respuesta(bad), contexto=copy.deepcopy(BASE))

    def test_json_estricto(self):
        valido = respuesta(original())
        for bad in ("", "[]", valido + " extra", '{"a": 1, "a": 2}', '{"x": NaN}', None, b"{}"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                d.interpretar("proponer", bad, contexto=copy.deepcopy(BASE))

    def test_campos_extra_en_original(self):
        with self.assertRaises(ValueError):
            d.interpretar("proponer", respuesta(original(actor="Atlas")), contexto=copy.deepcopy(BASE))


class AyudaHumana(unittest.TestCase):
    def test_cada_fase_admite_ayuda_humana(self):
        content = respuesta({"human_help": "Falta un antecedente ficticio sobre la ladera."})
        for phase, ctx in (("proponer", copy.deepcopy(BASE)), ("criticar", abierto(own_sequence=1)),
                           ("decidir", contexto_decidir())):
            with self.subTest(phase=phase):
                self.assertEqual(d.interpretar(phase, content, contexto=ctx),
                                 {"human_help": "Falta un antecedente ficticio sobre la ladera."})

    def test_ayuda_humana_sin_mezcla(self):
        for bad in (dict(original(), human_help="Ayuda"), {"human_help": ""}, {"human_help": 3}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                d.interpretar("proponer", respuesta(bad), contexto=copy.deepcopy(BASE))


class Critica(unittest.TestCase):
    def test_critica_al_otro_original(self):
        ctx = abierto(own_sequence=1)
        self.assertEqual(d.interpretar("criticar", respuesta(critica()), contexto=ctx), critica())
        alternativa = critica(action="ampliar", reason="Alternativa: medir por ladera.")
        self.assertEqual(d.interpretar("criticar", respuesta(alternativa), contexto=ctx)["action"], "ampliar")
        refutar = critica(action="refutar", reason="Desacuerdo con el supuesto de completitud.")
        self.assertEqual(d.interpretar("criticar", respuesta(refutar), contexto=ctx)["action"], "refutar")

    def test_autocritica_no_es_contraste_independiente(self):
        with self.assertRaisesRegex(ValueError, "autocrítica"):
            d.interpretar("criticar", respuesta(critica(target=1)), contexto=abierto(own_sequence=1))

    def test_critica_invalida(self):
        ctx = abierto(own_sequence=2)
        for bad in (critica(target=1, action="aprobar"), critica(target=9), critica(target=True),
                    critica(target=1, evidence=" "), dict(critica(target=1), actor="Nara"),
                    critica(target=1, evidence="Según [F7]."), [critica(target=1)]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                d.interpretar("criticar", respuesta(bad), contexto=ctx)


class Decision(unittest.TestCase):
    def test_division_valida(self):
        result = d.interpretar("decidir", respuesta(decision()), contexto=contexto_decidir())
        self.assertEqual(result["selected"], 1)
        rama = decision(children=[
            {k: v for k, v in hija(general_objective="Aislar la altitud.").items() if k not in ("text", "contribution")}
            | {"branch_index": 0},
            hija(),
        ])
        self.assertEqual(d.interpretar("decidir", respuesta(rama), contexto=contexto_decidir())["children"][0]
                         ["branch_index"], 0)

    def test_desacuerdo_abierto_exige_disenso(self):
        ctx = contexto_decidir([critica(action="refutar")])
        with self.assertRaises(ValueError):
            d.interpretar("decidir", respuesta(decision()), contexto=ctx)
        con = decision(dissent=["Se mantiene la objeción sobre la completitud."])
        self.assertEqual(d.interpretar("decidir", respuesta(con), contexto=ctx)["dissent"], con["dissent"])

    def test_subdivision_circular(self):
        repite_pregunta = hija(text="¿cómo varía la floración del arbusto ficticio Zeta, en el valle simulado")
        repite_objetivo = hija(general_objective=BASE["general"].upper())
        repite_elegido = hija(general_objective=original()["general_objective"])
        rama_circular = {k: v for k, v in hija(general_objective="Otra meta.").items()
                         if k not in ("text", "contribution")} | {"branch_index": 0}
        circular_ctx = contexto_decidir()
        circular_ctx["proposals"][0]["proposal"]["branches"][0]["text"] = BASE["question"]
        for children, ctx in (([repite_pregunta, hija(text="Otra?", general_objective="Otra.")], contexto_decidir()),
                              ([repite_objetivo, hija(text="Otra?", general_objective="Otra.")], contexto_decidir()),
                              ([repite_elegido, hija(text="Otra?", general_objective="Otra.")], contexto_decidir()),
                              ([hija(), hija()], contexto_decidir()),
                              ([rama_circular, hija()], circular_ctx)):
            with self.subTest(children=children), self.assertRaisesRegex(ValueError, "circular"):
                d.interpretar("decidir", respuesta(decision(children=children)), contexto=ctx)

    def test_decision_incompleta_o_ajena(self):
        sin_hijas = {k: v for k, v in decision().items() if k != "children"}
        for bad in (sin_hijas, decision(selected=9), decision(selected=True), decision(closure_criteria=[]),
                    decision(children=[hija()]), decision(extra="x"), decision(reason="Ver [F5].")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                d.interpretar("decidir", respuesta(bad), contexto=contexto_decidir())

    def test_interpretar_no_modifica_el_contexto(self):
        ctx = contexto_decidir()
        before = copy.deepcopy(ctx)
        d.interpretar("decidir", respuesta(decision()), contexto=ctx)
        d.decidir(ctx)
        self.assertEqual(ctx, before)


class IntegracionDeliberacion(unittest.TestCase):
    def test_secuencias_opacas_y_critica_con_evidencia_interna(self):
        ctx = abierto(own_sequence=47)
        ctx["proposals"][0]["sequence"] = 18
        ctx["proposals"][1]["sequence"] = 47
        ctx["background"] = []
        for item in ctx["proposals"]:
            item["proposal"]["sources"] = []
        comentario = critica(target=18, action="ampliar", reason="Incluir la estación.",
                             evidence="Las dos actividades solo agrupan por altitud y ladera.")
        self.assertEqual(d.interpretar("criticar", respuesta(comentario), contexto=ctx), comentario)
        for target in (1, 2, 47, 18.0):
            with self.subTest(target=target), self.assertRaises(ValueError):
                d.interpretar("criticar", respuesta(dict(comentario, target=target)), contexto=ctx)

    def test_apertura_valida_cobertura_y_fuentes_antes_de_reenviar(self):
        primera = original()["activities"][0]
        for propuesta in (original(activities=[primera, primera]),
                          original(sources=["Catálogo ficticio ausente"]),
                          original(assumptions=["Ver [F20]."])):
            for funcion, ctx in ((d.criticar, abierto(own_sequence=2)), (d.decidir, contexto_decidir())):
                ctx["proposals"][0]["proposal"] = propuesta
                with self.subTest(fase=funcion.__name__, propuesta=propuesta), self.assertRaises(ValueError):
                    funcion(ctx)

    def test_apertura_con_historico_v1_no_inventa_actividades(self):
        historico = original()
        del historico["schema_version"], historico["activities"]
        ctx = abierto(own_sequence=2)
        ctx["proposals"][0]["proposal"] = historico
        self.assertEqual(json.loads(d.criticar(ctx)[1]["content"]), ctx)

    def test_critica_previa_y_ayuda_no_admiten_referencias_ajenas(self):
        for marca in ("[F3]", "[F-1]", "[F01]", "[F1.5]"):
            with self.subTest(marca=marca, fase="decidir"), self.assertRaises(ValueError):
                d.decidir(contexto_decidir([critica(evidence=marca)]))
            with self.subTest(marca=marca, fase="ayuda"), self.assertRaises(ValueError):
                d.interpretar("proponer", respuesta({"human_help": f"Revisar {marca}."}), contexto=BASE)
        ayuda = {"human_help": "¿Puede alguien aclarar la leyenda de [F2]?"}
        self.assertEqual(d.interpretar("proponer", respuesta(ayuda), contexto=BASE), ayuda)

    def test_fuente_literal_con_etiqueta_y_referencia_en_actividad(self):
        fuente = "[Ficticio] Cuaderno del valle"
        ctx = dict(BASE, background=[fuente])
        propuesta = original(sources=[fuente])
        self.assertEqual(d.interpretar("proponer", respuesta(propuesta), contexto=ctx), propuesta)
        propuesta["activities"][1]["criterion"] = "Comparar con [F2]."
        with self.assertRaises(ValueError):
            d.interpretar("proponer", respuesta(propuesta), contexto=ctx)

    def test_ramas_circulares_desde_la_propuesta(self):
        rama = original()["branches"][0]
        for repetida in (BASE["question"].replace("ó", "o\u0301"), BASE["general"],
                         original()["general_objective"], rama["text"].replace("altitud", "al\u200btitud")):
            propuesta = original(branches=[rama, dict(text=repetida, contribution="Otra zona.")])
            with self.subTest(repetida=repetida), self.assertRaisesRegex(ValueError, "circular"):
                d.interpretar("proponer", respuesta(propuesta), contexto=BASE)

    def test_hija_explicita_no_duplica_la_rama_elegida(self):
        indexada = hija(general_objective="Separar alturas.")
        del indexada["text"], indexada["contribution"]
        indexada["branch_index"] = 0
        repetida = hija(text=original()["branches"][0]["text"].upper())
        with self.assertRaisesRegex(ValueError, "circular"):
            d.interpretar("decidir", respuesta(decision(children=[indexada, repetida])),
                          contexto=contexto_decidir())
        with self.assertRaises(ValueError):
            d.interpretar("decidir", respuesta(decision(selected=2, children=[indexada, hija()])),
                          contexto=contexto_decidir())

    def test_decision_no_mezcla_division_y_evaluacion_ni_inventa_condiciones(self):
        evaluacion = decision(assessment={"inventada": True}, assessment_reasons={"inventada": "Sin respaldo."})
        sin_hijas = {k: v for k, v in evaluacion.items() if k != "children"}
        for invalida in (evaluacion, sin_hijas, dict(sin_hijas, assessment_reasons={})):
            with self.subTest(decision=invalida), self.assertRaises(ValueError):
                d.interpretar("decidir", respuesta(invalida), contexto=contexto_decidir())

    def test_texto_no_codificable_y_claves_anidadas_duplicadas(self):
        with self.assertRaises(ValueError):
            d.proponer(dict(BASE, question="\ud800"))
        with self.assertRaises(ValueError):
            d.interpretar("criticar", respuesta(critica(reason="\udfff")), contexto=abierto(own_sequence=1))
        repetida = respuesta(original()).replace('"objective_index": 0', '"objective_index": 1, "objective_index": 0')
        with self.assertRaises(ValueError):
            d.interpretar("proponer", repetida, contexto=BASE)


OCULTAS = ("[F\u200b99]", "[\u200bF9]", "[\uff26\uff19]", "[F\u03019]", "[F\u2060\u00a03]", "[F\ufe0f7]",
           "[F\U000e00019]")


class ReferenciasOcultas(unittest.TestCase):
    def test_critica_no_elude_referencias_con_invisibles(self):
        ctx = abierto(own_sequence=1)
        for marca in OCULTAS:
            with self.subTest(marca=marca), self.assertRaises(ValueError):
                d.interpretar("criticar", respuesta(critica(evidence=f"Según {marca}.")), contexto=ctx)
        valida = critica(evidence="Según [F\u200b2] hay dos zonas.")
        self.assertEqual(d.interpretar("criticar", respuesta(valida), contexto=ctx), valida)

    def test_decision_no_elude_referencias_con_invisibles(self):
        for marca in OCULTAS:
            with self.subTest(marca=marca, origen="respuesta"), self.assertRaises(ValueError):
                d.interpretar("decidir", respuesta(decision(reason=f"Ver {marca}.")), contexto=contexto_decidir())
            with self.subTest(marca=marca, origen="disenso"), self.assertRaises(ValueError):
                d.interpretar("decidir", respuesta(decision(dissent=[f"Objeción según {marca}."])),
                              contexto=contexto_decidir())
            with self.subTest(marca=marca, origen="critica previa"), self.assertRaises(ValueError):
                d.decidir(contexto_decidir([critica(evidence=f"Según {marca}.")]))

    def test_ayuda_humana_no_elude_referencias_con_invisibles(self):
        for marca in OCULTAS:
            with self.subTest(marca=marca), self.assertRaises(ValueError):
                d.interpretar("proponer", respuesta({"human_help": f"Revisar {marca}."}), contexto=BASE)
        for texto in ("¿Qué indica [\u200bF1]?", "Consultar el cuaderno [Fi\u200bcticio]."):
            ayuda = {"human_help": texto}
            with self.subTest(texto=texto):
                self.assertEqual(d.interpretar("proponer", respuesta(ayuda), contexto=BASE), ayuda)

    def test_original_no_elude_referencias_con_invisibles(self):
        for marca in OCULTAS:
            with self.subTest(marca=marca), self.assertRaises(ValueError):
                d.interpretar("proponer", respuesta(original(assumptions=[f"Lo indica {marca}."])), contexto=BASE)


def criterios_ficticios(validar, **colecciones):
    modulo = types.ModuleType("criterios_ficticios")
    modulo.validate_atomicity = validar
    for nombre, valor in colecciones.items():
        setattr(modulo, nombre, valor)
    return modulo


class DescubrimientoAtomicidad(unittest.TestCase):
    def test_solo_claves_confirmadas_por_el_validador(self):
        def validar(assessment, reasons):
            if set(assessment) != {"alcance", "cierre"} or set(reasons) != set(assessment):
                raise ValueError("Condición desconocida.")
            return dict(assessment), dict(reasons)

        modulo = criterios_ficticios(validar, ACCIONES=("refutar", "corregir"), CONDICIONES=("cierre", "alcance"),
                                     SIGNIFICADOS={"alcance": "Un solo  alcance\n delimitado.",
                                                   "cierre": "Criterio de cierre propio."})
        self.assertEqual(d._descubrir(modulo), (("alcance", "Un solo alcance delimitado."),
                                                ("cierre", "Criterio de cierre propio.")))

    def test_subconjunto_completado_por_el_validador_no_es_canonico(self):
        def validar(assessment, reasons):
            if set(assessment) - {"a", "b"}:
                raise ValueError("Condición desconocida.")
            return {k: assessment.get(k, False) for k in ("a", "b")}, dict(reasons)

        modulo = criterios_ficticios(validar, PARCIAL=("a",), TODAS=("a", "b"))
        self.assertEqual(d._descubrir(modulo), (("a", ""), ("b", "")))

    def test_ambiguedad_o_falta_de_validador_no_inventa_condiciones(self):
        def validar(assessment, reasons):
            if set(assessment) not in ({"a"}, {"b"}):
                raise ValueError("Condición desconocida.")
            return dict(assessment), dict(reasons)

        self.assertEqual(d._descubrir(criterios_ficticios(validar, A=("a",), B=("b",))), ())
        self.assertEqual(d._descubrir(types.ModuleType("vacio")), ())
        self.assertEqual(d._descubrir(criterios_ficticios(validar, X=("x",))), ())


class MensajeAtomicidad(unittest.TestCase):
    def test_decidir_nombra_condiciones_y_significados(self):
        condiciones = (("separable", "La pregunta no admite subpreguntas propias."), ("verificable", ""))
        with mock.patch.object(d, "condiciones_atomicidad", return_value=condiciones):
            system = d.decidir(contexto_decidir())[0]["content"]
            otras = d.criticar(abierto(own_sequence=1))[0]["content"] + d.proponer(copy.deepcopy(BASE))[0]["content"]
        self.assertIn("«separable»: La pregunta no admite subpreguntas propias.", system)
        self.assertIn("«verificable»", system)
        for campo in ("assessment", "assessment_reasons", "false"):
            self.assertIn(campo, system)
        self.assertNotIn("assessment", otras)

    def test_sin_condiciones_canonicas_no_pide_adivinarlas(self):
        with mock.patch.object(d, "condiciones_atomicidad", return_value=()):
            system = d.decidir(contexto_decidir())[0]["content"]
        self.assertIn("no están disponibles", system)
        self.assertIn("human_help", system)
        self.assertNotIn("assessment", system)
        self.assertNotIn("«", system)


class DecisionAtomica(unittest.TestCase):
    """Integración con criterios.validate_atomicity real, sin red ni Django."""

    def condiciones(self):
        condiciones = d.condiciones_atomicidad()
        self.assertTrue(condiciones, "Faltan las condiciones canónicas de criterios.validate_atomicity.")
        return [nombre for nombre, _ in condiciones]

    def evaluacion(self, valores):
        base = {k: v for k, v in decision().items() if k != "children"}
        motivos = {k: "Justificación ficticia de esta condición." for k in valores}
        return dict(base, assessment=valores, assessment_reasons=motivos)

    def paso(self, resultado):
        from servidor.investigacion.motor import _decision_step

        originales = {1: validate_proposal(original()), 2: validate_proposal(original(branches=[]))}
        return _decision_step(resultado, originales, [critica()])

    def test_mensaje_nombra_las_condiciones_canonicas(self):
        system = d.decidir(contexto_decidir())[0]["content"]
        for nombre, significado in d.condiciones_atomicidad() or ((None, None),):
            self.assertIsNotNone(nombre, "Faltan las condiciones canónicas de criterios.validate_atomicity.")
            self.assertIn(f"«{nombre}»", system)
            if significado:
                self.assertIn(significado, system)

    def test_decision_atomica_valida(self):
        data = self.evaluacion(dict.fromkeys(self.condiciones(), True))
        resultado = d.interpretar("decidir", respuesta(data), contexto=contexto_decidir())
        self.assertEqual(resultado, data)
        self.assertEqual(self.paso(resultado), "atomic")

    def test_reconsideracion_con_condicion_incumplida(self):
        nombres = self.condiciones()
        data = self.evaluacion(dict(dict.fromkeys(nombres, True), **{nombres[0]: False}))
        resultado = d.interpretar("decidir", respuesta(data), contexto=contexto_decidir())
        self.assertEqual(resultado, data)
        self.assertEqual(self.paso(resultado), "reconsider")

    def test_evaluacion_con_referencia_oculta(self):
        data = self.evaluacion(dict.fromkeys(self.condiciones(), True))
        data["assessment_reasons"][self.condiciones()[0]] = "Lo respalda [F\u200b9]."
        with self.assertRaises(ValueError):
            d.interpretar("decidir", respuesta(data), contexto=contexto_decidir())


class ValidacionDeRonda(unittest.TestCase):
    def test_catalogo_de_pares_conserva_orden_y_exige_claves_validadas(self):
        def validar(assessment, reasons):
            if set(assessment) != {"unidad", "alcance"} or set(reasons) != set(assessment):
                raise ValueError("Condiciones ajenas.")
            return assessment, reasons

        pares = (("unidad", "Un resultado."), ("alcance", "Una zona delimitada."))
        modulo = criterios_ficticios(validar, CRITERIOS=pares, OTROS=(("ajena", "Otra condición."),))
        self.assertEqual(d._descubrir(modulo), pares)

    def test_alternativas_distintas_por_tilde_conservan_el_texto(self):
        propuesta = original(branches=[
            dict(text="¿Qué registró?", contribution="Identificar las observaciones previas."),
            dict(text="¿Qué registro?", contribution="Delimitar la observación actual."),
        ])
        self.assertEqual(d.interpretar("proponer", respuesta(propuesta), contexto=BASE), propuesta)

    def test_apertura_no_reenvia_ramas_circulares(self):
        for funcion, ctx in ((d.criticar, abierto(own_sequence=1)), (d.decidir, contexto_decidir())):
            propuesta = ctx["proposals"][1]["proposal"]
            repetida = BASE["question"].replace("Zeta", "Ze\ufe0fta")
            propuesta["branches"] = [dict(text=repetida, contribution="Estudiar el valle.")]
            with self.subTest(fase=funcion.__name__), self.assertRaisesRegex(ValueError, "circular"):
                funcion(ctx)

    def test_texto_invisible_no_justifica_un_paso(self):
        vacio = " \u200b\u2060\ufe0f\u0301 "
        for fase, ctx, contenido in (
            ("proponer", BASE, original(specific_objectives=[vacio, "Comparar laderas."])),
            ("proponer", BASE, {"human_help": vacio}),
            ("criticar", abierto(own_sequence=1), critica(reason=vacio)),
            ("criticar", abierto(own_sequence=1), critica(evidence=vacio)),
            ("decidir", contexto_decidir(), decision(reason=vacio)),
            ("decidir", contexto_decidir([critica(action="refutar")]), decision(dissent=[vacio])),
        ):
            with self.subTest(fase=fase, contenido=contenido), self.assertRaises(ValueError):
                d.interpretar(fase, respuesta(contenido), contexto=ctx)

    def test_referencia_mal_formada_no_aporta_evidencia(self):
        for marca in ("[ F9]", "[F:9]", "[F]", "[F\n9]", "[Ḟ9]", "[F\x079]"):
            with self.subTest(marca=marca), self.assertRaises(ValueError):
                d.interpretar("criticar", respuesta(critica(evidence=f"Ver {marca}.")),
                              contexto=abierto(own_sequence=1))

    def test_evaluacion_exige_un_motivo_por_booleano(self):
        nombres = [nombre for nombre, _ in d.condiciones_atomicidad()]
        self.assertTrue(nombres)
        datos = decision(assessment=dict.fromkeys(nombres, True),
                         assessment_reasons=dict.fromkeys(nombres, "La observación es directa."))
        del datos["children"]
        for campo, valor in (("assessment", 1), ("assessment_reasons", True),
                             ("assessment_reasons", "\u2060"), ("assessment_reasons", None)):
            invalida = copy.deepcopy(datos)
            if valor is None:
                del invalida[campo][nombres[0]]
            else:
                invalida[campo][nombres[0]] = valor
            with self.subTest(campo=campo, valor=valor), self.assertRaises(ValueError):
                d.interpretar("decidir", respuesta(invalida), contexto=contexto_decidir())


MAL_FORMADAS = ("[Fn99]", "[fn99]", "[Fn1]", "[FN 2]", "[Fn]", "[F n9]", "[Fn\u200b99]", "[\uff26n99]",
                "[Fx1]", "[F1a]")
VACIOS = (".", "...", "—", "¿?", "·", ". \u200b .", "\u3164", "\uffa0", "\u115f\u1160", "\u2800", "-\u0301-")


class ReferenciasMalFormadas(unittest.TestCase):
    """Índices como [Fn99] no eluden el cotejo con background en ninguna fase."""

    def test_proponer(self):
        for marca in MAL_FORMADAS:
            for propuesta in (original(assumptions=[f"Lo confirma {marca}."]), original(sources=[marca])):
                with self.subTest(marca=marca), self.assertRaises(ValueError):
                    d.interpretar("proponer", respuesta(propuesta), contexto=copy.deepcopy(BASE))
            propuesta = original()
            propuesta["activities"][0]["criterion"] = f"Contrastar con {marca}."
            with self.subTest(marca=marca, campo="criterio"), self.assertRaises(ValueError):
                d.interpretar("proponer", respuesta(propuesta), contexto=copy.deepcopy(BASE))
            with self.subTest(marca=marca, campo="ayuda"), self.assertRaises(ValueError):
                d.interpretar("proponer", respuesta({"human_help": f"Revisar {marca}."}),
                              contexto=copy.deepcopy(BASE))

    def test_criticar(self):
        for marca in MAL_FORMADAS:
            for comentario in (critica(evidence=f"Según {marca} hay dos zonas."),
                               critica(reason=f"Falta separar estaciones {marca}.")):
                with self.subTest(marca=marca, comentario=comentario), self.assertRaises(ValueError):
                    d.interpretar("criticar", respuesta(comentario), contexto=abierto(own_sequence=1))

    def test_decidir(self):
        for marca in MAL_FORMADAS:
            with self.subTest(marca=marca, origen="motivo"), self.assertRaises(ValueError):
                d.interpretar("decidir", respuesta(decision(reason=f"Ver {marca}.")), contexto=contexto_decidir())
            with self.subTest(marca=marca, origen="disenso"), self.assertRaises(ValueError):
                d.interpretar("decidir", respuesta(decision(dissent=[f"Objeción según {marca}."])),
                              contexto=contexto_decidir())
            with self.subTest(marca=marca, origen="critica previa"), self.assertRaises(ValueError):
                d.decidir(contexto_decidir([critica(evidence=f"Según {marca}.")]))
            with self.subTest(marca=marca, origen="apertura"), self.assertRaises(ValueError):
                ctx = contexto_decidir()
                ctx["proposals"][1]["proposal"]["assumptions"] = [f"Lo indica {marca}."]
                d.decidir(ctx)

    def test_palabras_entre_corchetes_y_citas_validas(self):
        for texto in ("Falta el mapa [Falta el mapa].", "Consultar [Ficticio].", "Revisar [F2] y [F1]."):
            ayuda = {"human_help": texto}
            with self.subTest(texto=texto):
                self.assertEqual(d.interpretar("proponer", respuesta(ayuda), contexto=copy.deepcopy(BASE)), ayuda)

    def test_fuente_literal_con_corchetes_propios(self):
        fuente = "[Fase 2] Cuaderno ficticio"
        ctx = dict(copy.deepcopy(BASE), background=[fuente])
        propuesta = original(sources=[fuente])
        self.assertEqual(d.interpretar("proponer", respuesta(propuesta), contexto=ctx), propuesta)
        with self.assertRaises(ValueError):
            d.interpretar("proponer", respuesta(original(assumptions=["Según [Fase 2]."])), contexto=ctx)


class JustificacionSignificativa(unittest.TestCase):
    """Puntuación o caracteres visualmente vacíos no razonan una crítica ni una decisión."""

    def test_critica_razonada(self):
        ctx = abierto(own_sequence=1)
        for vacio in VACIOS:
            for comentario in (critica(reason=vacio), critica(evidence=vacio), critica(reason=vacio, evidence=vacio)):
                with self.subTest(vacio=vacio, comentario=comentario), self.assertRaises(ValueError):
                    d.interpretar("criticar", respuesta(comentario), contexto=ctx)
            with self.subTest(vacio=vacio, origen="critica previa"), self.assertRaises(ValueError):
                d.decidir(contexto_decidir([critica(reason=vacio)]))

    def test_motivo_no_es_solo_una_cita(self):
        ctx = abierto(own_sequence=1)
        with self.assertRaises(ValueError):
            d.interpretar("criticar", respuesta(critica(reason="[F2].")), contexto=ctx)
        solo_cita = critica(evidence="[F2]")
        self.assertEqual(d.interpretar("criticar", respuesta(solo_cita), contexto=ctx), solo_cita)

    def test_decision_fundamentada(self):
        refutada = contexto_decidir([critica(action="refutar")])
        for vacio in VACIOS + ("[F1]",):
            for datos, ctx in ((decision(reason=vacio), contexto_decidir()),
                               (decision(dissent=[vacio]), refutada),
                               (decision(dissent=["Se mantiene la objeción.", vacio]), refutada)):
                with self.subTest(vacio=vacio, datos=datos), self.assertRaises(ValueError):
                    d.interpretar("decidir", respuesta(datos), contexto=ctx)

    def test_evaluacion_fundamentada_antes_del_motor(self):
        base = {k: v for k, v in decision().items() if k != "children"}
        for vacio in VACIOS + ("[F2]",):
            datos = dict(base, assessment={"alcance": True}, assessment_reasons={"alcance": vacio})
            with self.subTest(vacio=vacio), self.assertRaises(ValueError):
                d.interpretar("decidir", respuesta(datos), contexto=contexto_decidir())

    def test_ayuda_humana_con_contenido(self):
        for vacio in VACIOS + ("[F1]",):
            with self.subTest(vacio=vacio), self.assertRaises(ValueError):
                d.interpretar("criticar", respuesta({"human_help": vacio}), contexto=abierto(own_sequence=1))

    def test_original_sin_textos_vacios(self):
        for vacio in VACIOS:
            for propuesta in (original(general_objective=vacio), original(assumptions=[vacio])):
                with self.subTest(vacio=vacio), self.assertRaises(ValueError):
                    d.interpretar("proponer", respuesta(propuesta), contexto=copy.deepcopy(BASE))


class IntegracionP02(unittest.TestCase):
    def test_referencia_truncada_o_anidada_no_pasa_a_la_decision(self):
        for marca in ("[F9", "[F1", "[F9[F1]]", "[F[9]]", "[F\u200b99 [F2]"):
            comentario = critica(evidence=f"Ver {marca}.")
            with self.subTest(marca=marca, fase="criticar"), self.assertRaises(ValueError):
                d.interpretar("criticar", respuesta(comentario), contexto=abierto(own_sequence=1))
            with self.subTest(marca=marca, fase="decidir"), self.assertRaises(ValueError):
                d.decidir(contexto_decidir([comentario]))

    def test_un_antecedente_no_puede_asignarse_un_indice_ajeno(self):
        ctx = dict(BASE, background=["[F9]"])
        with self.assertRaises(ValueError):
            d.interpretar("proponer", respuesta(original(sources=["[F9]"])), contexto=ctx)
        self.assertEqual(d.interpretar("proponer", respuesta(original()), contexto=ctx), original())

    def test_citar_una_fuente_no_crea_otra_pregunta(self):
        for texto in (BASE["question"] + " [F1]", "[F2] " + BASE["general"], BASE["question"] + " [Ḟ1]"):
            rama = dict(text=texto, contribution="Delimitar el estudio.")
            with self.subTest(texto=texto), self.assertRaisesRegex(ValueError, "circular"):
                d.interpretar("proponer", respuesta(original(branches=[rama])), contexto=BASE)
        datos = decision()
        datos["children"][1]["text"] = hija()["text"] + " [F\u200b2]"
        with self.assertRaisesRegex(ValueError, "circular"):
            d.interpretar("decidir", respuesta(datos), contexto=contexto_decidir())

    def test_alternativas_distintas_con_citas_conservan_su_redaccion(self):
        datos = original()
        for rama in datos["branches"]:
            rama["text"] += " [F1]"
        self.assertEqual(d.interpretar("proponer", respuesta(datos), contexto=BASE), datos)

    def test_no_se_omiten_condiciones_aunque_falten_tambien_sus_motivos(self):
        datos = decision(assessment={"unidad": True}, assessment_reasons={"unidad": "Un único conteo."})
        del datos["children"]
        for condiciones in ((), (("unidad", ""), ("alcance", ""))):
            with self.subTest(condiciones=condiciones), mock.patch.object(
                    d, "condiciones_atomicidad", return_value=condiciones):
                with self.assertRaisesRegex(ValueError, "condiciones de atomicidad"):
                    d.interpretar("decidir", respuesta(datos), contexto=contexto_decidir())

    def test_error_de_codificacion_de_o07_no_expone_el_contenido(self):
        datos = original(general_objective="\ud800")
        with self.assertRaisesRegex(ValueError, "Texto no válido en general_objective"):
            d.interpretar("proponer", respuesta(datos), contexto=BASE)


class RevisionDiferencialP02(unittest.TestCase):
    """Regresiones de la revisión: literales con índices ajenos y campos que son solo citas."""

    def test_literal_con_indice_inexistente_no_es_evidencia(self):
        for fuente in ("Informe [F99]", "Informe [Fn99]", "Informe [F\u200b99]", "[F7] Informe"):
            ctx = dict(copy.deepcopy(BASE), background=[fuente])
            with self.subTest(fuente=fuente, campo="sources"), self.assertRaises(ValueError):
                d.interpretar("proponer", respuesta(original(sources=[fuente])), contexto=ctx)
            abierto_ctx = dict(abierto(own_sequence=1), background=[fuente])
            with self.subTest(fuente=fuente, campo="evidence"), self.assertRaises(ValueError):
                d.interpretar("criticar", respuesta(critica(evidence=fuente)), contexto=abierto_ctx)

    def test_literal_con_rotulo_e_indice_valido_se_conserva(self):
        for fuente in ("[Fase 2] Cuaderno ficticio", "Informe [F1]", "[Fichero 12] Mapa simulado"):
            ctx = dict(copy.deepcopy(BASE), background=[fuente])
            propuesta = original(sources=[fuente])
            with self.subTest(fuente=fuente):
                self.assertEqual(d.interpretar("proponer", respuesta(propuesta), contexto=ctx), propuesta)
        mixta = "[Fase 2] Informe [F9]"
        with self.assertRaises(ValueError):
            d.interpretar("proponer", respuesta(original(sources=[mixta])),
                          contexto=dict(copy.deepcopy(BASE), background=[mixta]))

    def test_objetivo_actividad_y_criterio_no_son_solo_citas(self):
        for marca in ("[F1]", " [F2] ", "[F1] [F2].", "[F\u200b1]"):
            casos = [original(specific_objectives=[marca, "Comparar laderas."]),
                     original(general_objective=marca)]
            for campo in ("text", "criterion"):
                propuesta = original()
                propuesta["activities"][0][campo] = marca
                casos.append(propuesta)
            for propuesta in casos:
                with self.subTest(marca=marca, propuesta=propuesta), self.assertRaises(ValueError):
                    d.interpretar("proponer", respuesta(propuesta), contexto=copy.deepcopy(BASE))
                ctx = abierto(own_sequence=2)
                ctx["proposals"][0]["proposal"] = propuesta
                with self.subTest(marca=marca, fase="apertura"), self.assertRaises(ValueError):
                    d.criticar(ctx)

    def test_texto_con_cita_y_contenido_se_admite(self):
        propuesta = original()
        propuesta["specific_objectives"][0] = "Comparar altitudes según [F1]."
        propuesta["activities"][0]["criterion"] = "Tabla 1 contrastada con [F2]."
        self.assertEqual(d.interpretar("proponer", respuesta(propuesta), contexto=copy.deepcopy(BASE)), propuesta)

    def test_criterios_de_cierre_no_son_solo_citas(self):
        for marca in ("[F1]", "[F1] [F2]"):
            casos = [decision(closure_criteria=[marca]),
                     decision(closure_criteria=["Hijas con criterios propios.", marca])]
            for campo in ("closure_criteria", "specific_objectives"):
                datos = decision()
                datos["children"][0][campo] = [marca]
                casos.append(datos)
            for datos in casos:
                with self.subTest(marca=marca, datos=datos), self.assertRaises(ValueError):
                    d.interpretar("decidir", respuesta(datos), contexto=contexto_decidir())
        citada = decision(closure_criteria=["Hijas con criterios propios según [F1]."])
        self.assertEqual(d.interpretar("decidir", respuesta(citada), contexto=contexto_decidir()), citada)


class ContrasteYDivisionP02(unittest.TestCase):
    def test_cita_intercalada_no_crea_una_hija_distinta(self):
        for pregunta in (BASE["question"].replace("Zeta", "Ze[F1]ta"),
                         BASE["question"].replace("del arbusto", "del[F2]arbusto")):
            rama = dict(text=pregunta, contribution="Delimitar la observación.")
            with self.subTest(pregunta=pregunta), self.assertRaisesRegex(ValueError, "circular"):
                d.interpretar("proponer", respuesta(original(branches=[rama])), contexto=BASE)

        datos = decision()
        datos["children"][1]["text"] = hija()["text"].replace("florece", "flo[F\u200b2]rece")
        with self.assertRaisesRegex(ValueError, "circular"):
            d.interpretar("decidir", respuesta(datos), contexto=contexto_decidir())

    def test_cita_sola_no_describe_aporte_ni_alcance(self):
        marca = "[F1] [F2]."
        propuesta = original()
        propuesta["branches"][0]["contribution"] = marca
        with self.assertRaises(ValueError):
            d.interpretar("proponer", respuesta(propuesta), contexto=BASE)
        ctx = abierto(own_sequence=2)
        ctx["proposals"][0]["proposal"] = propuesta
        with self.assertRaises(ValueError):
            d.criticar(ctx)

        with self.assertRaises(ValueError):
            d.interpretar("decidir", respuesta(decision(scope=marca)), contexto=contexto_decidir())
        for campo in ("scope", "contribution"):
            datos = decision()
            datos["children"][1][campo] = marca
            with self.subTest(campo=campo), self.assertRaises(ValueError):
                d.interpretar("decidir", respuesta(datos), contexto=contexto_decidir())
        datos = decision(scope="Valle de [F1].")
        datos["children"][1]["contribution"] = "Delimitar la zona baja de [F2]."
        self.assertEqual(d.interpretar("decidir", respuesta(datos), contexto=contexto_decidir()), datos)

    def test_referencias_externas_ajenas_en_texto_libre(self):
        for referencia in ("https://ejemplo.invalid/mapa", "ht\u200btps://ejemplo.invalid",
                           "doi:10.0000/ficticio"):
            texto = f"Ver {referencia}."
            with self.subTest(referencia=referencia, fase="proponer"), self.assertRaises(ValueError):
                d.interpretar("proponer", respuesta(original(assumptions=[texto])), contexto=BASE)
            comentario = critica(evidence=texto)
            with self.subTest(referencia=referencia, fase="criticar"), self.assertRaises(ValueError):
                d.interpretar("criticar", respuesta(comentario), contexto=abierto(own_sequence=1))
            with self.subTest(referencia=referencia, fase="decidir"), self.assertRaises(ValueError):
                d.decidir(contexto_decidir([comentario]))
            with self.subTest(referencia=referencia, campo="disenso"), self.assertRaises(ValueError):
                d.interpretar("decidir", respuesta(decision(dissent=[texto])), contexto=contexto_decidir())

    def test_antecedente_literal_con_enlace_se_puede_citar(self):
        fuente = "[Fase de campo 2] Mapa simulado en https://ejemplo.invalid/mapa"
        ctx = dict(BASE, background=[fuente])
        for cita in (fuente, "[F1]"):
            propuesta = original(sources=[cita])
            with self.subTest(cita=cita):
                self.assertEqual(d.interpretar("proponer", respuesta(propuesta), contexto=ctx), propuesta)

    def test_indice_mal_formado_no_es_un_rotulo_literal(self):
        fuente = "Mapa [Fnn99]"
        with self.assertRaises(ValueError):
            d.interpretar("proponer", respuesta(original(sources=[fuente])),
                          contexto=dict(BASE, background=[fuente]))


EXTERNAS = ("ftp://ejemplo.invalid/informe", "FTP://ejemplo.invalid/informe", "sftp://ejemplo.invalid/a",
            "file:///tmp/ficticio.txt", "gopher://ejemplo.invalid", "f\u200btp://ejemplo.invalid/informe",
            "\uff46\uff54\uff50\uff1a\uff0f\uff0fejemplo.invalid/informe", "//ejemplo.invalid/informe",
            "mailto:equipo@ejemplo.invalid", "urn:ficticio:informe", "www.ejemplo.invalid",
            "10.0000/ficticio")


class EnlacesDeCualquierEsquemaP02(unittest.TestCase):
    """Regresión: ftp:// y otros esquemas no eluden el cotejo con background en ninguna fase."""

    def test_proponer(self):
        for enlace in EXTERNAS:
            texto = f"Ver {enlace}."
            propuesta = original()
            propuesta["activities"][0]["criterion"] = f"Tabla contrastada con {enlace}."
            for caso in (original(assumptions=[texto]), original(sources=[enlace]), propuesta,
                         {"human_help": f"Revisar {enlace}."}):
                with self.subTest(enlace=enlace, caso=caso), self.assertRaises(ValueError):
                    d.interpretar("proponer", respuesta(caso), contexto=copy.deepcopy(BASE))

    def test_criticar(self):
        for enlace in EXTERNAS:
            texto = f"Según {enlace} hay dos zonas."
            for caso in (critica(evidence=texto), critica(reason=f"Falta separar estaciones, {enlace}."),
                         {"human_help": f"Revisar {enlace}."}):
                with self.subTest(enlace=enlace, caso=caso), self.assertRaises(ValueError):
                    d.interpretar("criticar", respuesta(caso), contexto=abierto(own_sequence=1))
            ctx = abierto(own_sequence=2)
            ctx["proposals"][0]["proposal"]["assumptions"] = [texto]
            with self.subTest(enlace=enlace, origen="apertura"), self.assertRaises(ValueError):
                d.criticar(ctx)

    def test_decidir(self):
        for enlace in EXTERNAS:
            texto = f"Ver {enlace}."
            with self.subTest(enlace=enlace, origen="critica previa"), self.assertRaises(ValueError):
                d.decidir(contexto_decidir([critica(evidence=texto)]))
            for caso in (decision(reason=f"El original 1 separa factores, {enlace}."),
                         decision(dissent=[texto]), decision(scope=f"Valle de {enlace}."),
                         {"human_help": f"Revisar {enlace}."}):
                with self.subTest(enlace=enlace, caso=caso), self.assertRaises(ValueError):
                    d.interpretar("decidir", respuesta(caso), contexto=contexto_decidir())

    def test_antecedente_literal_con_ftp_se_admite_solo_literal(self):
        fuente = "Informe ficticio en ftp://ejemplo.invalid/informe"
        ctx = dict(copy.deepcopy(BASE), background=[fuente])
        propuesta = original(sources=[fuente])
        self.assertEqual(d.interpretar("proponer", respuesta(propuesta), contexto=ctx), propuesta)
        abierto_ctx = dict(abierto(own_sequence=1), background=[fuente])
        for item in abierto_ctx["proposals"]:
            item["proposal"]["sources"] = []
        comentario = critica(evidence=fuente)
        self.assertEqual(d.interpretar("criticar", respuesta(comentario), contexto=abierto_ctx), comentario)
        with self.assertRaises(ValueError):
            d.interpretar("proponer", respuesta(original(assumptions=["Ver ftp://ejemplo.invalid/informe."])),
                          contexto=ctx)

    def test_texto_con_horas_y_proporciones_no_es_enlace(self):
        propuesta = original(assumptions=["Registro a las 10:30 en la escala 1:2.", "Nota: revisar y/o comparar."])
        self.assertEqual(d.interpretar("proponer", respuesta(propuesta), contexto=copy.deepcopy(BASE)), propuesta)


CRITERIOS = "servidor.investigacion.criterios"
MOTOR = "servidor.investigacion.motor"


def _validar_ficticio(assessment, reasons):
    claves = {"unidad", "alcance"}
    if (type(assessment) is not dict or set(assessment) != claves
            or type(reasons) is not dict or set(reasons) != claves):
        raise ValueError("Condiciones ajenas.")
    return dict(assessment), dict(reasons)


@contextlib.contextmanager
def catalogo(modulo):
    """Sustituir criterios (None = ausente) y forzar que motor se importe de nuevo.

    Restaura sys.modules y los atributos del paquete al salir.
    """
    import servidor.investigacion as paquete

    previos = {nombre: getattr(paquete, nombre) for nombre in ("motor", "criterios") if hasattr(paquete, nombre)}
    condiciones = d._descubrir(modulo) if modulo is not None else ()
    try:
        with mock.patch.dict(sys.modules, {CRITERIOS: modulo}), \
                mock.patch.object(d, "condiciones_atomicidad", return_value=condiciones):
            sys.modules.pop(MOTOR, None)
            yield
    finally:
        for nombre in ("motor", "criterios"):
            if nombre in previos:
                setattr(paquete, nombre, previos[nombre])
            elif hasattr(paquete, nombre):
                delattr(paquete, nombre)


def criterios_disponibles():
    modulo = types.ModuleType(CRITERIOS)
    modulo.validate_atomicity = _validar_ficticio
    modulo.CONDICIONES = (("unidad", "Un único resultado."), ("alcance", "Una zona delimitada."))
    return modulo


def divisiones():
    """Casos de división válidos e inválidos, comunes a ambos caminos."""
    indexada = {k: v for k, v in hija(general_objective="Aislar la altitud.").items()
                if k not in ("text", "contribution")} | {"branch_index": 0}
    sin_supuestos = hija()
    del sin_supuestos["assumptions"]
    return (
        ("valida", decision(), contexto_decidir(), True),
        ("rama", decision(children=[indexada, hija()]), contexto_decidir(), True),
        ("una hija", decision(children=[hija()]), contexto_decidir(), False),
        ("rama ajena", decision(children=[dict(indexada, branch_index=5), hija()]), contexto_decidir(), False),
        ("rama repetida", decision(children=[indexada, dict(indexada, general_objective="Otra meta.")]),
         contexto_decidir(), False),
        ("rama de otro original", decision(selected=2, children=[indexada, hija()]), contexto_decidir(), False),
        ("campo extra", decision(extra="x"), contexto_decidir(), False),
        ("hija incompleta", decision(children=[sin_supuestos, hija(text="Otra?", general_objective="Otra.")]),
         contexto_decidir(), False),
        ("division y evaluacion", decision(assessment={"unidad": True}, assessment_reasons={"unidad": "Sí."}),
         contexto_decidir(), False),
        ("refutacion sin disenso", decision(), contexto_decidir([critica(action="refutar")]), False),
        ("refutacion con disenso", decision(dissent=["Se mantiene la objeción."]),
         contexto_decidir([critica(action="refutar")]), True),
        ("circular", decision(children=[hija(), hija()]), contexto_decidir(), False),
        ("sin criterios de cierre", decision(closure_criteria=[]), contexto_decidir(), False),
    )


class DependenciaDelCatalogoP02(unittest.TestCase):
    """Regresión: dividir sin criterios no termina en ModuleNotFoundError."""

    def test_mensaje_sin_catalogo_admite_dividir_y_ayuda(self):
        with catalogo(None):
            system = d.decidir(contexto_decidir())[0]["content"]
        self.assertIn("children", system)
        self.assertIn("human_help", system)
        self.assertNotIn("assessment", system)

    def test_division_sin_catalogo(self):
        with catalogo(None):
            for nombre, datos, ctx, valida in divisiones():
                with self.subTest(caso=nombre):
                    if valida:
                        self.assertEqual(d.interpretar("decidir", respuesta(datos), contexto=ctx), datos)
                    else:
                        with self.assertRaises(ValueError):
                            d.interpretar("decidir", respuesta(datos), contexto=ctx)

    def test_evaluacion_sin_catalogo_se_rechaza_con_valueerror(self):
        datos = {k: v for k, v in decision().items() if k != "children"}
        datos.update(assessment={"unidad": True}, assessment_reasons={"unidad": "Un único conteo."})
        with catalogo(None):
            with self.assertRaises(ValueError):
                d.interpretar("decidir", respuesta(datos), contexto=contexto_decidir())
            with self.assertRaises(ValueError):
                d._step(datos, {1: validate_proposal(original())}, [])

    def test_division_con_catalogo_disponible_usa_el_motor(self):
        with catalogo(criterios_disponibles()):
            for nombre, datos, ctx, valida in divisiones():
                with self.subTest(caso=nombre):
                    if valida:
                        self.assertEqual(d.interpretar("decidir", respuesta(datos), contexto=ctx), datos)
                    else:
                        with self.assertRaises(ValueError):
                            d.interpretar("decidir", respuesta(datos), contexto=ctx)
            self.assertIn(MOTOR, sys.modules)

    def test_evaluacion_con_catalogo_disponible(self):
        base = {k: v for k, v in decision().items() if k != "children"}
        motivos = {"unidad": "Un único conteo ficticio.", "alcance": "Una zona simulada."}
        with catalogo(criterios_disponibles()):
            originales = {1: validate_proposal(original()), 2: validate_proposal(original(branches=[]))}
            for valores, paso in (({"unidad": True, "alcance": True}, "atomic"),
                                  ({"unidad": False, "alcance": True}, "reconsider")):
                datos = dict(base, assessment=valores, assessment_reasons=motivos)
                with self.subTest(paso=paso):
                    self.assertEqual(d.interpretar("decidir", respuesta(datos), contexto=contexto_decidir()), datos)
                    self.assertEqual(d._step(datos, originales, [critica()]), paso)
            incompleta = dict(base, assessment={"unidad": True}, assessment_reasons={"unidad": "Un conteo."})
            with self.assertRaises(ValueError):
                d.interpretar("decidir", respuesta(incompleta), contexto=contexto_decidir())

    def test_replica_local_coincide_con_el_motor(self):
        resultados = {}
        for nombre_catalogo, modulo in (("ausente", None), ("disponible", criterios_disponibles())):
            with catalogo(modulo):
                for nombre, datos, ctx, _ in divisiones():
                    try:
                        d.interpretar("decidir", respuesta(datos), contexto=ctx)
                        resultados.setdefault(nombre, {})[nombre_catalogo] = "aceptada"
                    except ValueError:
                        resultados.setdefault(nombre, {})[nombre_catalogo] = "rechazada"
        for nombre, por_catalogo in resultados.items():
            with self.subTest(caso=nombre):
                self.assertEqual(por_catalogo["ausente"], por_catalogo["disponible"])

    def test_otro_fallo_de_importacion_no_se_oculta(self):
        with catalogo(criterios_disponibles()), mock.patch.dict(sys.modules, {"kit.nucleo.propuestas": None}):
            with self.assertRaises(ModuleNotFoundError):
                d.interpretar("decidir", respuesta(decision()), contexto=contexto_decidir())


class IntegracionDeCitasP02(unittest.TestCase):
    def test_citas_entre_palabras_y_dentro_de_otra_no_crean_una_rama(self):
        repetida = BASE["question"].replace("del arbusto", "del[F1]arbusto").replace("Zeta", "Ze[F2]ta")
        rama = dict(text=repetida, contribution="Examinar el valle simulado.")
        with self.assertRaisesRegex(ValueError, "circular"):
            d.interpretar("proponer", respuesta(original(branches=[rama])), contexto=BASE)

        datos = decision()
        datos["children"][1]["text"] = hija()["text"].replace(
            "florece", "flo[F1]rece").replace("zona alta", "zona[F2]alta")
        with self.assertRaisesRegex(ValueError, "circular"):
            d.interpretar("decidir", respuesta(datos), contexto=contexto_decidir())

    def test_alternativas_con_desigualdades_opuestas_y_palabras_distintas(self):
        ramas = [dict(text=pregunta, contribution="Comparar umbrales ficticios.") for pregunta in (
            "¿La altitud es > 200 [F1]?", "¿La altitud es < 200 [F1]?",
            "¿Cuándo florece Zeta Azul?", "¿Cuándo florece Zetaazul?",
        )]
        datos = original(branches=ramas)
        self.assertEqual(d.interpretar("proponer", respuesta(datos), contexto=BASE), datos)
        ramas.append(dict(text="¿La altitud es>200?", contribution="Examinar la misma cota."))
        with self.assertRaisesRegex(ValueError, "circular"):
            d.interpretar("proponer", respuesta(datos), contexto=BASE)

    def test_una_cita_no_habilita_una_referencia_externa(self):
        for fuente in ("https:/[F1]/ejemplo.invalid", "www[F1].ejemplo.invalid", "10.00[F2]00/informe",
                       "mail[F1]to:equipo@ejemplo.invalid"):
            comentario = critica(evidence=f"Ver {fuente}.")
            with self.subTest(fuente=fuente, fase="criticar"), self.assertRaises(ValueError):
                d.interpretar("criticar", respuesta(comentario), contexto=abierto(own_sequence=1))
            with self.subTest(fuente=fuente, fase="decidir"), self.assertRaises(ValueError):
                d.decidir(contexto_decidir([comentario]))


class CitasNumericasP02(unittest.TestCase):
    def test_critica_y_decision_cotejan_cada_indice_con_los_antecedentes(self):
        for marca in ("[99]", "[0]", "[3]", "［９９］", "[9\u200b9]", "[9 9]", "[99[F1]]", "[F1] y [99]"):
            comentario = critica(evidence=f"Según {marca} hay dos zonas.")
            with self.subTest(marca=marca, fase="criticar"), self.assertRaisesRegex(ValueError, "Referencia"):
                d.interpretar("criticar", respuesta(comentario), contexto=abierto(own_sequence=1))
            with self.subTest(marca=marca, fase="historial"), self.assertRaisesRegex(ValueError, "Referencia"):
                d.decidir(contexto_decidir([comentario]))
            for datos in (decision(reason=f"Separar zonas según {marca}."),
                          decision(dissent=[f"Queda por verificar el mapa de {marca}."])):
                with self.subTest(marca=marca, fase="decidir", datos=datos), self.assertRaisesRegex(
                        ValueError, "Referencia"):
                    d.interpretar("decidir", respuesta(datos), contexto=contexto_decidir())

    def test_secuencia_del_original_no_concede_un_indice_de_antecedente(self):
        ctx = abierto(own_sequence=1)
        ctx["proposals"][1]["sequence"] = 99
        for texto in ("Según [99]", "Según [99"):
            with self.subTest(texto=texto), self.assertRaisesRegex(ValueError, "Referencia"):
                d.interpretar("criticar", respuesta(critica(target=99, evidence=texto)), contexto=ctx)
        comentario = critica(target=99, evidence="Según [2] hay 99 puntos de observación.")
        self.assertEqual(d.interpretar("criticar", respuesta(comentario), contexto=ctx), comentario)

    def test_cita_valida_no_sustituye_un_criterio_ni_crea_otra_hija(self):
        datos = decision(reason="Separar las dos zonas del mapa [2].")
        self.assertEqual(d.interpretar("decidir", respuesta(datos), contexto=contexto_decidir()), datos)
        with self.assertRaises(ValueError):
            d.interpretar("decidir", respuesta(decision(closure_criteria=["[1]"])), contexto=contexto_decidir())
        datos["children"][1]["text"] = hija()["text"] + " [1]"
        with self.assertRaisesRegex(ValueError, "circular"):
            d.interpretar("decidir", respuesta(datos), contexto=contexto_decidir())

    def test_cita_ajena_en_literal_original_o_ayuda(self):
        fuente = "Cuaderno ficticio [99]"
        ctx = dict(BASE, background=[fuente])
        for datos in (original(sources=[fuente]), original(assumptions=["Según [99] hay nieve."]),
                      {"human_help": "¿Quién puede confirmar el dato de [99]?"}):
            with self.subTest(datos=datos), self.assertRaisesRegex(ValueError, "Referencia"):
                d.interpretar("proponer", respuesta(datos), contexto=ctx)

    def test_la_notacion_en_prosa_conserva_el_formato_de_sources(self):
        datos = original(assumptions=["El mapa [2] incluye ambas laderas."], sources=["[F2]"])
        self.assertEqual(d.interpretar("proponer", respuesta(datos), contexto=BASE), datos)
        with self.assertRaises(ValueError):
            d.interpretar("proponer", respuesta(dict(datos, sources=["[2]"])), contexto=BASE)


class CitasAgrupadasP02(unittest.TestCase):
    def test_cada_indice_de_la_critica_y_la_decision_debe_existir(self):
        for marca in ("[1, 99]", "[99; 2]", "[1–99]", "[0-2]", "[1, F99]", "[1, 2, 9\u200b9]", "［１，９９］"):
            comentario = critica(evidence=f"Según {marca} hay dos zonas.")
            with self.subTest(marca=marca, fase="criticar"), self.assertRaisesRegex(ValueError, "Referencia"):
                d.interpretar("criticar", respuesta(comentario), contexto=abierto(own_sequence=1))
            with self.subTest(marca=marca, fase="historial"), self.assertRaisesRegex(ValueError, "Referencia"):
                d.decidir(contexto_decidir([comentario]))
            datos = decision(reason=f"Separar las dos zonas descritas en {marca}.")
            with self.subTest(marca=marca, fase="decidir"), self.assertRaisesRegex(ValueError, "Referencia"):
                d.interpretar("decidir", respuesta(datos), contexto=contexto_decidir())

    def test_citas_disponibles_no_sustituyen_contenido_ni_distinguen_hijas(self):
        for marca in ("[1, 2]", "[2; 1]", "[1–2]"):
            with self.subTest(marca=marca):
                comentario = critica(evidence=f"El cuaderno y el mapa {marca} distinguen dos zonas.")
                self.assertEqual(d.interpretar("criticar", respuesta(comentario),
                                               contexto=abierto(own_sequence=1)), comentario)
                with self.assertRaises(ValueError):
                    d.interpretar("decidir", respuesta(decision(closure_criteria=[marca])),
                                  contexto=contexto_decidir())
                datos = decision()
                datos["children"][1]["text"] = hija()["text"] + " " + marca
                with self.assertRaisesRegex(ValueError, "circular"):
                    d.interpretar("decidir", respuesta(datos), contexto=contexto_decidir())

    def test_intervalos_con_signo_conservan_los_limites_de_cada_alternativa(self):
        ramas = [dict(text=f"¿La temperatura cae en {intervalo}?", contribution="Contrastar el límite inferior.")
                 for intervalo in ("[-5, 5]", "[-2, 5]")]
        datos = original(branches=ramas)
        self.assertEqual(d.interpretar("proponer", respuesta(datos), contexto=BASE), datos)
        ramas[1]["text"] = "¿La temperatura cae en [−5, 5] según el mapa?"
        ctx = dict(BASE, question="¿La temperatura cae en [-5, 5] según el mapa?")
        with self.assertRaisesRegex(ValueError, "circular"):
            d.interpretar("proponer", respuesta(datos), contexto=ctx)


class SignosNumericosP02(unittest.TestCase):
    def test_un_guion_entre_palabras_no_basta_para_subdividir(self):
        ctx = dict(BASE, question="¿Cómo varía la floración de norte a sur?")
        rama = dict(text="¿Cómo varía la floración de norte-a-sur?", contribution="Examinar el eje del valle.")
        with self.assertRaisesRegex(ValueError, "circular"):
            d.interpretar("proponer", respuesta(original(branches=[rama])), contexto=ctx)

    def test_ramas_con_temperaturas_distintas_conservan_el_signo(self):
        ramas = [dict(text=f"¿La temperatura es {valor}?", contribution="Contrastar el umbral ficticio.")
                 for valor in ("-5", "5")]
        datos = original(branches=ramas)
        self.assertEqual(d.interpretar("proponer", respuesta(datos), contexto=BASE), datos)
        for variante in ("-5", "−5", "- 5", "-[F1]5"):
            ctx = dict(BASE, question=f"¿La temperatura es {variante}?")
            with self.subTest(variante=variante), self.assertRaisesRegex(ValueError, "circular"):
                d.interpretar("proponer", respuesta(datos), contexto=ctx)

    def test_hijas_distinguen_valores_opuestos_pero_no_variaciones_tipograficas(self):
        datos = decision()
        negativa, positiva = datos["children"]
        negativa["text"] = "¿La temperatura es -5?"
        positiva["text"] = "¿La temperatura es 5?"
        self.assertEqual(d.interpretar("decidir", respuesta(datos), contexto=contexto_decidir()), datos)
        positiva["text"] = "¿La temperatura es −5 [2]?"
        with self.assertRaisesRegex(ValueError, "circular"):
            d.interpretar("decidir", respuesta(datos), contexto=contexto_decidir())


class LocalizadoresBibliograficosP02(unittest.TestCase):
    def test_indice_ajeno_con_localizador_en_critica_historial_y_decision(self):
        for marca in ("[99, p. 3]", "[0, pp. 3–5]", "[9\u200b9, pág. 1]", "［９９，ｐ．３］",
                      "[1, 99, p. 2]", "[1, p. 3; 99, cap. 2]", "[99, p. 3"):
            texto = f"Según {marca} hay dos zonas."
            comentario = critica(evidence=texto)
            with self.subTest(marca=marca, fase="criticar"), self.assertRaisesRegex(ValueError, "Referencia"):
                d.interpretar("criticar", respuesta(comentario), contexto=abierto(own_sequence=1))
            with self.subTest(marca=marca, fase="historial"), self.assertRaisesRegex(ValueError, "Referencia"):
                d.decidir(contexto_decidir([comentario]))
            with self.subTest(marca=marca, fase="decidir"), self.assertRaisesRegex(ValueError, "Referencia"):
                d.interpretar("decidir", respuesta(decision(reason=texto)), contexto=contexto_decidir())

    def test_la_pagina_no_es_otro_indice(self):
        for marca in ("[1, p. 99]", "[2, págs. 3–5]", "[1, p. 3; 2, § 4]"):
            with self.subTest(marca=marca):
                texto = f"Separar las laderas documentadas en {marca}."
                comentario = critica(evidence=texto)
                self.assertEqual(d.interpretar("criticar", respuesta(comentario),
                                               contexto=abierto(own_sequence=1)), comentario)
                datos = decision(reason=texto)
                self.assertEqual(d.interpretar("decidir", respuesta(datos),
                                               contexto=contexto_decidir([comentario])), datos)

    def test_el_localizador_no_justifica_ni_distingue_una_hija(self):
        with self.assertRaises(ValueError):
            d.interpretar("criticar", respuesta(critica(reason="[1, p. 3]")), contexto=abierto(own_sequence=1))
        datos = decision()
        datos["children"][1]["text"] = hija()["text"] + " [2, p. 3]"
        with self.assertRaisesRegex(ValueError, "circular"):
            d.interpretar("decidir", respuesta(datos), contexto=contexto_decidir())


class IntervalosPositivosP02(unittest.TestCase):
    def test_los_dos_limites_distinguen_alternativas(self):
        for inicio in ("¿La temperatura cae en", "¿La temperatura está en el intervalo", "¿T ∈"):
            ramas = [dict(text=f"{inicio} {limites}?", contribution="Contrastar bandas de temperatura.")
                     for limites in ("[5, 10]", "[6, 10]", "[5, 11]")]
            datos = original(branches=ramas)
            with self.subTest(inicio=inicio):
                self.assertEqual(d.interpretar("proponer", respuesta(datos), contexto=BASE), datos)
                contexto = dict(BASE, question=f"{inicio} [5,10] [1, p. 3]?")
                with self.assertRaisesRegex(ValueError, "circular"):
                    d.interpretar("proponer", respuesta(datos), contexto=contexto)

    def test_los_limites_se_conservan_aunque_coincidan_con_indices_validos(self):
        datos = decision()
        primera, segunda = datos["children"]
        primera["text"] = "¿T ∈ [1, 2]?"
        segunda["text"] = "¿T ∈ [2, 3]?"
        contexto = dict(contexto_decidir(), background=[*BASE["background"], "Registro ficticio C"])
        self.assertEqual(d.interpretar("decidir", respuesta(datos), contexto=contexto), datos)
        segunda["text"] = "¿T ∈ [1,2] según [2]?"
        primera["text"] = "¿T ∈ [1, 2] según [1]?"
        with self.assertRaisesRegex(ValueError, "circular"):
            d.interpretar("decidir", respuesta(datos), contexto=contexto)

    def test_intervalo_y_cita_agrupada_en_el_mismo_texto(self):
        contexto = abierto(own_sequence=1)
        texto = "Según [1, 2] la temperatura cae en [5, 10]."
        comentario = critica(evidence=texto)
        self.assertEqual(d.interpretar("criticar", respuesta(comentario), contexto=contexto), comentario)
        for evidencia in ("Según [5, 10] la temperatura cae en [5, 10].",
                          "El intervalo [5, 10] figura en [5, 10].",
                          "La temperatura cae en [99, p. 3]."):
            with self.subTest(evidencia=evidencia), self.assertRaisesRegex(ValueError, "Referencia"):
                d.interpretar("criticar", respuesta(critica(evidence=evidencia)), contexto=contexto)


class LocalizadoresEIntervalosP02(unittest.TestCase):
    def test_dos_puntos_separan_el_indice_de_la_pagina(self):
        for marca in ("[99:3]", "[1:8; 99:3]", "［９９：３］"):
            texto = f"El mapa {marca} distingue dos zonas."
            comentario = critica(evidence=texto)
            with self.subTest(marca=marca, fase="criticar"), self.assertRaisesRegex(ValueError, "Referencia"):
                d.interpretar("criticar", respuesta(comentario), contexto=abierto(own_sequence=1))
            with self.subTest(marca=marca, fase="historial"), self.assertRaisesRegex(ValueError, "Referencia"):
                d.decidir(contexto_decidir([comentario]))
            with self.subTest(marca=marca, fase="decidir"), self.assertRaisesRegex(ValueError, "Referencia"):
                d.interpretar("decidir", respuesta(decision(reason=texto)), contexto=contexto_decidir())

        comentario = critica(evidence="El mapa [2:99–101] distingue dos zonas.")
        self.assertEqual(d.interpretar("criticar", respuesta(comentario), contexto=abierto(own_sequence=1)),
                         comentario)
        datos = decision(reason="Separar las dos zonas del mapa [2:99].")
        ctx = contexto_decidir([comentario])
        self.assertEqual(d.interpretar("decidir", respuesta(datos), contexto=ctx), datos)
        datos["children"][1]["text"] = hija()["text"] + " [2:99]"
        with self.assertRaisesRegex(ValueError, "circular"):
            d.interpretar("decidir", respuesta(datos), contexto=ctx)

    def test_conservar_cada_intervalo_al_comparar_alternativas(self):
        ramas = [dict(text=f"¿Qué cambia entre los intervalos [5, 10] y {otro}?",
                      contribution="Delimitar la segunda franja.")
                 for otro in ("[11, 15]", "[11, 16]")]
        datos = original(branches=ramas)
        self.assertEqual(d.interpretar("proponer", respuesta(datos), contexto=BASE), datos)
        ctx = dict(BASE, question="¿Qué cambia entre los intervalos [5,10] y [11,15] [1:9]?")
        with self.assertRaisesRegex(ValueError, "circular"):
            d.interpretar("proponer", respuesta(datos), contexto=ctx)

    def test_la_serie_termina_antes_de_una_cita(self):
        ctx = abierto(own_sequence=1)
        texto = "La temperatura cae en [-5, 0], [1, 4] o [5, 10] según "
        comentario = critica(evidence=texto + "[1, 2].")
        self.assertEqual(d.interpretar("criticar", respuesta(comentario), contexto=ctx), comentario)
        for marca in ("[1, 99]", "[1, 2] y [5, 10]", "[99:3]"):
            with self.subTest(marca=marca), self.assertRaisesRegex(ValueError, "Referencia"):
                d.interpretar("criticar", respuesta(critica(evidence=texto + marca)), contexto=ctx)


class ContextoMatematicoP02(unittest.TestCase):
    """Una frase que localiza evidencia no convierte una cita agrupada en intervalo."""

    def test_localizar_evidencia_no_crea_un_intervalo(self):
        for texto in ("La evidencia está en [1, 99].", "Los datos están en [1, 99].",
                      "La evidencia se encuentra en [1, 99].", "La evidencia se sitúa en [1, 99].",
                      "La evidencia cae en [1, 99].", "La prueba pertenece a [1, 99].",
                      "El dato figura dentro de [1, 99].", "La evidencia de temperatura cae en [1, 99].",
                      "La evidencia de la temperatura está en [1, 99].", "La temperatura está en [1, 99].",
                      "La evidencia del intervalo de [1, 99].", "La evidencia es firme y cae en [1, 99].",
                      "La evidencia esta\u0301 en ［１，９９］."):
            comentario = critica(evidence=texto)
            with self.subTest(texto=texto, fase="criticar"), self.assertRaisesRegex(ValueError, "Referencia"):
                d.interpretar("criticar", respuesta(comentario), contexto=abierto(own_sequence=1))
            with self.subTest(texto=texto, fase="historial"), self.assertRaisesRegex(ValueError, "Referencia"):
                d.decidir(contexto_decidir([comentario]))
            for datos in (decision(reason=texto), decision(dissent=[texto])):
                with self.subTest(texto=texto, fase="decidir", datos=datos), self.assertRaisesRegex(
                        ValueError, "Referencia"):
                    d.interpretar("decidir", respuesta(datos), contexto=contexto_decidir())

    def test_la_misma_frase_admite_antecedentes_disponibles(self):
        comentario = critica(evidence="La evidencia está en [1, 2].")
        self.assertEqual(d.interpretar("criticar", respuesta(comentario), contexto=abierto(own_sequence=1)),
                         comentario)

    def test_contextos_inequivocos(self):
        for texto in ("El intervalo [5, 10] no cubre el invierno.", "Se cumple T ∈ [5, 10].",
                      "Según [2] la temperatura media cae en [5, 10].", "Se observa que la altitud cae en [5, 10].",
                      "El rango abierto ]5, 10[ frente a 3 zonas.", "Se cumple T ∈ [0,5; 1,5]."):
            comentario = critica(evidence=texto)
            with self.subTest(texto=texto):
                self.assertEqual(d.interpretar("criticar", respuesta(comentario),
                                               contexto=abierto(own_sequence=1)), comentario)

    def test_un_extremo_abierto_no_oculta_una_cita(self):
        for marca in ("[F99]", "[99]", "[ F 99]", "[F99", " [1, 99]", " según [99]"):
            with self.subTest(marca=marca), self.assertRaisesRegex(ValueError, "Referencia"):
                d.interpretar("criticar", respuesta(critica(evidence=f"Se cumple T ∈ ]5, 10{marca}")),
                              contexto=abierto(own_sequence=1))


class ExtremosDeIntervalosP02(unittest.TestCase):
    """Abierto, cerrado y semiabierto son alternativas distintas."""

    def test_cada_extremo_distingue_alternativas(self):
        for inicio in ("¿T ∈", "¿La temperatura cae en", "¿La temperatura está en el intervalo"):
            datos = original(branches=[dict(text=f"{inicio} {limites}?", contribution="Contrastar los extremos.")
                                       for limites in ("[5, 10]", "(5, 10)", "[5, 10)", "(5, 10]")])
            with self.subTest(inicio=inicio):
                self.assertEqual(d.interpretar("proponer", respuesta(datos), contexto=BASE), datos)

    def test_notaciones_equivalentes_siguen_siendo_circulares(self):
        for limites, variantes in (("[5, 10]", ("[5,10]", "[ 5 , 10 ] [1]", "[5; 10]")),
                                   ("(5, 10)", ("(5,10)", "]5, 10[", "（5, 10）")),
                                   ("[5, 10)", ("[5,10)", "[5, 10[")),
                                   ("(5, 10]", ("(5,10] [F2]", "]5, 10]"))):
            datos = original(branches=[dict(text=f"¿T ∈ {limites}?", contribution="Contrastar los extremos.")])
            for variante in variantes:
                ctx = dict(BASE, question=f"¿T ∈ {variante}?")
                with self.subTest(limites=limites, variante=variante), self.assertRaisesRegex(
                        ValueError, "circular"):
                    d.interpretar("proponer", respuesta(datos), contexto=ctx)

    def test_hijas_y_series_conservan_los_extremos(self):
        datos = decision()
        primera, segunda = datos["children"]
        primera["text"] = "¿Qué cambia entre los intervalos [0, 5] y [5, 10]?"
        segunda["text"] = "¿Qué cambia entre los intervalos [0, 5] y (5, 10]?"
        self.assertEqual(d.interpretar("decidir", respuesta(datos), contexto=contexto_decidir()), datos)
        segunda["text"] = "¿Qué cambia entre los intervalos [0,5] y [5,10] según [2]?"
        primera["text"] = "¿Qué cambia entre los intervalos [0, 5] y [5, 10] según [1]?"
        with self.assertRaisesRegex(ValueError, "circular"):
            d.interpretar("decidir", respuesta(datos), contexto=contexto_decidir())

    def test_decimales_e_infinito_conservan_cada_limite(self):
        datos = original(branches=[dict(text=f"¿T ∈ {limites}?", contribution="Contrastar los extremos.")
                                   for limites in ("[0.5, 1]", "(0.5, 1]", "[0, 5.1]", "[0, ∞)", "(0, ∞)",
                                                   "(-∞, 0]", "(-∞, 0)")])
        self.assertEqual(d.interpretar("proponer", respuesta(datos), contexto=BASE), datos)


class IntervalosConCitasP02(unittest.TestCase):
    def test_citar_tras_el_extremo_abierto_no_crea_otra_rama(self):
        for intervalo, equivalente in (("]5, 10[", "(5, 10)"), ("[5, 10[", "[5, 10)")):
            for cita in (" [F1]", "[2, p. 99]"):
                rama = dict(text=f"¿T ∈ {intervalo}{cita}?", contribution="Contrastar la franja simulada.")
                datos = original(branches=[rama])
                with self.subTest(intervalo=intervalo, cita=cita):
                    self.assertEqual(d.interpretar("proponer", respuesta(datos), contexto=BASE), datos)
                    with self.assertRaisesRegex(ValueError, "circular"):
                        d.interpretar("proponer", respuesta(datos),
                                      contexto=dict(BASE, question=f"¿T ∈ {equivalente}?"))

    def test_cada_operacion_conserva_los_extremos_del_segundo_intervalo(self):
        for operacion in ("∪", "∩"):
            datos = decision()
            primera, segunda = datos["children"]
            primera["text"] = f"¿T ∈ [5, 10[ {operacion} [8, 15]?"
            segunda["text"] = f"¿T ∈ [5, 10[ {operacion} (8, 15]?"
            with self.subTest(operacion=operacion):
                self.assertEqual(d.interpretar("decidir", respuesta(datos), contexto=contexto_decidir()), datos)
                segunda["text"] = f"¿T ∈ [5,10){operacion}[8,15] [2]?"
                with self.assertRaisesRegex(ValueError, "circular"):
                    d.interpretar("decidir", respuesta(datos), contexto=contexto_decidir())

    def test_cotejar_la_cita_separada_del_extremo_abierto(self):
        for marca in ("[1, 99]", "[99, p. 3]", "[F99]"):
            texto = f"La temperatura cae en ]5, 10[ {marca}."
            comentario = critica(evidence=texto)
            with self.subTest(marca=marca, fase="criticar"), self.assertRaisesRegex(ValueError, "Referencia"):
                d.interpretar("criticar", respuesta(comentario), contexto=abierto(own_sequence=1))
            with self.subTest(marca=marca, fase="historial"), self.assertRaisesRegex(ValueError, "Referencia"):
                d.decidir(contexto_decidir([comentario]))
            with self.subTest(marca=marca, fase="decidir"), self.assertRaisesRegex(ValueError, "Referencia"):
                d.interpretar("decidir", respuesta(decision(reason=texto)), contexto=contexto_decidir())


class LocalizadoresEntreParentesisP02(unittest.TestCase):
    def test_indice_ajeno_en_critica_historial_y_decision(self):
        for marca in ("[99 (p. 3)]", "[99(p. 3)]", "[99, (p. 3)]", "[1 (p. 3); 99 (p. 2)]",
                      "[1 (p. 3), 99 (p. 2)]", "[1, 99 (págs. 3–5)]", "［９９ （ｐ． ３）］",
                      "[9\u200b9 (p. 3)]", "[99 (véase p. 3)]", "[99 (p. 3)"):
            texto = f"Según {marca} hay dos zonas."
            comentario = critica(evidence=texto)
            with self.subTest(marca=marca, fase="criticar"), self.assertRaisesRegex(ValueError, "Referencia"):
                d.interpretar("criticar", respuesta(comentario), contexto=abierto(own_sequence=1))
            with self.subTest(marca=marca, fase="historial"), self.assertRaisesRegex(ValueError, "Referencia"):
                d.decidir(contexto_decidir([comentario]))
            for datos in (decision(reason=texto), decision(dissent=[texto])):
                with self.subTest(marca=marca, fase="decidir", datos=datos), self.assertRaisesRegex(
                        ValueError, "Referencia"):
                    d.interpretar("decidir", respuesta(datos), contexto=contexto_decidir())

    def test_la_pagina_entre_parentesis_no_es_un_indice(self):
        for marca in ("[2 (p. 99)]", "[1, 2 (págs. 3–5)]", "[1 (p. 3), 2 (§ 4)]", "[1 (p. 3); 2 (cap. 7)]"):
            texto = f"Separar las laderas documentadas en {marca}."
            comentario = critica(evidence=texto)
            with self.subTest(marca=marca):
                self.assertEqual(d.interpretar("criticar", respuesta(comentario),
                                               contexto=abierto(own_sequence=1)), comentario)
                datos = decision(reason=texto)
                self.assertEqual(d.interpretar("decidir", respuesta(datos),
                                               contexto=contexto_decidir([comentario])), datos)

    def test_no_justifica_ni_distingue_una_hija(self):
        with self.assertRaises(ValueError):
            d.interpretar("criticar", respuesta(critica(reason="[1 (p. 3)]")), contexto=abierto(own_sequence=1))
        datos = decision()
        datos["children"][1]["text"] = hija()["text"] + " [2 (p. 3)]"
        with self.assertRaisesRegex(ValueError, "circular"):
            d.interpretar("decidir", respuesta(datos), contexto=contexto_decidir())


class CitasAntesDelIntervaloP02(unittest.TestCase):
    """Una cita entre el contexto matemático y el intervalo no oculta sus límites."""

    def circular(self, pregunta, repetida):
        rama = dict(text=repetida, contribution="Contrastar la franja simulada.")
        with self.subTest(repetida=repetida, fase="proponer"), self.assertRaisesRegex(ValueError, "circular"):
            d.interpretar("proponer", respuesta(original(branches=[rama])), contexto=dict(BASE, question=pregunta))
        datos = decision()
        datos["children"][0]["text"] = repetida
        with self.subTest(repetida=repetida, fase="decidir"), self.assertRaisesRegex(ValueError, "circular"):
            d.interpretar("decidir", respuesta(datos), contexto=dict(contexto_decidir(), question=pregunta))

    def test_cita_intercalada_no_crea_una_hija(self):
        for inicio in ("¿T ∈", "¿Qué cambia en el intervalo", "¿La temperatura cae en"):
            for cita in ("[F1]", "[2]", "[F1] [2]", "[1, p. 3]", "[1 (p. 3)]", "[F\u200b1]"):
                self.circular(f"{inicio} [1, 2]?", f"{inicio} {cita} [1, 2]?")
        self.circular("¿Qué cambia en el intervalo [1, 2]?", "¿Qué cambia en el inter[F1]valo [1, 2]?")

    def test_cita_intercalada_en_una_serie(self):
        for repetida in ("¿T ∈ [0, 5] [F1] ∪ [1, 2]?", "¿T ∈ [0, 5] ∪ [F1] [1, 2]?",
                         "¿T ∈ [0, 5] [1, 2] ∪ [1, 2]?"):
            self.circular("¿T ∈ [0, 5] ∪ [1, 2]?", repetida)
        self.circular("¿T ∈ [0, 5] y [1, 2]?", "¿T ∈ [0, 5] [F1] y [1, 2]?")
        # El mismo par también puede continuar una lista de citas.
        self.circular("¿T ∈ [0, 5]?", "¿T ∈ [0, 5] [F1], [1, 2]?")

    def test_limites_distintos_siguen_siendo_alternativas(self):
        ctx = dict(BASE, background=[*BASE["background"], "Registro ficticio C"])
        for inicio in ("¿T ∈", "¿Qué cambia en el intervalo"):
            datos = original(branches=[dict(text=f"{inicio} [F1] {limites}?", contribution="Contrastar extremos.")
                                       for limites in ("[1, 2]", "[2, 3]")])
            with self.subTest(inicio=inicio):
                self.assertEqual(d.interpretar("proponer", respuesta(datos), contexto=ctx), datos)
        datos = original(branches=[dict(text=f"¿T ∈ [F1] {limites}?", contribution="Contrastar extremos.")
                                   for limites in ("[5, 10]", "(5, 10)", "[5, 10)")])
        self.assertEqual(d.interpretar("proponer", respuesta(datos), contexto=BASE), datos)

    def test_solo_un_signo_matematico_exime_del_cotejo(self):
        ctx = abierto(own_sequence=1)
        for texto in ("Se cumple T ∈ [F1] [5, 10].", "Se cumple T ∈ [0, 5] [1, 2] ∪ [5, 10]."):
            comentario = critica(evidence=texto)
            with self.subTest(texto=texto):
                self.assertEqual(d.interpretar("criticar", respuesta(comentario), contexto=ctx), comentario)
        for texto in ("El intervalo [F1] [1, 99].", "La temperatura cae en [F1] [1, 99].",
                      "Se cumple T ∈ [0, 5] [F1] y [1, 99].", "Se cumple T ∈ [F1] [5, 10] [1, 99].",
                      "Se cumple T ∈ [F9] [5, 10]."):
            comentario = critica(evidence=texto)
            with self.subTest(texto=texto, fase="criticar"), self.assertRaisesRegex(ValueError, "Referencia"):
                d.interpretar("criticar", respuesta(comentario), contexto=ctx)
            with self.subTest(texto=texto, fase="historial"), self.assertRaisesRegex(ValueError, "Referencia"):
                d.decidir(contexto_decidir([comentario]))
            with self.subTest(texto=texto, fase="decidir"), self.assertRaisesRegex(ValueError, "Referencia"):
                d.interpretar("decidir", respuesta(decision(reason=texto)), contexto=contexto_decidir())

    def test_cita_agrupada_dentro_del_contexto_no_crea_otra_pregunta(self):
        self.circular("¿La temperatura cae en [1, 2]?", "¿La temperatura [1, 2] cae en [1, 2]?")
        self.circular("¿La temperatura cae en [1, 2]?", "¿La temperatura[1; 2]cae en [1, 2]?")
        self.circular("¿Qué cambia en el intervalo [1, 2]?", "¿Qué cambia en el inter[1, 2]valo [1, 2]?")

    def test_cita_agrupada_conserva_las_alternativas_con_limites_distintos(self):
        ctx = dict(BASE, background=[*BASE["background"], "Registro ficticio C"])
        ramas = [dict(text=f"¿La temperatura [1, 2] cae en {franja}?", contribution="Comparar franjas.")
                 for franja in ("[1, 2]", "[2, 3]", "(1, 2]", "[1, 2)")]
        propuesta = original(branches=ramas)
        self.assertEqual(d.interpretar("proponer", respuesta(propuesta), contexto=ctx), propuesta)


class CitasConConjuncionP02(unittest.TestCase):
    def test_cotejar_cada_antecedente_incluso_con_localizador(self):
        for texto in ("Según [1 y 99] hay dos zonas.", "Según [99 y 1] hay dos zonas.",
                      "Según [1 and 99 (p. 3)] hay dos zonas.", "Según [1 (p. 3) y 99 (p. 2)] hay dos zonas.",
                      "La temperatura [1, 2] cae en [1, 99]."):
            comentario = critica(evidence=texto)
            with self.subTest(texto=texto, fase="criticar"), self.assertRaisesRegex(ValueError, "Referencia"):
                d.interpretar("criticar", respuesta(comentario), contexto=abierto(own_sequence=1))
            with self.subTest(texto=texto, fase="historial"), self.assertRaisesRegex(ValueError, "Referencia"):
                d.decidir(contexto_decidir([comentario]))
            with self.subTest(texto=texto, fase="decidir"), self.assertRaisesRegex(ValueError, "Referencia"):
                d.interpretar("decidir", respuesta(decision(reason=texto)), contexto=contexto_decidir())

    def test_una_agrupacion_valida_es_evidencia_pero_no_un_motivo_ni_una_hija(self):
        ctx = abierto(own_sequence=1)
        for cita in ("[1 y 2]", "[1 and 2]", "[1 (p. 99) y 2 (p. 3)]"):
            with self.subTest(cita=cita):
                comentario = critica(evidence=cita)
                self.assertEqual(d.interpretar("criticar", respuesta(comentario), contexto=ctx), comentario)
                with self.assertRaises(ValueError):
                    d.interpretar("criticar", respuesta(critica(reason=cita)), contexto=ctx)
                datos = decision()
                datos["children"][1]["text"] = hija()["text"] + " " + cita
                with self.assertRaisesRegex(ValueError, "circular"):
                    d.interpretar("decidir", respuesta(datos), contexto=contexto_decidir())


class CitasConSeparadorP02(unittest.TestCase):
    """El separador & y las conjunciones disyuntivas no ocultan un índice ajeno."""

    def test_indice_ajeno_en_critica_historial_y_decision(self):
        for marca in ("[1 & 99]", "[99 & 1]", "[1&99]", "[1, 2 & 99]", "［1 ＆ 99］", "[1 &\u200b 99]",
                      "[1 (p. 3) & 99 (p. 2)]", "[1, p. 3 & 99]", "[1 & F99]", "[1 && 2]", "[1 & 99",
                      "[1 o 99]", "[1 or 99]", "[1 y/o 99]"):
            texto = f"Según {marca} hay dos zonas."
            comentario = critica(evidence=texto)
            with self.subTest(marca=marca, fase="criticar"), self.assertRaisesRegex(ValueError, "Referencia"):
                d.interpretar("criticar", respuesta(comentario), contexto=abierto(own_sequence=1))
            with self.subTest(marca=marca, fase="historial"), self.assertRaisesRegex(ValueError, "Referencia"):
                d.decidir(contexto_decidir([comentario]))
            for datos in (decision(reason=texto), decision(dissent=[texto])):
                with self.subTest(marca=marca, fase="decidir", datos=datos), self.assertRaisesRegex(
                        ValueError, "Referencia"):
                    d.interpretar("decidir", respuesta(datos), contexto=contexto_decidir())

    def test_agrupacion_valida_no_es_motivo_ni_distingue_una_hija(self):
        ctx = abierto(own_sequence=1)
        for cita in ("[1 & 2]", "[1&2]", "[1 (p. 99) & 2 (p. 3)]", "[1 o 2]"):
            with self.subTest(cita=cita):
                comentario = critica(evidence=f"El cuaderno y el mapa {cita} distinguen dos zonas.")
                self.assertEqual(d.interpretar("criticar", respuesta(comentario), contexto=ctx), comentario)
                with self.assertRaises(ValueError):
                    d.interpretar("criticar", respuesta(critica(reason=cita)), contexto=ctx)
                datos = decision()
                datos["children"][1]["text"] = hija()["text"] + " " + cita
                with self.assertRaisesRegex(ValueError, "circular"):
                    d.interpretar("decidir", respuesta(datos), contexto=contexto_decidir())


class ExtremosEquivalentesP02(unittest.TestCase):
    """Escribir el mismo límite de otra forma no crea una subpregunta."""

    def test_representaciones_equivalentes_son_circulares(self):
        for limites, variantes in (
            ("[5, 10]", ("[5.0, 10]", "[5, 10.00]", "[05, 10]", "[+5, 10]", "[5., 10]", "[5,0; 10,0]",
                         "[F1] [5.0, 10]", "[5.0, 10] [F1]")),
            ("(-0.5, 0]", ("(-.50, -0.0]", "(- 0.5, 0]", "]−0,5; 0]")),
            ("[0, ∞)", ("[0.0, +∞)",)),
        ):
            pregunta = f"¿T ∈ {limites}?"
            for variante in variantes:
                repetida = f"¿T ∈ {variante}?"
                rama = dict(text=repetida, contribution="Contrastar la franja simulada.")
                with self.subTest(variante=variante, fase="proponer"), self.assertRaisesRegex(
                        ValueError, "circular"):
                    d.interpretar("proponer", respuesta(original(branches=[rama])),
                                  contexto=dict(BASE, question=pregunta))
                datos = decision()
                datos["children"][0]["text"] = repetida
                with self.subTest(variante=variante, fase="decidir"), self.assertRaisesRegex(
                        ValueError, "circular"):
                    d.interpretar("decidir", respuesta(datos),
                                  contexto=dict(contexto_decidir(), question=pregunta))

    def test_valores_y_aperturas_distintos_siguen_siendo_alternativas(self):
        datos = original(branches=[dict(text=f"¿T ∈ {limites}?", contribution="Contrastar los extremos.")
                                   for limites in ("[5.0, 10]", "(5.0, 10]", "[5.0, 10)", "[-5.0, 10]",
                                                   "[5.01, 10]", "[5.1, 10]", "[51, 10]", "[50, 100]",
                                                   "[0.1, 1]", "[0.1000000000000000000000001, 1]")])
        self.assertEqual(d.interpretar("proponer", respuesta(datos), contexto=BASE), datos)


class OperadoresEquivalentesP02(unittest.TestCase):
    """Escribir el mismo operador con otros signos no crea una subpregunta."""

    def test_operadores_equivalentes_son_circulares(self):
        for signo, variantes in (
            ("≤", ("<=", "< =", "＜＝", "<\u200b=", "<[F1]=", "<= [F1]", "≦", "⩽")),
            ("≥", (">=", "> =", "＞＝", ">[2]=", "≧", "⩾")),
            ("≠", ("!=", "！＝", "![F1]=", "=\u0338", "<>")),
            ("=", ("==",)),
        ):
            for variante in variantes:
                formas = (f"¿T {signo} -5?", f"¿T {variante} -5?")
                # La equivalencia no depende de cuál de las dos formas usa la pregunta.
                for pregunta, repetida in (formas, formas[::-1]):
                    rama = dict(text=repetida, contribution="Contrastar el umbral simulado.")
                    with self.subTest(pregunta=pregunta, repetida=repetida, fase="proponer"), \
                            self.assertRaisesRegex(ValueError, "circular"):
                        d.interpretar("proponer", respuesta(original(branches=[rama])),
                                      contexto=dict(BASE, question=pregunta))
                    datos = decision()
                    datos["children"][0]["text"] = repetida
                    with self.subTest(pregunta=pregunta, repetida=repetida, fase="decidir"), \
                            self.assertRaisesRegex(ValueError, "circular"):
                        d.interpretar("decidir", respuesta(datos),
                                      contexto=dict(contexto_decidir(), question=pregunta))

    def test_dos_hijas_con_el_mismo_operador_son_circulares(self):
        datos = decision()
        datos["children"][0]["text"] = "¿T <= 5?"
        datos["children"][1]["text"] = "¿T≤5?"
        with self.assertRaisesRegex(ValueError, "circular"):
            d.interpretar("decidir", respuesta(datos), contexto=contexto_decidir())

    def test_desigualdades_distintas_siguen_siendo_alternativas(self):
        preguntas = ("¿T <= 5?", "¿T < 5?", "¿T >= 5?", "¿T > 5?", "¿T = 5?", "¿T != 5?", "¿T <= 6?", "¿T <= -5?")
        datos = original(branches=[dict(text=texto, contribution="Contrastar el umbral.") for texto in preguntas])
        self.assertEqual(d.interpretar("proponer", respuesta(datos), contexto=BASE), datos)
        for primera, segunda in (("¿T <= 5?", "¿T < 5?"), ("¿T >= 5?", "¿T > 5?"), ("¿T != 5?", "¿T = 5?"),
                                 ("¿T <= 5?", "¿T ≥ 5?"), ("¿n != 120?", "¿n! = 120?")):
            datos = decision()
            datos["children"][0]["text"], datos["children"][1]["text"] = primera, segunda
            with self.subTest(primera=primera, segunda=segunda):
                self.assertEqual(d.interpretar("decidir", respuesta(datos), contexto=contexto_decidir()), datos)


class RangosBibliograficosP02(unittest.TestCase):
    def test_ambos_extremos_deben_corresponder_a_antecedentes(self):
        for marca in ("[1 a 99]", "[99 al 2]", "[1 hasta 99]", "[1 to 99]", "[99 through 2]",
                      "[1 a 9\u200b9 (p. 3)]", "[1 a 2 & 99]", "[2, pp. 1 a 3; 1 a 99]"):
            texto = f"Según {marca} hay dos zonas."
            comentario = critica(evidence=texto)
            with self.subTest(marca=marca, fase="criticar"), self.assertRaisesRegex(ValueError, "Referencia"):
                d.interpretar("criticar", respuesta(comentario), contexto=abierto(own_sequence=1))
            with self.subTest(marca=marca, fase="historial"), self.assertRaisesRegex(ValueError, "Referencia"):
                d.decidir(contexto_decidir([comentario]))
            with self.subTest(marca=marca, fase="decidir"), self.assertRaisesRegex(ValueError, "Referencia"):
                d.interpretar("decidir", respuesta(decision(reason=texto)), contexto=contexto_decidir())

    def test_los_rangos_de_paginas_no_consumen_indices(self):
        for marca in ("[1 a 2]", "[1 al 2, págs. 3 a 99]", "[1 (pp. 3 through 99) & 2]", "[2:3 hasta 99]"):
            comentario = critica(evidence=marca)
            with self.subTest(marca=marca):
                self.assertEqual(d.interpretar("criticar", respuesta(comentario),
                                               contexto=abierto(own_sequence=1)), comentario)
                self.assertEqual(json.loads(d.decidir(contexto_decidir([comentario]))[1]["content"])["comments"],
                                 [comentario])
                with self.assertRaises(ValueError):
                    d.interpretar("criticar", respuesta(critica(reason=marca)), contexto=abierto(own_sequence=1))

    def test_un_rango_intercalado_no_crea_otra_pregunta(self):
        pregunta = "¿T ∈ [1, 2]?"
        repetida = "¿T ∈ [1 a 2] [1.0, 2]?"
        rama = dict(text=repetida, contribution="Delimitar la franja simulada.")
        with self.assertRaisesRegex(ValueError, "circular"):
            d.interpretar("proponer", respuesta(original(branches=[rama])), contexto=dict(BASE, question=pregunta))
        datos = decision()
        datos["children"][0]["text"] = repetida
        with self.assertRaisesRegex(ValueError, "circular"):
            d.interpretar("decidir", respuesta(datos), contexto=dict(contexto_decidir(), question=pregunta))


class UmbralesDeComparacionP02(unittest.TestCase):
    def test_el_mismo_umbral_no_crea_una_rama_ni_una_hija(self):
        for pregunta, variante in (
            ("¿T ≤ 5?", "¿T <= 5.0?"),
            ("¿T ≥ -0.5?", "¿T >= [F1] −,50?"),
            ("¿T ≠ 0?", "¿T != -0.00?"),
            ("¿5 < T ≤ 10?", "¿05,00 < T <= +10.0?"),
            ("¿T + 5 < 10?", "¿T+5.00 < 10.0?"),
        ):
            rama = dict(text=variante, contribution="Contrastar el umbral ficticio.")
            with self.subTest(variante=variante, fase="proponer"), self.assertRaisesRegex(ValueError, "circular"):
                d.interpretar("proponer", respuesta(original(branches=[rama])), contexto=dict(BASE, question=pregunta))
            datos = decision()
            datos["children"][0]["text"] = variante
            with self.subTest(variante=variante, fase="decidir"), self.assertRaisesRegex(ValueError, "circular"):
                d.interpretar("decidir", respuesta(datos), contexto=dict(contexto_decidir(), question=pregunta))

    def test_umbrales_distintos_conservan_precision_signo_y_texto(self):
        preguntas = ("¿T ≤ .5?", "¿T <= 5?", "¿T ≤ 0.500000000000000000000001?", "¿T ≤ -.5?", "¿T < .5?")
        datos = original(branches=[dict(text=p, contribution="Comparar umbrales.") for p in preguntas])
        self.assertEqual(d.interpretar("proponer", respuesta(datos), contexto=BASE), datos)
        division = decision()
        for otra in preguntas[1:]:
            division["children"][0]["text"] = preguntas[0]
            division["children"][1]["text"] = otra
            with self.subTest(otra=otra):
                self.assertEqual(d.interpretar("decidir", respuesta(division), contexto=contexto_decidir()), division)


class GuionesDeRangoP02(unittest.TestCase):
    def test_un_guion_tipografico_no_oculta_un_antecedente_ajeno(self):
        for guion in ("\u2010", "\u2011", "\u2012"):
            texto = f"Según [1{guion}99] hay dos zonas."
            comentario = critica(evidence=texto)
            with self.subTest(guion=guion, fase="criticar"), self.assertRaisesRegex(ValueError, "Referencia"):
                d.interpretar("criticar", respuesta(comentario), contexto=abierto(own_sequence=1))
            with self.subTest(guion=guion, fase="historial"), self.assertRaisesRegex(ValueError, "Referencia"):
                d.decidir(contexto_decidir([comentario]))
            with self.subTest(guion=guion, fase="decidir"), self.assertRaisesRegex(ValueError, "Referencia"):
                d.interpretar("decidir", respuesta(decision(reason=texto)), contexto=contexto_decidir())

    def test_los_extremos_de_paginas_no_son_indices(self):
        comentario = critica(evidence="Según [1‑2, pp. 3‒99] hay dos zonas.")
        self.assertEqual(d.interpretar("criticar", respuesta(comentario), contexto=abierto(own_sequence=1)),
                         comentario)


class FactorialesP02(unittest.TestCase):
    def test_el_factorial_distingue_ramas_e_hijas(self):
        for primera, segunda in (
            ("¿n! = 120?", "¿n = 120?"),
            ("¿n! = 120?", "¿n != 120?"),
            ("¿120 = n!?", "¿120 = n?"),
            ("¿5!?", "¿5?"),
            ("¿5! ≥ n?", "¿5 ≥ n?"),
            ("¿(n + 1)! ≤ 120?", "¿(n + 1) ≤ 120?"),
            ("¿n!! = 120?", "¿n! = 120?"),
        ):
            ramas = [dict(text=texto, contribution="Comparar expresiones ficticias.")
                     for texto in (primera, segunda)]
            propuesta = original(branches=ramas)
            with self.subTest(primera=primera, segunda=segunda, fase="proponer"):
                self.assertEqual(d.interpretar("proponer", respuesta(propuesta), contexto=BASE), propuesta)
            datos = decision()
            datos["children"][0]["text"], datos["children"][1]["text"] = primera, segunda
            with self.subTest(primera=primera, segunda=segunda, fase="decidir"):
                self.assertEqual(d.interpretar("decidir", respuesta(datos), contexto=contexto_decidir()), datos)

    def test_variar_espacios_citas_o_exclamaciones_no_crea_una_hija(self):
        for pregunta, repetida in (
            ("¿n! = 120?", "¿n [F1] ！ = 120.0?"),
            ("¿n! ≤ 120?", "¿n! [2] <= 120?"),
            ("¿5! = n?", "¿05.0! = n?"),
            ("¿n! = 120?", "¡n! = 120!"),
            ("¿Medir la zona A?", "Medir la zona A!"),
            (BASE["question"], BASE["question"].strip("¿?") + "!"),
        ):
            rama = dict(text=repetida, contribution="Contrastar la pregunta ficticia.")
            with self.subTest(repetida=repetida, fase="proponer"), self.assertRaisesRegex(ValueError, "circular"):
                d.interpretar("proponer", respuesta(original(branches=[rama])), contexto=dict(BASE, question=pregunta))
            datos = decision()
            datos["children"][0]["text"] = repetida
            with self.subTest(repetida=repetida, fase="decidir"), self.assertRaisesRegex(ValueError, "circular"):
                d.interpretar("decidir", respuesta(datos), contexto=dict(contexto_decidir(), question=pregunta))


class AlcanceDelFactorialP02(unittest.TestCase):
    def test_el_operando_y_la_operacion_distinguen_alternativas(self):
        for primera, segunda in (("(n + 1)!", "n + 1!"), ("(n + (m + 1))!", "n + (m + 1)!"),
                                 ("(n!)!", "n!!"), ("(n * 2)!", "(n / 2)!"), ("n! * 2", "n! ^ 2")):
            preguntas = [f"¿{expresion} ≤ 120?" for expresion in (primera, segunda)]
            propuesta = original(branches=[dict(text=p, contribution="Comparar los conteos ficticios.")
                                           for p in preguntas])
            with self.subTest(preguntas=preguntas, fase="proponer"):
                self.assertEqual(d.interpretar("proponer", respuesta(propuesta), contexto=BASE), propuesta)
            datos = decision()
            datos["children"][0]["text"], datos["children"][1]["text"] = preguntas
            with self.subTest(preguntas=preguntas, fase="decidir"):
                self.assertEqual(d.interpretar("decidir", respuesta(datos), contexto=contexto_decidir()), datos)

    def test_variantes_tipograficas_no_cambian_el_operando(self):
        for pregunta, variante in (("¿n! = 120?", "¿(n) [F1] ! = 120?"),
                                   ("¿(n + 1)! ≤ 120?", "¿((n+1)) [2] ! <= 120.0?"),
                                   ("¿(n * 2)! = 120?", "¿(n×2)! = 120?"),
                                   ("¿n! / 2 ≤ 120?", "¿n! [F1] ÷ 2 <= 120?"),
                                   ("¿n! ^ 2 ≥ 120?", "¿n!**2 >= 120?"),
                                   ("¿T < 5 de norte a sur?", "¿T < 5 de norte-a-sur?")):
            rama = dict(text=variante, contribution="Comparar el mismo conteo ficticio.")
            with self.subTest(variante=variante, fase="proponer"), self.assertRaisesRegex(ValueError, "circular"):
                d.interpretar("proponer", respuesta(original(branches=[rama])), contexto=dict(BASE, question=pregunta))
            datos = decision()
            datos["children"][0]["text"] = variante
            with self.subTest(variante=variante, fase="decidir"), self.assertRaisesRegex(ValueError, "circular"):
                d.interpretar("decidir", respuesta(datos), contexto=dict(contexto_decidir(), question=pregunta))


class PrecedenciaP02(unittest.TestCase):
    """Los paréntesis distinguen una alternativa solo si cambian el orden de las operaciones."""

    def test_agrupar_de_otra_forma_crea_una_alternativa(self):
        for primera, segunda in (
            ("¿(n + 1) * 2 = 10?", "¿n + 1 * 2 = 10?"),
            ("¿10 = 2 * (n + 1)?", "¿10 = 2 * n + 1?"),
            ("¿n - (m - 1) = 5?", "¿n - m - 1 = 5?"),
            ("¿n - (m + 1) = 5?", "¿n - m + 1 = 5?"),
            ("¿n / (m * 2) = 5?", "¿n / m * 2 = 5?"),
            ("¿(n + 1) / 2 ≤ 5?", "¿n + 1 / 2 ≤ 5?"),
            ("¿(n + 1) · 2 = 10?", "¿n + 1 · 2 = 10?"),
            ("¿2 ^ (n + 1) = 8?", "¿2 ^ n + 1 = 8?"),
            ("¿(n ^ 2) ^ 3 = 64?", "¿n ^ 2 ^ 3 = 64?"),
            ("¿(-5)^2 = n?", "¿-5^2 = n?"),
            ("¿-(n + 1) = 5?", "¿-n + 1 = 5?"),
            ("¿2(n + 1) = 10?", "¿2n + 1 = 10?"),
            ("¿2(-5) = n?", "¿2 - 5 = n?"),
            ("¿√(n + 1) = 3?", "¿√n + 1 = 3?"),
            ("¿[n + 1] * 2 = 10?", "¿n + 1 * 2 = 10?"),
            ("¿(coste + tasa) * 2 = 10?", "¿coste + tasa * 2 = 10?"),
            ("¿precio * (coste + tasa) = 10?", "¿precio / (coste + tasa) = 10?"),
            ("¿Cuánto vale (n + 1) * 2?", "¿Cuánto vale n + 1 * 2?"),
        ):
            ramas = [dict(text=texto, contribution="Comparar expresiones ficticias.") for texto in (primera, segunda)]
            propuesta = original(branches=ramas)
            with self.subTest(primera=primera, segunda=segunda, fase="proponer"):
                self.assertEqual(d.interpretar("proponer", respuesta(propuesta), contexto=BASE), propuesta)
            datos = decision()
            datos["children"][0]["text"], datos["children"][1]["text"] = primera, segunda
            with self.subTest(primera=primera, segunda=segunda, fase="decidir"):
                self.assertEqual(d.interpretar("decidir", respuesta(datos), contexto=contexto_decidir()), datos)

    def test_los_parentesis_redundantes_no_crean_una_hija(self):
        for pregunta, repetida in (
            ("¿(n + 1) * 2 = 10?", "¿((n + 1)) * 2 = 10?"),
            ("¿(n + 1) * 2 = 10?", "¿((n+1) [F1] × (2)) = (10)?"),
            ("¿(n + 1) * 2 = 10?", "¿[n + 1] * 2 = 10.0?"),
            ("¿n + 1 * 2 = 10?", "¿n + (1 * 2) = 10?"),
            ("¿n + 1 * 2 = 10?", "¿(n) + 1 * 2 = 10?"),
            ("¿n + 1 = 10?", "¿(n + 1.0) = 10?"),
            ("¿n + m + 1 = 5?", "¿n + (m + 1) = 5?"),
            ("¿n - m - 1 = 5?", "¿(n - m) - 1 = 5?"),
            ("¿n ^ 2 ^ 3 = 64?", "¿n ^ (2 ** 3) = 64?"),
            ("¿n ^ -2 = 4?", "¿n ^ (-2) = 4?"),
            ("¿(coste + tasa) * 2 = 10?", "¿((coste + tasa)) × 2 = 10?"),
            ("¿Cuánto vale (n + 1) * 2?", "¿Cuánto vale ((n+1)) × 2?"),
            ("¿Florece Zeta en la zona (norte/sur)?", "¿Florece Zeta en la zona(norte/sur)?"),
            ("¿Florece Zeta al norte + sur?", "¿Florece Zeta al (norte + sur)?"),
        ):
            for base, variante in ((pregunta, repetida), (repetida, pregunta)):
                rama = dict(text=variante, contribution="Comparar la misma expresión ficticia.")
                with self.subTest(base=base, variante=variante, fase="proponer"), \
                        self.assertRaisesRegex(ValueError, "circular"):
                    d.interpretar("proponer", respuesta(original(branches=[rama])),
                                  contexto=dict(BASE, question=base))
                datos = decision()
                datos["children"][0]["text"] = variante
                with self.subTest(base=base, variante=variante, fase="decidir"), \
                        self.assertRaisesRegex(ValueError, "circular"):
                    d.interpretar("decidir", respuesta(datos), contexto=dict(contexto_decidir(), question=base))


class OperandosP02(unittest.TestCase):
    """Comparar también una hija explícita con la rama elegida por índice."""

    def casos(self, primera, segunda):
        ramas = [dict(text=texto, contribution="Comparar los cálculos ficticios.")
                 for texto in (primera, segunda)]
        yield "proponer", original(branches=ramas), BASE

        contexto = contexto_decidir()
        contexto["proposals"][0]["proposal"] = original(branches=ramas[:1])
        datos = decision()
        elegida, alternativa = datos["children"]
        del elegida["text"], elegida["contribution"]
        elegida["branch_index"] = 0
        alternativa["text"] = segunda
        yield "decidir", datos, contexto

    def test_operaciones_y_valores_distintos_conservan_ambas_alternativas(self):
        for primera, segunda in (
            ("¿Cuánto vale n * 2?", "¿Cuánto vale n / 2?"),
            ("¿Cuánto vale n + (1 * 2)?", "¿Cuánto vale n + (1 / 2)?"),
            ("¿coste * tasa = 10?", "¿coste / tasa = 10?"),
            ("¿n! = (.5)?", "¿n! = 5?"),
            ("¿(n + .5) * 2 = 10?", "¿(n + 5) * 2 = 10?"),
        ):
            for fase, datos, contexto in self.casos(primera, segunda):
                with self.subTest(primera=primera, segunda=segunda, fase=fase):
                    self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=contexto), datos)

    def test_cambiar_notacion_y_parentesis_redundantes_sigue_siendo_circular(self):
        for primera, segunda in (
            ("¿Cuánto vale n * 2?", "¿Cuánto vale (n × 2)?"),
            ("¿Cuánto vale n / 2?", "¿Cuánto vale n ÷ (2.0)?"),
            ("¿coste * tasa = 10?", "¿(coste · tasa) = 10?"),
            ("¿n! = 120?", "¿(n)! = [F1] ((120.0))?"),
            ("¿T ≤ 0.5?", "¿T <= (,50)?"),
            ("¿(n + 1) * 2 = 10?", "¿((n + 1.0)) × 2 = (10.00)?"),
        ):
            for fase, datos, contexto in self.casos(primera, segunda):
                with self.subTest(primera=primera, segunda=segunda, fase=fase), \
                        self.assertRaisesRegex(ValueError, "circular"):
                    d.interpretar(fase, respuesta(datos), contexto=contexto)

    def test_operar_con_palabras_sin_igualdad_distingue_alternativas(self):
        for primera, segunda in (
            ("coste * tasa", "coste / tasa"),
            ("coste*tasa", "coste/tasa"),
            ("coste × tasa", "coste / tasa"),
            ("coste * tasa", "coste ÷ tasa"),
            ("coste · tasa", "coste / tasa"),
            ("coste - tasa", "coste / tasa"),
            ("coste + tasa", "coste * tasa"),
            ("coste ** tasa", "coste * tasa"),
            ("coste medio * tasa anual", "coste medio / tasa anual"),
            ("n * tasa", "n / tasa"),
            ("coste * 2", "coste / 2"),
            ("coste * .5", "coste * 5"),
            ("coste * -tasa", "coste * tasa"),
            ("(coste * tasa)", "(coste / tasa)"),
            ("precio * coste / tasa", "precio / coste * tasa"),
            ("coste * √tasa", "coste / √tasa"),
        ):
            preguntas = [f"¿Cuánto vale {expresion}?" for expresion in (primera, segunda)]
            for fase, datos, contexto in self.casos(*preguntas):
                with self.subTest(preguntas=preguntas, fase=fase):
                    self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=contexto), datos)

    def test_notacion_equivalente_entre_palabras_es_circular(self):
        for primera, segunda in (
            ("coste * tasa", "coste × tasa"),
            ("coste * tasa", "coste*tasa"),
            ("coste * tasa", "coste · tasa"),
            ("coste * tasa", "(coste) [F1] × (tasa)"),
            ("coste / tasa", "coste ÷ tasa"),
            ("coste / tasa", "coste/tasa"),
            ("coste / tasa", "(coste [2] ÷ tasa)"),
            ("coste - tasa", "coste − tasa"),
            ("coste ^ tasa", "coste**tasa"),
            ("n * tasa", "n × tasa"),
            ("coste * 2.0", "coste × 2"),
            ("2.0 / coste", "2 ÷ coste"),
            ("coste * -tasa", "coste × (-tasa)"),
        ):
            for par in ((primera, segunda), (segunda, primera)):
                preguntas = [f"¿Cuánto vale {expresion}?" for expresion in par]
                for fase, datos, contexto in self.casos(*preguntas):
                    with self.subTest(preguntas=preguntas, fase=fase), \
                            self.assertRaisesRegex(ValueError, "circular"):
                        d.interpretar(fase, respuesta(datos), contexto=contexto)

    def test_la_puntuacion_entre_palabras_no_crea_otra_pregunta(self):
        for primera, segunda in (
            ("¿Florece Zeta en la zona norte/sur?", "¿Florece Zeta en la zona norte sur?"),
            ("¿Cuánto vale el *coste* total?", "¿Cuánto vale el coste total?"),
            ("¿Cuánto vale el **coste**?", "¿Cuánto vale el coste?"),
            ("¿Varía de norte-a-sur?", "¿Varía de norte a sur?"),
        ):
            for par in ((primera, segunda), (segunda, primera)):
                for fase, datos, contexto in self.casos(*par):
                    with self.subTest(par=par, fase=fase), self.assertRaisesRegex(ValueError, "circular"):
                        d.interpretar(fase, respuesta(datos), contexto=contexto)

    def test_precedencia_entre_palabras_sin_igualdad(self):
        for primera, segunda in (
            ("(coste - tasa) * precio", "coste - tasa * precio"),
            ("(coste + tasa) · precio", "coste + tasa · precio"),
            ("precio · (coste + tasa)", "precio · coste + tasa"),
            ("precio / (coste · tasa)", "precio / coste · tasa"),
            ("precio - (coste - tasa)", "precio - coste - tasa"),
        ):
            preguntas = [f"¿Cuánto vale {expresion}?" for expresion in (primera, segunda)]
            for fase, datos, contexto in self.casos(*preguntas):
                with self.subTest(preguntas=preguntas, fase=fase):
                    self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=contexto), datos)

    def test_cambiar_signos_sin_cambiar_la_agrupacion_es_circular(self):
        for primera, segunda in (
            ("(coste - tasa) · precio", "((coste − tasa)) × precio"),
            ("precio · (coste + tasa)", "precio * ((coste + tasa))"),
            ("precio / (coste · tasa)", "precio ÷ (coste × tasa)"),
            ("precio - (coste - tasa)", "precio − ((coste − tasa))"),
            ("(coste · tasa) / precio", "coste × tasa ÷ precio"),
        ):
            preguntas = [f"¿Cuánto vale {expresion}?" for expresion in (primera, segunda)]
            for fase, datos, contexto in self.casos(*preguntas):
                with self.subTest(preguntas=preguntas, fase=fase), self.assertRaisesRegex(ValueError, "circular"):
                    d.interpretar(fase, respuesta(datos), contexto=contexto)

    def test_el_factorial_tras_texto_introductorio_distingue_alternativas(self):
        for primera, segunda in (
            ("¿Cuánto vale 5!?", "¿Cuánto vale 5?"),
            ("¿Cuánto vale (5)!?", "¿Cuánto vale 5?"),
            ("¿Cuánto vale 5!?", "¿Cuánto vale 6!?"),
            ("¿Cuánto vale 5!!?", "¿Cuánto vale 5!?"),
            ("¿Cuánto vale .5!?", "¿Cuánto vale 5!?"),
            ("¿Cuánto vale n!?", "¿Cuánto vale n?"),
            ("¿Cuánto es 5! exactamente?", "¿Cuánto es 5 exactamente?"),
            ("¿Cuál es el valor de 5!?", "¿Cuál es el valor de 5?"),
            ("¿Cuántos ceros tiene 10!?", "¿Cuántos ceros tiene 10?"),
            ("What is 5!?", "What is 5?"),
            ("¿n = 5.0!?", "¿n = 5.0?"),
        ):
            for par in ((primera, segunda), (segunda, primera)):
                for fase, datos, contexto in self.casos(*par):
                    with self.subTest(par=par, fase=fase):
                        self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=contexto), datos)

    def test_el_mismo_factorial_tras_texto_introductorio_es_circular(self):
        for primera, segunda in (
            ("¿Cuánto vale 5!?", "¿Cuánto vale (5)!?"),
            ("¿Cuánto vale 5!?", "¿Cuánto vale (5!)?"),
            ("¿Cuánto vale 5!?", "¿Cuánto vale ((5)) [F1] ！?"),
            ("¿Cuánto vale 5!?", "¿Cuánto vale [F1] 5 !?"),
            ("¿Cuánto vale 5!?", "¿Cuánto vale 5.0!?"),
            ("¿Cuánto vale 5!?", "¿Cuánto vale (05,0)!?"),
            ("¿Cuánto vale n!?", "¿Cuánto vale (n)!?"),
            ("¿Cuál es el valor de 5!?", "¿Cuál es el valor de (5)!?"),
        ):
            for par in ((primera, segunda), (segunda, primera)):
                for fase, datos, contexto in self.casos(*par):
                    with self.subTest(par=par, fase=fase), self.assertRaisesRegex(ValueError, "circular"):
                        d.interpretar(fase, respuesta(datos), contexto=contexto)

    def test_el_punto_de_producto_conserva_el_factorial(self):
        for alternativa in ("coste · 5", "coste / 5!"):
            for fase, datos, contexto in self.casos("¿Cuánto vale coste · 5!?", f"¿Cuánto vale {alternativa}?"):
                with self.subTest(alternativa=alternativa, fase=fase):
                    self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=contexto), datos)

    def test_el_producto_con_factorial_no_se_repite_con_otro_signo(self):
        for variante in ("coste × 5!", "coste * (5)!", "coste · [F1] 5.0!"):
            for fase, datos, contexto in self.casos("¿Cuánto vale coste · 5!?", f"¿Cuánto vale {variante}?"):
                with self.subTest(variante=variante, fase=fase), self.assertRaisesRegex(ValueError, "circular"):
                    d.interpretar(fase, respuesta(datos), contexto=contexto)

    def test_una_exclamacion_tras_una_cifra_no_crea_otra_pregunta(self):
        for primera, segunda in (
            ("¿Florece Zeta en la zona 5?", "¡Florece Zeta en la zona 5!"),
            ("¿Florece Zeta en la zona 5?", "¿Florece Zeta en la zona 5!?"),
            ("¿Cuánto vale el lote 5?", "¿Cuánto vale el lote 5!?"),
            ("¿Cuánto vale 5?", "¡Cuánto vale 5!"),
            ("¿Cuánto vale 5?", "¿¡Cuánto vale 5!?"),
            ("¿Cuánto vale 5?", "¡¿Cuánto vale 5?!"),
            ("¿Cuánto vale 5!?", "¿¡Cuánto vale 5!!?"),
        ):
            for par in ((primera, segunda), (segunda, primera)):
                for fase, datos, contexto in self.casos(*par):
                    with self.subTest(par=par, fase=fase), self.assertRaisesRegex(ValueError, "circular"):
                        d.interpretar(fase, respuesta(datos), contexto=contexto)

    def test_el_superindice_distingue_la_potencia_de_una_cifra_mas(self):
        for primera, segunda in (
            ("5²", "52"),
            ("5¹²", "512"),
            ("5²", "5³"),
            ("5⁻²", "5²"),
            ("n²", "n2"),
            ("(n + 1)²", "n + 1²"),
            ("(-5)²", "-5²"),
        ):
            preguntas = [f"¿Cuánto vale {expresion}?" for expresion in (primera, segunda)]
            for fase, datos, contexto in self.casos(*preguntas):
                with self.subTest(preguntas=preguntas, fase=fase):
                    self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=contexto), datos)

    def test_escribir_el_exponente_con_otro_signo_es_circular(self):
        for primera, segunda in (
            ("5²", "5^2"),
            ("5²", "(5) ** 2"),
            ("5¹²", "5^12"),
            ("5⁻²", "5^(-2)"),
            ("5⁺²", "5^2"),
            ("n²", "n ^ 2"),
            ("(n + 1)²", "(n + 1)^2"),
            ("5!²", "5!^2"),
            ("5[F1]²", "5^2"),
        ):
            for par in ((primera, segunda), (segunda, primera)):
                preguntas = [f"¿Cuánto vale {expresion}?" for expresion in par]
                for fase, datos, contexto in self.casos(*preguntas):
                    with self.subTest(preguntas=preguntas, fase=fase), self.assertRaisesRegex(ValueError, "circular"):
                        d.interpretar(fase, respuesta(datos), contexto=contexto)

    def test_la_potencia_de_la_pregunta_no_se_repite_en_una_hija(self):
        for fase, datos, contexto in self.casos("¿Cuánto vale 3 + 4?", "¿Cuánto vale 5^2?"):
            with self.subTest(fase=fase), self.assertRaisesRegex(ValueError, "circular"):
                d.interpretar(fase, respuesta(datos), contexto=dict(contexto, question="¿Cuánto vale 5²?"))

    def test_las_cifras_de_una_cita_no_son_exponentes(self):
        for fase, datos, contexto in self.casos("¿Cuánto vale 5²?", "¿Cuánto vale 5^2 [1²]?"):
            with self.subTest(fase=fase, antecedentes=2), self.assertRaisesRegex(ValueError, "inexistente"):
                d.interpretar(fase, respuesta(datos), contexto=contexto)
            fuentes = [f"Ficha ficticia {i}" for i in range(1, 13)]
            with self.subTest(fase=fase, antecedentes=12), self.assertRaisesRegex(ValueError, "circular"):
                d.interpretar(fase, respuesta(datos), contexto=dict(contexto, background=fuentes))

    def test_una_cita_no_divide_el_exponente(self):
        for expresion, equivalente in (
            ("5¹[F1]²", "5^12"),
            ("5 [F1] ¹ [2] ²", "5¹²"),
            ("5⁻[F1]²", "5^(-2)"),
            ("(n + 1) [F1] ²", "(n + 1)^2"),
        ):
            preguntas = [f"¿Cuánto vale {valor}?" for valor in (expresion, equivalente)]
            for fase, datos, contexto in self.casos(*preguntas):
                with self.subTest(expresion=expresion, fase=fase), self.assertRaisesRegex(ValueError, "circular"):
                    d.interpretar(fase, respuesta(datos), contexto=contexto)

    def test_una_cita_en_el_exponente_conserva_las_alternativas_y_exige_fuente(self):
        for alternativa in ("5^1^2", "512", "5⁻¹²"):
            for fase, datos, contexto in self.casos("¿Cuánto vale 5¹[F1]²?", f"¿Cuánto vale {alternativa}?"):
                with self.subTest(alternativa=alternativa, fase=fase):
                    self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=contexto), datos)
        for fase, datos, contexto in self.casos("¿Cuánto vale 5¹²?", "¿Cuánto vale 5¹[F9]²?"):
            with self.subTest(fase=fase), self.assertRaisesRegex(ValueError, "inexistente"):
                d.interpretar(fase, respuesta(datos), contexto=contexto)

    def test_decimal_sin_operador_distingue_alternativas_y_conserva_el_texto(self):
        for primera, segunda in (
            ("¿Cuánto vale .5?", "¿Cuánto vale 5?"),
            ("¿Cuánto vale ,5?", "¿Cuánto vale -,5?"),
            ("¿Cuánto vale .5?", "¿Cuánto vale 0.50000000000000000001?"),
            ("What is (.5)?", "What is 5?"),
            ("¿Cuánto vale el lote 05?", "¿Cuánto vale el lote 5?"),
        ):
            for fase, datos, contexto in self.casos(primera, segunda):
                with self.subTest(primera=primera, segunda=segunda, fase=fase):
                    self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=contexto), datos)

    def test_decimal_sin_operador_con_otra_notacion_es_circular(self):
        for primera, segunda in (
            ("¿Cuánto vale .5?", "¿Cuánto vale 0.5?"),
            ("¿Cuánto vale ,5?", "¿Cuánto vale [F1] ((+00,50))?"),
            ("¿Cuál es el valor de -.5?", "¿Cuál es el valor de (−0,50) [2]?"),
            ("What is .5?", "What is 0.50?"),
            ("¿.5?", "¿(0,50)?"),
        ):
            for fase, datos, contexto in self.casos(primera, segunda):
                with self.subTest(primera=primera, segunda=segunda, fase=fase), \
                        self.assertRaisesRegex(ValueError, "circular"):
                    d.interpretar(fase, respuesta(datos), contexto=contexto)

    def test_decimal_de_la_pregunta_no_se_repite_en_una_hija(self):
        for fase, datos, contexto in self.casos("¿Cuánto vale 5?", "¿Cuánto vale 0,50?"):
            with self.subTest(fase=fase), self.assertRaisesRegex(ValueError, "circular"):
                d.interpretar(fase, respuesta(datos), contexto=dict(contexto, question="¿Cuánto vale .5?"))

    def test_decimal_antes_de_una_aclaracion_conserva_el_valor_y_los_rotulos(self):
        for primera, segunda in (
            ("¿Cuánto vale .5 en porcentaje?", "¿Cuánto vale 5 en porcentaje?"),
            ("What is (,5) in metres?", "What is (5) in metres?"),
            ("¿Cuánto vale 05B en la serie?", "¿Cuánto vale 5B en la serie?"),
            ("¿05 de la serie?", "¿5 de la serie?"),
        ):
            for fase, datos, contexto in self.casos(primera, segunda):
                with self.subTest(primera=primera, segunda=segunda, fase=fase):
                    self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=contexto), datos)

    def test_decimal_antes_de_una_aclaracion_no_admite_repeticiones(self):
        for primera, segunda in (
            ("¿Cuánto vale .5 en porcentaje?", "¿Cuánto vale 0.5 en porcentaje?"),
            ("¿Cuánto vale -,5 exactamente?", "¿Cuánto vale (−0,50) [F1] exactamente?"),
            ("What is (.5) in metres?", "What is 0.50 in metres?"),
        ):
            for fase, datos, contexto in self.casos(primera, segunda):
                with self.subTest(primera=primera, segunda=segunda, fase=fase), \
                        self.assertRaisesRegex(ValueError, "circular"):
                    d.interpretar(fase, respuesta(datos), contexto=contexto)

    def test_el_porcentaje_distingue_alternativas_y_conserva_el_texto(self):
        for primera, segunda in (
            ("¿Cuánto vale 5%?", "¿Cuánto vale 5?"),
            ("¿Cuánto vale (5)%?", "¿Cuánto vale 5?"),
            ("¿Cuánto vale 5%?", "¿Cuánto vale 6%?"),
            ("¿Cuánto vale .5%?", "¿Cuánto vale 5%?"),
            ("¿Cuánto vale -5%?", "¿Cuánto vale 5%?"),
            ("¿Cuánto vale 5%?", "¿Cuánto vale 5‰?"),
            ("¿Cuánto vale n%?", "¿Cuánto vale n?"),
            ("¿Cuánto vale 5!%?", "¿Cuánto vale 5%?"),
            ("¿5%?", "¿5?"),
            ("¿n = 5%?", "¿n = 5?"),
            ("¿La humedad supera el 5% en el valle?", "¿La humedad supera el 5 en el valle?"),
            ("¿T ∈ [5, 10]%?", "¿T ∈ [5, 10]?"),
            ("¿Cuánto vale (5 + 3)%?", "¿Cuánto vale 5 + 3%?"),
            ("¿Cuánto vale 2(-5)%?", "¿Cuánto vale 2 - 5%?"),
            ("¿Cuánto vale 5% * tasa?", "¿Cuánto vale 5% / tasa?"),
            ("¿Cuánto vale 5% * 2?", "¿Cuánto vale 5 * 2%?"),
        ):
            for par in ((primera, segunda), (segunda, primera)):
                for fase, datos, contexto in self.casos(*par):
                    with self.subTest(par=par, fase=fase):
                        self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=contexto), datos)

    def test_el_mismo_porcentaje_con_otra_notacion_es_circular(self):
        for primera, segunda in (
            ("¿Cuánto vale 5%?", "¿Cuánto vale 5.0%?"),
            ("¿Cuánto vale 5%?", "¿Cuánto vale 05,00 %?"),
            ("¿Cuánto vale 5%?", "¿Cuánto vale ((5)) [F1] ％?"),
            ("¿Cuánto vale 5%?", "¿Cuánto vale (5%)?"),
            ("¿Cuánto vale .5%?", "¿Cuánto vale 0,50%?"),
            ("¿Cuánto vale -5%?", "¿Cuánto vale (−5.0)%?"),
            ("¿Cuánto vale 5‰?", "¿Cuánto vale 5.0 ‰?"),
            ("¿Cuánto vale 5!%?", "¿Cuánto vale (5!)%?"),
            ("¿5%?", "¿(5.0)%?"),
            ("¿n = 5%?", "¿n = (5.0)%?"),
            ("¿La humedad supera el 5% en el valle?", "¿La humedad supera el 5.0 % en el valle?"),
            ("¿Cuánto vale (5 + 3)%?", "¿Cuánto vale ((5+3.0)) %?"),
            ("¿Cuánto vale 5% * tasa?", "¿Cuánto vale 5.0% × tasa?"),
            ("¿Cuánto vale 5%²?", "¿Cuánto vale 5.0%^2?"),
        ):
            for par in ((primera, segunda), (segunda, primera)):
                for fase, datos, contexto in self.casos(*par):
                    with self.subTest(par=par, fase=fase), self.assertRaisesRegex(ValueError, "circular"):
                        d.interpretar(fase, respuesta(datos), contexto=contexto)

    def test_el_porcentaje_no_convierte_la_puntuacion_en_operadores(self):
        for primera, segunda in (
            ("¿Cuál es la tasa (%) anual?", "¿Cuál es la tasa anual?"),
            ("¿Florece el 5% en la zona norte/sur?", "¿Florece el 5.0% en la zona norte sur?"),
            ("¿Florece el 5% -norte?", "¿Florece el 5% norte?"),
            ("¿Cuánto vale 5%?", "¡Cuánto vale 5%!"),
        ):
            for par in ((primera, segunda), (segunda, primera)):
                for fase, datos, contexto in self.casos(*par):
                    with self.subTest(par=par, fase=fase), self.assertRaisesRegex(ValueError, "circular"):
                        d.interpretar(fase, respuesta(datos), contexto=contexto)

    def test_porcentaje_de_la_pregunta_frente_a_una_hija(self):
        for fase, datos, contexto in self.casos("¿Cuánto vale 7?", "¿Cuánto vale 5.0%?"):
            with self.subTest(fase=fase, pregunta="5%"), self.assertRaisesRegex(ValueError, "circular"):
                d.interpretar(fase, respuesta(datos), contexto=dict(contexto, question="¿Cuánto vale 5%?"))
            with self.subTest(fase=fase, pregunta="5"):
                self.assertEqual(d.interpretar(fase, respuesta(datos),
                                               contexto=dict(contexto, question="¿Cuánto vale 5?")), datos)

    def test_una_cita_dentro_del_decimal_no_crea_otra_rama(self):
        for expresion, equivalente, distinta in (
            (".[F1]5", "0.5", "5"),
            ("5.0[F1]0%", "5%", "50%"),
            ("0[F1],[2]50 %", ".5%", "5%"),
        ):
            pregunta = f"¿Cuánto vale {expresion}?"
            for fase, datos, contexto in self.casos(pregunta, f"¿Cuánto vale {equivalente}?"):
                with self.subTest(fase=fase, expresion=expresion, equivalente=equivalente), \
                        self.assertRaisesRegex(ValueError, "circular"):
                    d.interpretar(fase, respuesta(datos), contexto=contexto)
            for fase, datos, contexto in self.casos(pregunta, f"¿Cuánto vale {distinta}?"):
                with self.subTest(fase=fase, expresion=expresion, distinta=distinta):
                    self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=contexto), datos)

    def test_una_cita_dentro_del_decimal_exige_antecedente(self):
        for fase, datos, contexto in self.casos("¿Cuánto vale 5%?", "¿Cuánto vale 5.0[F9]0%?"):
            with self.subTest(fase=fase), self.assertRaisesRegex(ValueError, "inexistente"):
                d.interpretar(fase, respuesta(datos), contexto=contexto)

    def test_el_porcentaje_separado_de_una_variable_distingue_alternativas(self):
        pares = [(f"¿Cuánto vale {letra} %?", f"¿Cuánto vale {letra}?") for letra in "aeouy"]
        pares += [
            ("¿Cuánto vale y %?", "¿Cuánto vale y ‰?"),
            ("¿Cuánto vale y %?", "¿Cuánto vale e %?"),
            ("¿Cuánto vale (y %)?", "¿Cuánto vale y?"),
            ("¿Cuál es el valor de e %?", "¿Cuál es el valor de e?"),
            ("¿Cuánto vale y % en el valle?", "¿Cuánto vale y en el valle?"),
            ("What is a %?", "What is a?"),
            ("¿Cuánto vale 5 + y %?", "¿Cuánto vale 5 + y?"),
            ("¿Cuánto vale y % + 5?", "¿Cuánto vale y + 5?"),
            ("¿n = y %?", "¿n = y?"),
            ("¿y %?", "¿y?"),
            ("¿y % = 5?", "¿y = 5?"),
            ("¿Florece si y % > 5?", "¿Florece si y > 5?"),
            ("¿La humedad supera el y % en el valle?", "¿La humedad supera el y en el valle?"),
        ]
        for primera, segunda in pares:
            for par in ((primera, segunda), (segunda, primera)):
                for fase, datos, contexto in self.casos(*par):
                    with self.subTest(par=par, fase=fase):
                        self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=contexto), datos)

    def test_el_espacio_ante_el_porcentaje_de_una_variable_es_circular(self):
        pares = [(f"¿Cuánto vale {letra}%?", f"¿Cuánto vale {letra} %?") for letra in "aeouy"]
        pares += [
            ("¿Cuánto vale y%?", "¿Cuánto vale (y) %?"),
            ("¿Cuánto vale y%?", "¿Cuánto vale (y %)?"),
            ("¿Cuánto vale y%?", "¿Cuánto vale [F1] y [2] ％?"),
            ("¿Cuánto vale y‰?", "¿Cuánto vale y ‰?"),
            ("¿Cuánto vale -y%?", "¿Cuánto vale -y %?"),
            ("¿Cuánto vale 5 * y%?", "¿Cuánto vale 5.0 × (y %)?"),
            ("¿Cuánto vale y% + e%?", "¿Cuánto vale y % + e %?"),
            ("¿n = y%?", "¿n = (y) %?"),
            ("¿y%?", "¿y %?"),
            ("¿La humedad supera el y% en el valle?", "¿La humedad supera el y % en el valle?"),
        ]
        for primera, segunda in pares:
            for par in ((primera, segunda), (segunda, primera)):
                for fase, datos, contexto in self.casos(*par):
                    with self.subTest(par=par, fase=fase), self.assertRaisesRegex(ValueError, "circular"):
                        d.interpretar(fase, respuesta(datos), contexto=contexto)

    def test_una_conjuncion_ante_el_porcentaje_no_es_una_variable(self):
        for primera, segunda in (
            ("¿Cuál es la tasa y % anual?", "¿Cuál es la tasa y anual?"),
            ("¿Florece Zeta al norte y % sur?", "¿Florece Zeta al norte y sur?"),
            ("¿Se mide en gramos o %?", "¿Se mide en gramos o?"),
            ("¿Y % de humedad?", "¿Y de humedad?"),
            ("¿Cuánto vale y % representa la tasa?", "¿Cuánto vale y representa la tasa?"),
        ):
            for par in ((primera, segunda), (segunda, primera)):
                for fase, datos, contexto in self.casos(*par):
                    with self.subTest(par=par, fase=fase), self.assertRaisesRegex(ValueError, "circular"):
                        d.interpretar(fase, respuesta(datos), contexto=contexto)

    def test_cita_pegada_a_la_conjuncion_no_crea_otra_rama(self):
        for citada, repetida in (
            ("¿Cuál es la tasa y[F1] % anual?", "¿Cuál es la tasa y % anual?"),
            ("¿Se mide en gramos o[2] %?", "¿Se mide en gramos o?"),
            ("¿Cuánto vale y[F1] % representa la tasa?", "¿Cuánto vale y representa la tasa?"),
        ):
            for fase, datos, contexto in self.casos(citada, repetida):
                with self.subTest(fase=fase, citada=citada), self.assertRaisesRegex(ValueError, "circular"):
                    d.interpretar(fase, respuesta(datos), contexto=contexto)

    def test_cita_pegada_a_la_variable_conserva_el_porcentaje_del_calculo(self):
        for letra in "aeouy":
            citada = f"¿Cuánto vale {letra}[F1] %?"
            for fase, datos, contexto in self.casos(citada, f"¿Cuánto vale {letra}%?"):
                with self.subTest(fase=fase, citada=citada), self.assertRaisesRegex(ValueError, "circular"):
                    d.interpretar(fase, respuesta(datos), contexto=contexto)
            for fase, datos, contexto in self.casos(citada, f"¿Cuánto vale {letra}?"):
                with self.subTest(fase=fase, citada=citada):
                    self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=contexto), datos)

    def test_citas_sin_espacio_no_separan_el_porcentaje_de_su_variable(self):
        citada = "¿La tasa supera y[F1][2]%?"
        for fase, datos, contexto in self.casos(citada, "¿La tasa supera y%?"):
            with self.subTest(fase=fase), self.assertRaisesRegex(ValueError, "circular"):
                d.interpretar(fase, respuesta(datos), contexto=contexto)

    def test_porcentaje_con_operadores_verbales_en_ambas_lenguas(self):
        for pregunta in (
            "¿Cuánto vale y % más 5?",
            "¿Cuánto vale e % menos 5?",
            "¿Cuánto vale a % entre 2?",
            "¿Cuánto vale o % multiplicado por 3?",
            "¿Cuánto vale u[F1] % [2] MÁS 5?",
            "What is y % plus 5?",
            "What is a % minus 5?",
            "What is e % times 3?",
            "What is u % divided by 2?",
            "¿Cuánto vale 5 menos y %?",
            "What is 5 plus a %?",
            "¿Cuánto vale y % más e %?",
            "¿y % más 5?",
            "y % minus 5?",
        ):
            sin_signo = pregunta.replace(" %", "")
            unido = pregunta.replace(" %", "%")
            for fase, datos, contexto in self.casos(pregunta, sin_signo):
                with self.subTest(fase=fase, pregunta=pregunta, alternativa=sin_signo):
                    self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=contexto), datos)
            for fase, datos, contexto in self.casos(pregunta, unido):
                with self.subTest(fase=fase, pregunta=pregunta, repetida=unido), \
                        self.assertRaisesRegex(ValueError, "circular"):
                    d.interpretar(fase, respuesta(datos), contexto=contexto)

    def test_operadores_verbales_en_prosa_no_convierten_conjunciones_en_variables(self):
        for pregunta in (
            "¿Cuál es la tasa y % más alto del valle?",
            "¿Qué unidad se usa menos, gramos o % por volumen?",
            "¿Y % más alto?",
            "¿Cuánto vale y % representa la tasa más baja?",
            "Is a % plus tax included?",
        ):
            for fase, datos, contexto in self.casos(pregunta, pregunta.replace(" %", "")):
                with self.subTest(fase=fase, pregunta=pregunta), self.assertRaisesRegex(ValueError, "circular"):
                    d.interpretar(fase, respuesta(datos), contexto=contexto)

    def test_porcentaje_en_operaciones_antes_de_la_comparacion_y_con_citas(self):
        for pregunta, equivalente in (
            ("¿Qué ocurre si y % más 5 > 10?", "¿Qué ocurre si y% más 5 > 10?"),
            ("¿Qué ocurre si e % + 5 > 10?", "¿Qué ocurre si e% + 5 > 10?"),
            ("What happens if a % minus 5 < 10?", "What happens if a% minus 5 < 10?"),
            ("¿Cuánto vale y % m[F1]ás 5?", "¿Cuánto vale y% más 5?"),
            ("¿Cuánto vale 5 me[2]nos u %?", "¿Cuánto vale 5 menos u%?"),
            ("What is o % div[F1]ided[2]by 5?", "What is o% divided by 5?"),
        ):
            for fase, datos, contexto in self.casos(pregunta, equivalente.replace("%", "")):
                with self.subTest(fase=fase, pregunta=pregunta, alternativa=True):
                    self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=contexto), datos)
            for fase, datos, contexto in self.casos(pregunta, equivalente):
                with self.subTest(fase=fase, pregunta=pregunta, alternativa=False), \
                        self.assertRaisesRegex(ValueError, "circular"):
                    d.interpretar(fase, respuesta(datos), contexto=contexto)

    def test_palabras_sin_operando_en_prosa_con_cita_o_condicion(self):
        for pregunta, repetida in (
            ("¿Y % m[F1]ás alto?", "¿Y más alto?"),
            ("What changes if a % over budget is reported?", "What changes if a over budget is reported?"),
        ):
            for fase, datos, contexto in self.casos(pregunta, repetida):
                with self.subTest(fase=fase, pregunta=pregunta), self.assertRaisesRegex(ValueError, "circular"):
                    d.interpretar(fase, respuesta(datos), contexto=contexto)

    def test_cita_inventada_dentro_de_un_operador(self):
        for fase, datos, contexto in self.casos("¿Cuánto vale y% más 5?", "¿Cuánto vale y % m[F9]ás 5?"):
            with self.subTest(fase=fase), self.assertRaisesRegex(ValueError, "inexistente"):
                d.interpretar(fase, respuesta(datos), contexto=contexto)

    def test_porcentaje_en_potencias_verbales_en_ambas_lenguas(self):
        for pregunta, equivalente in (
            ("¿Cuánto vale y % elevado a 2?", "¿Cuánto vale y% elevado a 2?"),
            ("¿Cuánto vale e % elevada a 3?", "¿Cuánto vale e% elevada a 3?"),
            ("¿Cuánto vale 2 elevado a y %?", "¿Cuánto vale 2 elevado a y%?"),
            ("¿Cuánto vale (o %) elevado al cubo?", "¿Cuánto vale (o%) elevado al cubo?"),
            ("¿y % al cuadrado?", "¿y% al cuadrado?"),
            ("¿Qué ocurre si y % elev[F1]ado[2]a 2 > 5?", "¿Qué ocurre si y% elevado a 2 > 5?"),
            ("What is y % squared?", "What is y% squared?"),
            ("What is a % raised to 3?", "What is a% raised to 3?"),
            ("What is u % to the power of 2?", "What is u% to the power of 2?"),
            ("What if y % to the power 2 > 5?", "What if y% to the power 2 > 5?"),
            ("What is a % cubed plus 5?", "What is a% cubed plus 5?"),
            ("What changes if e % squ[F1]ared < 5?", "What changes if e% squared < 5?"),
        ):
            for fase, datos, contexto in self.casos(pregunta, equivalente.replace("%", "")):
                with self.subTest(fase=fase, pregunta=pregunta, alternativa=True):
                    self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=contexto), datos)
            for fase, datos, contexto in self.casos(pregunta, equivalente):
                with self.subTest(fase=fase, pregunta=pregunta, alternativa=False), \
                        self.assertRaisesRegex(ValueError, "circular"):
                    d.interpretar(fase, respuesta(datos), contexto=contexto)

    def test_potencias_en_prosa_no_convierten_conjunciones_en_variables(self):
        for pregunta in (
            "¿Cuál es la tasa y % elevado a diario?",
            "¿Y % elevado a la categoría superior?",
            "What changes if a % squared error is reported?",
        ):
            for fase, datos, contexto in self.casos(pregunta, pregunta.replace(" %", "")):
                with self.subTest(fase=fase, pregunta=pregunta), self.assertRaisesRegex(ValueError, "circular"):
                    d.interpretar(fase, respuesta(datos), contexto=contexto)

    def test_porcentaje_del_segundo_operando_tras_una_potencia_verbal(self):
        for inicio in (
            "¿Cuánto vale y % al cuadrado más e",
            "¿Cuánto vale 2 elevado al cubo menos u",
            "What is x squared plus a",
            "What is y % cub[F1]ed minus e",
        ):
            separada = inicio + " %?"
            for fase, datos, contexto in self.casos(separada, inicio + "?"):
                with self.subTest(fase=fase, pregunta=separada, alternativa=True):
                    self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=contexto), datos)
            for fase, datos, contexto in self.casos(separada, inicio + "%?"):
                with self.subTest(fase=fase, pregunta=separada, alternativa=False), \
                        self.assertRaisesRegex(ValueError, "circular"):
                    d.interpretar(fase, respuesta(datos), contexto=contexto)

    def test_unidad_al_cuadrado_en_prosa_no_convierte_el_articulo_en_variable(self):
        pregunta = "What is the cost per metre squared plus a % for tax?"
        for fase, datos, contexto in self.casos(pregunta, pregunta.replace(" %", "")):
            with self.subTest(fase=fase), self.assertRaisesRegex(ValueError, "circular"):
                d.interpretar(fase, respuesta(datos), contexto=contexto)


class IdentificadoresBibliograficosP02(unittest.TestCase):
    referencias = ("PMID: 999999999", "ISBN: 978-0-00-000000-0", "arXiv: 9999.99999")

    def test_referencia_ajena_en_texto_libre_y_ayuda_de_cada_fase(self):
        for referencia in self.referencias:
            texto = f"Contrastar el mapa con {referencia}."
            for fase, contexto, datos in (
                ("proponer", BASE, original(assumptions=[texto])),
                ("criticar", abierto(own_sequence=1), critica(evidence=referencia)),
                ("decidir", contexto_decidir(), decision(dissent=[texto])),
            ):
                for caso in (datos, dict(human_help=texto)):
                    with self.subTest(fase=fase, referencia=referencia, ayuda="human_help" in caso), \
                            self.assertRaises(ValueError):
                        d.interpretar(fase, respuesta(caso), contexto=contexto)

    def test_revisar_tambien_originales_abiertos_y_criticas_previas(self):
        for referencia in self.referencias:
            contexto = abierto(own_sequence=1)
            contexto["proposals"][1]["proposal"]["activities"][0]["criterion"] = f"Ver {referencia}."
            with self.subTest(referencia=referencia, fase="criticar"), self.assertRaises(ValueError):
                d.criticar(contexto)
            with self.subTest(referencia=referencia, fase="decidir"), self.assertRaises(ValueError):
                d.decidir(contexto_decidir([critica(evidence=referencia)]))

    def test_separadores_unicode_y_citas_intercaladas(self):
        for referencia in ("PMID:999999999", "pmid :\t 999999999", "ISBN-13:\u00a09780000000000",
                           "ISBN 978-0-00-000000-0", "ar[F1]Xiv：\n9999.99999", "PMID 999999999"):
            with self.subTest(referencia=referencia), self.assertRaises(ValueError):
                d.interpretar("criticar", respuesta(critica(evidence=referencia)), contexto=abierto(own_sequence=1))

    def test_antecedente_autorizado_por_texto_completo_o_posicion(self):
        for referencia in self.referencias:
            fuente = f"Ficha ficticia de Zeta · {referencia}"
            fondo = [*BASE["background"], fuente]
            for cita in (fuente, "[F3]"):
                division = decision()
                division["children"][0]["assumptions"] = [cita]
                for fase, contexto, datos in (
                    ("proponer", BASE, original(sources=[cita])),
                    ("criticar", abierto(own_sequence=1), critica(evidence=cita)),
                    ("decidir", contexto_decidir([critica(evidence=cita)]), division),
                ):
                    with self.subTest(fase=fase, cita=cita):
                        resultado = d.interpretar(fase, respuesta(datos), contexto=dict(contexto, background=fondo))
                        self.assertEqual(resultado, datos)
            with self.subTest(fragmento=referencia), self.assertRaises(ValueError):
                d.interpretar("criticar", respuesta(critica(evidence=referencia)),
                              contexto=abierto(own_sequence=1, background=fondo))

    def test_mencionar_el_tipo_de_identificador_no_inventa_una_fuente(self):
        ayuda = dict(human_help="Falta el ISBN del cuaderno ficticio y el PMID del informe.")
        self.assertEqual(d.interpretar("proponer", respuesta(ayuda), contexto=BASE), ayuda)
        comentario = critica(evidence="Data: two simulated samples in [F1].")
        self.assertEqual(d.interpretar("criticar", respuesta(comentario), contexto=abierto(own_sequence=1)),
                         comentario)

    def test_guiones_tipograficos_del_isbn_no_omiten_el_cotejo(self):
        for referencia in ("ISBN\u201113: 978-0-00-000000-0", "ISBN–10 0000000000", "ISBN ‐ 13 : 9780000000000"):
            fuente = f"Mapa ficticio de Zeta · {referencia}"
            for fase, contexto, datos in (
                ("proponer", BASE, original(assumptions=[fuente])),
                ("criticar", abierto(own_sequence=1), critica(evidence=fuente)),
                ("decidir", contexto_decidir(), decision(dissent=[fuente])),
            ):
                with self.subTest(fase=fase, referencia=referencia):
                    for caso in (datos, dict(human_help=f"Verificar {referencia}.")):
                        with self.assertRaisesRegex(ValueError, "bibliográficos"):
                            d.interpretar(fase, respuesta(caso), contexto=contexto)
                    autorizado = dict(contexto, background=[*contexto["background"], fuente])
                    self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=autorizado), datos)

    def test_pedir_el_isbn_sin_aportar_un_numero_es_ayuda_valida(self):
        ayuda = dict(human_help="Falta el ISBN\u201113 del mapa ficticio.")
        self.assertEqual(d.interpretar("proponer", respuesta(ayuda), contexto=BASE), ayuda)


class EstructuraDeIdentificadoresP02(unittest.TestCase):
    """Pedir un identificador es ayuda legítima. Aportar uno ajeno a background no lo es."""

    def casos(self, texto):
        for fase, contexto, datos in (
            ("proponer", BASE, original(assumptions=[texto])),
            ("criticar", abierto(own_sequence=1), critica(reason=texto)),
            ("criticar", abierto(own_sequence=1), critica(evidence=texto)),
            ("decidir", contexto_decidir(), decision(dissent=[texto])),
        ):
            yield fase, contexto, datos
            yield fase, contexto, dict(human_help=texto)

    def test_pedir_el_dato_tras_dos_puntos_se_admite_en_cada_fase(self):
        for texto in (
            "Falta el ISBN: solicita el dato al responsable.",
            "Falta el ISBN:solicita el dato al responsable.",
            "Falta el ISBN-13: solicita el dato al responsable.",
            "Falta el ISBN 13 del mapa ficticio.",
            "Falta el ISBN: 2 cuadernos ficticios no lo indican.",
            "Falta el PMID: el responsable conserva el informe ficticio.",
            "Falta el PMID: [2] no lo incluye.",
            "Falta el DOI: consulta al equipo del valle.",
            "Falta el arXiv: pide la ficha del informe simulado.",
            "Missing ISBN: ask the curator for it.",
            "Missing PMID: request it from the archive.",
        ):
            for fase, contexto, datos in self.casos(texto):
                with self.subTest(fase=fase, texto=texto, datos=datos):
                    self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=contexto), datos)

    def test_identificador_inventado_se_rechaza_en_cada_fase(self):
        for referencia in (
            "PMID: 999999999", "PMID: 123", "PMID=999999999", "PMID: (999999999)", "PMID: n.º 999999999",
            "PMID: número 999999999", "PMID: véase 999999999", "PMID: [F1] 999999999", "PMID: PMC999999",
            "ISBN: 978-0-00-000000-0", "ISBN: «978 0 00 000000 0»", "ISBN 13: 9780000000000",
            "ISBN (13): 9780000000000", "ISBN: 0-00-000000-X", "ISBN: solicita el 978-0-00-000000-0",
            "arXiv: 9999.99999", "arXiv: hep-th/9999999", "arXiv:math.GT/9999999", "arXiv: véase 9999.99999",
            "DOI: 10.9999", "DOI: 10.0000/ficticio", "doi: 10/ficticio",
        ):
            texto = f"Contrastar el mapa con {referencia}."
            for fase, contexto, datos in self.casos(texto):
                with self.subTest(fase=fase, referencia=referencia, datos=datos), \
                        self.assertRaisesRegex(ValueError, "bibliográficos"):
                    d.interpretar(fase, respuesta(datos), contexto=contexto)

    def test_una_peticion_no_oculta_el_identificador_que_la_acompana(self):
        texto = "Falta el ISBN: solicita el dato al responsable. El informe es PMID: 999999999."
        for fase, contexto, datos in self.casos(texto):
            with self.subTest(fase=fase, datos=datos), self.assertRaisesRegex(ValueError, "bibliográficos"):
                d.interpretar(fase, respuesta(datos), contexto=contexto)

    def test_critica_previa_con_peticion_llega_a_la_decision(self):
        comentario = critica(reason="Falta el ISBN: solicita el dato al responsable.")
        contexto = contexto_decidir([comentario])
        self.assertEqual(json.loads(d.decidir(contexto)[1]["content"])["comments"], [comentario])

    def test_anio_de_edicion_no_sustituye_al_identificador_que_falta(self):
        for texto in (
            "Falta el ISBN: 2025 es solo el año del mapa ficticio.",
            "Missing ISBN-13: 2025 is the publication year of the simulated map.",
            "Falta el arXiv: 2025 es el año del informe simulado.",
            "Missing arXiv: 2025. Please ask the curator for the identifier.",
        ):
            for fase, contexto, datos in self.casos(texto):
                with self.subTest(fase=fase, texto=texto, datos=datos):
                    self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=contexto), datos)

    def test_identificadores_tras_una_indicacion_requieren_antecedente_literal(self):
        for texto in (
            "PMID: véase 123.",
            "DOI: see 10.9999.",
            "ISBN-10: véase 0-00-000000-X.",
            "ISBN: consult the record 0 00 000000 x.",
            "arXiv: consultar hep-th/9999999.",
            "arXiv: see math.GT/9999999v2.",
            "arXiv: véase 9999.9999.",
        ):
            for fase, contexto, datos in self.casos(texto):
                with self.subTest(fase=fase, texto=texto, datos=datos):
                    with self.assertRaisesRegex(ValueError, "bibliográficos"):
                        d.interpretar(fase, respuesta(datos), contexto=contexto)
                    autorizado = dict(contexto, background=[*contexto["background"], texto])
                    self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=autorizado), datos)

    def test_identificador_corto_tras_consultar_requiere_antecedente_literal(self):
        for texto in (
            "PMID: consultar 123",
            "PMID: consultar 7.",
            "PMID: consúltese el número 123.",
            "PMID: consultar la ficha «123».",
            "PMID: consultar n.º 123.",
            "PMID: consultar [F1] 123.",
            "PMID: por favor, revisa 123.",
            "PMID: consultar 123 antes de decidir.",
            "PMID (ver 123).",
            "PMID consultar 123.",
            "PMID: cf. 123.",
            "PMID: check 123.",
            "PMID: please refer to record 123.",
            "DOI: consultar 10.9999.",
            "DOI: check 10/ficticio.",
        ):
            for fase, contexto, datos in self.casos(texto):
                with self.subTest(fase=fase, texto=texto, datos=datos):
                    with self.assertRaisesRegex(ValueError, "bibliográficos"):
                        d.interpretar(fase, respuesta(datos), contexto=contexto)
                    autorizado = dict(contexto, background=[*contexto["background"], texto])
                    self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=autorizado), datos)

    def test_consultar_sin_aportar_un_identificador_sigue_siendo_ayuda(self):
        for texto in (
            "Falta el PMID: consultar al responsable del archivo.",
            "Falta el PMID: consultar [2] y pedir el dato.",
            "Falta el PMID: consultar 2 cuadernos ficticios.",
            "Falta el PMID: consultar 1 informe simulado.",
            "Falta el PMID: consultar el cuaderno de la zona 2.",
            "Falta el PMID: revisión 2 del cuaderno ficticio.",
            "Missing PMID: check 2 notebooks in the simulated archive.",
            "Falta el DOI: consultar al equipo de la zona 2.",
        ):
            for fase, contexto, datos in self.casos(texto):
                with self.subTest(fase=fase, texto=texto, datos=datos):
                    self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=contexto), datos)

    def test_original_abierto_y_critica_previa_con_identificador_corto(self):
        texto = "PMID: consultar 123"
        contexto = abierto(own_sequence=1)
        contexto["proposals"][1]["proposal"]["assumptions"] = [texto]
        with self.assertRaisesRegex(ValueError, "bibliográficos"):
            d.criticar(contexto)
        with self.assertRaisesRegex(ValueError, "bibliográficos"):
            d.decidir(contexto_decidir([critica(evidence=texto)]))

    def test_registro_sin_verbo_y_con_rotulo_explicito_exige_antecedente_completo(self):
        for texto in (
            "PMID: registro 123",
            "PMID: la ficha de PubMed 7.",
            "PMID: registro [F1] n.º 123.",
            "PMID: consultar el registro con ID 123.",
            "PMID: record 123",
            "PMID: check the record with number 7.",
        ):
            for fase, contexto, datos in self.casos(texto):
                with self.subTest(fase=fase, texto=texto, ayuda="human_help" in datos):
                    fondo = contexto["background"]
                    parcial = dict(contexto, background=[*fondo, f"Ficha ficticia · {texto}"])
                    with self.assertRaisesRegex(ValueError, "bibliográficos"):
                        d.interpretar(fase, respuesta(datos), contexto=parcial)
                    literal = dict(contexto, background=[*fondo, texto])
                    self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=literal), datos)

    def test_pedir_un_registro_o_contar_articulos_no_aporta_un_pmid(self):
        for texto in (
            "Falta el PMID: la ficha del archivo de la zona 2 no lo indica.",
            "Falta el PMID: consultar 1 artículo ficticio.",
            "Missing PMID: record the date of the 2 simulated observations.",
            "Missing PMID: check 1 article in the simulated archive.",
        ):
            for fase, contexto, datos in self.casos(texto):
                with self.subTest(fase=fase, texto=texto, ayuda="human_help" in datos):
                    self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=contexto), datos)

    def test_identificador_delimitado_sin_dos_puntos_exige_antecedente_literal(self):
        for texto in (
            "PMID (999999999)",
            "PMID (123)",
            "PMID(7).",
            "PMID \uff08123\uff09.",
            "PMID (n.º 123).",
            "PMID («123»).",
            "PMID ([F1] 123).",
            "PMID (registro 123).",
            "PMID (por favor, revisa 123).",
            "PMID (dato pendiente 999999999).",
            "PMID «123».",
            "PMID - 123.",
            "PMID, 999999999.",
            "Identificador (PMID): 123.",
            "Identificador (PMID) 123.",
            "ISBN (978-0-00-000000-0).",
            "ISBN-13 (9780000000000).",
            "ISBN (solicita el 978-0-00-000000-0).",
            "arXiv (9999.99999).",
            "arXiv (hep-th/9999999).",
            "DOI (10.9999).",
        ):
            for fase, contexto, datos in self.casos(texto):
                with self.subTest(fase=fase, texto=texto, datos=datos):
                    fondo = contexto["background"]
                    parcial = dict(contexto, background=[*fondo, f"Ficha ficticia · {texto}"])
                    for ajeno in (contexto, parcial):
                        with self.assertRaisesRegex(ValueError, "bibliográficos"):
                            d.interpretar(fase, respuesta(datos), contexto=ajeno)
                    literal = dict(contexto, background=[*fondo, texto])
                    self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=literal), datos)

    def test_aclaracion_entre_parentesis_sin_identificador_sigue_siendo_ayuda(self):
        for texto in (
            "Falta el PMID (2 cuadernos ficticios no lo indican).",
            "Falta el PMID (consultar 2 cuadernos ficticios).",
            "Falta el PMID (zona 2 del valle).",
            "Falta el PMID (pendiente) del lote 202512 de Zeta.",
            "Falta el identificador (PMID). 2 de las fichas no lo indican.",
            "Falta el PMID, 2 de las fichas no lo indican.",
            "Falta el ISBN (2025 es el año del mapa ficticio).",
            "Falta el arXiv (2025 es el año del informe simulado).",
            "Falta el DOI (consultar al equipo de la zona 2).",
            "Missing PMID (ask the curator for it).",
        ):
            for fase, contexto, datos in self.casos(texto):
                with self.subTest(fase=fase, texto=texto, datos=datos):
                    self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=contexto), datos)

    def test_original_abierto_y_critica_previa_con_identificador_entre_parentesis(self):
        texto = "PMID (999999999)"
        contexto = abierto(own_sequence=1)
        contexto["proposals"][1]["proposal"]["assumptions"] = [texto]
        with self.assertRaisesRegex(ValueError, "bibliográficos"):
            d.criticar(contexto)
        with self.assertRaisesRegex(ValueError, "bibliográficos"):
            d.decidir(contexto_decidir([critica(evidence=texto)]))

    def test_identificador_delimitado_despues_del_rotulo_exige_antecedente_literal(self):
        for texto in (
            "PMID: consultar n.º (123)",
            "PMID n.° «7».",
            "PMID (n.º) 999999999.",
            "PMID: consultar el registro con ID (123).",
            "PMID: check the record with No. (7).",
            "ISBN núm. (978-0-00-000000-0).",
            "arXiv ID (9999.99999).",
            "DOI: consultar número (10.9999).",
        ):
            for fase, contexto, datos in self.casos(texto):
                with self.subTest(fase=fase, texto=texto, datos=datos):
                    fondo = contexto["background"]
                    parcial = dict(contexto, background=[*fondo, f"Ficha ficticia · {texto}"])
                    for ajeno in (contexto, parcial):
                        with self.assertRaisesRegex(ValueError, "bibliográficos"):
                            d.interpretar(fase, respuesta(datos), contexto=ajeno)
                    literal = dict(contexto, background=[*fondo, texto])
                    self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=literal), datos)

    def test_pedir_un_numero_sin_identificar_una_fuente_sigue_siendo_ayuda(self):
        for texto in (
            "¿Hay PMID? No (2 cuadernos ficticios no lo indican).",
            "PMID: no (2 cuadernos ficticios no lo indican).",
            "Falta el PMID: consultar el número (pendiente) en la zona 2.",
            "Falta el ISBN núm. (pedir al responsable del mapa ficticio).",
            "Missing arXiv ID (ask the curator for the simulated report).",
        ):
            for fase, contexto, datos in self.casos(texto):
                with self.subTest(fase=fase, texto=texto, datos=datos):
                    self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=contexto), datos)

    def test_plural_bibliografico_exige_la_lista_literal_en_cada_fase(self):
        for texto in (
            "PMIDs: 999999999 y 888888888",
            "pmids (7, 8)",
            "PMID(s): consultar 123 y 456.",
            "PMID’s: 7 and 8.",
            "PMID[F1]s: 123 y 456.",
            "ＰＭＩＤｓ： 123 y 456.",
            "PMIDs: números 7 y 8.",
            "DOIs: 10.9999 y 10.8888.",
            "ISBNs: 978-0-00-000000-0 y 978-0-00-000000-1.",
            "ISBN-10s: 0-00-000000-X and 0-00-000000-0.",
            "arXivs: 9999.99999 y 8888.88888.",
            "arXiv IDs: hep-th/9999999 and hep-th/8888888.",
        ):
            for fase, contexto, datos in self.casos(texto):
                with self.subTest(fase=fase, texto=texto, datos=datos):
                    with self.assertRaisesRegex(ValueError, "bibliográficos"):
                        d.interpretar(fase, respuesta(datos), contexto=contexto)
                    literal = dict(contexto, background=[*contexto["background"], texto])
                    self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=literal), datos)

    def test_un_pmid_autorizado_no_permite_anadir_otro_al_plural(self):
        texto = "PMIDs: 999999999 y 888888888"
        for fase, contexto, datos in self.casos(texto):
            parcial = dict(contexto, background=[*contexto["background"], "PMIDs: 999999999"])
            with self.subTest(fase=fase, datos=datos), self.assertRaisesRegex(ValueError, "bibliográficos"):
                d.interpretar(fase, respuesta(datos), contexto=parcial)

    def test_plural_en_original_abierto_y_critica_previa(self):
        texto = "PMIDs: 999999999 y 888888888"
        ronda = abierto(own_sequence=1)
        ronda["proposals"][1]["proposal"]["assumptions"] = [texto]
        debate = contexto_decidir([critica(evidence=texto)])
        for preparar, contexto in ((d.criticar, ronda), (d.decidir, debate)):
            with self.subTest(fase=preparar.__name__):
                with self.assertRaisesRegex(ValueError, "bibliográficos"):
                    preparar(contexto)
                literal = dict(contexto, background=[*contexto["background"], texto])
                self.assertEqual(json.loads(preparar(literal)[1]["content"]), literal)

    def test_pedir_identificadores_en_plural_sin_citarlos_es_ayuda_valida(self):
        for texto in (
            "Faltan los PMIDs: consultar 2 cuadernos ficticios.",
            "Faltan los PMIDs (pedir las fichas del valle).",
            "Faltan los ISBNs del mapa y los DOIs de los informes ficticios.",
            "Missing arXiv IDs: please ask the curator.",
        ):
            ayuda = dict(human_help=texto)
            for fase, contexto in (("proponer", BASE), ("criticar", abierto(own_sequence=1)),
                                   ("decidir", contexto_decidir())):
                with self.subTest(fase=fase, texto=texto):
                    self.assertEqual(d.interpretar(fase, respuesta(ayuda), contexto=contexto), ayuda)

    def test_plural_separado_y_listas_mixtas_exigen_el_antecedente_completo(self):
        for texto in (
            "PMID (s): 123",
            "PMID ( s ) (999999999 y 888888888)",
            "PMIDs: [F1] y 123",
            "PMIDs [F1] y 888888888",
            "PMID(s): consultar [1], [F2] o (7).",
            "PMIDs: check [F1] and 456.",
            "PMIDs: [F1], [F2], and 7.",
            "DOI (s): [F1] y 10.9999.",
            "ISBNs [F1] and 978-0-00-000000-0.",
            "arXiv IDs [2] y 9999.99999.",
        ):
            for fase, contexto, datos in self.casos(texto):
                with self.subTest(fase=fase, texto=texto, ayuda="human_help" in datos):
                    with self.assertRaisesRegex(ValueError, "bibliográficos"):
                        d.interpretar(fase, respuesta(datos), contexto=contexto)
                    literal = dict(contexto, background=[*contexto["background"], texto])
                    self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=literal), datos)

    def test_lista_de_antecedentes_y_cantidad_de_documentos_siguen_siendo_ayuda(self):
        for texto in (
            "Faltan los PMID (s): consultar [F1] y [F2].",
            "Faltan los PMIDs: consultar [F1] y 2 cuadernos ficticios.",
            "Missing PMIDs: check [1] and 1 simulated report.",
        ):
            for fase, contexto, datos in self.casos(texto):
                with self.subTest(fase=fase, texto=texto, ayuda="human_help" in datos):
                    self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=contexto), datos)

    def test_frecuencia_de_consulta_no_oculta_un_pmid_corto(self):
        for texto in (
            "PMID: consultar 123 dos veces",
            "PMID: consultar 123 tres veces",
            "PMID: consultar 7 SEIS días seguidos.",
            "PMID: revisar 42 dieciséis veces.",
            "PMIDs: consultar [F1] y 123 veintidós veces.",
            "PMID (consultar 123 trescientas veces).",
            "PMID: consultar 123 varias veces.",
            "PMID: check 123 countless times.",
        ):
            for fase, contexto, datos in self.casos(texto):
                with self.subTest(fase=fase, texto=texto, ayuda="human_help" in datos):
                    contenido = respuesta(datos)
                    with self.assertRaisesRegex(ValueError, "bibliográficos"):
                        d.interpretar(fase, contenido, contexto=contexto)
                    literal = dict(contexto, background=[*contexto["background"], texto])
                    self.assertEqual(d.interpretar(fase, contenido, contexto=literal), datos)

    def test_pmid_con_numeral_en_original_abierto_y_critica_previa(self):
        texto = "PMID: consultar 123 tres veces"
        ronda = abierto(own_sequence=1)
        ronda["proposals"][1]["proposal"]["assumptions"] = [texto]
        debate = contexto_decidir([critica(evidence=texto)])
        for preparar, contexto in ((d.criticar, ronda), (d.decidir, debate)):
            with self.subTest(fase=preparar.__name__):
                parcial = dict(contexto, background=[*contexto["background"], "PMID: consultar 123"])
                with self.assertRaisesRegex(ValueError, "bibliográficos"):
                    preparar(parcial)
                literal = dict(contexto, background=[*contexto["background"], texto])
                self.assertEqual(json.loads(preparar(literal)[1]["content"]), literal)

    def test_contar_documentos_y_repetir_la_consulta_sigue_siendo_valido(self):
        for texto in (
            "Falta el PMID: consultar 2 cuadernos.",
            "Falta el PMID: consultar 2 cuadernos tres veces.",
            "Missing PMIDs: check 2 notebooks several times.",
        ):
            for fase, contexto, datos in self.casos(texto):
                with self.subTest(fase=fase, texto=texto, ayuda="human_help" in datos):
                    self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=contexto), datos)

    def test_la_periodicidad_no_convierte_el_pmid_en_cantidad(self):
        for texto in (
            "PMID: consultar 123 todos los días.",
            "PMIDs: consultar [F1] y 7 todas las semanas.",
            "PMID (revisar 42 los lunes).",
            "PMID: check 123 Mondays and Fridays.",
        ):
            for fase, contexto, datos in self.casos(texto):
                with self.subTest(fase=fase, texto=texto, ayuda="human_help" in datos):
                    contenido = respuesta(datos)
                    with self.assertRaisesRegex(ValueError, "bibliográficos"):
                        d.interpretar(fase, contenido, contexto=contexto)
                    literal = dict(contexto, background=[*contexto["background"], texto])
                    self.assertEqual(d.interpretar(fase, contenido, contexto=literal), datos)

    def test_la_periodicidad_es_compatible_con_contar_fuentes(self):
        for texto in (
            "Falta el PMID: consultar 2 cuadernos todos los días.",
            "Faltan los PMIDs: consultar [F1] y 3 publicaciones todas las semanas.",
            "Missing PMID: check 2 simulated studies Mondays and Fridays.",
            "Missing PMID: check 1 fictional copy twice.",
        ):
            for fase, contexto, datos in self.casos(texto):
                with self.subTest(fase=fase, texto=texto, ayuda="human_help" in datos):
                    self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=contexto), datos)

    def test_adverbio_intercalado_no_oculta_un_identificador_corto(self):
        for texto in (
            "PMID: consultar también 123",
            "PMID: consultar TAMBIÉN el número 123.",
            "PMID: consultar, además, el registro 123.",
            "PMID: consultar cuidadosamente 7.",
            "PMID: consultar de nuevo n.º 123.",
            "PMID: consultar tres veces 123.",
            "PMID: consultar también, por favor, 123.",
            "PMID: consultar también [F1] 123.",
            "PMID (consultar también 123).",
            "PMID también consultar 123.",
            "PMID: también 123.",
            "PMIDs: consultar también [F1] y 123.",
            "PMIDs: [F1] y también 123.",
            "PMIDs: [F1] y, además, el registro 123.",
            "PMID: check also 123.",
            "PMID: please check carefully record 7.",
            "DOI: consultar también 10.9999.",
        ):
            for fase, contexto, datos in self.casos(texto):
                with self.subTest(fase=fase, texto=texto, ayuda="human_help" in datos):
                    contenido = respuesta(datos)
                    fondo = contexto["background"]
                    parcial = dict(contexto, background=[*fondo, f"Ficha ficticia · {texto}"])
                    for ajeno in (contexto, parcial):
                        with self.assertRaisesRegex(ValueError, "bibliográficos"):
                            d.interpretar(fase, contenido, contexto=ajeno)
                    literal = dict(contexto, background=[*fondo, texto])
                    self.assertEqual(d.interpretar(fase, contenido, contexto=literal), datos)

    def test_adverbio_intercalado_es_compatible_con_pedir_ayuda(self):
        for texto in (
            "Falta el PMID: consultar también 2 cuadernos ficticios.",
            "Falta el PMID: consultar además los 2 informes simulados.",
            "Falta el PMID: consultar también al equipo de la zona 2.",
            "Falta el PMID: consultar cuidadosamente el cuaderno de la zona 2.",
            "Falta el PMID: también 2 cuadernos ficticios carecen de él.",
            "Faltan los PMIDs: consultar [F1] y también 2 cuadernos ficticios.",
            "Missing PMID: check carefully 2 notebooks in the simulated archive.",
            "Missing PMID: check July 2 in the simulated calendar.",
        ):
            for fase, contexto, datos in self.casos(texto):
                with self.subTest(fase=fase, texto=texto, ayuda="human_help" in datos):
                    self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=contexto), datos)

    def test_pmid_con_adverbio_en_original_abierto_y_critica_previa(self):
        texto = "PMID: consultar también 123"
        ronda = abierto(own_sequence=1)
        ronda["proposals"][1]["proposal"]["assumptions"] = [texto]
        debate = contexto_decidir([critica(evidence=texto)])
        for preparar, contexto in ((d.criticar, ronda), (d.decidir, debate)):
            with self.subTest(fase=preparar.__name__):
                with self.assertRaisesRegex(ValueError, "bibliográficos"):
                    preparar(contexto)
                literal = dict(contexto, background=[*contexto["background"], texto])
                self.assertEqual(json.loads(preparar(literal)[1]["content"]), literal)

    def test_citas_y_locuciones_no_ocultan_el_valor_consultado(self):
        for texto in (
            "PMID: consultar[F1]también 123 dos veces.",
            "PMID: consultar por[2]favor 7.",
            "PM[F2]ID: consultar también 123.",
            "PMID: consultar por segunda vez 123.",
            "PMID: consultar también en la ficha 123.",
            "PMIDs [F1] y consultar también 123.",
            "PMID: check[1]also 123.",
            "PMID: check for the second time 123.",
            "PMIDs [F1] and check again in the record 7.",
        ):
            for fase, contexto, datos in self.casos(texto):
                with self.subTest(fase=fase, texto=texto, ayuda="human_help" in datos):
                    contenido = respuesta(datos)
                    fondo = contexto["background"]
                    parcial = dict(contexto, background=[*fondo, f"Ficha ficticia · {texto}"])
                    for ajeno in (contexto, parcial):
                        with self.assertRaisesRegex(ValueError, "bibliográficos"):
                            d.interpretar(fase, contenido, contexto=ajeno)
                    literal = dict(contexto, background=[*fondo, texto])
                    self.assertEqual(d.interpretar(fase, contenido, contexto=literal), datos)

    def test_citas_y_locuciones_con_cantidades_o_lugares(self):
        for texto in (
            "Falta el PMID: consultar[F1]también 2 cuadernos.",
            "Falta el PMID: consultar por segunda vez 2 informes.",
            "Falta el PMID: consultar también en la zona 2.",
            "Faltan los PMIDs [F1] y consultar también 2 registros.",
            "Missing PMID: check[1]also 2 notebooks.",
            "Missing PMIDs [F1] and check again in the archive of zone 2.",
        ):
            for fase, contexto, datos in self.casos(texto):
                with self.subTest(fase=fase, texto=texto, ayuda="human_help" in datos):
                    self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=contexto), datos)

    def test_cada_cita_une_o_separa_con_independencia_de_las_demas(self):
        for texto in (
            "PM[F1]ID: consultar[F2]también 123",
            "PM[F1]IDs: [F2] y 123.",
            "PM[F1]IDs: [F2]; 123.",
            "PM[F1]IDs: consultar el registro[F2]y[F1]también 123.",
            "PM[F1]ID: con[F2]sultar[F1]tam[F2]bién 123.",
            "PM[F1]ID: consultar por[F2]fa[F1]vor 7.",
            "PM[F1]ID: consultar[F2]simultánea[F1]mente 123.",
            "PM[F1][F2]ID: check[1]also 123.",
            "D[F1]OI: consultar[F2]también 10.9999.",
            "IS[F1]BN consultar[F2]también 978-0-00-000000-0.",
            "ar[F1]Xiv consultar[F2]también hep-t[F1]h/9999999.",
            "Mapa de la zona[F1]10.1[F2]234/ficticio.",
        ):
            for fase, contexto, datos in self.casos(texto):
                with self.subTest(fase=fase, texto=texto, ayuda="human_help" in datos):
                    contenido = respuesta(datos)
                    fondo = contexto["background"]
                    parcial = dict(contexto, background=[*fondo, f"Ficha ficticia · {texto}"])
                    for ajeno in (contexto, parcial):
                        with self.assertRaisesRegex(ValueError, "bibliográficos"):
                            d.interpretar(fase, contenido, contexto=ajeno)
                    literal = dict(contexto, background=[*fondo, texto])
                    self.assertEqual(d.interpretar(fase, contenido, contexto=literal), datos)

    def test_citas_independientes_son_compatibles_con_pedir_ayuda(self):
        for texto in (
            "Falta el PM[F1]ID: consultar[F2]también 2 cuadernos.",
            "Falta el PM[F1]ID: consultar[F2]también al equipo de la zona 2.",
            "Faltan los PM[F1]IDs: consultar [F2] y 2 registros.",
            "Missing PM[F1]ID: check[F2]again 2 notebooks.",
        ):
            for fase, contexto, datos in self.casos(texto):
                with self.subTest(fase=fase, texto=texto, ayuda="human_help" in datos):
                    self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=contexto), datos)

    def test_muchas_citas_independientes_se_analizan_sin_enumerar_combinaciones(self):
        # Con 60 separadores, probar cada combinación no terminaría.
        consulta = "Falta el PM[F1]ID: consultar" + "[F2]también" * 60
        inventado = dict(human_help=f"{consulta} 123.")
        with self.assertRaisesRegex(ValueError, "bibliográficos"):
            d.interpretar("proponer", respuesta(inventado), contexto=BASE)
        ayuda = dict(human_help=f"{consulta} 2 cuadernos.")
        self.assertEqual(d.interpretar("proponer", respuesta(ayuda), contexto=BASE), ayuda)

    def test_listas_con_sigla_interrumpida_exigen_el_ultimo_identificador_literal(self):
        for texto in (
            "PM[F1]IDs [F2], [F1] y 123.",
            "PM[F1]IDs [F2], [F1], and check[F2]also 7.",
            "PM[F1]IDs [F2], [F1] & 42.",
        ):
            for fase, contexto, datos in self.casos(texto):
                with self.subTest(fase=fase, texto=texto, ayuda="human_help" in datos):
                    contenido = respuesta(datos)
                    with self.assertRaisesRegex(ValueError, "bibliográficos"):
                        d.interpretar(fase, contenido, contexto=contexto)
                    literal = dict(contexto, background=[*contexto["background"], texto])
                    self.assertEqual(d.interpretar(fase, contenido, contexto=literal), datos)

    def test_lista_con_citas_no_convierte_una_cantidad_en_pmid_directo(self):
        for texto in (
            "Faltan los PM[F1]IDs: [F2] y 2 registros no los indican.",
            "Faltan los PMIDs: [F1], [F2] y 2 cuadernos no los indican.",
            "Faltan los PM[F1]IDs: [F1] & 2 mapas no los indican.",
            "Faltan los PMIDs: [F2], 2 mapas y 1 cuaderno no los indican.",
            "Missing PM[F1]IDs: [F2] and 1 simulated report omit them.",
        ):
            for fase, contexto, datos in self.casos(texto):
                with self.subTest(fase=fase, texto=texto, ayuda="human_help" in datos):
                    self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=contexto), datos)

    def test_lista_literal_conserva_el_cotejo_de_cada_indice_real(self):
        texto = "PM[F1]IDs [F2], [F9] y 123."
        for fase, contexto, datos in self.casos(texto):
            literal = dict(contexto, background=[*contexto["background"], texto])
            with self.subTest(fase=fase, ayuda="human_help" in datos):
                with self.assertRaisesRegex(ValueError, "antecedente inexistente"):
                    d.interpretar(fase, respuesta(datos), contexto=literal)

    def test_citas_independientes_en_original_abierto_y_critica_previa(self):
        texto = "PM[F1]ID: consultar[F2]también 123"
        ronda = abierto(own_sequence=1)
        ronda["proposals"][1]["proposal"]["assumptions"] = [texto]
        debate = contexto_decidir([critica(evidence=texto)])
        for preparar, contexto in ((d.criticar, ronda), (d.decidir, debate)):
            with self.subTest(fase=preparar.__name__):
                with self.assertRaisesRegex(ValueError, "bibliográficos"):
                    preparar(contexto)
                literal = dict(contexto, background=[*contexto["background"], texto])
                self.assertEqual(json.loads(preparar(literal)[1]["content"]), literal)

    def test_consultar_de_inmediato_exige_antecedente_literal_para_el_identificador(self):
        for texto in (
            "PMID: consultar de inmediato 123",
            "PMID: consultar, DE INMEDIATO, el registro 7.",
            "PMID: consultar de[F1]inmediato 123.",
            "PM[F1]ID: con[F2]sultar[F1]de[2]in[F1]mediato 7.",
            "PM[F1]IDs: [F2] y consultar de[F1]inme[F2]diato 123.",
        ):
            for fase, contexto, datos in self.casos(texto):
                with self.subTest(fase=fase, texto=texto, campo=list(datos)):
                    contenido = respuesta(datos)
                    fondo = contexto["background"]
                    parcial = dict(contexto, background=[*fondo, f"Ficha ficticia · {texto}"])
                    for ajeno in (contexto, parcial):
                        with self.assertRaisesRegex(ValueError, "bibliográficos"):
                            d.interpretar(fase, contenido, contexto=ajeno)
                    literal = dict(contexto, background=[*fondo, texto])
                    self.assertEqual(d.interpretar(fase, contenido, contexto=literal), datos)

    def test_consultar_de_inmediato_admite_cantidades_y_lugares(self):
        for texto in (
            "Falta el PMID: consultar de inmediato 2 cuadernos ficticios.",
            "Falta el PM[F1]ID: consultar[F2]de[F1]in[F2]mediato 1 informe.",
            "Faltan los PM[F1]IDs: [F2] y consultar de[F1]inme[F2]diato 2 registros.",
            "Falta el PMID: consultar de inmediato al equipo de la zona 2.",
        ):
            for fase, contexto, datos in self.casos(texto):
                with self.subTest(fase=fase, texto=texto, campo=list(datos)):
                    self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=contexto), datos)

    def test_consulta_inmediata_distingue_identificadores_de_cantidades(self):
        for consulta, cantidad in (
            ("PMID: consultar de forma inmediata", "2 cuadernos"),
            ("PM[F1]ID: consultar[F2]de[F1]forma[F2]inmediata", "1 informe"),
            ("PM[F1]IDs: [F2] y consultar de manera[F1]inme[F2]diata", "2 registros"),
            ("PMID: revisar al instante", "2 mapas"),
            ("PMID: consultar en seguida", "2 documentos"),
            ("PMID: consultar enseguida", "1 libro"),
            ("PM[F1]ID: check[F2]at[F1]once", "2 notebooks"),
            ("PMID: check right away", "1 report"),
        ):
            texto = f"{consulta} 123"
            for fase, contexto, datos in self.casos(texto):
                with self.subTest(fase=fase, texto=texto, campos=list(datos)):
                    contenido = respuesta(datos)
                    with self.assertRaisesRegex(ValueError, "bibliográficos"):
                        d.interpretar(fase, contenido, contexto=contexto)
                    literal = dict(contexto, background=[*contexto["background"], texto])
                    self.assertEqual(d.interpretar(fase, contenido, contexto=literal), datos)
            ayuda = f"{consulta} {cantidad}"
            for fase, contexto, datos in self.casos(ayuda):
                with self.subTest(fase=fase, texto=ayuda, campos=list(datos)):
                    self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=contexto), datos)

    def test_consultar_sin_demora_requiere_el_antecedente_completo(self):
        for texto in (
            "PMID: consultar sin demora 123",
            "PMID: consultar, SIN DEMORA, el registro 7.",
            "PM[F1]ID: con[F2]sultar[F1]sin[2]de[F1]mora 123.",
            "PM[F1]IDs: [F2] y consultar sin[F1]demo[F2]ra 7.",
            "PMID: consultar sin demoras 7.",
            "PMID: revisar sin más demora 42.",
            "PMID: consultar sin dilación 123.",
            "PMID: consultar sin dilaciones 123.",
            "PMID: consultar sin tardanza 123.",
            "PMID: consultar sin retraso 7.",
            "PMID: consultar sin perder tiempo 42.",
            "PMID: consultar lo antes posible 7.",
            "PMID: consultar a la brevedad 7.",
            "PMID: consultar a la mayor brevedad 123.",
            "PMID: check straight away 7.",
            "PM[F1]ID: check[F2]without[F1]de[F2]lay 123.",
            "PMID: check without further delay 7.",
            "PMID: check as soon as possible 42.",
        ):
            for fase, contexto, datos in self.casos(texto):
                with self.subTest(fase=fase, texto=texto, campos=list(datos)):
                    contenido = respuesta(datos)
                    fondo = contexto["background"]
                    parcial = dict(contexto, background=[*fondo, f"Ficha ficticia · {texto}"])
                    for ajeno in (contexto, parcial):
                        with self.assertRaisesRegex(ValueError, "bibliográficos"):
                            d.interpretar(fase, contenido, contexto=ajeno)
                    literal = dict(contexto, background=[*fondo, texto])
                    self.assertEqual(d.interpretar(fase, contenido, contexto=literal), datos)

    def test_consultar_sin_demora_admite_cantidades_y_lugares(self):
        for texto in (
            "Falta el PMID: consultar sin demora 2 cuadernos ficticios.",
            "Falta el PM[F1]ID: consultar[F2]sin[F1]de[F2]mora 1 informe.",
            "Faltan los PM[F1]IDs: [F2] y consultar sin[F1]demo[F2]ra 2 registros.",
            "Falta el PMID: consultar sin demora al equipo de la zona 2.",
            "Missing PM[F1]ID: check[F2]without[F1]de[F2]lay 2 notebooks.",
        ):
            for fase, contexto, datos in self.casos(texto):
                with self.subTest(fase=fase, texto=texto, campos=list(datos)):
                    self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=contexto), datos)

    def test_sin_demora_en_original_abierto_y_critica_previa(self):
        texto = "PMID: consultar sin demora 123"
        ronda = abierto(own_sequence=1)
        ronda["proposals"][1]["proposal"]["assumptions"] = [texto]
        debate = contexto_decidir([critica(evidence=texto)])
        for preparar, contexto in ((d.criticar, ronda), (d.decidir, debate)):
            with self.subTest(fase=preparar.__name__):
                with self.assertRaisesRegex(ValueError, "bibliográficos"):
                    preparar(contexto)
                literal = dict(contexto, background=[*contexto["background"], texto])
                self.assertEqual(json.loads(preparar(literal)[1]["content"]), literal)

    def test_modificadores_de_demora_no_ocultan_un_identificador_corto(self):
        for texto in (
            "PMID: consultar sin más dilación 123",
            "PM[F1]IDs: [F2] y consultar sin[F1]más[F2]di[F1]laciones 7.",
            "PMID: revisar sin demora alguna el registro 42.",
            "PMID: consultar sin ningún retraso 7.",
            "PMID: consultar sin perder más tiempo 123.",
            "PM[F1]ID: check[F2]without[F1]any[F2]further[F1]de[F2]lay 7.",
        ):
            for fase, contexto, datos in self.casos(texto):
                with self.subTest(fase=fase, texto=texto, campos=list(datos)):
                    contenido = respuesta(datos)
                    fondo = contexto["background"]
                    parcial = dict(contexto, background=[*fondo, f"Ficha ficticia · {texto}"])
                    for ajeno in (contexto, parcial):
                        with self.assertRaisesRegex(ValueError, "bibliográficos"):
                            d.interpretar(fase, contenido, contexto=ajeno)
                    literal = dict(contexto, background=[*fondo, texto])
                    self.assertEqual(d.interpretar(fase, contenido, contexto=literal), datos)

    def test_modificadores_de_demora_con_cantidades_y_lugares(self):
        for texto in (
            "Falta el PMID: consultar sin más dilación 2 cuadernos.",
            "Faltan los PM[F1]IDs: [F2] y consultar sin[F1]más[F2]di[F1]laciones 1 informe.",
            "Falta el PMID: consultar sin demora alguna al equipo de la zona 2.",
            "Falta el PMID: consultar sin el mapa de la zona 2.",
            "Missing PM[F1]ID: check[F2]without[F1]any[F2]further[F1]de[F2]lay 2 notebooks.",
        ):
            for fase, contexto, datos in self.casos(texto):
                with self.subTest(fase=fase, texto=texto, campos=list(datos)):
                    self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=contexto), datos)

    def comprobar_rechazo_sin_literal(self, textos):
        for texto in textos:
            for fase, contexto, datos in self.casos(texto):
                with self.subTest(fase=fase, texto=texto, campos=list(datos)):
                    contenido = respuesta(datos)
                    fondo = contexto["background"]
                    parcial = dict(contexto, background=[*fondo, f"Ficha ficticia · {texto}"])
                    for ajeno in (contexto, parcial):
                        with self.assertRaisesRegex(ValueError, "bibliográficos"):
                            d.interpretar(fase, contenido, contexto=ajeno)
                    literal = dict(contexto, background=[*fondo, texto])
                    self.assertEqual(d.interpretar(fase, contenido, contexto=literal), datos)

    def test_consultar_sin_falta_requiere_el_antecedente_completo(self):
        self.comprobar_rechazo_sin_literal((
            "PMID: consultar sin falta 123",
            "PMID: consultar, SIN FALTA, el registro 7.",
            "PMID: sin falta 123.",
            "PM[F1]ID: con[F2]sultar[F1]sin[2]fal[F1]ta 123.",
            "PM[F1]IDs: [F2] y consultar sin[F1]fal[F2]ta 7.",
            "PMID: check without fail 42.",
        ))

    def test_locuciones_no_enumeradas_no_ocultan_un_identificador_corto(self):
        self.comprobar_rechazo_sin_literal((
            "PMID: consultar sin excusa 123 dos veces.",
            "PMID: consultar sin ninguna excusa el registro 7.",
            "PMID: consultar con prisa 123",
            "PMID: revisar con la mayor celeridad 7.",
            "PMID: consultar cueste lo que cueste 42.",
            "PMID: consultar como sea 123 y 456.",
            "PMID: consultar con prisa 123 todos los días.",
            "PMID (consultar con prisa n.º 123).",
            "PM[F1]ID: consultar[F2]con[F1]pri[F2]sa 7.",
            "PM[F1]IDs: [F2] y consultar con[F1]prisa 123.",
            "PMID: check without excuses 123.",
            "PMID: check right now 7.",
            "DOI: consultar con prisa 10.9999.",
        ))

    def test_locuciones_con_cantidades_lugares_y_fechas_siguen_siendo_ayuda(self):
        for texto in (
            "Falta el PMID: consultar sin falta 2 cuadernos ficticios.",
            "Falta el PM[F1]ID: consultar[F2]sin[F1]fal[F2]ta 1 informe.",
            "Faltan los PM[F1]IDs: [F2] y consultar sin[F1]falta 2 registros.",
            "Falta el PMID: consultar sin falta al equipo de la zona 2.",
            "Falta el PMID: consultar sin falta la página 2 del mapa.",
            "Falta el PMID: consultar con prisa 2 mapas.",
            "Falta el PMID: consultar con prisa la tabla 2.",
            "Falta el PMID: consultar con prisa al equipo 2.",
            "Falta el PMID: consultar con calma el informe de mayo de 2031.",
            "Falta el PMID: consultar si hay 2 equipos disponibles.",
            "Missing PMID: check without fail 2 notebooks.",
            "Missing PMID: check with care zone 2.",
        ):
            for fase, contexto, datos in self.casos(texto):
                with self.subTest(fase=fase, texto=texto, campos=list(datos)):
                    self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=contexto), datos)

    def test_locuciones_en_original_abierto_y_critica_previa(self):
        for texto in ("PMID: consultar sin falta 123", "PMID: consultar con prisa 123"):
            ronda = abierto(own_sequence=1)
            ronda["proposals"][1]["proposal"]["assumptions"] = [texto]
            debate = contexto_decidir([critica(evidence=texto)])
            for preparar, contexto in ((d.criticar, ronda), (d.decidir, debate)):
                with self.subTest(fase=preparar.__name__, texto=texto):
                    with self.assertRaisesRegex(ValueError, "bibliográficos"):
                        preparar(contexto)
                    literal = dict(contexto, background=[*contexto["background"], texto])
                    self.assertEqual(json.loads(preparar(literal)[1]["content"]), literal)

    def test_consulta_extensa_sin_identificador_termina_y_se_admite(self):
        ayuda = dict(human_help="Falta el PMID: consultar " + "sin excusa con prisa " * 200 + "al equipo 2.")
        self.assertEqual(d.interpretar("proponer", respuesta(ayuda), contexto=BASE), ayuda)

    def test_objeto_de_consulta_antes_de_indicar_la_finalidad_o_el_lugar(self):
        self.comprobar_rechazo_sin_literal((
            "PMID: consultar con prisa 123 para contrastar.",
            "PMID: consultar con prisa el 7.",
            "PM[F1]ID: con[F2]sultar con prisa el 123[F1]para contrastar.",
            "PMIDs: consultar con prisa 7 y 42 en el archivo ficticio.",
            "PMID: check with care the 7 to compare the records.",
            "PMID: consultar, con toda la atención que exige la revisión de los dos informes ficticios, 123.",
        ))

    def test_finalidad_de_la_consulta_respeta_cantidades_fechas_y_lugares(self):
        for texto in (
            "Falta el PMID: consultar con prisa los 2 informes para contrastar.",
            "Falta el PM[F1]ID: con[F2]sultar con prisa al equipo 2[F1]para contrastar.",
            "Falta el PMID: consultar con prisa 2 equipos en el valle.",
            "Falta el PMID: consultar con prisa el 2 de mayo.",
            "Falta el PMID: consultar con prisa la tabla 2 para comparar.",
            "Missing PMID: check with care the 2 notebooks to compare the records.",
        ):
            for fase, contexto, datos in self.casos(texto):
                with self.subTest(fase=fase, texto=texto, campos=list(datos)):
                    self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=contexto), datos)

    def test_rotulo_explicito_identifica_el_valor_aunque_la_frase_continue(self):
        self.comprobar_rechazo_sin_literal((
            "PMID: consultar con prisa n.º 123 y comprobar el registro",
            "PMID: consultar con prisa nº 7 y comprobar el registro.",
            "PMID: consultar con prisa el número 123 comprobando la fecha.",
            "PMID: consultar con prisa núm. (42) que figura en el archivo.",
            "PMID: acudir y consultar con prisa al n.º 123 y anotar la fecha.",
            "PMID: consultar con prisa el registro 123 comprobando la fecha.",
            "PM[F1]ID: consultar[F2]con prisa n.º 123[F1] y comprobar el registro.",
            "PMID: check with care number 7 and compare the dates.",
            "PMID: check with care ID 123 listed in the archive.",
        ))

    def test_continuacion_con_otra_accion_no_oculta_un_valor_sin_rotulo(self):
        self.comprobar_rechazo_sin_literal((
            "PMID: consultar con prisa 123 y comprobar el registro.",
            "PMID: consultar con prisa 123 o pedir ayuda.",
            "PMID: consultar con prisa 123 y más tarde comprobar la fecha.",
            "PMIDs: consultar con prisa 7 y 42 y comprobar las fechas.",
            "PMID: consultar con prisa el mapa y 123.",
            "PMID consultar con prisa 999999999 y comprobar el registro.",
            "PM[F1]ID: consultar[F2]con prisa 123[F1] y comprobar el registro.",
            "PMID: check with care 7 & compare the dates.",
        ))

    def test_continuacion_verbal_respeta_cantidades_y_numeros_de_otros_objetos(self):
        for texto in (
            "Falta el PMID: consultar con prisa 2 cuadernos y comprobar el registro.",
            "Falta el PMID: consultar con prisa al equipo n.º 2 y comprobar el registro.",
            "Falta el PMID: consultar con prisa al equipo simulado número 2 y pedir el dato.",
            "Falta el PMID: consultar con prisa la zona 2 y comprobar el mapa.",
            "Falta el PMID: consultar con prisa 2 o más equipos.",
            "Falta el PMID: consultar con prisa 2 o tres equipos.",
            "Falta el PMID: consultar con prisa 2 y 3 mapas.",
            "Falta el PM[F1]ID: consultar[F2]con prisa 2[F1] o más equipos.",
            "Falta el PMID: consultar con prisa a uno y no 2 equipos.",
            "Falta el PMID: consultar con prisa el número pendiente y comprobar la zona 2.",
            "Missing PMID: check with care 2 or more teams.",
            "Missing PMID: check with care team number 2 and compare the dates.",
        ):
            for fase, contexto, datos in self.casos(texto):
                with self.subTest(fase=fase, texto=texto, campos=list(datos)):
                    self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=contexto), datos)

    def test_continuacion_verbal_en_original_abierto_y_critica_previa(self):
        for texto in ("PMID: consultar con prisa n.º 123 y comprobar el registro",
                      "PMID: consultar con prisa 123 y comprobar el registro"):
            ronda = abierto(own_sequence=1)
            ronda["proposals"][1]["proposal"]["assumptions"] = [texto]
            debate = contexto_decidir([critica(evidence=texto)])
            for preparar, contexto in ((d.criticar, ronda), (d.decidir, debate)):
                with self.subTest(fase=preparar.__name__, texto=texto):
                    with self.assertRaisesRegex(ValueError, "bibliográficos"):
                        preparar(contexto)
                    literal = dict(contexto, background=[*contexto["background"], texto])
                    self.assertEqual(json.loads(preparar(literal)[1]["content"]), literal)

    def test_articulo_o_preposicion_antes_del_rotulo_no_ocultan_el_identificador(self):
        self.comprobar_rechazo_sin_literal((
            "PMID: consultar con prisa el ID 123 y comprobar el registro.",
            "PMID: consultar con prisa el nº 7 que figura en el archivo.",
            "PMID: revisar con calma el PMC 42 indicado en la ficha.",
            "PM[F1]ID: consultar con prisa el I[F2]D 123 y comparar.",
            "PMID: check with care the ID 7 listed in the archive.",
            "PMID: check with care details of ID 7 listed in the archive.",
        ))

    def test_oracion_de_relativo_tras_el_identificador_sin_rotulo(self):
        self.comprobar_rechazo_sin_literal((
            "PMID: consultar con prisa 123 que figura en la ficha.",
            "PMID: revisar con calma el 7 que se menciona en el informe.",
            "PMID: check with care 42 which appears in the record.",
            "PMID: check with care the 7 that appears in the record.",
        ))

    def test_cantidades_y_rotulos_del_equipo_siguen_siendo_ayuda(self):
        for texto in (
            "Falta el PMID: consultar sin falta 2 equipos que tengan el informe.",
            "Falta el PMID: consultar sin falta 2 o más equipos.",
            "Falta el PMID: consultar con prisa al equipo ID 2 y pedir la ficha.",
            "Falta el PMID: consultar con prisa el equipo nº 2 que preparó la ficha.",
            "Missing PMID: check without fail 2 or more teams.",
            "Missing PMID: check with care the team ID 7 listed in the archive.",
        ):
            for fase, contexto, datos in self.casos(texto):
                with self.subTest(fase=fase, texto=texto, campos=list(datos)):
                    self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=contexto), datos)

    def test_identificador_rotulado_no_depende_del_verbo_introductorio(self):
        self.comprobar_rechazo_sin_literal((
            "PMID: localizar el identificador 123 y comprobar el registro",
            "PMID: obtener del archivo el n.º 7 comprobando la fecha.",
            "PMID: facilitamos el número 42 indicado en la ficha.",
            "PMID: localizar en el mapa el ID 123 indicado en la ficha.",
            "PMID: localizar el registro 123 comprobando la fecha.",
            "PMID: el identificador es 123.",
            "PMID (localizar el identificador 7 y comparar).",
            "PMID localizar el ID 42 indicado en la ficha.",
            "Falta el PMID del mapa: localizar el identificador 123 y comprobar la fecha.",
            "PM[F1]ID: locali[F2]zar el identi[F1]ficador 123 y comprobar el registro.",
            "PMIDs: [F1], [F2] y localizar el identificador 7 indicado en la ficha.",
            "PMID: locate the identifier 123 and compare the record.",
            "PMID: we obtained ID 7 listed in the archive.",
            "PMIDs: find identifiers 7 and 8 listed in the archive.",
            "PMID: the identifier is 123.",
        ))

    def test_busqueda_con_otro_verbo_no_oculta_un_valor_sin_rotulo(self):
        self.comprobar_rechazo_sin_literal((
            "PMID: localizar 123 y comprobar el registro.",
            "PMID: localizar con prisa el 7.",
            "PMID: hay que localizar 42 en el archivo.",
            "PMID localizar 123.",
            "PM[F1]ID: locali[F2]zar 123 y comprobar el registro.",
            "PMID: locate 123 and compare the dates.",
            "DOI: localizar 10.9999.",
        ))

    def test_otros_verbos_respetan_cantidades_y_numeros_ajenos(self):
        for texto in (
            "Falta el PMID: localizar 2 cuadernos y pedir el identificador.",
            "Falta el PMID: localizar 2 zonas del valle.",
            "Falta el PMID: localizar el identificador en 2 cuadernos.",
            "Falta el PMID: solicitar el identificador pendiente al equipo de la zona 2.",
            "Falta el PMID: localizar al equipo número 2 y comprobar el registro.",
            "Falta el PMID: localizar al equipo con identificador 2 y pedir el dato.",
            "Falta el PMID: preguntar a las 10.",
            "Falta el PMID del número 2 de la revista ficticia.",
            "Falta el PMID (pendiente) del registro 7 de Zeta.",
            "Falta el PM[F1]ID: locali[F2]zar 2 cuadernos y pedir el dato.",
            "Falta el DOI: localizar al equipo de la zona 2.",
            "Missing PMID: locate 2 notebooks and ask for the identifier.",
            "Missing PMID: locate team number 2 and compare the dates.",
            "Missing PMID: find 2 or more teams.",
        ):
            for fase, contexto, datos in self.casos(texto):
                with self.subTest(fase=fase, texto=texto, campos=list(datos)):
                    self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=contexto), datos)

    def test_otros_verbos_en_original_abierto_y_critica_previa(self):
        for texto in ("PMID: localizar el identificador 123 y comprobar el registro",
                      "PMID: locate the identifier 123 and compare the record"):
            ronda = abierto(own_sequence=1)
            ronda["proposals"][1]["proposal"]["assumptions"] = [texto]
            debate = contexto_decidir([critica(evidence=texto)])
            for preparar, contexto in ((d.criticar, ronda), (d.decidir, debate)):
                with self.subTest(fase=preparar.__name__, texto=texto):
                    with self.assertRaisesRegex(ValueError, "bibliográficos"):
                        preparar(contexto)
                    literal = dict(contexto, background=[*contexto["background"], texto])
                    self.assertEqual(json.loads(preparar(literal)[1]["content"]), literal)

    def test_busqueda_extensa_sin_identificador_termina_y_se_admite(self):
        ayuda = dict(human_help="Falta el PMID: " + "localizar y pedir ayuda " * 200 + "al equipo 2.")
        self.assertEqual(d.interpretar("proponer", respuesta(ayuda), contexto=BASE), ayuda)

    def test_rotulo_despues_de_cantidades_o_lugares_exige_el_antecedente_completo(self):
        self.comprobar_rechazo_sin_literal((
            "PMID: localizar en 2 cuadernos el identificador 123 y comprobar el registro.",
            "PMID: consultar con prisa en la zona 2 el n.º 7 y contrastar las fechas.",
            "PMID: el equipo ID 2 indica que el identificador es 42.",
            "PM[F1]ID: en 3 mapas de la zona 2 figura el identi[F2]ficador 7.",
            "PMID: locate in 2 notebooks the identifier 123 and compare the record.",
            "PMID: team number 2 provided ID 7 listed in the archive.",
        ))

    def test_la_propia_sigla_puede_rotular_el_valor(self):
        self.comprobar_rechazo_sin_literal((
            "El PMID es 123 y hace falta comprobarlo.",
            "PMID: era el 7.",
            "The PMID is 123 according to the fictional report.",
            "PMID: was 7.",
        ))

    def test_cantidades_y_equipos_numerados_sin_referencia_siguen_siendo_ayuda(self):
        for texto in (
            "Falta el PMID: localizar en 2 cuadernos el identificador pendiente.",
            "Falta el PMID: en la zona 2 preguntar al equipo ID 7.",
            "Falta el PMID: consultar 2 mapas y pedir ayuda al equipo con identificador 3.",
            "Falta el PMID: consultar 2 mapas. El identificador 7 corresponde al equipo.",
            "Missing PMID: check 2 notebooks and ask team number 7.",
            "Missing PMID: in zone 2 ask the team with identifier 3.",
        ):
            for fase, contexto, datos in self.casos(texto):
                with self.subTest(fase=fase, texto=texto, campos=list(datos)):
                    self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=contexto), datos)

    def test_rotulo_tras_cantidad_en_original_abierto_y_critica_previa(self):
        texto = "PMID: localizar en 2 cuadernos el identificador 123 y comprobar el registro."
        ronda = abierto(own_sequence=1)
        ronda["proposals"][1]["proposal"]["assumptions"] = [texto]
        debate = contexto_decidir([critica(evidence=texto)])
        for preparar, contexto in ((d.criticar, ronda), (d.decidir, debate)):
            with self.subTest(fase=preparar.__name__):
                with self.assertRaisesRegex(ValueError, "bibliográficos"):
                    preparar(contexto)
                literal = dict(contexto, background=[*contexto["background"], texto])
                self.assertEqual(json.loads(preparar(literal)[1]["content"]), literal)

    def test_atribucion_del_pmid_con_complemento_exige_el_literal_completo(self):
        self.comprobar_rechazo_sin_literal((
            "El PMID del artículo es 123",
            "El PMID de la publicación ficticia era el 7.",
            "El PMID del artículo 2 de la zona 3 es el número 42.",
            "El PMID asignado al informe es 7 y queda por comprobar.",
            "El PM[F1]ID del artículo [F2] es 123.",
            "Los PMIDs de los artículos son 7 y 42.",
            "PMID del artículo ficticio: 123.",
            "The PMID of the article is 123",
            "The PMID for fictional article 2 was 7.",
            "The PMID assigned to the report is ID 42.",
            "The PMIDs of the simulated studies are 7 and 42.",
            "PMID of the report = 7.",
        ))

    def test_numero_del_articulo_y_cantidades_ajenas_no_atribuyen_un_pmid(self):
        for texto in (
            "Falta el PMID del artículo 2 de la zona 3.",
            "Falta el PMID del artículo y el total es 2.",
            "Falta el PMID de la publicación. El número de mapas es 2.",
            "Falta el PMID del artículo: 2 cuadernos no lo indican.",
            "Falta el PMID del artículo: 2 de las fichas están incompletas.",
            "Missing PMID for article 2 in zone 3.",
            "The PMID of the article is missing and the total is 2.",
            "Missing PMID of the report: 2 notebooks lack it.",
            "Missing PMID of the report: 2 of the records are incomplete.",
        ):
            for fase, contexto, datos in self.casos(texto):
                with self.subTest(fase=fase, texto=texto, campos=list(datos)):
                    self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=contexto), datos)

    def test_atribucion_del_pmid_en_original_abierto_y_critica_previa(self):
        for texto in ("El PMID del artículo es 123", "The PMID of the article is 123"):
            ronda = abierto(own_sequence=1)
            ronda["proposals"][1]["proposal"]["assumptions"] = [texto]
            debate = contexto_decidir([critica(evidence=texto)])
            for preparar, contexto in ((d.criticar, ronda), (d.decidir, debate)):
                with self.subTest(fase=preparar.__name__, texto=texto):
                    with self.assertRaisesRegex(ValueError, "bibliográficos"):
                        preparar(contexto)
                    literal = dict(contexto, background=[*contexto["background"], texto])
                    self.assertEqual(json.loads(preparar(literal)[1]["content"]), literal)

    def test_titulo_e_inciso_no_ocultan_el_identificador_atribuido(self):
        self.comprobar_rechazo_sin_literal((
            "El PMID del artículo «Zeta y el valle» es 123.",
            "PMID: el identificador del artículo es 123.",
            "El PM[F1]ID del informe (edición 2) es el número 7.",
            'El PMID de "Zeta" es 42.',
            "The PMID of the article “Zeta and the valley” is 123.",
            "PMID: the identifier of the article is 123.",
            "The PMID for the report (volume 2) was ID 7.",
            "The PMID of 'Zeta' is 42.",
        ))

    def test_atribucion_conserva_el_formato_de_cada_tipo_de_referencia(self):
        self.comprobar_rechazo_sin_literal((
            "El ISBN del libro «Zeta» es 978-0-00-000000-0.",
            "The ISBN of the fictional book is 0-00-000000-X.",
            "El arXiv del informe ficticio es 9999.99999.",
            "The arXiv ID of the report is hep-th/9999999.",
            "El DOI del informe ficticio es 10.9999.",
            "The DOI of the fictional report is 10.9999.",
        ))

    def test_titulo_y_edicion_sin_identificador_admiten_ayuda(self):
        for texto in (
            "Falta el PMID del artículo «Zeta y el valle» (edición 2).",
            "Falta el PMID del artículo «Zeta» y el total es 2.",
            "Falta el PMID de «Zeta»: 2 cuadernos no lo indican.",
            "Missing PMID of “Zeta and the valley” (volume 2).",
            "Missing PMID of “Zeta” and the total is 2.",
            "Missing PMID of “Zeta”: 2 notebooks lack it.",
            "Falta el ISBN del libro «Zeta»: 2025 es el año de edición.",
            "Missing arXiv of the fictional report: 2025 is the year.",
        ):
            for fase, contexto, datos in self.casos(texto):
                with self.subTest(fase=fase, texto=texto, campos=list(datos)):
                    self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=contexto), datos)

    def test_revalidar_el_titulo_y_sus_citas_al_preparar_mensajes(self):
        for marca in ("[F1]", "[F99]"):
            texto = f"El PMID del artículo «Zeta y el valle {marca}» es 123."
            ronda = abierto(own_sequence=1)
            ronda["proposals"][1]["proposal"]["assumptions"] = [texto]
            debate = contexto_decidir([critica(evidence=texto)])
            for preparar, contexto in ((d.criticar, ronda), (d.decidir, debate)):
                with self.subTest(fase=preparar.__name__, marca=marca):
                    with self.assertRaisesRegex(ValueError, "bibliográficos"):
                        preparar(contexto)
                    literal = dict(contexto, background=[*contexto["background"], texto])
                    if marca == "[F99]":
                        with self.assertRaisesRegex(ValueError, "antecedente inexistente"):
                            preparar(literal)
                    else:
                        self.assertEqual(json.loads(preparar(literal)[1]["content"]), literal)

    def test_precision_tras_la_copula_no_oculta_el_identificador(self):
        self.comprobar_rechazo_sin_literal((
            "El PMID del artículo es exactamente 123",
            "El PMID es exactamente 7.",
            "El PMID del artículo es exactamente el número 42.",
            "PMID: el identificador es precisamente 123.",
            "Los PMIDs de los artículos son exactamente 7 y 42.",
            "El PM[F1]ID del artículo es[F2]exacta[F1]mente 123.",
            "PMID del artículo: exactamente 123.",
            "The PMID of the article is exactly 123",
            "The PMID is exactly 7 according to the fictional report.",
            "The PMID of the report was precisely ID 42.",
            "PMID: the identifier is exactly 123.",
        ))

    def test_matices_no_enumerados_no_ocultan_el_identificador(self):
        self.comprobar_rechazo_sin_literal((
            "El PMID del artículo es, exactamente, 123.",
            "El PMID del artículo es, si no me equivoco, 123.",
            "El PMID del artículo es sin lugar a dudas 7.",
            "The PMID of the article is, to be exact, 123.",
            "The PMID of the article is without doubt 7.",
        ))

    def test_precision_en_otros_tipos_de_referencia(self):
        self.comprobar_rechazo_sin_literal((
            "El ISBN del libro ficticio es exactamente 978-0-00-000000-0.",
            "The ISBN of the book is, to be exact, 0-00-000000-X.",
            "El arXiv del informe es exactamente 9999.99999.",
            "The arXiv ID of the report is exactly hep-th/9999999.",
            "El DOI del informe es exactamente 10.9999.",
            "The DOI of the report is, to be exact, 10.9999.",
        ))

    def test_precision_en_cantidades_y_numeros_ajenos_sigue_siendo_ayuda(self):
        for texto in (
            "Falta el PMID del artículo y el total es exactamente 2.",
            "Falta el PMID del artículo: exactamente 2 cuadernos no lo indican.",
            "El PMID del artículo es ilegible en exactamente 2 cuadernos.",
            "El PMID del artículo es ilegible en la página 2.",
            "El PMID del artículo es ilegible y el total es 2.",
            "El PMID es exactamente lo que falta en la zona 2.",
            "Falta el ISBN del libro y el año es exactamente 2025.",
            "The PMID of the article is missing and the total is exactly 2.",
            "The PMID of the article is missing in exactly 2 notebooks.",
            "The PMID of the article is still missing in zone 2.",
        ):
            for fase, contexto, datos in self.casos(texto):
                with self.subTest(fase=fase, texto=texto, campos=list(datos)):
                    self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=contexto), datos)

    def test_precision_en_original_abierto_y_critica_previa(self):
        for texto in ("El PMID del artículo es exactamente 123", "The PMID of the article is exactly 123"):
            ronda = abierto(own_sequence=1)
            ronda["proposals"][1]["proposal"]["assumptions"] = [texto]
            debate = contexto_decidir([critica(evidence=texto)])
            for preparar, contexto in ((d.criticar, ronda), (d.decidir, debate)):
                with self.subTest(fase=preparar.__name__, texto=texto):
                    with self.assertRaisesRegex(ValueError, "bibliográficos"):
                        preparar(contexto)
                    literal = dict(contexto, background=[*contexto["background"], texto])
                    self.assertEqual(json.loads(preparar(literal)[1]["content"]), literal)

    def test_cita_junto_a_la_copula_no_oculta_el_identificador(self):
        self.comprobar_rechazo_sin_literal((
            "El PM[F1]ID es[F2]precisamente 7.",
            "Los PM[F1]IDs de los artículos son[F2]exacta[F1]mente 7 y 42.",
            "The PM[F1]ID of the article is[F2]exact[F1]ly 123.",
            "The PM[F1]ID of the report was[F2]precisely ID 42.",
            # Aquí la cita interrumpe el adverbio y «es» no es otra cópula.
            "El PM[F1]ID es, muy es[F2]pecialmente, 123.",
        ))

    def test_cita_junto_a_la_copula_admite_cantidades_y_numeros_ajenos(self):
        for texto in (
            "El PM[F1]ID del artículo es[F2]exacta[F1]mente lo que falta en la zona 2.",
            "El PM[F1]ID del artículo es[F2]ilegible en 2 cuadernos.",
            "Falta el PM[F1]ID: consultar es[F2]pecialmente 2 cuadernos.",
            "The PM[F1]ID of the article is[F2]miss[F1]ing in exactly 2 notebooks.",
        ):
            for fase, contexto, datos in self.casos(texto):
                with self.subTest(fase=fase, texto=texto, campos=list(datos)):
                    self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=contexto), datos)

    def test_atribucion_extensa_sin_identificador_termina_y_se_admite(self):
        for relleno in ("exactamente ", "si no me equivoco "):
            ayuda = dict(human_help="El PMID del artículo es " + relleno * 200 + "el dato pendiente.")
            with self.subTest(relleno=relleno):
                self.assertEqual(d.interpretar("proponer", respuesta(ayuda), contexto=BASE), ayuda)

    def test_citas_a_ambos_lados_del_verbo_conservan_la_atribucion(self):
        self.comprobar_rechazo_sin_literal((
            "El PM[F1]ID del informe[F2]es[F1]exacta[F2]mente 123.",
            "The PM[F1]ID of the draft[F2]is[F1]exact[F2]ly 7.",
            "El D[F1]OI del informe[F2]es[F1]precisamente 10.9999.",
            "The IS[F1]BN of the draft[F2]was[F1]precisely 0-00-000000-X.",
        ))

    def test_una_cita_autorizada_no_avala_el_siguiente_identificador_atribuido(self):
        self.comprobar_rechazo_sin_literal((
            "Los PMIDs de los artículos son exactamente [F1] y 123.",
            "The PMIDs of the reports are exactly [1], [2] and 7.",
            "Los DOI de los informes son [F2] y 10.9999.",
            "The arXiv IDs of the reports are [F1] and 9999.99999.",
        ))

    def test_citas_en_la_atribucion_conservan_recuentos_y_lugares(self):
        for texto in (
            "El PM[F1]ID del informe[F2]es[F1]ilegible en exactamente 2 cuadernos.",
            "The PM[F1]ID of the draft[F2]is[F1]missing in zone 2.",
            "El PMID del informe es [F1] y 2 de las fichas lo omiten.",
            "The PMID of the draft is [F1] and 2 notebooks omit it.",
        ):
            for fase, contexto, datos in self.casos(texto):
                with self.subTest(fase=fase, texto=texto, campos=list(datos)):
                    self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=contexto), datos)

    def test_atribucion_literal_exige_indices_vigentes_al_preparar_mensajes(self):
        texto = "Los PMIDs de los informes son [F9] y 123."
        ronda = abierto(own_sequence=1)
        ronda["proposals"][1]["proposal"]["assumptions"] = [texto]
        debate = contexto_decidir([critica(evidence=texto)])
        for preparar, contexto in ((d.criticar, ronda), (d.decidir, debate)):
            with self.subTest(fase=preparar.__name__):
                with self.assertRaisesRegex(ValueError, "bibliográficos"):
                    preparar(contexto)
                literal = dict(contexto, background=[*contexto["background"], texto])
                with self.assertRaisesRegex(ValueError, "antecedente inexistente"):
                    preparar(literal)

    def comprobar_ayuda(self, textos):
        for texto in textos:
            for fase, contexto, datos in self.casos(texto):
                with self.subTest(fase=fase, texto=texto, campos=list(datos)):
                    self.assertEqual(d.interpretar(fase, respuesta(datos), contexto=contexto), datos)

    def test_inciso_cerrado_no_oculta_el_identificador_atribuido(self):
        self.comprobar_rechazo_sin_literal((
            "El PMID del artículo, según el informe, es exactamente 123",
            "El PMID, según el informe, es 7.",
            "El PMID, según el informe, del artículo es 123.",
            "El PMID del artículo, según la ficha, el mapa y el informe, es 42.",
            "El PMID del artículo, el más reciente, es 123.",
            "El PMID del artículo —según el informe— es 123.",
            "El PMID (según el informe) es 123.",
            "El PM[F1]ID del artículo, según [F2], es 123.",
            "The PMID of the article, according to the report, is exactly 123",
            "The PMID, as the report states, is 7.",
            "The PMID of the article – per the report – was 42.",
            "El ISBN del libro, según la ficha, es 978-0-00-000000-0.",
            "The DOI of the report, as noted, is 10.9999.",
        ))

    def test_inciso_sin_atribucion_sigue_siendo_ayuda(self):
        self.comprobar_ayuda((
            "Falta el PMID del artículo, según el informe, y el total es 2.",
            "Si falta el PMID del artículo, según el informe, el total es 2.",
            "Falta el PMID del artículo, el total, por zonas, es 2.",
            "El PMID del artículo, según el informe, es ilegible en 2 cuadernos.",
            "El PMID del artículo, según el informe, es ilegible y el total es 2.",
            "Falta el PMID (pendiente) y el total es 2.",
            "Missing PMID of the article, according to the report, and the total is 2.",
            "The PMID of the article, according to the report, is missing in zone 2.",
        ))

    def test_inciso_en_original_abierto_y_critica_previa(self):
        for texto in ("El PMID del artículo, según el informe, es exactamente 123",
                      "The PMID of the article, according to the report, is exactly 123"):
            ronda = abierto(own_sequence=1)
            ronda["proposals"][1]["proposal"]["assumptions"] = [texto]
            debate = contexto_decidir([critica(evidence=texto)])
            for preparar, contexto in ((d.criticar, ronda), (d.decidir, debate)):
                with self.subTest(fase=preparar.__name__, texto=texto):
                    with self.assertRaisesRegex(ValueError, "bibliográficos"):
                        preparar(contexto)
                    literal = dict(contexto, background=[*contexto["background"], texto])
                    self.assertEqual(json.loads(preparar(literal)[1]["content"]), literal)

    def test_incisos_extensos_sin_identificador_terminan_y_se_admiten(self):
        ayuda = dict(human_help="Falta el PMID del artículo" + ", según el informe" * 200 + ", en la zona 2.")
        self.assertEqual(d.interpretar("proponer", respuesta(ayuda), contexto=BASE), ayuda)

    def test_cantidad_de_cualquier_nombre_sigue_siendo_ayuda(self):
        self.comprobar_ayuda((
            "Falta el PMID: consultar 2 revistas",
            "Falta el PMID: consultar 3 catálogos ficticios.",
            "Falta el PMID: consultar también 12 bases de datos.",
            "Falta el PMID: consultar 2 nuevas revistas.",
            "Falta el PMID: consultar 2 o más revistas.",
            "Falta el PMID: consultar 1 revista.",
            "Falta el PMID (2 revistas no lo indican).",
            "Falta el PM[F1]ID: consultar[F2]también 2 revistas.",
            "Faltan los PMIDs: [F1] y 2 revistas no los indican.",
            "Falta el PMID: consultar 2 revistas tres veces.",
            "Missing PMID: consult 2 journals",
            "Missing PMID: consult 2 scientific journals.",
            "Missing PMID: consult 1 journal.",
            "Missing PMID: check also 3 databases.",
            "Missing PMIDs: check [F1] and 2 journals.",
        ))

    def test_estructura_de_cantidad_no_oculta_un_identificador(self):
        self.comprobar_rechazo_sin_literal((
            "PMID: consultar 123 después.",
            "PMID: consultar 123 varias mañanas.",
            "PMID: consultar 123 algunos lunes.",
            "PMID: consultar 1 dos veces.",
            "PMID: registro 123 contiene datos.",
            "PMID del artículo: 123 es correcto.",
            "PMID: record 123 appears in the archive.",
            "PMID: the record 7 lists the date.",
            "PMID: consult 123 comparing dates.",
            "PMID: consult 123 across archives.",
            "PMID: consult 123 which appears in the archive.",
        ))

    def test_la_frecuencia_tras_un_valor_atribuido_no_es_un_recuento(self):
        self.comprobar_rechazo_sin_literal((
            "PMID del artículo: 123 después de la revisión.",
            "PMID del informe: 7 varias mañanas.",
            "PMID of the article: 123 Mondays and Fridays.",
            "Los PMIDs del artículo, según el informe, son [F1] y 123 después del cambio.",
            "The PMIDs of the articles are [F1] and 7 afterwards.",
            "PMID del artículo: 7 y 42.",
        ))

    def test_recuentos_parciales_y_coordinados_en_consulta_y_atribucion(self):
        self.comprobar_ayuda((
            "Falta el PMID: consultar 2 de las revistas.",
            "Falta el PMID: consultar 1 de ellas.",
            "Falta el PMID: consultar 2 o 3 revistas especializadas.",
            "Falta el PMID del artículo: 2 de las revistas no lo indican.",
            "Faltan los PMIDs: [F1] y 2 de las fichas no los indican.",
            "Missing PMID: consult 2 of the journals.",
            "Missing PMID: check 1 of them.",
            "Missing PMID: consult 2 or 3 scientific journals.",
            "Missing PMID of the article: 2 of the journals omit it.",
            "The PMID of the article is [F1] and 2 of the journals omit it.",
        ))

    def test_recuento_no_autoriza_un_identificador_posterior(self):
        self.comprobar_rechazo_sin_literal((
            "PMID: consultar 2 de las revistas y verificar el identificador 7.",
            "PMID: check 2 or 3 scientific journals and verify ID 42.",
        ))

    def test_espacios_y_citas_entre_rotulo_y_valor_conservan_el_vinculo(self):
        self.comprobar_rechazo_sin_literal((
            "PMID: registro  123 contiene datos.",
            "PMID: registro [F1] 123 contiene datos.",
            "PMID: record \t 7 appears in the archive.",
            "PMID: record [F2] 7 appears in the archive.",
        ))
        self.comprobar_ayuda((
            "Falta el PMID: consultar  2 revistas.",
            "Missing PMID: consult [F1]  2 journals.",
        ))

    def test_atribucion_directa_prevalece_sobre_la_palabra_siguiente(self):
        self.comprobar_rechazo_sin_literal((
            "The PMID of the article is 123 whereas its title is missing",
            "The PMID of the article, according to [F1], is exactly 1000 whereas its date is missing.",
            "The PM[F1]ID of the report is, to be exact, 7 whereas its title is missing.",
            "PMID of the report = 123 whereas the title is unknown.",
            "PMID: the report states the identifier is 123 whereas its title is missing.",
            "El PMID del artículo es 123 según [F1], aunque falta el título.",
            "El PMID del informe, según [F2], es exactamente 1000000.",
        ))

    def test_recuento_sin_limite_de_cifras_en_ambas_lenguas(self):
        self.comprobar_ayuda((
            "Falta el PMID: consultar 1000 revistas",
            "Missing PMID: consult 1000 journals",
            "Falta el PMID: consultar 1000000 revistas especializadas.",
            "Missing PMID: consult 1000000 scientific journals.",
            "Falta el PMID: consultar 1000 o 2000000 catálogos.",
            "Missing PMID: consult 1000000 of the journals.",
            "Missing PMID: find the identifier. 1000 journals lack it.",
            "Falta el PMID del artículo: 1000000 revistas no lo indican.",
            "The PMID of the article is [F1] and 1000000 journals omit it.",
        ))

    def test_recuento_grande_no_autoriza_un_valor_sin_antecedente(self):
        self.comprobar_rechazo_sin_literal((
            "PMID: consultar 1000.",
            "PMID: consult 1000000.",
            "PMID: consultar 1000000 revistas y verificar el identificador 7.",
            "PMID: check 1000 journals and verify ID 42.",
        ))

    def test_revalidar_la_atribucion_al_abrir_y_al_decidir(self):
        texto = "The PMID of the article is 123 whereas its title is missing."
        ronda = abierto(own_sequence=1)
        ronda["proposals"][1]["proposal"]["assumptions"] = [texto]
        debate = contexto_decidir([critica(evidence=texto)])
        for preparar, contexto in ((d.criticar, ronda), (d.decidir, debate)):
            with self.subTest(fase=preparar.__name__):
                with self.assertRaisesRegex(ValueError, "bibliográficos"):
                    preparar(contexto)
                literal = dict(contexto, background=[*contexto["background"], texto])
                self.assertEqual(json.loads(preparar(literal)[1]["content"]), literal)

    def test_rotulo_explicito_vincula_el_valor_antes_de_leer_la_continuacion(self):
        self.comprobar_rechazo_sin_literal((
            "PMID: verificar ID = 123 mientras falta el título.",
            "PMID: check ID = 123 whereas its title is missing.",
            "PMID: verify that identifier 123 records the correct date.",
            "PM[F1]ID: check I[F2]D # 7 whereas its title is missing.",
        ))
        self.comprobar_ayuda((
            "Falta el PMID: consultar al equipo ID = 123.",
            "Missing PMID: check with team ID # 7.",
            "Falta el PMID: obtener el identificador. 1000 revistas no lo indican.",
            "Missing PMID: find the identifier (2 journals lack it).",
            "Falta el PMID: pedir el identificador al equipo (2 revistas lo omiten).",
        ))

    def test_millares_con_objeto_contado_conservan_el_texto(self):
        self.comprobar_ayuda((
            "Falta el PMID: consultar 1.000 revistas.",
            "Falta el PMID: consultar 1.000 o 2.000 catálogos.",
            "Falta el PMID: consultar 1\u202f000\u202f000 de las revistas.",
            "Missing PMID: consult 1,000 journals.",
            "Missing PMID: check 1,000,000 scientific journals.",
            "Missing PMID: check 1 000 or 2 000 records.",
        ))

    def test_millares_no_ocultan_una_referencia_ajena_en_la_misma_frase(self):
        self.comprobar_rechazo_sin_literal((
            "PMID: consultar 1.000 revistas y pedir el identificador 7.",
            "PMID: localizar en 1.000.000 de las revistas el ID = 123.",
            "PMID: check 1,000 journals and find ID = 7 whereas its title is missing.",
            "PMID: consultar 1.000.",
            "PMID: check 1,000.",
        ))

    def test_al_reenviar_se_cotejan_el_literal_y_sus_indices_por_separado(self):
        for marca in ("[F1]", "[F99]"):
            texto = f"PMID: consultar 1.000 revistas y pedir el identificador 7 según {marca}."
            ronda = abierto(own_sequence=1)
            ronda["proposals"][1]["proposal"]["activities"][0]["criterion"] = texto
            debate = contexto_decidir([critica(evidence=texto)])
            for preparar, contexto in ((d.criticar, ronda), (d.decidir, debate)):
                with self.subTest(fase=preparar.__name__, marca=marca):
                    with self.assertRaisesRegex(ValueError, "bibliográficos"):
                        preparar(contexto)
                    literal = dict(contexto, background=[*contexto["background"], texto])
                    if marca == "[F99]":
                        with self.assertRaisesRegex(ValueError, "antecedente inexistente"):
                            preparar(literal)
                    else:
                        self.assertEqual(json.loads(preparar(literal)[1]["content"]), literal)

    def test_predicado_con_preposicion_vincula_el_valor_al_identificador(self):
        self.comprobar_rechazo_sin_literal((
            "El PMID del artículo corresponde a 123",
            "El PMID corresponde al número 7.",
            "El PMID del artículo 2, según [F1], figura como 42.",
            "El PM[F1]ID del informe se corresponde con exactamente 123.",
            "Los PMIDs de los artículos corresponden a [F1] y 7.",
            "The PMID of the article corresponds to 123",
            "The PMID of the article corresponds to 123 whereas its title is missing.",
            "The PMID of the report is listed as 42.",
            "The PMIDs of the reports correspond to [F1] and 7.",
            "El DOI del artículo figura como 10.9999.",
            "The ISBN of the book corresponds to 0-00-000000-X.",
        ))

    def test_la_relacion_no_convierte_en_identificador_el_numero_de_otro_objeto(self):
        self.comprobar_ayuda((
            "El PMID del artículo corresponde a 2 revistas.",
            "El PMID del artículo remite a la página 2.",
            "Falta el PMID del artículo y el informe corresponde a 123.",
            "The PMID of the paper corresponds to 2 local scientific journals.",
            "The PMID of the article points to page 2.",
            "The PMID is missing whereas the total corresponds to 123.",
        ))

    def test_recuentos_con_varios_modificadores_conservan_el_texto(self):
        self.comprobar_ayuda((
            "Missing PMID: consult 2 local scientific journals",
            "Missing PMID: consult 1,000 peer-reviewed local scientific journals.",
            "Missing PMIDs: check [F1] and 2 or 3 local scientific journals.",
            "Falta el PMID: consultar 2 nuevas revistas científicas locales.",
            "Falta el PMID: consultar 2 de las nuevas revistas científicas.",
            "Falta el PMID: consultar 1.000 publicaciones científicas locales.",
        ))

    def test_el_grupo_contado_no_se_extiende_hasta_otra_oracion_o_referencia(self):
        self.comprobar_rechazo_sin_literal((
            "PMID: consult 123 and check local scientific journals.",
            "PMID: consult 123. Check local scientific journals.",
            "PMID: consult 2 local scientific journals and verify ID 123.",
            "PMID: consultar 2 nuevas revistas científicas y verificar el identificador 123.",
            "El PMID del artículo corresponde a 123 y faltan las revistas.",
        ))

    def test_al_reabrir_se_exigen_el_predicado_literal_y_la_cita_vigente(self):
        for marca in ("[F1]", "[F99]"):
            texto = f"El PMID del artículo, según {marca}, corresponde a 123."
            ronda = abierto(own_sequence=1)
            ronda["proposals"][1]["proposal"]["assumptions"] = [texto]
            debate = contexto_decidir([critica(evidence=texto)])
            for preparar, contexto in ((d.criticar, ronda), (d.decidir, debate)):
                with self.subTest(fase=preparar.__name__, marca=marca):
                    with self.assertRaisesRegex(ValueError, "bibliográficos"):
                        preparar(contexto)
                    literal = dict(contexto, background=[*contexto["background"], texto])
                    if marca == "[F99]":
                        with self.assertRaisesRegex(ValueError, "antecedente inexistente"):
                            preparar(literal)
                    else:
                        self.assertEqual(json.loads(preparar(literal)[1]["content"]), literal)

    def test_el_rotulo_del_equipo_conserva_su_numero_dentro_del_complemento(self):
        self.comprobar_ayuda((
            "Falta el PMID: en la zona 2 preguntar al equipo con identificador 3.",
            "Missing PMID: in zone 2 ask the group with identifier # 3.",
            "Falta el PMID del equipo con identificador = 7.",
            "Missing PMID of the team with identifier: 7.",
            "Falta el PM[F1]ID del grupo con el identificador 3.",
            "Missing PM[F1]ID of the team with ID # 3.",
            "Falta el PMID: en la zona 2 preguntar al equipo con identificador 1234567.",
            "Missing PMID: in zone 2 ask the team with identifier 1234567.",
        ))

    def test_el_rotulo_del_equipo_no_autoriza_el_valor_atribuido_al_pmid(self):
        self.comprobar_rechazo_sin_literal((
            "El PMID del equipo con identificador = 7 corresponde a 123.",
            "The PMID of the team with identifier # 7 corresponds to 123.",
            "El PMID del grupo con identificador 3 es exactamente 42 según [F1].",
            "The PMID of the group with identifier 3 is exactly 42 according to [F1].",
            "El PMID del equipo coincide con el identificador 123.",
            "The PMID of the team matches with identifier 123.",
            "El PMID del equipo con identificador 3 figura con ID 42.",
            "PMID: en la zona 2 preguntar al equipo con identificador 3 por el ID 42.",
            "PMID: in zone 2 ask the team with identifier 3 for ID 42.",
            "PMID: el equipo con identificador 1234567 informa 7654321.",
            "PMID: the team with identifier 1234567 supplied 7654321.",
        ))

    def test_numero_del_equipo_y_citas_se_cotejan_al_preparar_el_debate(self):
        for marca in ("[F1]", "[F99]"):
            texto = f"Missing PMID: in zone 2 ask the team with identifier 3 according to {marca}."
            ronda = abierto(own_sequence=1)
            ronda["proposals"][1]["proposal"]["assumptions"] = [texto]
            debate = contexto_decidir([critica(evidence=texto)])
            for preparar, contexto in ((d.criticar, ronda), (d.decidir, debate)):
                with self.subTest(fase=preparar.__name__, marca=marca):
                    if marca == "[F99]":
                        with self.assertRaisesRegex(ValueError, "antecedente inexistente"):
                            preparar(contexto)
                    else:
                        self.assertEqual(json.loads(preparar(contexto)[1]["content"]), contexto)

    def test_cita_dentro_del_rotulo_conserva_el_numero_del_equipo(self):
        self.comprobar_ayuda((
            "Falta el PMID: en la zona 2 preguntar al equipo [F1] con identificador 3.",
            "Missing PMID: in zone 2 ask the team with [F2] identifier 1234567.",
            "Falta el PMID del grupo con el identificador [F2] = 7.",
            "Missing PMID of the team [1] with ID # 7.",
        ))

    def test_el_predicado_no_absorbe_el_rotulo_del_identificador_bibliografico(self):
        self.comprobar_rechazo_sin_literal((
            "PMID: el informe indica ID 123.",
            "PMID: the report lists ID 123.",
            "PMID: el informe indica número 7.",
            "PMID: the report lists number 7.",
            "PMID: el equipo [F1] con identificador 3 indica ID 42.",
            "PMID: the group with [F2] identifier 3 reports ID 42.",
        ))

    def test_al_reabrir_se_coteja_la_cita_interna_del_equipo(self):
        for marca in ("[F1]", "[F99]"):
            texto = f"Falta el PMID: preguntar al equipo {marca} con identificador 3."
            ronda = abierto(own_sequence=1)
            ronda["proposals"][1]["proposal"]["assumptions"] = [texto]
            debate = contexto_decidir([critica(evidence=texto)])
            for preparar, contexto in ((d.criticar, ronda), (d.decidir, debate)):
                with self.subTest(fase=preparar.__name__, marca=marca):
                    if marca == "[F99]":
                        with self.assertRaisesRegex(ValueError, "antecedente inexistente"):
                            preparar(contexto)
                    else:
                        self.assertEqual(json.loads(preparar(contexto)[1]["content"]), contexto)

    def test_igualdad_verbal_exige_el_antecedente_literal(self):
        self.comprobar_rechazo_sin_literal((
            "The PMID of the article equals 123",
            "El PMID del artículo vale 123",
            "El PMID del informe, según [F1], vale exactamente 7.",
            "The PMID of article 2 equals exactly 7 whereas its title is missing.",
            "The PM[F1]ID of the report equ[F2]als 42.",
            "Los PMIDs de los artículos valen [F1] y 42.",
            "The PMIDs of the articles equal [F1] and 42.",
            "El DOI del artículo vale 10.9999.",
            "The ISBN of the book equals 0-00-000000-X.",
        ))

    def test_la_igualdad_de_otro_sujeto_no_asigna_un_identificador(self):
        self.comprobar_ayuda((
            "Falta el PMID del artículo y el total vale 2.",
            "Missing PMID of the article. The total equals 2.",
            "The PMID of the article is missing whereas the count equals 2.",
            "Falta el PMID del artículo 2 del equipo con identificador 7.",
            "Missing PMID of article 2 from the team with identifier 7.",
        ))

    def test_modificadores_del_objeto_contado_admiten_ayuda(self):
        self.comprobar_ayuda((
            "Missing PMID: consult 2 existing records",
            "Falta el PMID: consultar 2 registros existentes.",
            "Missing PMID: check 1 existing record.",
            "Missing PMID: compare 2 existing scientific journals.",
            "Missing PMIDs: consult [F1] and 2 or 3 matching local reports.",
            "Missing PMID: consult 1,000 existing peer-reviewed articles.",
            "Falta el PMID: consultar 1.000 artículos existentes y preguntar al equipo ID 7.",
            "The PMID of the article corresponds to 2 existing records.",
        ))

    def test_un_recuento_no_avala_una_referencia_ni_absorbe_otra_accion(self):
        self.comprobar_rechazo_sin_literal((
            "PMID: consult 2 existing records and check ID 123.",
            "PMID: consultar 2 registros existentes y verificar el identificador 123.",
            "PMID: consult 123 comparing dates and records.",
            "PMID: consult 123 comparing records.",
            "PMID: consult 123 checking existing records.",
            "PMID: consultar 123 comparando registros.",
            "PMID: record 7 lists records.",
            "The PMID of the article equals 7 according to 2 existing records.",
        ))

    def test_al_reabrir_se_distinguen_recuentos_igualdades_e_indices(self):
        for texto, error in (
            ("Missing PMID: consult 2 existing records according to [F1].", None),
            ("Missing PMID: consult 2 existing records according to [F99].", "antecedente inexistente"),
            ("The PMID of the article equals 123 according to [F1].", "bibliográficos"),
            ("El PMID del artículo vale 123 según [F1].", "bibliográficos"),
        ):
            ronda = abierto(own_sequence=1)
            ronda["proposals"][1]["proposal"]["assumptions"] = [texto]
            debate = contexto_decidir([critica(evidence=texto)])
            for preparar, contexto in ((d.criticar, ronda), (d.decidir, debate)):
                with self.subTest(fase=preparar.__name__, texto=texto):
                    if error:
                        with self.assertRaisesRegex(ValueError, error):
                            preparar(contexto)
                    if error == "bibliográficos":
                        contexto = dict(contexto, background=[*contexto["background"], texto])
                    if error != "antecedente inexistente":
                        self.assertEqual(json.loads(preparar(contexto)[1]["content"]), contexto)

    def test_modificador_y_nombre_sin_catalogo_cerrado_de_objetos(self):
        self.comprobar_ayuda((
            "Missing PMID: consult 2 existing databases.",
            "Missing PMID: check 1 existing catalogue.",
            "Missing PMID: consult 1,000 matching local inventories.",
            "The PMID of the report corresponds to 2 existing databases.",
            "Falta el PMID: consultar 2 catálogos existentes.",
            "Falta el PMID: consultar 1 inventario local y avisar al equipo ID 7.",
        ))
        self.comprobar_rechazo_sin_literal((
            "PMID: consult 123 comparing existing databases.",
            "PMID: consult 123 using databases.",
            "PMID: check 123 citing existing records.",
            "PMID: consultar 123 usando catálogos.",
            "PMID: check 2 existing databases and verify ID 123.",
            "PMID: consultar 2 catálogos existentes y verificar el identificador 123.",
            "The PMID of the report equals 123 according to 2 existing databases.",
        ))

    def test_el_inciso_conserva_la_asignacion_por_signo(self):
        self.comprobar_rechazo_sin_literal((
            "PMID del artículo —según [F1]— = 123.",
            "PMID of the article, according to [F2], = 123.",
            "PMID del informe —según [F1]—: 7.",
            "DOI of the report – per [F2] –: 10.9999.",
        ))
        self.comprobar_ayuda((
            "Falta el PMID del artículo —según [F1]—: 2 catálogos no lo indican.",
            "Missing PMID of the report – per [F2] –: 2 existing databases omit it.",
            "Falta el PMID del artículo —según [F1]— y el total = 2.",
        ))

    def test_el_inciso_literal_no_autoriza_un_indice_ajeno(self):
        texto = "PMID del informe —según [F99]— = 123."
        for fase, contexto, datos in self.casos(texto):
            literal = dict(contexto, background=[*contexto["background"], texto])
            with self.subTest(fase=fase, campos=list(datos)), self.assertRaisesRegex(
                    ValueError, "antecedente inexistente"):
                d.interpretar(fase, respuesta(datos), contexto=literal)

    def test_pmcid_y_valor_pmc_exigen_el_antecedente_completo(self):
        self.comprobar_rechazo_sin_literal((
            "Consultar PMCID: PMC1234567",
            "Check PMCID: PMC1234567.",
            "Consultar PMCID: 1234567.",
            "Ver PMC1234567 en el archivo ficticio.",
            "Check pmc1234567 against [F1].",
            "El PMCID del informe es exactamente 123.",
            "The PMCID of the article equals 7.",
            "PM[F1]CID： PM[F2]C１２３４５６７.",
            "PMCIDs: [F1] and 42.",
        ))

    def test_dos_puntos_admiten_recuentos_sin_aportar_identificador(self):
        self.comprobar_ayuda((
            "Falta el PMID: 2 cuadernos no lo indican",
            "Missing PMID: 2 existing records omit it",
            "Falta el PMCID: 2 catálogos no lo indican.",
            "Falta el PMC[F1]ID: 2 cuadernos no lo indican.",
            "Missing PMCID: 1 existing catalogue omits it.",
            "Falta el PM[F1]ID： 2 de las fichas lo omiten.",
            "Missing PMID: 1,000 existing scientific journals omit it.",
            "Falta el PMCID del informe. Solicitarlo al equipo.",
            "Missing PMCID. Please ask the team for it.",
        ))

    def test_el_recuento_no_anula_una_asignacion_ni_otra_referencia(self):
        self.comprobar_rechazo_sin_literal((
            "PMID: 7.",
            "PMID: 7 y 42.",
            "PMID = 7 registros.",
            "PMID: #7 records the date.",
            "PMID: ID 7 records the date.",
            "PMCID: PMC7 records the date.",
            "Falta el PMID: 2 cuadernos remiten a PMC1234567.",
            "Missing PMID: 2 existing records cite PMCID: PMC1234567.",
        ))

    def test_pmcid_literal_y_posicion_se_validan_al_reenviar(self):
        fuente = "Informe ficticio [F1] · PMCID: PMC1234567"
        fondo = [*BASE["background"], fuente]
        for texto in (fuente, "[F3]", "PMCID: PMC1234567", "PMC1234568", "[F4]"):
            ronda = abierto(own_sequence=1, background=fondo)
            ronda["proposals"][1]["proposal"]["assumptions"] = [texto]
            debate = dict(contexto_decidir([critica(evidence=texto)]), background=fondo)
            for preparar, contexto in ((d.criticar, ronda), (d.decidir, debate)):
                with self.subTest(fase=preparar.__name__, texto=texto):
                    if texto in (fuente, "[F3]"):
                        self.assertEqual(json.loads(preparar(contexto)[1]["content"]), contexto)
                    else:
                        with self.assertRaises(ValueError):
                            preparar(contexto)

    def test_recuentos_con_citas_rangos_y_proporciones_conservan_el_texto(self):
        self.comprobar_ayuda((
            "Falta el PMID: 2 [F1] cuadernos no lo indican.",
            "Falta el PMCID: consultar 2[F1]cuadernos.",
            "Missing PMID: 2 existing [2] records omit it.",
            "Missing PMCID: check 1 [F2] existing catalogue.",
            "Falta el PMID: consultar 2–3 catálogos.",
            "Missing PMCID: 2 to 3 existing records omit it.",
            "Missing PMCID: consult 2 to 3 existing catalogues.",
            "Falta el PMCID: 12,5 % de los registros lo omiten.",
            "Missing PMID: 5‰ of the records omit it.",
        ))

    def test_un_recuento_no_autoriza_un_identificador_explicito(self):
        self.comprobar_rechazo_sin_literal((
            "PMID: #2 [F1] registros.",
            "PMCID = 2 existing [2] records.",
            "PMIDs: 7–42.",
            "PMCIDs: 7 to 42.",
            "PMID: consult 123 to verify the date.",
            "Falta el PMID: 2 [F1] cuadernos citan PMC1234567.",
            "Missing PMCID: 5% of the records cite PMID: 123.",
        ))

    def test_los_indices_del_recuento_se_cotejan_tambien_al_reabrir(self):
        for marca in ("[F1]", "[F99]"):
            texto = f"Falta el PMID: 2 {marca} cuadernos no lo indican."
            ronda = abierto(own_sequence=1)
            ronda["proposals"][1]["proposal"]["assumptions"] = [texto]
            debate = contexto_decidir([critica(evidence=texto)])
            for preparar, contexto in ((d.criticar, ronda), (d.decidir, debate)):
                with self.subTest(fase=preparar.__name__, marca=marca):
                    if marca == "[F1]":
                        self.assertEqual(json.loads(preparar(contexto)[1]["content"]), contexto)
                    else:
                        with self.assertRaisesRegex(ValueError, "antecedente inexistente"):
                            preparar(contexto)

    def test_cada_extremo_de_la_cita_debe_corresponder_al_fondo(self):
        for marca in ("[1…99]", "[99..2]", "[1...99, p. 2]", "[1, 2, and 99]"):
            texto = f"Verificar las fechas de {marca}."
            for fase, contexto, datos in self.casos(texto):
                with self.subTest(fase=fase, marca=marca, campos=list(datos)):
                    with self.assertRaisesRegex(ValueError, "antecedente inexistente"):
                        d.interpretar(fase, respuesta(datos), contexto=contexto)
            with self.assertRaisesRegex(ValueError, "antecedente inexistente"):
                d.decidir(contexto_decidir([critica(evidence=texto)]))

    def test_rangos_de_fuentes_y_paginas_conservan_sus_funciones(self):
        fondo = [*BASE["background"], "Inventario ficticio"]
        ronda = abierto(own_sequence=1, background=fondo)
        for marca in ("[1…3]", "[1..2, pp. 3…99]", "[1, 2, and 3]", "[1, 2, & 3]"):
            with self.subTest(marca=marca):
                datos = critica(evidence=marca)
                self.assertEqual(d.interpretar("criticar", respuesta(datos), contexto=ronda), datos)
                with self.assertRaises(ValueError):
                    d.interpretar("criticar", respuesta(critica(reason=marca)), contexto=ronda)
                rama = dict(text=f"{BASE['question']} {marca}", contribution="Aporte ficticio.")
                with self.assertRaisesRegex(ValueError, "circular"):
                    d.interpretar("proponer", respuesta(original(branches=[rama])),
                                  contexto=dict(BASE, background=fondo))

    def test_un_verbo_tras_el_valor_no_demuestra_un_recuento(self):
        self.comprobar_rechazo_sin_literal((
            "PMID: 123 supports our hypothesis.",
            "PMID: 123 supports previous findings.",
            "PMCID: 7 confirms their observations.",
            "PM[F1]ID： １２３ supports [F2] our conclusions.",
            "PMID: 123 respalda nuestras hipótesis.",
            "PMID: check whether 123 supports our hypothesis.",
            "PMIDs: [F1] and 123 reports the results.",
            "PMID: 123 records our findings.",
        ))

    def test_partitivo_con_denominador_y_objeto_contado(self):
        self.comprobar_ayuda((
            "Falta el PMID: 2 de 5 fichas lo omiten",
            "Missing PMID: 2 of 5 records omit it",
            "Falta el PMCID: 1 de 5 catálogos locales lo indica.",
            "Missing PMCID: 1 out of 5 existing catalogues lists it.",
            "PMID: consultar 2 de 1.000 revistas.",
            "PMID: check 2 of 1,000 existing scientific journals.",
            "Falta el PM[F1]ID: 2 de 5 [F2] fichas lo omiten.",
            "Missing PMID: 2 [1] of 5 existing [F2] records omit it.",
        ))

    def test_un_partitivo_no_anula_una_asignacion_ni_otra_cita(self):
        self.comprobar_rechazo_sin_literal((
            "PMID: 2 de 5.",
            "PMID: 2 of 5.",
            "Missing PMID: 1 out of 5.",
            "PMID = 2 de 5 fichas.",
            "Missing PMCID: #2 of 5 records.",
            "El PMID del artículo es exactamente 2 de 5 fichas.",
            "The PMID of the article is exactly 2 of 5 records.",
            "Falta el PMID: 2 de 5 fichas citan PMC1234567.",
            "Missing PMID: 2 of 5 records cite PMID: 123.",
        ))

    def test_revalidar_partitivos_y_atribuciones_tras_la_apertura(self):
        for texto, error in (
            ("Falta el PMID: 2 de 5 [F1] fichas lo omiten.", None),
            ("Missing PMID: 2 of 5 [F99] records omit it.", "antecedente inexistente"),
            ("PMID: 123 supports our hypothesis.", "bibliográficos"),
        ):
            ronda = abierto(own_sequence=1)
            ronda["proposals"][1]["proposal"]["assumptions"] = [texto]
            debate = contexto_decidir([critica(evidence=texto)])
            for preparar, contexto in ((d.criticar, ronda), (d.decidir, debate)):
                with self.subTest(fase=preparar.__name__, texto=texto):
                    if error:
                        with self.assertRaisesRegex(ValueError, error):
                            preparar(contexto)
                    else:
                        self.assertEqual(json.loads(preparar(contexto)[1]["content"]), contexto)

    def test_un_articulo_singular_no_demuestra_que_se_cuenten_objetos(self):
        self.comprobar_rechazo_sin_literal((
            "PMID: 123 of the article.",
            "PMCID: 42 of the original report [1, p. 99].",
            "PMID: 123 del artículo.",
            "PMID: 123 de la publicación [1, 2].",
        ))

    def test_recuentos_con_denominador_y_citas_compuestas(self):
        self.comprobar_ayuda((
            "Falta el PMID: 2 [1, 2] de las 5 fichas lo omiten.",
            "Missing PMCID: 2 of the 5 [1, p. 99] records omit it.",
            "Falta el PMCID: 2/5 fichas lo omiten.",
            "Missing PMID: 2⁄5 existing records omit it.",
            "Falta el PMID: 20 % del inventario está incompleto.",
            "Missing PMCID: 20% of the sample is incomplete.",
        ))
        self.comprobar_rechazo_sin_literal((
            "PMIDs: 7/42.",
            "PMCID = 2/5 records.",
            "Falta el PMID: 2 [1, 2] de las 5 fichas citan PMC1234567.",
            "Missing PMCID: 2 of the 5 [1, p. 99] records cite PMID: 123.",
        ))

    def test_un_localizador_no_autoriza_otro_indice_en_el_recuento(self):
        for marca in ("[1, 99]", "[1, p. 99; 3, p. 2]"):
            texto = f"Falta el PMID: 2 de 5 {marca} fichas lo omiten."
            for fase, contexto, datos in self.casos(texto):
                with self.subTest(fase=fase, marca=marca, campos=list(datos)):
                    with self.assertRaisesRegex(ValueError, "antecedente inexistente"):
                        d.interpretar(fase, respuesta(datos), contexto=contexto)
            ronda = abierto(own_sequence=1)
            ronda["proposals"][1]["proposal"]["assumptions"] = [texto]
            with self.assertRaisesRegex(ValueError, "antecedente inexistente"):
                d.criticar(ronda)
            with self.assertRaisesRegex(ValueError, "antecedente inexistente"):
                d.decidir(contexto_decidir([critica(evidence=texto)]))

    def test_una_palabra_ambigua_no_convierte_el_identificador_en_recuento(self):
        self.comprobar_rechazo_sin_literal((
            "PMID: 123 reports statistically significant results.",
            "PMCID: 42 records unexpected changes.",
            "PM[F1]ID： １２３ reports [F2] similar findings.",
            "PMID: 123 reports it.",
            "PMID: 123 reports results are incomplete.",
            "PMID: 123 documenta cambios significativos.",
            "El PMCID del informe: 7 describe resultados preliminares.",
            "The PMID of the report: 123 reports significant results.",
        ))

    def test_el_recuento_tiene_predicado_propio_sin_formula_de_ausencia(self):
        self.comprobar_ayuda((
            "No consta el PMID: 2 catálogos lo omiten.",
            "No figura el PMCID: 2 catálogos locales no lo incluyen.",
            "Revisar el PM[F1]ID： 2 [F2] inventarios lo indican.",
            "The PMID is unavailable: 2 catalogues omit it.",
            "PMID: 2 reports omit it.",
            "PMID: 2 reports are incomplete.",
            "PMCID: 2 catálogos están incompletos.",
            "PMCID: 2 existing records do not include it.",
            "PMID: 1 report lists it.",
            "PMID: consultar 2 informes.",
            "PMID: consult 2 reports.",
        ))

    def test_el_predicado_del_recuento_no_autoriza_asignaciones_ni_otras_fuentes(self):
        self.comprobar_rechazo_sin_literal((
            "No consta el PMID = 2 catálogos lo omiten.",
            "PMID: #2 reports omit it.",
            "PMCID: PMC2 records omit it.",
            "El PMID del informe es exactamente 2 catálogos lo omiten.",
            "The PMID of the report is exactly 2 reports omit it.",
            "No consta el PMID: 2 catálogos lo omiten y citan PMC123.",
            "PMID: 2 reports omit it. PMID: 123 reports similar results.",
        ))

    def test_al_reenviar_se_distingue_el_recuento_de_la_referencia_ambigua(self):
        for texto, error in (
            ("No consta el PMID: 2 catálogos [F1] lo omiten.", None),
            ("PMID: 2 reports [F99] omit it.", "antecedente inexistente"),
            ("PMID: 123 reports statistically significant results.", "bibliográficos"),
        ):
            ronda = abierto(own_sequence=1)
            ronda["proposals"][1]["proposal"]["assumptions"] = [texto]
            debate = contexto_decidir([critica(evidence=texto)])
            for preparar, contexto in ((d.criticar, ronda), (d.decidir, debate)):
                with self.subTest(fase=preparar.__name__, texto=texto):
                    if error:
                        with self.assertRaisesRegex(ValueError, error):
                            preparar(contexto)
                    else:
                        self.assertEqual(json.loads(preparar(contexto)[1]["content"]), contexto)

    def test_la_puntuacion_no_desvincula_el_signo_de_asignacion(self):
        self.comprobar_rechazo_sin_literal((
            "PMID: (#2 informes lo omiten).",
            "PMCID: «=2 de 5 fichas lo indican».",
            "PM[F1]ID： (＃２ reports omit it).",
            "The PMCID of the report: (#2 of 5 catalogues list it).",
            "PMID: consultar (# 2 informes).",
            "PMCID: check # [F1] 2 reports.",
            "PMIDs: [F2] and # 2 reports omit them.",
        ))
        self.comprobar_ayuda((
            "Falta el PMID: (2 informes lo omiten).",
            "Missing PMCID: (2 of 5 catalogues list it).",
            "PMID: consultar 2 informes y preguntar al equipo ID # 7.",
            "PMCID: check [F1] and 2 reports.",
        ))

    def test_un_segundo_sujeto_no_convierte_la_referencia_en_recuento(self):
        self.comprobar_rechazo_sin_literal((
            "PMID: 123 reports studies confirm it.",
            "PMCID: 42 suggests [F1] observations contradict it.",
            "The PMID of the report: 123 claims records support it.",
        ))
        self.comprobar_ayuda((
            "PMID: 2 studies confirm it.",
            "PMCID: 2 existing observations contradict it.",
            "PMIDs: 2 catálogos locales los omiten.",
            "PMCIDs: 2 de 5 fichas [F1] los indican.",
        ))

    def test_cotejar_el_recuento_y_la_asignacion_al_reabrir(self):
        for texto, error in (
            ("PMIDs: 2 fichas [F1] los omiten.", None),
            ("PMIDs: 2 fichas [F9] los omiten.", "antecedente inexistente"),
            ("PMID: (#2 informes lo omiten).", "bibliográficos"),
            ("PMCID: 42 suggests [F1] observations contradict it.", "bibliográficos"),
        ):
            ronda = abierto(own_sequence=1)
            ronda["proposals"][1]["proposal"]["assumptions"] = [texto]
            debate = contexto_decidir([critica(evidence=texto)])
            for preparar, contexto in ((d.criticar, ronda), (d.decidir, debate)):
                with self.subTest(fase=preparar.__name__, texto=texto):
                    if error:
                        with self.assertRaisesRegex(ValueError, error):
                            preparar(contexto)
                    else:
                        self.assertEqual(json.loads(preparar(contexto)[1]["content"]), contexto)

    def test_un_gerundio_como_objeto_no_acredita_un_recuento(self):
        self.comprobar_rechazo_sin_literal((
            "PMID: 123 recommends repeating it.",
            "PMID: 1 recommends repeating it.",
            "PMCID: 42 suggests revising them.",
            "PM[F1]ID： １２３ recommends [F2] repeating it.",
            "The PMID of the report: 123 recommends repeating it.",
            "PMID: 123 recomienda repetirlo.",
            "El PMCID del informe: 42 propone revisarlos.",
        ))

    def test_recuentos_con_complementos_del_verbo(self):
        self.comprobar_ayuda((
            "No consta el PMID: 2 catálogos carecen de él.",
            "PMCID: 2 catálogos locales carecen de código.",
            "PMID: 1 inventario carece de ese dato.",
            "PMIDs: 3 fichas deben indicarlos.",
            "El PM[F1]ID del artículo: 2 registros [F2] prescinden de él.",
            "PMID: 2 existing catalogues lack it.",
            "PMCID: 2 matching records do not mention it.",
        ))

    def test_el_complemento_no_oculta_una_asignacion_ni_otro_identificador(self):
        self.comprobar_rechazo_sin_literal((
            "No consta el PMID = 2 catálogos carecen de él.",
            "PMCID: (#2 catálogos carecen de él).",
            "El PMID del artículo es exactamente 2 catálogos carecen de él.",
            "The PMID of the article is exactly 2 existing catalogues lack it.",
            "PMID: 2 catálogos carecen de él y citan PMC123.",
            "PMID: 2 reports omit it. PMCID: 42 suggests revising it.",
        ))

    def test_al_reabrir_se_cotejan_el_predicado_y_sus_citas(self):
        for texto, error in (
            ("PMID: 2 registros [F1] carecen de él.", None),
            ("PMID: 2 registros [F99] carecen de él.", "antecedente inexistente"),
            ("PMID: 123 recommends [F1] repeating it.", "bibliográficos"),
        ):
            ronda = abierto(own_sequence=1)
            ronda["proposals"][1]["proposal"]["assumptions"] = [texto]
            debate = contexto_decidir([critica(evidence=texto)])
            for preparar, contexto in ((d.criticar, ronda), (d.decidir, debate)):
                with self.subTest(fase=preparar.__name__, texto=texto):
                    if error:
                        with self.assertRaisesRegex(ValueError, error):
                            preparar(contexto)
                    else:
                        self.assertEqual(json.loads(preparar(contexto)[1]["content"]), contexto)

    def test_otra_oracion_no_aporta_el_predicado_del_recuento(self):
        self.comprobar_rechazo_sin_literal((
            "PMID: 123 explains how it works.",
            "PMCID: 42 investigates whether it matters.",
            "PM[F1]ID： １２３ explains [F2] why the procedure changed.",
            "The PMID of the report: 1 reports studies confirm it.",
            "PMID: 1 describe los resultados.",
            "El PMCID del informe: 123 explica cómo funciona.",
        ))

    def test_el_recuento_admite_un_objeto_con_articulo(self):
        self.comprobar_ayuda((
            "No consta el PMID: 2 catálogos omiten el dato.",
            "PMCID: 2 fichas locales no incluyen la fecha.",
            "PMID: 1 inventario omite los códigos.",
            "PMID: 2 reports omit the identifier.",
            "PMID: 2 reports omit all the identifiers.",
            "Missing PMCID: 1 existing catalogue lists the code.",
            "PM[F1]ID： 2 records [F2] do not include the date.",
        ))
        self.comprobar_rechazo_sin_literal((
            "PMID: #2 catálogos omiten el dato.",
            "PMCID = 2 records omit the identifier.",
            "El PMID del artículo es exactamente 2 fichas que omiten el dato.",
            "PMID: 2 reports omit the code and cite PMC123.",
            "PMID: 123 recommends repeating the experiment.",
            "PMID: 123 reports all the results.",
        ))

    def test_el_objeto_con_articulo_conserva_las_citas_al_reabrir(self):
        for texto, error in (
            ("PMID: 2 catálogos [F1] omiten el dato.", None),
            ("PMID: 2 records omit the date [F99].", "antecedente inexistente"),
            ("PMCID: 123 explains how it works [F1].", "bibliográficos"),
        ):
            ronda = abierto(own_sequence=1)
            ronda["proposals"][1]["proposal"]["assumptions"] = [texto]
            debate = contexto_decidir([critica(evidence=texto)])
            for preparar, contexto in ((d.criticar, ronda), (d.decidir, debate)):
                with self.subTest(fase=preparar.__name__, texto=texto):
                    if error:
                        with self.assertRaisesRegex(ValueError, error):
                            preparar(contexto)
                    else:
                        self.assertEqual(json.loads(preparar(contexto)[1]["content"]), contexto)

    def test_dos_complementos_no_sustituyen_el_verbo_del_recuento(self):
        self.comprobar_rechazo_sin_literal((
            "PMID: 123 shows us the results.",
            "PMCID: 1 tells me the reason.",
            "PM[F1]ID： １２３ shows [F2] you the results.",
            "The PMID of the report: 42 gives them the figures.",
            "PMID: 123 shows readers the results.",
            "PMID: 123 nos muestra los resultados.",
            "El PMCID del informe: 7 les comunica los datos.",
        ))
        self.comprobar_ayuda((
            "PMID: 2 reports show us the results.",
            "PMCID: 1 catalogue gives them the figures.",
            "PMID: 2 informes muestran los resultados.",
        ))

    def test_el_recuento_puede_terminar_en_el_verbo(self):
        self.comprobar_ayuda((
            "No consta el PMID: 2 catálogos discrepan.",
            "PMCID: 3 inventarios locales no coinciden.",
            "El PMID del artículo: 2 cuadernos [F1] difieren.",
            "PM[F1]ID： (２ catálogos discreparon [F2]).",
            "Missing PMID: 2 catalogues disagree.",
            "PMCID: 3 local databases do not agree.",
            "PMID: 2 reports do not match.",
            "The PMID of the report: 2 [F1] journals differ.",
        ))
        self.comprobar_rechazo_sin_literal((
            "PMID: 123 reports evidence.",
            "PMCID: 42 records information.",
            "No consta el PMID = 2 catálogos discrepan.",
            "PMCID: (#2 catalogues disagree).",
            "El PMID del artículo es exactamente 2 catálogos discrepan.",
            "The PMID of the article is exactly 2 journals differ.",
            "PMID: 2 catálogos discrepan. Ver PMC123.",
            "PMID: 2 catalogues disagree. PMCID: 42 shows us the results.",
        ))

    def test_al_reabrir_se_cotejan_el_recuento_y_la_fuente_completa(self):
        referencia = "PMID: 123 shows us the results."
        for texto, fondo, error in (
            ("PMID: 2 catálogos [F1] discrepan.", [], None),
            ("PMID: 2 catalogues disagree [F99].", [], "antecedente inexistente"),
            (referencia, [f"Fuente ficticia · {referencia}"], "bibliográficos"),
            (referencia, [referencia], None),
        ):
            antecedentes = [*BASE["background"], *fondo]
            ronda = abierto(own_sequence=1, background=antecedentes)
            ronda["proposals"][1]["proposal"]["assumptions"] = [texto]
            debate = dict(contexto_decidir([critica(evidence=texto)]), background=antecedentes)
            for preparar, contexto in ((d.criticar, ronda), (d.decidir, debate)):
                with self.subTest(fase=preparar.__name__, texto=texto, fondo=fondo):
                    if error:
                        with self.assertRaisesRegex(ValueError, error):
                            preparar(contexto)
                    else:
                        self.assertEqual(json.loads(preparar(contexto)[1]["content"]), contexto)

    def test_los_complementos_del_identificador_no_forman_un_recuento(self):
        self.comprobar_rechazo_sin_literal((
            "PMID: 123 gives everyone the results.",
            "PMCID: 42 shows someone the figures.",
            "PMID: 123 gives Zeta the details.",
            "PMCID: 42 reports evidence about the case.",
            "The PM[F1]ID of the report: １２３ gives [F2] everyone the details.",
            "PMID: 123 describes children.",
            "PMCID: 42 examines women.",
            "El PMID del artículo: 123 muestra a todos los resultados.",
            "PMID: 2 catálogos se contradicen. Ver PMC123.",
            "PMCID: #2 reports give everyone the results.",
        ))

    def test_recuentos_con_predicado_reflexivo_o_doble_complemento(self):
        self.comprobar_ayuda((
            "No consta el PMID: 2 catálogos se contradicen.",
            "PMCID: 2 fichas locales no se corresponden.",
            "PMID: 2 informes [F1] discrepan.",
            "Missing PMID: 2 archives omit it.",
            "PMID: 2 reports give everyone the results.",
            "PMCID: 2 local catalogues show someone the figures.",
            "The PM[F1]ID of the report: ２ records [F2] give everyone the details.",
        ))

    def test_al_reabrir_se_coteja_cada_indice_incluso_en_el_literal(self):
        referencia = "PMID: 123 gives [F1] everyone the results."
        ajena = referencia.replace("[F1]", "[F99]")
        for texto, fondo, error in (
            (referencia, [referencia.replace("123", "124")], "bibliográficos"),
            (referencia, [referencia], None),
            (ajena, [ajena], "antecedente inexistente"),
            ("PMID: 2 fichas [F1] se contradicen.", [], None),
            ("PMID: 2 fichas [F99] se contradicen.", [], "antecedente inexistente"),
        ):
            antecedentes = [*BASE["background"], *fondo]
            ronda = abierto(own_sequence=1, background=antecedentes)
            ronda["proposals"][1]["proposal"]["assumptions"] = [texto]
            debate = dict(contexto_decidir([critica(evidence=texto)]), background=antecedentes)
            for preparar, contexto in ((d.criticar, ronda), (d.decidir, debate)):
                with self.subTest(fase=preparar.__name__, texto=texto, fondo=fondo):
                    if error:
                        with self.assertRaisesRegex(ValueError, error):
                            preparar(contexto)
                    else:
                        self.assertEqual(json.loads(preparar(contexto)[1]["content"]), contexto)

    def test_el_objeto_del_infinitivo_no_acredita_un_sujeto_plural(self):
        self.comprobar_rechazo_sin_literal((
            "PMID: 123 helps explain it.",
            "PMCID: 7 helps identify them.",
            "Missing PMID: 123 helps explain it.",
            "Missing PMID: 123 reports evidence.",
            "Missing PMCID: 42 describes children.",
            "The PM[F1]ID of the report: １２３ helps [F2] explain it.",
            "PMID: 123 helps explain the discrepancy.",
            "El PMCID del artículo: 123 ayuda a explicarlo.",
            "PMID: 123 ayuda a entender los resultados.",
        ))

    def test_recuentos_con_sujetos_nuevos_y_sin_complemento(self):
        self.comprobar_ayuda((
            "Missing PMID: 2 libraries disagree.",
            "Missing PMCID: 3 clinics disagree.",
            "Missing PMCID: 3 clinics do not agree.",
            "PMID: 2 local panels differ.",
            "PMCID: 2 libraries omit it.",
            "The PM[F1]ID of the report: ２ libraries [F2] disagree.",
            "No consta el PMID: 2 bibliotecas discrepan.",
            "PMCID: 3 bibliotecas locales [F1] difieren.",
        ))
        self.comprobar_rechazo_sin_literal((
            "Missing PMID: #2 libraries disagree.",
            "Missing PMCID = 2 local clinics disagree.",
            "The PMID of the report is exactly 2 libraries disagree.",
            "El PMID del informe es exactamente 2 bibliotecas discrepan.",
            "Missing PMID: 2 local clinics disagree. PMCID: 7 helps explain it.",
            "Falta el PMID: 2 bibliotecas discrepan. Ver PMC123.",
        ))

    def test_al_reabrir_se_cotejan_el_infinitivo_y_los_indices_del_recuento(self):
        referencia = "PMID: 123 helps explain it."
        for texto, fondo, error in (
            (referencia, [referencia.replace("123", "124")], "bibliográficos"),
            (referencia, [referencia], None),
            ("Missing PMID: 2 libraries [F1] disagree.", [], None),
            ("Missing PMID: 2 libraries [F99] disagree.", [], "antecedente inexistente"),
        ):
            antecedentes = [*BASE["background"], *fondo]
            ronda = abierto(own_sequence=1, background=antecedentes)
            ronda["proposals"][1]["proposal"]["assumptions"] = [texto]
            debate = dict(contexto_decidir([critica(evidence=texto)]), background=antecedentes)
            for preparar, contexto in ((d.criticar, ronda), (d.decidir, debate)):
                with self.subTest(fase=preparar.__name__, texto=texto, fondo=fondo):
                    if error:
                        with self.assertRaisesRegex(ValueError, error):
                            preparar(contexto)
                    else:
                        self.assertEqual(json.loads(preparar(contexto)[1]["content"]), contexto)

    def test_el_articulo_ingles_no_aporta_un_predicado_espanol(self):
        self.comprobar_rechazo_sin_literal((
            "PMID: 123 shows children a map.",
            "PMCID: 42 gives women a choice.",
            "PMCID: 42 shows promise.",
            "PMID: 123 reports danger.",
            "PMID: 123 reveals evidence.",
            "PMCID: 42 reveals information.",
            "The PM[F1]ID of the report: １２３ shows [F2] children a map.",
            "El PMID del informe: 123 muestra un mapa a los niños.",
            "PMID: 123 explica por qué dos sedes discrepan.",
        ))

    def test_recuentos_sin_lista_de_sujetos_y_asignaciones_explicitas(self):
        self.comprobar_ayuda((
            "Falta el PMID: 2 sedes discrepan.",
            "El PMCID del informe: 3 comunidades [1] difieren.",
            "Missing PMID: 2 panels disagree.",
            "The PMCID of the report: 3 teams [F1] disagree.",
            "Falta el PMID: 2 comités han discrepado.",
            "Missing PMID: 2 committees have disagreed.",
        ))
        self.comprobar_rechazo_sin_literal((
            "Falta el PMID: #2 sedes discrepan.",
            "El PMCID del informe es exactamente 3 comunidades [1] difieren.",
            "Missing PMID = 2 panels disagree.",
            "The PMCID of the report is exactly 3 teams [F1] disagree.",
        ))

    def test_el_objeto_del_verbo_no_es_el_predicado_de_un_recuento(self):
        self.comprobar_rechazo_sin_literal((
            "PMID: 123 reveals risk.",
            "PMID: 2 reveals risk.",
            "Missing PMCID: 2 signals danger.",
            "The PM[F1]ID of the report: １２３ reveals [2] risk.",
            "PMID: 123 revela riesgo.",
            "El PMCID del informe: 2 señala [F2] peligro.",
        ))

    def test_el_recuento_sin_complemento_no_depende_de_la_cifra_ni_del_nombre(self):
        self.comprobar_ayuda((
            "Missing PMID: 2 teams differ.",
            "PMID: 123 teams differ.",
            "PMCID: 2 labs [F1] differ.",
            "The PM[F1]ID of the report: １２３ teams [2] differ.",
            "Falta el PMID: 2 equipos difieren.",
            "PMCID: 123 laboratorios [1] difieren.",
        ))
        self.comprobar_rechazo_sin_literal((
            "Missing PMID: #2 teams differ.",
            "PMID = 123 teams differ.",
            "The PMID of the report is exactly 2 teams differ.",
            "El PMID del informe es exactamente 2 equipos difieren.",
            "Falta el PMCID: 2 equipos difieren. Ver PMID: 2 revela riesgo.",
            "Missing PMCID: 2 teams differ. See PMID: 2 reveals risk.",
        ))

    def test_un_adverbio_no_convierte_la_atribucion_en_consulta(self):
        self.comprobar_rechazo_sin_literal((
            "PMID: 123 reveals size.",
            "PMID: exactly 123 reveals risk.",
            "The PMCID of the report: precisely 123 helps explain it.",
            "PMID: # exactly 2 teams still differ.",
            "PMID: exactamente 123 revela riesgo.",
            "El PMCID del informe: precisamente 123 ayuda a explicarlo.",
            "PMID = exactamente 2 equipos aún difieren.",
        ))

    def test_el_adverbio_conserva_el_predicado_del_recuento_y_la_consulta(self):
        self.comprobar_ayuda((
            "Missing PMID: exactly 2 teams still differ.",
            "Missing PMCID: 3 libraries [F1] strongly disagree.",
            "PMID: 1 catalogue still lists it.",
            "Missing PMID: check exactly 2 notebooks.",
            "Falta el PMID: exactamente 2 equipos aún difieren.",
            "Falta el PMCID: 3 bibliotecas [1] todavía discrepan.",
            "PMID: 1 inventario aún omite el dato.",
            "Falta el PMID: consultar exactamente 2 cuadernos.",
        ))

    def test_revalidar_recuento_y_referencia_al_abrir_y_decidir(self):
        for fuente, recuento in (
            ("PMID: 123 reveals risk.", "Missing PMID: 2 teams [F1] differ."),
            ("PMID: 123 revela riesgo.", "Falta el PMID: 2 equipos [1] difieren."),
        ):
            for texto, antecedente, error in (
                (fuente, fuente, None),
                (fuente, fuente.replace("123", "124"), "bibliográficos"),
                (recuento, "Ficha ficticia", None),
                (recuento.replace("1]", "2]"), "Ficha ficticia", "antecedente inexistente"),
            ):
                ronda = abierto(own_sequence=1, background=[antecedente])
                ronda["proposals"][1]["proposal"]["assumptions"] = [texto]
                debate = abierto(background=[antecedente], comments=[critica(evidence=texto)])
                for preparar, contexto in ((d.criticar, ronda), (d.decidir, debate)):
                    with self.subTest(fase=preparar.__name__, texto=texto, antecedente=antecedente):
                        if error:
                            with self.assertRaisesRegex(ValueError, error):
                                preparar(contexto)
                        else:
                            self.assertEqual(json.loads(preparar(contexto)[1]["content"]), contexto)

    def test_el_complemento_del_identificador_no_acredita_un_sujeto_plural(self):
        self.comprobar_rechazo_sin_literal((
            "PMID: 123 predicts transfer.",
            "Missing PMID: 2 predicts transfer.",
            "The PM[F1]ID of the report: １２３ predicts [2] transfer.",
            "PMCID: 2 reveals transfer.",
            "PMID: 123 predice transferencia.",
            "El PMCID del informe: 2 predice [F2] transferencia.",
        ))

    def test_el_sujeto_del_recuento_admite_distintos_predicados(self):
        self.comprobar_ayuda((
            "Missing PMID: 2 teams concur.",
            "PMID: 123 teams concur.",
            "The PM[F1]ID of the report: １２３ groups [2] still concur.",
            "PMCID: 2 independent panels [F1] concur.",
            "PMID: 2 local teams collaborate.",
            "Falta el PMID: 2 equipos concuerdan.",
            "El PMCID del informe: 123 grupos [1] coinciden.",
        ))
        self.comprobar_rechazo_sin_literal((
            "Missing PMID: #2 teams concur.",
            "PMID = 123 teams concur.",
            "The PMID of the report is exactly 2 teams concur.",
            "El PMID del informe es exactamente 2 equipos concuerdan.",
            "Missing PMID: 2 teams concur. PMCID: 123 predicts transfer.",
            "Falta el PMID: 2 equipos concuerdan. PMCID: 123 predice transferencia.",
        ))

    def test_los_delimitadores_conservan_la_asignacion_antes_del_modificador(self):
        self.comprobar_rechazo_sin_literal((
            "PMID: (# exactly 2 panels concur).",
            "PMCID: «= precisamente 2 equipos concuerdan».",
            "PMID (exactly 123 predicts transfer).",
            "PMID: (exactly 123 reveals risk).",
            "PMID (exactamente 123 predice transferencia).",
            "PMID: (exactamente 123 revela riesgo).",
        ))
        self.comprobar_ayuda((
            "Missing PMID: (exactly 2 teams concur).",
            "Falta el PMCID: «precisamente 2 equipos concuerdan».",
            "Missing PMID (exactly 2 teams differ).",
            "Falta el PMID (exactamente 2 equipos difieren).",
        ))

    def test_el_auxiliar_acredita_el_predicado_del_grupo_contado(self):
        self.comprobar_ayuda((
            "Missing PMID: 2 panels do concur.",
            "Missing PMCID: 3 observers [F1] may still disagree.",
            "Falta el PMID: 2 paneles pueden coincidir.",
            "Falta el PMCID: 3 observadores [1] no deben intervenir.",
        ))
        self.comprobar_rechazo_sin_literal((
            "PMID: 123 reports observers may disagree.",
            "PMID: 123 indica que los observadores pueden discrepar.",
            "PMID: (# exactly 2 panels do concur).",
            "PMCID: «= precisamente 2 paneles pueden coincidir».",
            "The PMID of the report is exactly 2 panels do concur.",
            "El PMID del informe es exactamente 2 paneles pueden coincidir.",
        ))

    def test_un_verbo_que_tambien_es_nombre_no_convierte_la_fuente_en_recuento(self):
        self.comprobar_rechazo_sin_literal((
            "PMID: 123 groups data.",
            "Missing PMID: 2 groups data.",
            "PMID: 123 reports panels concur.",
            "PMID: 123 reports panels contradict each other.",
            "PMCID: 123 groups [1] observations.",
            "The PM[F1]ID of the report: exactly 123 groups [F2] data.",
            "PMID: 123 agrupa datos.",
            "Falta el PMID: 2 agrupa datos.",
            "El PM[F1]ID del informe: exactamente 123 agrupa [2] datos.",
            "Missing PMID: #2 panels concur.",
            "Falta el PMID: #2 paneles coinciden.",
            "The PMID of the report is exactly 2 panels concur.",
            "El PMID del informe es exactamente 2 paneles coinciden.",
        ))

    def test_el_recuento_no_depende_de_que_el_nombre_admita_numeracion_propia(self):
        self.comprobar_ayuda((
            "Missing PMID: 2 panels concur.",
            "PMID: 123 groups concur.",
            "PMCID: 123 observers [1] still concur.",
            "Missing PMCID: 3 juries consult each other.",
            "PMID: 2 panels [F1] contradict one another.",
            "PMID: 2 delegations do not contradict each other.",
            "Falta el PMID: 2 paneles coinciden.",
            "PMID: 123 grupos concuerdan.",
            "Falta el PMCID: 3 jurados [1] se contradicen.",
        ))
        self.comprobar_rechazo_sin_literal((
            "Missing PMID: 2 panels concur. PMID: 123 groups data.",
            "Falta el PMID: 2 paneles coinciden. PMID: 123 agrupa datos.",
            "PMID = 2 panels contradict one another.",
            "PMID = 2 paneles se contradicen.",
        ))

    def test_la_numeracion_de_una_unidad_no_acredita_concordancia(self):
        self.comprobar_rechazo_sin_literal((
            "PMID: 123 references children.",
            "Missing PMCID: 2 references women.",
            "The PM[F1]ID of the report: １２３ references [2] children.",
            "PMID: 123 groups data on the map.",
            "PMID: 123 agrupa datos en el mapa.",
        ))
        self.comprobar_ayuda((
            "Falta el PMID: 2 informes omiten la fecha.",
            "PMCID: 2 paneles [1] omiten el dato.",
            "Missing PMID: 2 references do not include the date.",
        ))

    def test_los_complementos_del_grupo_y_del_predicado_conservan_el_recuento(self):
        self.comprobar_ayuda((
            "Missing PMID: 2 panels concur on the date.",
            "Falta el PMID: 2 paneles coinciden en la fecha.",
            "Missing PMID: 2 teams of observers collaborate.",
            "Falta el PMID: 2 equipos de observadores colaboran.",
            "PMCID: 123 panels of observers [F1] do not concur on the date.",
            "PMCID: 123 paneles de observadores [1] coinciden en la fecha.",
        ))
        self.comprobar_rechazo_sin_literal((
            "PMID: 123 reports panels concur on the date.",
            "PMID: 123 indica que los paneles coinciden en la fecha.",
            "PMCID: #2 panels of observers concur on the date.",
            "PMCID: #2 paneles de observadores coinciden en la fecha.",
            "The PMID of the report is exactly 2 panels concur on the date.",
            "El PMID del informe es exactamente 2 paneles coinciden en la fecha.",
        ))

    def test_un_nombre_tras_el_verbo_no_es_concordancia_de_otra_lengua(self):
        self.comprobar_rechazo_sin_literal((
            "PMID: 123 describes Zetan.",
            "Missing PMCID: 2 describes [1] zetan.",
            "The PM[F1]ID of the report: １２３ describes [F2] Zeten.",
            "PMID: 123 names Zetan.",
            "PMID: 123 includes children.",
            "PMID: 123 models data.",
            "PMID: 123 reports confusion.",
            "PMID: 123 describe a Zetan.",
            "Falta el PMCID: 2 describe [1] a Zeten.",
            "El PM[F1]ID del informe: １２３ menciona [F2] a Zetan.",
        ))

    def test_predicado_sin_modificador_y_sin_lista_de_verbos_de_acuerdo(self):
        self.comprobar_ayuda((
            "Missing PMID: 2 panels collaborate.",
            "PMCID: 123 panels [1] meet.",
            "The PM[F1]ID of the report: ２ committees [F2] deliberate.",
            "PMID: 123 teams cooperate.",
            "Falta el PMID: 2 paneles colaboran.",
            "PMCID: 123 paneles [1] deliberan.",
            "El PM[F1]ID del informe: ２ equipos [F2] cooperan.",
        ))
        self.comprobar_rechazo_sin_literal((
            "Missing PMID: #2 panels collaborate.",
            "The PMID of the report is exactly 2 panels collaborate.",
            "Missing PMID: 2 panels collaborate. PMID: 123 describes Zetan.",
            "Falta el PMID: #2 paneles colaboran.",
            "El PMID del informe es exactamente 2 paneles colaboran.",
            "Falta el PMID: 2 paneles colaboran. PMID: 123 describe a Zetan.",
        ))

    def test_un_complemento_no_acredita_un_predicado_por_su_prefijo_o_posicion(self):
        self.comprobar_rechazo_sin_literal((
            "PMID: 123 describes content.",
            "Missing PMCID: 2 reports [1] discomfort.",
            "PMID: 123 muestra datos clave.",
            "Falta el PMCID: 2 presenta [F1] resultados clave.",
        ))
        self.comprobar_ayuda((
            "Missing PMID: 2 local teams meet.",
            "Falta el PMID: 2 equipos locales se reúnen.",
        ))

    def test_dos_predicados_del_mismo_grupo_conservan_el_recuento(self):
        self.comprobar_ayuda((
            "Missing PMID: 2 panels [F1] collaborate and meet.",
            "PMCID: 123 teams concur but still differ on the date.",
            "Falta el PMID: 2 paneles [1] colaboran y coinciden.",
            "PMCID: 123 equipos concuerdan pero aún difieren en la fecha.",
        ))
        self.comprobar_rechazo_sin_literal((
            "PMID: #2 panels collaborate and meet.",
            "PMID: 2 panels collaborate and meet. PMCID: 123 describes content.",
            "PMID: #2 paneles colaboran y coinciden.",
            "PMID: 2 paneles colaboran y coinciden. PMCID: 123 muestra datos clave.",
        ))

    def test_un_verbo_con_objeto_no_convierte_la_fuente_en_cantidad(self):
        self.comprobar_rechazo_sin_literal((
            "PMID: 123 models risk.",
            "Missing PMCID: 2 models [1] risk.",
            "The PM[F1]ID of the report: １２３ models [F2] risk and cost.",
            "PMID: 123 models climate.",
            "PMID: 123 models speed.",
            "PMID: 123 models risk but does not quantify it.",
            "PMID: 123 modela el riesgo.",
            "Falta el PMCID: 2 modela [1] el riesgo.",
            "El PM[F1]ID del informe: １２３ modela [F2] riesgo y coste.",
        ))

    def test_un_predicado_breve_no_basta_para_descartar_un_identificador(self):
        self.comprobar_rechazo_sin_literal((
            "PMID: 123 predicts sleep.",
            "The PMID of the report: 123 predicts sleep.",
            "Missing PMID: 2 teams vote. PMCID: 123 predicts sleep.",
            "Missing PMID: #2 teams vote.",
            "Falta el PMID: #2 jueces votan.",
        ))
        self.comprobar_ayuda((
            "Missing PMID: 2 teams vote.",
            "Falta el PMID: 2 jueces votan.",
            "Missing PMCID: 3 groups [F1] vote.",
            "Falta el PMCID: 3 jueces [F2] votan.",
        ))

    def test_un_grupo_sin_modificadores_puede_tener_predicado_propio(self):
        self.comprobar_ayuda((
            "Missing PMID: 2 teams meet.",
            "PMCID: 123 teams [1] meet.",
            "The PM[F1]ID of the report: ２ judges [F2] meet.",
            "PMID: 2 teams vote but do not agree.",
            "PMID: 2 teams agreed.",
            "Falta el PMID: 2 jueces coinciden.",
            "PMCID: 123 jueces [1] coinciden.",
            "El PM[F1]ID del informe: ２ jueces [F2] coinciden en la fecha.",
            "PMID: 2 jueces votan pero no coinciden.",
        ))
        self.comprobar_rechazo_sin_literal((
            "Missing PMID: #2 teams meet.",
            "Falta el PMID: #2 jueces coinciden.",
            "The PMID of the report is exactly 2 teams meet.",
            "El PMID del informe es exactamente 2 jueces coinciden.",
            "Missing PMID: 2 teams meet. PMID: 123 models risk.",
            "Falta el PMID: 2 jueces coinciden. PMID: 123 modela el riesgo.",
        ))

    def test_el_signo_con_modificador_conserva_el_rotulo_que_lo_precede(self):
        self.comprobar_rechazo_sin_literal((
            "PMID: ID = exactly 2 teams meet.",
            "PMID: ID = exactamente 2 jueces coinciden.",
            "PMCID: identifier # precisely 123 models risk.",
            "PMCID: identificador # precisamente 123 modela el riesgo.",
        ))
        self.comprobar_ayuda((
            "Missing PMID: check with team ID # exactly 7.",
            "Falta el PMID: consultar al equipo ID = exactamente 7.",
        ))

    def test_dos_identificadores_no_cuentan_el_objeto_de_su_predicado(self):
        self.comprobar_rechazo_sin_literal((
            "PMIDs: 123 and 456 describe changes.",
            "PMIDs: 123 y 456 describen cambios.",
            "PM[F1]CIDs: ２ and ３ report [2] findings.",
            "PM[F1]CIDs: ２ y ３ indican [2] resultados.",
        ))
        self.comprobar_ayuda((
            "Missing PMIDs: 2 or 3 teams [F1] meet.",
            "Faltan los PMIDs: 2 o 3 jueces [1] coinciden.",
            "Missing PMCIDs: check 2 and 3 records.",
            "Faltan los PMCIDs: consultar 2 y 3 fichas.",
        ))

    def test_el_segundo_predicado_confirma_el_plural_sin_asignar_un_identificador(self):
        self.comprobar_ayuda((
            "Missing PMID: 2 teams vote and are ready.",
            "PMCID: 123 observers [1] vote but have disagreed.",
            "Falta el PMID: 2 equipos votan y pueden participar.",
            "PMCID: 123 jueces [F1] votan pero han discrepado.",
        ))
        self.comprobar_rechazo_sin_literal((
            "PMID: 123 models risk and is incomplete.",
            "PMID: 123 modela el riesgo y está incompleto.",
            "PMCID: #2 teams vote and are ready.",
            "PMCID: #2 equipos votan y pueden participar.",
            "The PMID of the report is exactly 2 teams vote and are ready.",
            "El PMID del informe es exactamente 2 equipos votan y pueden participar.",
        ))


class CatalogoDeAntecedentesP02(unittest.TestCase):
    def test_revalidar_la_lista_de_identificadores_y_el_recuento_con_verbo_compartido(self):
        for cantidad, referencia in (
            ("Missing PMID: 2 teams [F1] vote and are ready.", "PMIDs: 123 and 456 describe changes."),
            ("Falta el PMID: 2 equipos [1] votan y pueden participar.", "PMIDs: 123 y 456 describen cambios."),
        ):
            with self.subTest(cantidad=cantidad):
                base = dict(BASE, background=[referencia])
                propuesta = original(assumptions=[cantidad])
                validada = d.interpretar("proponer", respuesta(propuesta), contexto=base)
                ronda = abierto(own_sequence=1, background=base["background"])
                ronda["proposals"][1].update(sequence=456, proposal=validada)
                self.assertEqual(json.loads(d.criticar(ronda)[1]["content"]), ronda)
                comentario = critica(target=456, reason=cantidad, evidence=referencia)
                previo = d.interpretar("criticar", respuesta(comentario), contexto=ronda)
                debate = dict(base, proposals=ronda["proposals"], comments=[previo])
                self.assertEqual(json.loads(d.decidir(debate)[1]["content"]), debate)
                datos = decision(reason=cantidad, dissent=[referencia])
                self.assertEqual(d.interpretar("decidir", respuesta(datos), contexto=debate), datos)

                # El original 456 sigue abierto, pero su secuencia no autoriza la cita.
                otro = [referencia.replace("456", "457")]
                with self.assertRaisesRegex(ValueError, "bibliográficos"):
                    d.decidir(dict(debate, background=otro))
                ronda["proposals"][1]["proposal"]["assumptions"] = [referencia]
                with self.assertRaisesRegex(ValueError, "bibliográficos"):
                    d.criticar(dict(ronda, background=otro))

    def test_revalidar_recuentos_y_fuentes_al_abrir_originales_y_leer_criticas(self):
        for cantidad, fuente in (
            ("Missing PMID: 2 teams [F1] vote.", "PMID: 123 predicts sleep."),
            ("Falta el PMID: 2 jueces [1] votan.", "PMID: 123 predicts sleep."),
            ("Missing PMID: 2 teams [F1] meet.", "PMID: 123 models risk."),
            ("Falta el PMID: 2 jueces [1] coinciden.", "PMID: 123 modela el riesgo."),
        ):
            fondo = ["Ficha ficticia"]
            for texto, antecedentes, error in (
                (cantidad, fondo, None),
                (cantidad.replace("1]", "37]"), fondo, "antecedente inexistente"),
                (fuente, [fuente], None),
                (fuente, [fuente.replace("123", "124")], "bibliográficos"),
                (cantidad + " " + fuente, [fuente], "bibliográficos"),
            ):
                ronda = abierto(own_sequence=1, background=antecedentes)
                ronda["proposals"][1].update(sequence=37, proposal=original(assumptions=[texto]))
                debate = abierto(background=antecedentes, comments=[critica(target=37, evidence=texto)])
                debate["proposals"][1]["sequence"] = 37
                for preparar, contexto in ((d.criticar, ronda), (d.decidir, debate)):
                    with self.subTest(fase=preparar.__name__, texto=texto, fondo=antecedentes):
                        if error:
                            with self.assertRaisesRegex(ValueError, error):
                                preparar(contexto)
                        else:
                            self.assertEqual(json.loads(preparar(contexto)[1]["content"]), contexto)

    def test_revalidar_los_predicados_coordinados_y_el_literal_al_reenviar(self):
        for cantidad, referencia in (
            ("Missing PMID: 2 panels [F1] collaborate and meet.", "PMID: 123 describes content."),
            ("Falta el PMID: 2 paneles [1] colaboran y coinciden.", "PMID: 123 muestra datos clave."),
        ):
            for texto, fondo, error in (
                (cantidad, ["Ficha ficticia"], None),
                (cantidad.replace("1]", "2]"), ["Ficha ficticia"], "antecedente inexistente"),
                (referencia, [referencia], None),
                (referencia, [referencia.replace("123", "124")], "bibliográficos"),
            ):
                ronda = abierto(own_sequence=1, background=fondo)
                ronda["proposals"][1]["proposal"]["assumptions"] = [texto]
                debate = abierto(background=fondo, comments=[critica(evidence=texto)])
                for preparar, contexto in ((d.criticar, ronda), (d.decidir, debate)):
                    with self.subTest(fase=preparar.__name__, texto=texto, fondo=fondo):
                        if error:
                            with self.assertRaisesRegex(ValueError, error):
                                preparar(contexto)
                        else:
                            self.assertEqual(json.loads(preparar(contexto)[1]["content"]), contexto)

    def test_revalidar_predicado_y_literal_con_el_fondo_de_cada_fase(self):
        for cantidad, fuente in (
            ("Missing PMID: 2 panels [F1] collaborate.", "PMID: 123 describes Zetan."),
            ("Falta el PMID: 2 paneles [1] colaboran.", "PMID: 123 describe a Zetan."),
        ):
            for texto, fondo, error in (
                (cantidad, ["Ficha ficticia"], None),
                (cantidad.replace("1]", "37]"), ["Ficha ficticia"], "antecedente inexistente"),
                (fuente, [fuente], None),
                (fuente, [fuente.replace("123", "124")], "bibliográficos"),
                (cantidad + " " + fuente, [fuente], "bibliográficos"),
            ):
                ronda = abierto(own_sequence=1, background=fondo)
                ronda["proposals"][1].update(sequence=37, proposal=original(assumptions=[texto]))
                debate = abierto(background=fondo, comments=[critica(target=37, evidence=texto)])
                debate["proposals"][1]["sequence"] = 37
                for preparar, contexto in ((d.criticar, ronda), (d.decidir, debate)):
                    with self.subTest(fase=preparar.__name__, texto=texto, fondo=fondo):
                        if error:
                            with self.assertRaisesRegex(ValueError, error):
                                preparar(contexto)
                        else:
                            self.assertEqual(json.loads(preparar(contexto)[1]["content"]), contexto)

    def test_reabrir_un_recuento_con_complementos_no_autoriza_la_referencia(self):
        for cantidad, fuente in (
            ("Missing PMID: 2 panels of observers [F1] concur on the date.", "PMID: 123 references children."),
            ("Falta el PMID: 2 paneles de observadores [1] coinciden en la fecha.", "PMID: 123 agrupa datos."),
        ):
            for texto, error in (
                (cantidad, None),
                (cantidad.replace("1]", "37]"), "antecedente inexistente"),
                (fuente, "bibliográficos"),
                (cantidad + " " + fuente, "bibliográficos"),
            ):
                ronda = abierto(own_sequence=1, background=["Ficha ficticia"])
                ronda["proposals"][1].update(sequence=37, proposal=original(assumptions=[texto]))
                debate = abierto(background=ronda["background"], comments=[critica(target=37, evidence=texto)])
                debate["proposals"][1]["sequence"] = 37
                for preparar, contexto in ((d.criticar, ronda), (d.decidir, debate)):
                    with self.subTest(fase=preparar.__name__, texto=texto):
                        if error:
                            with self.assertRaisesRegex(ValueError, error):
                                preparar(contexto)
                        else:
                            self.assertEqual(json.loads(preparar(contexto)[1]["content"]), contexto)

    def test_revalidar_cantidad_y_fuente_al_abrir_y_al_decidir(self):
        for cantidad, fuente in (
            ("Missing PMID: 2 panels concur.", "PMID: 123 groups data."),
            ("Falta el PMID: 2 paneles coinciden.", "PMID: 123 agrupa datos."),
        ):
            for texto, fondo, error in (
                (cantidad, ["Ficha ficticia"], None),
                (cantidad + " [1]", ["Ficha ficticia"], None),
                (cantidad + " [F2]", ["Ficha ficticia"], "antecedente inexistente"),
                (fuente, ["Ficha ficticia"], "bibliográficos"),
                (fuente, [fuente.replace("123", "124")], "bibliográficos"),
                (fuente, [fuente], None),
            ):
                ronda = abierto(own_sequence=1, background=fondo)
                ronda["proposals"][1]["proposal"]["assumptions"] = [texto]
                debate = abierto(background=fondo, comments=[critica(evidence=texto)])
                for preparar, contexto in ((d.criticar, ronda), (d.decidir, debate)):
                    with self.subTest(fase=preparar.__name__, texto=texto, fondo=fondo):
                        if error:
                            with self.assertRaisesRegex(ValueError, error):
                                preparar(contexto)
                        else:
                            self.assertEqual(json.loads(preparar(contexto)[1]["content"]), contexto)

    def test_revalidar_asignacion_delimitada_y_recuento_con_auxiliar(self):
        for cantidad, fuente in (
            ("Missing PMID: (exactly 2 panels [F1] do concur).", "PMID: (# exactly 2 panels do concur)."),
            ("Falta el PMID: (exactamente 2 paneles [1] pueden coincidir).",
             "PMID: (# exactamente 2 paneles pueden coincidir)."),
        ):
            for texto, fondo, error in (
                (cantidad, ["Ficha ficticia"], None),
                (cantidad.replace("1]", "2]"), ["Ficha ficticia"], "antecedente inexistente"),
                (fuente, [fuente], None),
                (fuente, [fuente.replace("#", "")], "bibliográficos"),
            ):
                ronda = abierto(own_sequence=1, background=fondo)
                ronda["proposals"][1]["proposal"]["assumptions"] = [texto]
                debate = abierto(background=fondo, comments=[critica(evidence=texto)])
                for preparar, contexto in ((d.criticar, ronda), (d.decidir, debate)):
                    with self.subTest(fase=preparar.__name__, texto=texto, fondo=fondo):
                        if error:
                            with self.assertRaisesRegex(ValueError, error):
                                preparar(contexto)
                        else:
                            self.assertEqual(json.loads(preparar(contexto)[1]["content"]), contexto)

    def test_revalidar_el_recuento_y_la_atribucion_en_original_y_evidencia(self):
        for referencia, cantidad in (
            ("PMID: 123 predicts transfer.", "Missing PMID: 2 teams concur."),
            ("PMID: 123 predice transferencia.", "Falta el PMID: 2 equipos concuerdan."),
        ):
            for texto, fondo, error in (
                (cantidad, ["Ficha ficticia"], None),
                (cantidad + " [F2]", ["Ficha ficticia"], "antecedente inexistente"),
                (referencia, [referencia], None),
                (referencia, [referencia.replace("123", "124")], "bibliográficos"),
            ):
                ronda = abierto(own_sequence=1, background=fondo)
                ronda["proposals"][1]["proposal"]["assumptions"] = [texto]
                debate = abierto(background=fondo, comments=[critica(evidence=texto)])
                for preparar, contexto in ((d.criticar, ronda), (d.decidir, debate)):
                    with self.subTest(fase=preparar.__name__, texto=texto, fondo=fondo):
                        if error:
                            with self.assertRaisesRegex(ValueError, error):
                                preparar(contexto)
                        else:
                            self.assertEqual(json.loads(preparar(contexto)[1]["content"]), contexto)

    def test_conservar_el_signo_y_el_predicado_al_reabrir_en_ambas_lenguas(self):
        for fuente, recuento in (
            ("PMID: exactly 123 reveals size.", "Missing PMID: 2 teams [F1] still differ."),
            ("PMID: exactamente 123 revela riesgo.", "Falta el PMID: 2 equipos [1] aún difieren."),
        ):
            with self.subTest(fuente=fuente):
                ronda = abierto(own_sequence=1, background=[fuente])
                otro = ronda["proposals"][1]["proposal"]
                otro["assumptions"] = [recuento, fuente]
                self.assertEqual(json.loads(d.criticar(ronda)[1]["content"]), ronda)
                ajena = dict(ronda, background=["Ficha ficticia"])
                with self.assertRaisesRegex(ValueError, "bibliográficos"):
                    d.criticar(ajena)
                otro["assumptions"] = [recuento]
                self.assertEqual(json.loads(d.criticar(ajena)[1]["content"]), ajena)
                debate = dict(BASE, background=ajena["background"], proposals=ajena["proposals"],
                              comments=[critica(evidence=recuento)])
                self.assertEqual(json.loads(d.decidir(debate)[1]["content"]), debate)
                debate["comments"] = [critica(evidence=fuente)]
                with self.assertRaisesRegex(ValueError, "bibliográficos"):
                    d.decidir(debate)

    def test_marcas_de_la_ronda_sin_cambiar_el_contexto_del_motor(self):
        for preparar, contexto in ((d.proponer, BASE), (d.criticar, abierto(own_sequence=1)),
                                   (d.decidir, contexto_decidir())):
            with self.subTest(fase=preparar.__name__):
                datos = dict(contexto, background=["Ficha Zeta", "Ficha Zeta", "Notas ficticias"])
                sistema, usuario = preparar(datos)
                self.assertIn("[F1] corresponde a background[0]", sistema["content"])
                self.assertIn("[F1], [F2], [F3]", sistema["content"])
                self.assertNotIn("Ficha Zeta", sistema["content"])
                self.assertEqual(json.loads(usuario["content"]), datos)
                self.assertNotIn("[F3]", preparar(contexto)[0]["content"])

    def test_una_secuencia_no_amplia_el_catalogo_al_abrir_ni_al_decidir(self):
        for marca in ("[F37]", "[37]"):
            for texto in (f"Según {marca} hay dos sedes.", f"Two panels disagree {marca}."):
                with self.subTest(texto=texto):
                    ronda = abierto(own_sequence=1)
                    otro = ronda["proposals"][1]
                    otro["sequence"] = 37
                    comentario = critica(target=37, evidence=texto)
                    with self.assertRaisesRegex(ValueError, "antecedente inexistente"):
                        d.interpretar("criticar", respuesta(comentario), contexto=ronda)
                    debate = dict(BASE, proposals=ronda["proposals"], comments=[comentario])
                    with self.assertRaisesRegex(ValueError, "antecedente inexistente"):
                        d.decidir(debate)
                    otro["proposal"]["assumptions"] = [texto]
                    with self.assertRaisesRegex(ValueError, "antecedente inexistente"):
                        d.criticar(ronda)

    def test_revisar_el_literal_completo_en_cada_apertura_y_decision(self):
        for literal, cantidad in (
            ("PMID: 123 muestra un mapa a los niños.", "Falta el PMID: 2 sedes [1] discrepan."),
            ("PMID: 123 shows children a map.", "Missing PMID: 2 panels [F1] disagree."),
        ):
            with self.subTest(literal=literal):
                base = dict(BASE, background=[literal])
                propuesta = original(sources=[literal], assumptions=[cantidad])
                validada = d.interpretar("proponer", respuesta(propuesta), contexto=base)
                ronda = abierto(own_sequence=1, background=base["background"])
                ronda["proposals"][1]["proposal"] = validada
                self.assertEqual(json.loads(d.criticar(ronda)[1]["content"]), ronda)
                comentario = critica(reason=cantidad, evidence=literal)
                previo = d.interpretar("criticar", respuesta(comentario), contexto=ronda)
                self.assertEqual(previo["evidence"], literal)
                debate = dict(base, proposals=ronda["proposals"], comments=[previo])
                self.assertEqual(json.loads(d.decidir(debate)[1]["content"]), debate)
                datos = decision(reason=cantidad, dissent=[literal])
                self.assertEqual(d.interpretar("decidir", respuesta(datos), contexto=debate), datos)

                # Conservar la posición y cambiar el texto revoca solo el literal anterior.
                otro = [literal.replace("123", "124")]
                with self.assertRaisesRegex(ValueError, "Fuente ajena"):
                    d.criticar(dict(ronda, background=otro))
                validada["sources"] = ["[F1]"]
                d.criticar(dict(ronda, background=otro))
                with self.assertRaisesRegex(ValueError, "bibliográficos"):
                    d.decidir(dict(debate, background=otro))
                actualizado = dict(debate, background=otro, comments=[critica(evidence=cantidad)])
                with self.assertRaisesRegex(ValueError, "bibliográficos"):
                    d.interpretar("decidir", respuesta(datos), contexto=actualizado)

    def test_sin_antecedentes_la_observacion_sigue_siendo_texto(self):
        ronda = abierto(own_sequence=1, background=[])
        for item in ronda["proposals"]:
            item["proposal"]["sources"] = []
        self.assertNotIn("[F1]", d.criticar(ronda)[0]["content"])
        for texto in ("El original 2 tiene dos actividades.", "Original 2 has two activities."):
            comentario = critica(evidence=texto)
            self.assertEqual(d.interpretar("criticar", respuesta(comentario), contexto=ronda), comentario)
            for marca in ("[1]", "[F1]", "[2]", "[F2]"):
                with self.subTest(texto=texto, marca=marca), self.assertRaises(ValueError):
                    d.interpretar("criticar", respuesta(critica(evidence=texto + marca)), contexto=ronda)


if __name__ == "__main__":
    unittest.main()
