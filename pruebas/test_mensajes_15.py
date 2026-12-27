"""F07 · Encuadre de los mensajes de deliberación, sin calificar la pregunta del titular.

Pruebas locales con datos sintéticos, sin transporte, red, puertos ni Django. No
dependen del enunciado científico concreto: cada comprobación de encuadre se
repite con dos redacciones distintas de la pregunta y del objetivo general.
"""

import copy
import inspect
import json
import unittest

from servidor.investigacion import deliberacion as d

BASE = dict(
    question="¿Qué factores explican la variación del indicador en el ensayo?",
    general="Describir la variación del indicador en el ensayo.",
    specific=["Registrar los valores del indicador."],
    criteria=["Cada objetivo tiene una actividad comprobable."],
    background=["Cuaderno de campo A", "Mapa del valle"],
)
OTRO = dict(BASE, question="¿Qué explica las diferencias del indicador entre turnos?",
            general="Explicar las diferencias del indicador entre turnos.")


def original(**cambios):
    data = dict(
        schema_version=2,
        general_objective="Comparar el indicador entre zonas del ensayo.",
        specific_objectives=["Comparar zonas.", "Comparar turnos."],
        assumptions=["Los registros del ensayo están completos."],
        sources=["[F1]"],
        activities=[dict(objective_index=0, text="Agrupar los registros por zona.", criterion="Tabla por zona."),
                    dict(objective_index=1, text="Agrupar los registros por turno.", criterion="Tabla por turno.")],
        branches=[dict(text="¿Influye la zona en el indicador?", contribution="Aísla la zona."),
                  dict(text="¿Influye el turno en el indicador?", contribution="Aísla el turno.")],
    )
    data.update(cambios)
    return data


def abierto(base=None, **extra):
    ctx = dict(copy.deepcopy(BASE if base is None else base),
               proposals=[dict(sequence=1, proposal=original()),
                          dict(sequence=2, proposal=original(branches=[]))])
    ctx.update(extra)
    return ctx


def critica(**cambios):
    data = dict(target=2, action="corregir", reason="Falta separar los turnos del ensayo.",
                evidence="Según [F2] hay dos zonas.")
    data.update(cambios)
    return data


def hija(**cambios):
    data = dict(scope="Zona alta del ensayo.", general_objective="Medir el indicador en la zona alta.",
                specific_objectives=["Contar registros de la zona alta."], assumptions=[],
                closure_criteria=["Conteo completo de la zona alta."],
                text="¿Cuándo sube el indicador en la zona alta?", contribution="Delimita la zona alta.")
    data.update(cambios)
    return data


def decision(**cambios):
    data = dict(selected=1, scope="Ensayo completo.", reason="El original 1 separa los factores.",
                dissent=[], closure_criteria=["Hijas con criterios propios."],
                children=[hija(), hija(scope="Zona baja del ensayo.",
                                       general_objective="Medir el indicador en la zona baja.",
                                       specific_objectives=["Contar registros de la zona baja."],
                                       closure_criteria=["Conteo completo de la zona baja."],
                                       text="¿Cuándo sube el indicador en la zona baja?",
                                       contribution="Delimita la zona baja.")])
    data.update(cambios)
    return data


def contextos(base):
    return (("proponer", copy.deepcopy(base)),
            ("criticar", abierto(base, own_sequence=1)),
            ("decidir", abierto(base, comments=[critica()])))


def mensajes(phase, ctx):
    return {"proponer": d.proponer, "criticar": d.criticar, "decidir": d.decidir}[phase](ctx)


def respuesta(data):
    return json.dumps(data, ensure_ascii=False)


class Encuadre(unittest.TestCase):
    def test_las_tres_fases_piden_objetivos_actividades_y_objeciones(self):
        for base in (BASE, OTRO):
            for phase, ctx in contextos(base):
                with self.subTest(pregunta=base["question"], fase=phase):
                    system = mensajes(phase, ctx)[0]["content"].casefold()
                    for pedido in ("titular", "objetivos", "actividades", "comprobables", "objeciones"):
                        self.assertIn(pedido, system)

    def test_no_califica_la_pregunta_del_titular(self):
        for base in (BASE, OTRO):
            for phase, ctx in contextos(base):
                with self.subTest(pregunta=base["question"], fase=phase):
                    messages = mensajes(phase, ctx)
                    system = messages[0]["content"].casefold()
                    self.assertNotIn("ficticia", system)
                    self.assertNotIn("datos ficticios", system)
                    data = json.loads(messages[1]["content"])
                    self.assertEqual(data["question"], base["question"])
                    self.assertEqual(data["general"], base["general"])
                    self.assertEqual(data["background"], base["background"])

    def test_sin_identidad_ni_plantilla_de_respuesta(self):
        for base in (BASE, OTRO):
            for phase, ctx in contextos(base):
                with self.subTest(pregunta=base["question"], fase=phase):
                    messages = mensajes(phase, ctx)
                    self.assertEqual([m["role"] for m in messages], ["system", "user"])
                    self.assertTrue(all(type(m["content"]) is str and m.keys() == {"role", "content"}
                                        for m in messages))
                    system = messages[0]["content"]
                    self.assertNotIn("{", system)
                    for prohibido in ("Atlas", "Nara", "deepseek", "qwen", "agent_id", "request_id",
                                      "execution_id", "Bearer", "http://", "https://"):
                        self.assertNotIn(prohibido, system)

    def test_el_contexto_y_la_respuesta_no_admiten_identidades(self):
        with self.assertRaises(ValueError):
            d.proponer(dict(BASE, actor="Atlas"))
        with self.assertRaises(ValueError):
            d.interpretar("proponer", respuesta(dict(original(), actor="Nara")), contexto=copy.deepcopy(BASE))


class OriginalesCiegos(unittest.TestCase):
    def test_proponer_no_ve_otros_originales(self):
        for base in (BASE, OTRO):
            with self.subTest(pregunta=base["question"]):
                messages = d.proponer(copy.deepcopy(base))
                texto = " ".join(m["content"] for m in messages)
                for prohibido in ("proposals", "own_sequence", "comments", "Atlas", "Nara"):
                    self.assertNotIn(prohibido, texto)
                self.assertIn("ciegas", messages[0]["content"].casefold())
                self.assertEqual(json.loads(messages[1]["content"]), base)

    def test_proponer_rechaza_la_apertura(self):
        with self.assertRaises(ValueError):
            d.proponer(abierto())
        with self.assertRaises(ValueError):
            d.proponer(dict(BASE, own_sequence=1))

    def test_critica_y_decision_solo_tras_la_apertura(self):
        with self.assertRaises(ValueError):
            d.criticar(copy.deepcopy(BASE))
        with self.assertRaises(ValueError):
            d.decidir(abierto())


class RespuestasAbiertas(unittest.TestCase):
    def test_proponer_admite_originales_distintos(self):
        alternativo = original(general_objective="Medir el indicador por turno.",
                               specific_objectives=["Medir por turno."],
                               activities=[dict(objective_index=0, text="Agrupar por turno.",
                                                criterion="Tabla por turno.")],
                               branches=[])
        for propuesta in (original(), alternativo):
            with self.subTest(objetivo=propuesta["general_objective"]):
                self.assertEqual(d.interpretar("proponer", respuesta(propuesta), contexto=copy.deepcopy(BASE)),
                                 propuesta)

    def test_critica_admite_las_tres_acciones(self):
        ctx = abierto(own_sequence=1)
        system = d.criticar(ctx)[0]["content"]
        for action in ("refutar", "corregir", "ampliar"):
            with self.subTest(action=action):
                self.assertIn(action, system)
                comentario = critica(action=action)
                self.assertEqual(d.interpretar("criticar", respuesta(comentario), contexto=ctx), comentario)

    def test_decidir_no_impone_el_original_elegido(self):
        for selected in (1, 2):
            with self.subTest(selected=selected):
                ctx = abierto(comments=[critica()])
                data = decision(selected=selected)
                self.assertEqual(d.interpretar("decidir", respuesta(data), contexto=ctx)["selected"], selected)

    def test_decidir_ofrece_dividir_o_pedir_ayuda(self):
        system = d.decidir(abierto(comments=[critica()]))[0]["content"]
        self.assertIn("children", system)
        self.assertIn("human_help", system)

    def test_decidir_conserva_el_disenso_de_la_refutacion(self):
        ctx = abierto(comments=[critica(action="refutar")])
        with self.assertRaises(ValueError):
            d.interpretar("decidir", respuesta(decision()), contexto=ctx)
        con = decision(dissent=["Se mantiene la objeción sobre los turnos."])
        self.assertEqual(d.interpretar("decidir", respuesta(con), contexto=ctx)["dissent"], con["dissent"])

    def test_ayuda_humana_en_las_tres_fases(self):
        ayuda = {"human_help": "Falta un antecedente sobre los turnos del ensayo."}
        for phase, ctx in contextos(BASE):
            with self.subTest(fase=phase):
                self.assertEqual(d.interpretar(phase, respuesta(ayuda), contexto=ctx), ayuda)


class FirmasYValidaciones(unittest.TestCase):
    def test_firmas_conservadas(self):
        for funcion in (d.proponer, d.criticar, d.decidir):
            with self.subTest(funcion=funcion.__name__):
                parametros = list(inspect.signature(funcion).parameters.values())
                self.assertEqual(len(parametros), 1)
                self.assertIs(parametros[0].kind, inspect.Parameter.POSITIONAL_OR_KEYWORD)
        contexto = inspect.signature(d.interpretar).parameters["contexto"]
        self.assertIs(contexto.kind, inspect.Parameter.KEYWORD_ONLY)

    def test_o07_v2_con_actividades_y_sin_huerfanos(self):
        v1 = {k: v for k, v in original().items() if k not in ("schema_version", "activities")}
        with self.assertRaises(ValueError):
            d.interpretar("proponer", respuesta(v1), contexto=copy.deepcopy(BASE))
        huerfano = original(activities=original()["activities"][:1])
        with self.assertRaises(ValueError):
            d.interpretar("proponer", respuesta(huerfano), contexto=copy.deepcopy(BASE))
        valido = d.interpretar("proponer", respuesta(original()), contexto=copy.deepcopy(BASE))
        self.assertEqual(valido["schema_version"], 2)
        self.assertEqual(len(valido["activities"]), 2)

    def test_ayuda_humana_sin_mezcla(self):
        for bad in (dict(original(), human_help="Ayuda"), {"human_help": ""}, {"human_help": 3}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                d.interpretar("proponer", respuesta(bad), contexto=copy.deepcopy(BASE))


if __name__ == "__main__":
    unittest.main()
