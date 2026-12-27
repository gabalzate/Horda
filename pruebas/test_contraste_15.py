"""Contraste de la ronda 15 con datos ficticios, sin red, transporte ni inferencia.

F14: trazabilidad de cada actividad a un objetivo y de cada hija a una
aportación, contraste de alternativas, crítica cruzada, desacuerdo sin
resolver, atomicidad y ayuda humana específica. Los datos son inéditos
respecto a las pruebas históricas.

Las clases aisladas solo usan kit, deliberacion y criterios, sin Django. La
integración persistida se ejecuta en un hijo [sys.executable, "-B", "-c", ...]
con directorio temporal privado y el almacenamiento real del portal; no hay
omisiones ni variable de entorno que las condicione. No se simulan el libro,
los permisos ni el árbol.

Las transiciones atomic y reconsider se comprueban en IntegracionMotorAtomicidad
con el motor auténtico: el observador envuelve _decision_step una sola vez,
registra su retorno literal str y lo comprueba directamente, sin segunda
invocación ni réplica local.

Los guiones persistidos no usan assert: comprueban con aserciones de unittest
sobre el caso real del portal, para que el fallo llegue al padre incluso con
Python optimizado. Hay dos recorridos aislados: el primero elige el original 1
con índices en orden natural; el segundo elige el original 2, invierte los
índices de rama y el selector de la comparación, y exige aportaciones
diferenciadas y el vínculo actividad-objetivo con los índices intercambiados.
En ambos guiones los originales, la crítica y las decisiones pasan antes por
deliberacion.interpretar, y el contexto de criticar y decidir se reconstruye
con lo que public_round devuelve: secuencias persistidas, propuestas y
comentarios reales. Los índices de rama, las aportaciones y el disenso se
comprueban contra el original publicado que quedó elegido, sin precargar la
decisión esperada.

La ayuda humana se valida en deliberacion.interpretar mediante _help_request
en las tres fases (F07A integrada); no hay un validador duplicado en criterios.
Las pruebas de ayuda pasan por interpretar: conservan las citas y los textos
breves, admiten una petición específica de una sola palabra como «¿Temperatura?»
y rechazan las peticiones vagas en las tres fases.

La integración persistida requiere F07 (motor, estructura y el portal de
pruebas). Los cinco módulos dirigidos están presentes en esta copia; la
ausencia de otros componentes en la copia aislada no demuestra su ausencia en
el producto y esos recorridos quedan pendientes de la verificación del
supervisor. Ninguna prueba se ha ejecutado en este taller; nada de esto
acredita disponibilidad de proveedor ni gasto.
"""

import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from kit.nucleo.propuestas import validate_original, validate_proposal
from servidor.investigacion import criterios as c
from servidor.investigacion import deliberacion as d

BASE = dict(
    question="¿Cómo cambia la cobertura del musgo ficticio Theta en la turbera simulada?",
    general="Describir el cambio de cobertura de Theta en la turbera simulada.",
    specific=["Registrar coberturas ficticias por parcela."],
    criteria=["Cada objetivo tiene una actividad comprobable."],
    background=["Cuaderno ficticio de turbera T1", "Registro simulado de humedad T2"],
)


def original(**changes):
    data = dict(
        schema_version=2,
        general_objective="Caracterizar la cobertura de Theta por humedad simulada.",
        specific_objectives=["Comparar parcelas húmedas.", "Comparar parcelas secas."],
        assumptions=["Los registros ficticios de cobertura son completos."],
        sources=["[F1]"],
        activities=[dict(objective_index=0, text="Agrupar coberturas por parcela húmeda.",
                         criterion="Tabla por parcela húmeda."),
                    dict(objective_index=1, text="Agrupar coberturas por parcela seca.",
                         criterion="Tabla por parcela seca.")],
        branches=[dict(text="¿Influye la humedad simulada en la cobertura?",
                       contribution="Aísla la humedad."),
                  dict(text="¿Influye la exposición de la parcela?",
                       contribution="Aísla la exposición.")],
    )
    data.update(changes)
    return data


def abierto(**extra):
    ctx = dict(copy.deepcopy(BASE),
               proposals=[dict(sequence=1, proposal=original()),
                          dict(sequence=2, proposal=original(branches=[]))])
    ctx.update(extra)
    return ctx


def critica(**changes):
    data = dict(target=2, action="corregir", reason="Falta separar estaciones simuladas.",
                evidence="Según [F2] hay dos zonas de humedad.")
    data.update(changes)
    return data


def hija(**changes):
    data = dict(scope="Parcela húmeda simulada.",
                general_objective="Medir la cobertura en la parcela húmeda.",
                specific_objectives=["Contar cuadrículas ficticias con Theta."],
                assumptions=[], closure_criteria=["Conteo completo de cuadrículas."],
                text="¿Qué cobertura tiene Theta en la parcela húmeda?",
                contribution="Delimita la parcela húmeda.")
    data.update(changes)
    return data


def hija_seca(**changes):
    data = hija(scope="Parcela seca simulada.",
                general_objective="Medir la cobertura en la parcela seca.",
                text="¿Qué cobertura tiene Theta en la parcela seca?",
                contribution="Delimita la parcela seca.")
    data.update(changes)
    return data


def decision(**changes):
    data = dict(selected=1, scope="Turbera simulada.",
                reason="El original 1 separa humedad y exposición.", dissent=[],
                closure_criteria=["Hijas con criterios propios."],
                children=[hija(), hija_seca()])
    data.update(changes)
    return data


def atomica(**changes):
    """Evaluación de atomicidad: la misma decisión sin hijas y con las condiciones canónicas."""
    data = {k: v for k, v in decision().items() if k != "children"}
    data.update(assessment=dict(bounded=True, independent_check=True, little_gain=True),
                assessment_reasons=dict(bounded="La turbera simulada acota el alcance.",
                                        independent_check="El conteo de cuadrículas se repite sin otra rama.",
                                        little_gain="Dividir no añadiría una verificación independiente."))
    data.update(changes)
    return data


def contexto_decidir(comments=None):
    return abierto(comments=comments if comments is not None else [critica()])


def respuesta(data):
    return json.dumps(data, ensure_ascii=False)


def interpretado(phase, data, ctx):
    """Validar en deliberacion el mismo contenido que después se persiste.

    El contexto se copia para que la interpretación no altere ni la ficha ni
    lo que la ronda ya publicó.
    """
    return d.interpretar(phase, respuesta(data), contexto=copy.deepcopy(ctx))


def contexto_publicado(debate, *, own_sequence=None):
    """Reconstruir el contexto de deliberacion con lo que la ronda publicó.

    La ficha ficticia es la del taller; las propuestas, sus secuencias y los
    comentarios se leen de la proyección persistida, no de datos precargados.
    En la crítica se añade own_sequence; en la decisión se proyectan los
    comentarios a las cuatro claves que admite deliberacion, sin los metadatos
    de la cronología.
    """
    ctx = dict(copy.deepcopy(BASE),
               proposals=[dict(sequence=p["sequence"], proposal=copy.deepcopy(p["proposal"]))
                          for p in debate["proposals"]])
    if own_sequence is not None:
        ctx["own_sequence"] = own_sequence
    else:
        ctx["comments"] = [dict(target=item["target"], action=item["action"],
                                reason=item["reason"], evidence=item["evidence"])
                           for item in debate["comments"]]
    return ctx


def _motor():
    """Exigir el motor auténtico de F07; una réplica local no acredita nada.

    Sin omisiones: cualquier fallo de importación se propaga al revisor.
    """
    from servidor.investigacion import motor
    return motor


def _paso_motor(data, ctx):
    """Devolver (respuesta interpretada, retorno literal del motor) con una sola invocación.

    El observador envuelve motor._decision_step una única vez durante la
    interpretación real, registra el retorno de esa invocación auténtica y lo
    devuelve tal cual. No se repite la llamada al motor ni se replica la regla:
    el paso comprobado es exactamente el que calculó deliberacion. Si no hay
    invocación o hay más de una, el fallo es explícito.
    """
    motor = _motor()
    funcion = motor._decision_step
    retornos = []

    def observador(*args, **kwargs):
        paso = funcion(*args, **kwargs)
        retornos.append(paso)
        return paso

    with mock.patch.object(motor, "_decision_step", observador):
        result = d.interpretar("decidir", respuesta(data), contexto=copy.deepcopy(ctx))
    if len(retornos) != 1:
        raise AssertionError(f"deliberacion invocó motor._decision_step {len(retornos)} veces; se exige una sola")
    return result, retornos[0]


class TrazabilidadOriginales(unittest.TestCase):
    def test_original_v2_con_actividades_y_aportes(self):
        data = original()
        before = copy.deepcopy(data)
        result = validate_original(data)
        self.assertEqual(result, original())
        self.assertEqual(data, before)
        self.assertIsNot(result, data)

    def test_original_aceptado_por_interpretar(self):
        ctx = copy.deepcopy(BASE)
        result = d.interpretar("proponer", respuesta(original()), contexto=ctx)
        self.assertEqual(result, original())
        self.assertEqual(ctx, BASE)

    def test_actividad_criterio_y_aporte_solo_citas_rechazados(self):
        segunda = original()["activities"][1]
        otra_rama = original()["branches"][1]
        malas = [
            original(activities=[dict(objective_index=0, text="[F1]", criterion="Tabla por parcela."), segunda]),
            original(activities=[dict(objective_index=0, text="Agrupar coberturas.", criterion="[F2]"), segunda]),
            original(branches=[dict(text="¿Influye la humedad simulada?", contribution="[F1]"), otra_rama]),
        ]
        for data in malas:
            with self.subTest(data=data), self.assertRaises(ValueError):
                d.interpretar("proponer", respuesta(data), contexto=copy.deepcopy(BASE))

    def test_objetivo_huerfano_no_es_original_nuevo(self):
        data = original(activities=original()["activities"][:1])
        validate_proposal(data)
        with self.assertRaises(ValueError):
            validate_original(data)
        with self.assertRaises(ValueError):
            d.interpretar("proponer", respuesta(data), contexto=copy.deepcopy(BASE))

    def test_indice_de_actividad_invalido(self):
        for index in (2, -1, True, "0"):
            mala = [dict(objective_index=index, text="Agrupar coberturas.", criterion="Tabla.")]
            with self.subTest(index=index), self.assertRaises(ValueError):
                validate_proposal(original(activities=mala))

    def test_hija_sin_aporte_rechazada(self):
        for branches in ([dict(text="¿Influye la humedad?")],
                         [dict(text="¿Influye la humedad?", contribution=" ")]):
            with self.subTest(branches=branches), self.assertRaises(ValueError):
                validate_proposal(original(branches=branches))

    def test_listas_vacias_permitidas_excepto_objetivos(self):
        validate_proposal(original(sources=[], assumptions=[]))
        with self.assertRaises(ValueError):
            validate_proposal(original(specific_objectives=[]))

    def test_campos_extra_rechazados(self):
        with self.assertRaises(ValueError):
            validate_proposal(original(actor="Atlas"))


class ContrasteDatos(unittest.TestCase):
    def test_equivalencia_de_unidades(self):
        left = c.parse_claim("duracion = 2 h · ensayo A · 2031-06")
        right = c.parse_claim("duracion = 120 min · ensayo A · 2031-06")
        self.assertEqual(left["canonical"], "120")
        rel = c.relate_claims(left, right)
        self.assertEqual(rel["status"], "equivalente")
        self.assertEqual(rel["differences"], ["unidad", "valor"])

    def test_estados_de_contraste(self):
        base = c.parse_claim("humedad = 40 % · parcela norte · 2031-04")
        self.assertEqual(base["canonical"], "40")
        casos = [
            ("humedad = 40 % · parcela norte · 2031-04", "equivalente", []),
            ("humedad = 55 % · parcela norte · 2031-04", "contradictoria", ["valor"]),
            ("humedad = 40 % · parcela sur · 2031-04", "contexto_distinto", ["alcance"]),
            ("humedad = 40 % · parcela norte · 2031-05", "contexto_distinto", ["fecha"]),
            ("cobertura = 40 % · parcela norte · 2031-04", "sin_relacion", ["magnitud"]),
        ]
        for text, status, differences in casos:
            with self.subTest(text=text):
                rel = c.relate_claims(base, c.parse_claim(text))
                self.assertEqual(rel["status"], status)
                self.assertEqual(rel["differences"], differences)

    def test_dimension_distinta_no_comparable(self):
        rel = c.relate_claims(c.parse_claim("altura = 3 m · perfil B · 2031-06"),
                              c.parse_claim("altura = 3 h · perfil B · 2031-06"))
        self.assertEqual(rel["status"], "no_comparable")
        self.assertEqual(rel["differences"], ["dimension", "unidad"])

    def test_redaccion_y_ene_se_conservan(self):
        base = c.parse_claim("humedad = 40 % · parcela norte · 2031-04")
        rel = c.relate_claims(base, c.parse_claim("Humedad = 40 % · Parcela Norte · 2031-04"))
        self.assertEqual(rel["status"], "equivalente")
        self.assertEqual(rel["differences"], ["redaccion"])
        rel = c.relate_claims(c.parse_claim("señal = 5 min · tramo C · 2031-07"),
                              c.parse_claim("senal = 5 min · tramo C · 2031-07"))
        self.assertEqual(rel["status"], "sin_relacion")
        self.assertEqual(rel["differences"], ["magnitud"])

    def test_formatos_invalidos_y_texto_libre(self):
        for bad in ("humedad = 1.500 % · parcela norte · 2031-04",
                    "humedad = 1,500 % · parcela norte · 2031-04",
                    "humedad = 40 litros · parcela norte · 2031-04",
                    "humedad = 40 % · parcela norte · 2031-13"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                c.parse_claim(bad)
        self.assertIsNone(c.parse_claim("Observación libre sin formato."))
        self.assertIsNone(c.parse_claim("humedad = 40 %"))
        with self.assertRaises(ValueError):
            c.parse_claim(3)

    def test_agrupacion_sin_fusion_ni_cierre(self):
        entries = [
            dict(sequence=11, actor="Atlas (simulado)", text="humedad = 40 % · parcela norte · 2031-04"),
            dict(sequence=12, actor="Nara (simulada)", text="humedad = 55 % · parcela norte · 2031-04"),
            dict(sequence=13, actor="Atlas (simulado)", text="humedad = 40 % · parcela sur · 2031-04"),
            dict(sequence=14, actor="Nara (simulada)", text="Observación libre sin formato."),
            dict(sequence=15, actor="Atlas (simulado)", text="humedad = 1.500 % · parcela norte · 2031-04"),
        ]
        result = c.group_claims(entries)
        self.assertEqual(len(result["groups"]), 2)
        first, second = result["groups"]
        self.assertEqual(first["status"], "contradictoria")
        self.assertEqual([m["sequence"] for m in first["members"]], [11, 12])
        self.assertEqual([v["canonical"] for v in first["values"]], ["40", "55"])
        self.assertEqual(first["values"][0]["sequences"], [11])
        self.assertEqual(first["members"][0]["actor"], "Atlas (simulado)")
        self.assertEqual(first["members"][0]["text"], entries[0]["text"])
        self.assertEqual(second["status"], "unica")
        self.assertEqual(first["related"], [dict(group=1, differences=["alcance"])])
        self.assertEqual(second["related"], [dict(group=0, differences=["alcance"])])
        self.assertEqual(len(result["invalid"]), 1)
        self.assertEqual(result["invalid"][0]["sequence"], 15)
        self.assertIn("error", result["invalid"][0])

    def test_agrupacion_equivalente_con_unidades_distintas(self):
        result = c.group_claims([
            dict(sequence=21, text="duracion = 2 h · ensayo A · 2031-06"),
            dict(sequence=22, text="duracion = 120 min · ensayo A · 2031-06"),
        ])
        group = result["groups"][0]
        self.assertEqual(group["status"], "equivalente")
        self.assertEqual(len(group["values"]), 1)
        self.assertEqual(group["values"][0]["sequences"], [21, 22])

    def test_entradas_invalidas(self):
        for bad in ([dict(sequence="x", text="a = 1 min · b · 2031-01")],
                    [dict(sequence=1, text=3)], ["no es un registro"]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                c.group_claims(bad)


_MARCA_HIJO = "F15-INTEGRACION-EJECUTADA"
_GUION_HIJO = '''
import unittest
from pathlib import Path

from pruebas.test_portal_investigacion import Casos, _configurar

_configurar(Path(@DIRECTORIO@))

from pruebas.test_contraste_15 import original, hija, hija_seca
from servidor.investigacion import estructura, rondas


class Portal(Casos, unittest.TestCase):
    pass


c = Portal()
c.setUpClass()
c.setUp()
project = c.create()
args = (project.pk, project.root_id)

from pruebas.test_contraste_15 import BASE, contexto_publicado, interpretado

uno = interpretado("proponer", original(), BASE)
dos = interpretado("proponer", original(
    activities=[dict(objective_index=1, text="Agrupar coberturas por parcela húmeda.",
                     criterion="Tabla por parcela seca."),
                dict(objective_index=0, text="Agrupar coberturas por parcela seca.",
                     criterion="Tabla por parcela húmeda.")],
    branches=[dict(text="¿Influye la humedad simulada en la cobertura?",
                   contribution="Aporte alternativo sobre la humedad."),
              original()["branches"][1]],
), BASE)
for entrada in (uno, dos):
    for actividad in entrada["activities"]:
        c.assertTrue(entrada["specific_objectives"][actividad["objective_index"]], actividad)
        c.assertTrue(actividad["criterion"].strip(), actividad)
fila1 = rondas.propose(*args, actor_id="Atlas (simulado)", proposal=uno)
fila2 = rondas.propose(*args, actor_id="Nara (simulada)", proposal=dos)
c.assertNotEqual(fila1.sequence, fila2.sequence)

# Ceguera: antes de la apertura solo se comparte el avance agregado.
previo = rondas.public_round(*args, with_milestones=True)
c.assertEqual(previo["phase"], "Propuestas independientes", previo)
c.assertEqual(previo["count"], 2, previo)
c.assertEqual(previo["proposals"], [], previo)

apertura = rondas.reveal(*args, actor_id="sistema", reason="Apertura conjunta ficticia de la ronda 15.")
c.assertEqual(apertura.data["sequences"], [fila1.sequence, fila2.sequence], apertura.data)

# La crítica se valida con el contexto de lo ya publicado, con secuencias reales.
objetado = interpretado("criticar", dict(target=fila1.sequence, action="refutar",
                                         reason="Discrepa del supuesto de completitud de los registros.",
                                         evidence="Registro simulado incompleto T2."),
                        contexto_publicado(rondas.public_round(*args, with_milestones=True),
                                           own_sequence=fila2.sequence))
comentario = rondas.discuss(*args, actor_id="Nara (simulada)", target=objetado["target"],
                            action=objetado["action"], scope="metodo",
                            comment=objetado["reason"], evidence=objetado["evidence"])

debate = rondas.public_round(*args, with_milestones=True)
c.assertEqual(debate["phase"], "Debate abierto", debate)
comp = rondas.compare_proposals(debate)
rama = next(r for r in comp["rows"] if r["label"] == "Subpreguntas")
c.assertEqual(rama["status"], "partial", rama)
c.assertEqual(len(rama["equivalent"]), 1, rama)
c.assertEqual(rama["equivalent"][0]["left"][0], rama["equivalent"][0]["right"][0])
c.assertNotEqual(rama["equivalent"][0]["left"][1], rama["equivalent"][0]["right"][1])
filas = {r["label"]: r for r in comp["rows"]}
c.assertEqual(filas["Actividades por objetivo"]["status"], "different")
c.assertEqual(filas["Criterios de las actividades"]["status"], "different")
c.assertIs(comp["has_objection"], True)
contra = [i for card in comp["evidence"] for i in card["against"]]
c.assertEqual([i["sequence"] for i in contra], [comentario.sequence], contra)

# Reconsideración con una condición falsa: el disenso se persiste y no cierra la ronda.
disenso = ["Sigue en desacuerdo la completitud de los registros ficticios."]
motivos = dict(bounded="El alcance no queda acotado en la turbera simulada.",
               independent_check="El conteo de cuadrículas se repite sin otra rama.",
               little_gain="Dividir no añadiría una verificación independiente.")
evaluacion = interpretado("decidir", dict(selected=fila1.sequence, scope="Turbera simulada.",
                                          reason="El original 1 separa humedad y exposición.",
                                          dissent=disenso, closure_criteria=["Hijas con criterios propios."],
                                          assessment=dict(bounded=False, independent_check=True, little_gain=True),
                                          assessment_reasons=motivos),
                          contexto_publicado(rondas.public_round(*args, with_milestones=True)))
c.assertEqual(evaluacion["dissent"], disenso, evaluacion)
reconsider = estructura.decide(*args, actor_id="sistema", **evaluacion)
c.assertEqual(reconsider.data["decision"], "reconsider", reconsider.data)
c.assertEqual(reconsider.data["dissent"], disenso, reconsider.data)
c.assertEqual(reconsider.data["selected"], fila1.sequence, reconsider.data)
hist = list(rondas.timeline(project.pk, event_id=project.root_id))
decisiones = [r for r in hist if r.kind == "tree.decision"]
c.assertTrue(decisiones, hist)
c.assertEqual(decisiones[-1].data["decision"], "reconsider")
c.assertEqual(decisiones[-1].data["dissent"], disenso)
c.assertTrue(any(r.kind == "round.comment" and r.data.get("action") == "refutar"
                 and r.data.get("target") == fila1.sequence for r in hist), hist)
c.assertEqual(rondas.public_round(*args, with_milestones=True)["phase"], "Debate abierto")

# División posterior: proposed_children materializa las ramas del original elegido.
borrador = [{k: v for k, v in hija().items() if k not in ("text", "contribution")} | {"branch_index": 0},
            {k: v for k, v in hija_seca().items() if k not in ("text", "contribution")} | {"branch_index": 1}]
validada = interpretado("decidir", dict(selected=fila1.sequence, scope="Turbera simulada.",
                                        reason="Dividir tras reconsiderar la atomicidad.",
                                        dissent=disenso, closure_criteria=["Hijas con criterios propios."],
                                        children=borrador),
                          contexto_publicado(rondas.public_round(*args, with_milestones=True)))
c.assertEqual(validada["dissent"], disenso, validada)
c.assertEqual([ch["branch_index"] for ch in validada["children"]], [0, 1], validada)
specs = [{k: ch[k] for k in ("scope", "general_objective", "specific_objectives", "assumptions",
                             "closure_criteria", "branch_index")} for ch in validada["children"]]
children = estructura.proposed_children(*args, validada["selected"], specs)
c.assertEqual(len(children), 2, children)
c.assertTrue(all("question_id" in ch for ch in children), children)
division = estructura.decide(*args, actor_id="sistema", selected=validada["selected"],
                             scope=validada["scope"], reason=validada["reason"],
                             dissent=validada["dissent"], closure_criteria=validada["closure_criteria"],
                             children=children)
c.assertEqual(division.data["decision"], "split", division.data)
c.assertEqual(division.data["selected"], fila1.sequence, division.data)
c.assertEqual(division.data["dissent"], disenso, division.data)
elegido = next(p["proposal"] for p in debate["proposals"] if p["sequence"] == division.data["selected"])
for ch, spec in zip(division.data["children"], specs, strict=True):
    rama_orig = elegido["branches"][spec["branch_index"]]
    c.assertEqual(ch["text"], rama_orig["text"], ch)
    c.assertEqual(ch["contribution"], rama_orig["contribution"], ch)

# Releer el tree.decision final persistido y contrastar allí las aportaciones,
# la correspondencia de índices de rama y el disenso, como en la reconsideración.
final = [r for r in rondas.timeline(project.pk, event_id=project.root_id)
         if r.kind == "tree.decision"][-1]
c.assertEqual(final.data["decision"], "split", final.data)
c.assertEqual(final.data["selected"], fila1.sequence, final.data)
c.assertEqual(final.data["dissent"], disenso, final.data)
elegido_final = next(p["proposal"] for p in debate["proposals"] if p["sequence"] == final.data["selected"])
for ch, spec in zip(final.data["children"], specs, strict=True):
    rama_orig = elegido_final["branches"][spec["branch_index"]]
    c.assertEqual(ch["text"], rama_orig["text"], ch)
    c.assertEqual(ch["contribution"], rama_orig["contribution"], ch)
c.assertEqual(rondas.public_round(*args, with_milestones=True)["phase"], "Decisión de estructura")

print("F15-INTEGRACION-EJECUTADA")
'''


_MARCA_SEGUNDO = "F15-SEGUNDO-ORIGINAL-EJECUTADO"
_GUION_HIJO_SEGUNDO = '''
import unittest
from pathlib import Path

from pruebas.test_portal_investigacion import Casos, _configurar

_configurar(Path(@DIRECTORIO@))

from pruebas.test_contraste_15 import original, hija, hija_seca
from servidor.investigacion import estructura, rondas


class Portal(Casos, unittest.TestCase):
    pass


c = Portal()
c.setUpClass()
c.setUp()
project = c.create()
args = (project.pk, project.root_id)

from pruebas.test_contraste_15 import BASE, contexto_publicado, interpretado

uno = interpretado("proponer", original(), BASE)
dos = interpretado("proponer", original(
    general_objective="Caracterizar la cobertura de Theta por exposición simulada.",
    activities=[dict(objective_index=1, text="Agrupar coberturas por parcela expuesta.",
                     criterion="Tabla por parcela expuesta."),
                dict(objective_index=0, text="Agrupar coberturas por parcela resguardada.",
                     criterion="Tabla por parcela resguardada.")],
    branches=[dict(text="¿Influye la insolación simulada en la cobertura?",
                   contribution="Aísla la insolación."),
              dict(text="¿Influye el viento simulado en la cobertura?",
                   contribution="Aísla el viento.")],
), BASE)
for entrada in (uno, dos):
    for actividad in entrada["activities"]:
        c.assertTrue(entrada["specific_objectives"][actividad["objective_index"]], actividad)
        c.assertTrue(actividad["criterion"].strip(), actividad)
fila1 = rondas.propose(*args, actor_id="Atlas (simulado)", proposal=uno)
fila2 = rondas.propose(*args, actor_id="Nara (simulada)", proposal=dos)
rondas.reveal(*args, actor_id="sistema", reason="Apertura conjunta ficticia del segundo original.")
apunte = interpretado("criticar", dict(target=fila2.sequence, action="ampliar",
                                       reason="Añadiría el registro de viento simulado antes de dividir.",
                                       evidence="Registro simulado de humedad T2."),
                      contexto_publicado(rondas.public_round(*args, with_milestones=True),
                                         own_sequence=fila1.sequence))
rondas.discuss(*args, actor_id="Atlas (simulado)", target=apunte["target"], action=apunte["action"],
               comment=apunte["reason"], evidence=apunte["evidence"])

# El selector invierte el orden de la comparación: manda la petición, no el alta.
comp = rondas.compare_proposals(rondas.public_round(*args, with_milestones=True),
                                requested=(str(fila2.sequence), str(fila1.sequence)))
c.assertFalse(comp["invalid"])
c.assertEqual([p["sequence"] for p in comp["pair"]], [fila2.sequence, fila1.sequence])
filas = {r["label"]: r for r in comp["rows"]}
actividades = filas["Actividades por objetivo"]
c.assertEqual(actividades["status"], "different")
c.assertEqual(actividades["sides"][0][1]["values"],
              [(a["text"], dos["specific_objectives"][a["objective_index"]]) for a in dos["activities"]])
c.assertEqual(filas["Subpreguntas"]["status"], "different")

motivos = dict(bounded="El alcance no queda acotado en la turbera simulada.",
               independent_check="El conteo de cuadrículas se repite sin otra rama.",
               little_gain="Dividir no añadiría una verificación independiente.")
evaluacion = interpretado("decidir", dict(selected=fila2.sequence, scope="Turbera simulada.",
                                          reason="El original 2 separa insolación y viento.",
                                          dissent=[], closure_criteria=["Hijas con criterios propios."],
                                          assessment=dict(bounded=False, independent_check=True, little_gain=True),
                                          assessment_reasons=motivos),
                          contexto_publicado(rondas.public_round(*args, with_milestones=True)))
c.assertEqual(evaluacion["assessment"]["bounded"], False, evaluacion)
reconsider = estructura.decide(*args, actor_id="sistema", **evaluacion)
c.assertEqual(reconsider.data["decision"], "reconsider", reconsider.data)
c.assertEqual(reconsider.data["selected"], fila2.sequence, reconsider.data)
c.assertEqual(rondas.public_round(*args, with_milestones=True)["phase"], "Debate abierto")

# Índices invertidos sobre el segundo original: la primera hija toma la rama 1.
borrador = [{k: v for k, v in hija_seca().items() if k not in ("text", "contribution")} | {"branch_index": 1},
            {k: v for k, v in hija().items() if k not in ("text", "contribution")} | {"branch_index": 0}]
validada = interpretado("decidir", dict(selected=fila2.sequence, scope="Turbera simulada.",
                                        reason="Dividir el segundo original tras reconsiderar.",
                                        dissent=[], closure_criteria=["Hijas con criterios propios."],
                                        children=borrador),
                          contexto_publicado(rondas.public_round(*args, with_milestones=True)))
c.assertEqual([ch["branch_index"] for ch in validada["children"]], [1, 0], validada)
specs = [{k: ch[k] for k in ("scope", "general_objective", "specific_objectives", "assumptions",
                             "closure_criteria", "branch_index")} for ch in validada["children"]]
children = estructura.proposed_children(*args, validada["selected"], specs)
c.assertEqual(len(children), 2, children)
c.assertTrue(all("question_id" in ch for ch in children), children)
division = estructura.decide(*args, actor_id="sistema", selected=validada["selected"],
                             scope=validada["scope"], reason=validada["reason"],
                             dissent=validada["dissent"], closure_criteria=validada["closure_criteria"],
                             children=children)
c.assertEqual(division.data["decision"], "split", division.data)
c.assertEqual(division.data["selected"], fila2.sequence, division.data)
elegido = next(p["proposal"] for p in rondas.public_round(*args, with_milestones=True)["proposals"]
               if p["sequence"] == division.data["selected"])
for ch, spec in zip(division.data["children"], specs, strict=True):
    rama_orig = elegido["branches"][spec["branch_index"]]
    c.assertEqual(ch["text"], rama_orig["text"], ch)
    c.assertEqual(ch["contribution"], rama_orig["contribution"], ch)
    c.assertNotIn(ch["contribution"], [b["contribution"] for b in uno["branches"]])
    c.assertNotIn(ch["text"], [b["text"] for b in uno["branches"]])
c.assertNotEqual(division.data["children"][0]["contribution"], division.data["children"][1]["contribution"])

# Releer el tree.decision final persistido y contrastar allí las aportaciones,
# la correspondencia de índices invertidos y el disenso.
final = [r for r in rondas.timeline(project.pk, event_id=project.root_id)
         if r.kind == "tree.decision"][-1]
c.assertEqual(final.data["decision"], "split", final.data)
c.assertEqual(final.data["selected"], fila2.sequence, final.data)
c.assertEqual(final.data["dissent"], [], final.data)
elegido_final = next(p["proposal"] for p in rondas.public_round(*args, with_milestones=True)["proposals"]
                     if p["sequence"] == final.data["selected"])
for ch, spec in zip(final.data["children"], specs, strict=True):
    rama_orig = elegido_final["branches"][spec["branch_index"]]
    c.assertEqual(ch["text"], rama_orig["text"], ch)
    c.assertEqual(ch["contribution"], rama_orig["contribution"], ch)
    c.assertNotIn(ch["contribution"], [b["contribution"] for b in uno["branches"]])
c.assertNotEqual(final.data["children"][0]["contribution"], final.data["children"][1]["contribution"])
c.assertEqual(rondas.public_round(*args, with_milestones=True)["phase"], "Decisión de estructura")

print("F15-SEGUNDO-ORIGINAL-EJECUTADO")
'''


class IntegracionPersistidaF15(unittest.TestCase):
    """Recorridos persistidos en hijos con Django real, sin omisiones ni simulación.

    Cada hijo configura el portal en un directorio temporal privado, deposita
    dos originales a ciegas, abre el debate, critica el original del otro,
    reconsidera con una condición falsa y divide después con proposed_children.
    Los originales, la crítica y las decisiones se validan antes en
    deliberacion.interpretar y el contexto de las fases se reconstruye con
    public_round, de modo que el recorrido persistido y la interpretación se
    comprueban en ambas direcciones sin precargar la decisión esperada.
    El primero elige el original 1 con índices en orden natural; el segundo
    elige el original 2 con los índices invertidos y aportaciones distintas.
    Las comprobaciones del guion son aserciones de unittest, no assert, para
    que el fallo llegue al padre incluso con Python optimizado. El padre
    verifica el retorno del proceso y la marca de ejecución; no fija variable
    de entorno alguna ni admite skips, y no simula el libro, los permisos ni
    el árbol. Requiere F07 (motor, estructura y el portal de pruebas).
    """

    def _ejecutar(self, plantilla, marca):
        with tempfile.TemporaryDirectory(prefix="horda-f15-") as directorio:
            guion = plantilla.replace("@DIRECTORIO@", repr(directorio))
            proceso = subprocess.run([sys.executable, "-B", "-c", guion],
                                     capture_output=True, text=True, timeout=300,
                                     cwd=str(Path(__file__).resolve().parents[1]))
        self.assertEqual(proceso.returncode, 0, proceso.stderr or proceso.stdout)
        self.assertIn(marca, proceso.stdout)

    def test_recorrido_persistido_reconsider_y_division(self):
        self._ejecutar(_GUION_HIJO, _MARCA_HIJO)

    def test_recorrido_persistido_segundo_original_e_indices_invertidos(self):
        self._ejecutar(_GUION_HIJO_SEGUNDO, _MARCA_SEGUNDO)


class CriticaCruzada(unittest.TestCase):
    def test_critica_al_otro_original(self):
        ctx = abierto(own_sequence=1)
        self.assertEqual(d.interpretar("criticar", respuesta(critica()), contexto=ctx), critica())
        for action in ("ampliar", "refutar"):
            item = critica(action=action, reason="Alternativa sobre la exposición simulada.")
            self.assertEqual(d.interpretar("criticar", respuesta(item), contexto=ctx)["action"], action)

    def test_autocritica_y_destino_invalido(self):
        ctx = abierto(own_sequence=1)
        with self.assertRaisesRegex(ValueError, "autocrítica"):
            d.interpretar("criticar", respuesta(critica(target=1)), contexto=ctx)
        for bad in (critica(target=9), critica(target=True), critica(target=2.0),
                    critica(evidence="Según [F3]."), dict(critica(), actor="Nara")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                d.interpretar("criticar", respuesta(bad), contexto=ctx)

    def test_apertura_conjunta_y_secuencia_propia(self):
        ctx = abierto(own_sequence=1)
        messages = d.criticar(ctx)
        self.assertEqual(json.loads(messages[1]["content"]), ctx)
        uno = abierto(own_sequence=1)
        uno["proposals"] = uno["proposals"][:1]
        for bad in (uno, abierto(own_sequence=3), abierto(own_sequence=True), abierto()):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                d.criticar(bad)


class DesacuerdoAbierto(unittest.TestCase):
    def test_refutar_exige_disenso_explicito(self):
        ctx = contexto_decidir([critica(action="refutar")])
        with self.assertRaises(ValueError):
            d.interpretar("decidir", respuesta(decision()), contexto=ctx)
        con = decision(dissent=["Se mantiene la objeción sobre la completitud."])
        result = d.interpretar("decidir", respuesta(con), contexto=ctx)
        self.assertEqual(result["dissent"], con["dissent"])
        self.assertEqual(result["selected"], 1)

    def test_disenso_se_conserva_en_la_respuesta(self):
        """Solo acredita el contenido devuelto; el cierre de la ronda se comprueba aparte."""
        ctx = contexto_decidir([critica(action="refutar")])
        con = decision(dissent=["Sigue en desacuerdo la completitud de los registros."])
        primero = d.interpretar("decidir", respuesta(con), contexto=copy.deepcopy(ctx))
        segundo = d.interpretar("decidir", respuesta(con), contexto=copy.deepcopy(ctx))
        self.assertEqual(primero["dissent"], con["dissent"])
        self.assertEqual(segundo["dissent"], con["dissent"])
        self.assertEqual(primero["selected"], segundo["selected"])
        self.assertNotIn("closed", primero)
        with self.assertRaises(ValueError):
            d.interpretar("decidir", respuesta(decision()), contexto=copy.deepcopy(ctx))

    def test_hija_con_rama_elegible_y_aporte_propio(self):
        rama = {k: v for k, v in hija().items() if k not in ("text", "contribution")} | {"branch_index": 0}
        ok = decision(children=[rama, hija_seca()])
        self.assertEqual(d.interpretar("decidir", respuesta(ok), contexto=contexto_decidir())
                         ["children"][0]["branch_index"], 0)

    def test_aporte_ausente_vacio_o_solo_citas_con_la_pregunta_conservada(self):
        # text se conserva en todos los casos: el rechazo solo puede deberse al
        # aporte, nunca a la falta de pregunta.
        sin_aporte = {k: v for k, v in hija().items() if k != "contribution"}
        for mala in (sin_aporte, hija(contribution=""), hija(contribution=" "),
                     hija(contribution="[F1]"), hija(contribution="[F2]")):
            with self.subTest(mala=mala), self.assertRaises(ValueError):
                d.interpretar("decidir", respuesta(decision(children=[mala, hija_seca()])),
                              contexto=contexto_decidir())
        self.assertEqual(d.interpretar("decidir", respuesta(decision()), contexto=contexto_decidir())
                         ["children"][0]["contribution"], hija()["contribution"])

    def test_hijas_no_circulares(self):
        otra = hija_seca(general_objective="Otra meta.", text="¿Otra pregunta?")
        for children in ([hija(), hija()], [hija(text=BASE["question"]), otra]):
            with self.subTest(children=children), self.assertRaises(ValueError):
                d.interpretar("decidir", respuesta(decision(children=children)), contexto=contexto_decidir())

    def test_indice_de_rama_repetido_o_ajeno_al_original_elegido(self):
        rama = {k: v for k, v in hija().items() if k not in ("text", "contribution")}
        otra = {k: v for k, v in hija_seca().items() if k not in ("text", "contribution")}
        repetido = decision(children=[dict(rama, branch_index=0), dict(otra, branch_index=0)])
        with self.assertRaises(ValueError):
            d.interpretar("decidir", respuesta(repetido), contexto=contexto_decidir())
        for index in (2, -1, True, "0"):
            mala = decision(children=[dict(rama, branch_index=index), hija_seca()])
            with self.subTest(index=index), self.assertRaises(ValueError):
                d.interpretar("decidir", respuesta(mala), contexto=contexto_decidir())
        # El índice 1 existe en el original 1, pero no en el original 2 elegido.
        ctx = contexto_decidir()
        ctx["proposals"][1]["proposal"] = original(branches=[original()["branches"][1]])
        ajeno = decision(selected=2, children=[dict(rama, branch_index=1), hija_seca()])
        with self.assertRaises(ValueError):
            d.interpretar("decidir", respuesta(ajeno), contexto=ctx)

    def test_interpretar_no_modifica_el_contexto(self):
        ctx = contexto_decidir()
        before = copy.deepcopy(ctx)
        d.interpretar("decidir", respuesta(decision()), contexto=ctx)
        self.assertEqual(ctx, before)


class ContinuidadInterpretar(unittest.TestCase):
    """Lo que devuelve interpretar alimenta el recorrido, con secuencias opacas.

    Sin Django ni F07: la división se valida con la rama local de deliberacion.
    Los índices de actividad y de rama se conservan al pasar de una fase a otra,
    las aportaciones siguen distinguidas y el disenso no cierra la ronda.
    """

    def test_de_la_apertura_a_la_division_sin_precargar_la_decision(self):
        uno = interpretado("proponer", original(), BASE)
        dos = interpretado("proponer", original(
            general_objective="Caracterizar la cobertura de Theta por exposición simulada.",
            branches=[dict(text="¿Influye la insolación simulada en la cobertura?",
                           contribution="Aísla la insolación."),
                      dict(text="¿Influye el viento simulado en la cobertura?",
                           contribution="Aísla el viento.")]), BASE)
        self.assertEqual(validate_original(uno), uno)
        self.assertEqual(validate_original(dos), dos)
        publicadas = [dict(sequence=18, proposal=uno), dict(sequence=47, proposal=dos)]
        ctx = dict(copy.deepcopy(BASE), proposals=publicadas, own_sequence=47)
        objecion = interpretado("criticar", dict(target=18, action="refutar",
                                                 reason="Discrepa del supuesto de completitud.",
                                                 evidence="Registro simulado incompleto T2."), ctx)
        deciso = dict(copy.deepcopy(BASE), proposals=publicadas, comments=[objecion])
        disenso = ["Sigue en desacuerdo la completitud de los registros ficticios."]
        borrador = [{k: v for k, v in hija_seca().items() if k not in ("text", "contribution")} | {"branch_index": 1},
                    {k: v for k, v in hija().items() if k not in ("text", "contribution")} | {"branch_index": 0}]
        validada = interpretado("decidir", dict(selected=47, scope="Turbera simulada.",
                                                reason="El original 2 separa insolación y viento.",
                                                dissent=disenso,
                                                closure_criteria=["Hijas con criterios propios."],
                                                children=borrador), deciso)
        self.assertEqual(validada["dissent"], disenso)
        self.assertNotIn("decision", validada)
        self.assertNotIn("closed", validada)
        elegido = next(p["proposal"] for p in publicadas if p["sequence"] == validada["selected"])
        indices = [ch["branch_index"] for ch in validada["children"]]
        self.assertEqual(indices, [1, 0])
        aportes = [elegido["branches"][i]["contribution"] for i in indices]
        self.assertEqual(len(set(aportes)), 2)
        for child, spec in zip(validada["children"], borrador, strict=True):
            self.assertEqual(child["branch_index"], spec["branch_index"])
            self.assertEqual(child["closure_criteria"], spec["closure_criteria"])
        for actividad in elegido["activities"]:
            self.assertTrue(elegido["specific_objectives"][actividad["objective_index"]])
            self.assertTrue(actividad["criterion"].strip())


class Atomicidad(unittest.TestCase):
    def test_condiciones_canonicas(self):
        checks = dict(bounded=True, independent_check=True, little_gain=False)
        reasons = dict(bounded="Delimitado.", independent_check="Verificable.", little_gain="Poca ganancia.")
        got_checks, got_reasons = c.validate_atomicity(checks, reasons)
        self.assertEqual(got_checks, checks)
        self.assertEqual(got_reasons, reasons)
        self.assertEqual(c.validate_atomicity(checks, None), (checks, None))

    def test_rechazos_de_atomicidad(self):
        base = dict(bounded=True, independent_check=True, little_gain=False)
        for bad in (dict(base, bounded=1), {k: v for k, v in base.items() if k != "bounded"},
                    dict(base, extra=True)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                c.validate_atomicity(bad, None)
        for reasons in (dict(bounded=" ", independent_check="Verificable.", little_gain="Poca ganancia."),
                        dict(bounded="Delimitado.")):
            with self.subTest(reasons=reasons), self.assertRaises(ValueError):
                c.validate_atomicity(base, reasons)

    def test_el_guion_usa_las_condiciones_canonicas(self):
        self.assertEqual(set(atomica()["assessment"]), c._ATOMIC)
        self.assertEqual(set(atomica()["assessment_reasons"]), c._ATOMIC)


class IntegracionMotorAtomicidad(unittest.TestCase):
    """Atomicidad decidida con el motor auténtico y el catálogo criterios reales.

    Sin motor, deliberacion rechaza toda evaluación de atomicidad y comprobar
    aquí la aceptación sería vacío. No hay omisiones: cualquier fallo se
    propaga. El observador registra el retorno literal str de la única
    invocación real de _decision_step. Una evaluación válida con una condición
    incumplida se conserva y produce reconsider: no se rechaza por su
    resultado, igual que en pruebas/test_deliberacion.py.
    """

    def test_evaluacion_completa_aceptada(self):
        self.assertTrue(hasattr(_motor(), "_decision_step"))
        data = atomica()
        result = d.interpretar("decidir", respuesta(data), contexto=contexto_decidir())
        self.assertEqual(result["assessment"], data["assessment"])
        self.assertEqual(result["assessment_reasons"], data["assessment_reasons"])
        self.assertEqual(result["selected"], 1)

    def test_condicion_incumplida_se_conserva_y_reconsidera(self):
        """F07: una condición falsa no invalida la evaluación; produce reconsider."""
        reasons = dict(atomica()["assessment_reasons"], bounded="El alcance no queda acotado en la turbera.")
        mala = atomica(assessment=dict(bounded=False, independent_check=True, little_gain=True),
                       assessment_reasons=reasons)
        result, paso = _paso_motor(mala, contexto_decidir())
        # deliberacion devuelve la evaluación original; el paso lo calcula el motor.
        self.assertEqual(result, mala)
        self.assertNotIn("decision", result)
        self.assertNotIn("children", result)
        self.assertIs(type(paso), str)
        self.assertEqual(paso, "reconsider")

    def test_transiciones_atomic_y_reconsider(self):
        """Las dos transiciones se comprueban con el motor auténtico, sin réplica local."""
        completa = atomica()
        result, paso = _paso_motor(completa, contexto_decidir())
        self.assertEqual(result, completa)
        self.assertNotIn("decision", result)
        self.assertIs(type(paso), str)
        self.assertEqual(paso, "atomic")
        for field in sorted(c._ATOMIC):
            assessment = dict(completa["assessment"], **{field: False})
            reasons = dict(completa["assessment_reasons"],
                           **{field: f"La condición {field} todavía no se cumple en la turbera."})
            parcial = atomica(assessment=assessment, assessment_reasons=reasons)
            with self.subTest(field=field):
                result, paso = _paso_motor(parcial, contexto_decidir())
                self.assertEqual(result, parcial)
                self.assertIs(type(paso), str)
                self.assertEqual(paso, "reconsider")

    def test_justificacion_invalida_rechazada(self):
        _motor()
        base = atomica()["assessment_reasons"]
        for reasons in (dict(base, bounded="[F1]"), dict(base, bounded=" "),
                        {k: v for k, v in base.items() if k != "bounded"}, dict(base, extra="x")):
            with self.subTest(reasons=reasons), self.assertRaises(ValueError):
                d.interpretar("decidir", respuesta(atomica(assessment_reasons=reasons)),
                              contexto=contexto_decidir())
        with self.assertRaises(ValueError):
            d.interpretar("decidir", respuesta(atomica(assessment=dict(bounded=1, independent_check=True,
                                                                     little_gain=True))),
                          contexto=contexto_decidir())


class AyudaEspecifica(unittest.TestCase):
    def test_ayuda_en_las_tres_fases(self):
        content = respuesta({"human_help": "Falta un registro ficticio de la parcela seca."})
        for phase, ctx in (("proponer", copy.deepcopy(BASE)), ("criticar", abierto(own_sequence=1)),
                           ("decidir", contexto_decidir())):
            with self.subTest(phase=phase):
                self.assertEqual(d.interpretar(phase, content, contexto=ctx),
                                 {"human_help": "Falta un registro ficticio de la parcela seca."})

    def test_ayuda_sin_mezcla_ni_vacia(self):
        for bad in (dict(original(), human_help="Ayuda"), {"human_help": ""}, {"human_help": 3}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                d.interpretar("proponer", respuesta(bad), contexto=copy.deepcopy(BASE))

    def test_peticion_concreta_aceptada(self):
        concreta = {"human_help": "Falta el registro ficticio de cobertura de la parcela seca."}
        self.assertEqual(d.interpretar("proponer", respuesta(concreta), contexto=copy.deepcopy(BASE)), concreta)

    def test_peticion_vaga_rechazada(self):
        """La ayuda vaga se rechaza en las tres fases por deliberacion.interpretar.

        F07A ya aplica _help_request en proponer, criticar y decidir, con el
        cotejo de [Fn] contra background y los campos exclusivos. No hay
        validador duplicado en criterios ni dependencia pendiente: estos
        negativos se comprueban sobre el recorrido público.
        """
        fases = (("proponer", copy.deepcopy(BASE)), ("criticar", abierto(own_sequence=1)),
                 ("decidir", contexto_decidir()))
        for vaga in ({"human_help": "Ayuda"}, {"human_help": "Necesito ayuda."}, {"human_help": "No sé."}):
            for phase, ctx in fases:
                with self.subTest(vaga=vaga, phase=phase), self.assertRaises(ValueError):
                    d.interpretar(phase, respuesta(vaga), contexto=copy.deepcopy(ctx))

    def test_peticiones_especificas_por_interpretar(self):
        """La especificidad se comprueba en el recorrido público, sin validador duplicado.

        Se conservan las peticiones históricas con marca citada y se añade una
        petición específica de una sola palabra, «¿Temperatura?», que la regla
        de dos palabras propias rechazaba indebidamente. Los negativos
        estructurales (solo marcas, vacío o no textual) también pasan por
        interpretar; los negativos vagos se conservan en
        test_peticion_vaga_rechazada.
        """
        fases = (("proponer", copy.deepcopy(BASE)), ("criticar", abierto(own_sequence=1)),
                 ("decidir", contexto_decidir()))
        for texto in ("Falta el registro ficticio de cobertura de la parcela seca.",
                      "Falta un registro ficticio de la parcela seca.",
                      "Falta un antecedente ficticio sobre la ladera.",
                      "¿Puede alguien aclarar la leyenda de [F2]?",
                      "Consultar [Ficticio].", "Revisar [F2] y [F1].", "¿Temperatura?"):
            for phase, ctx in fases:
                with self.subTest(texto=texto, phase=phase):
                    self.assertEqual(d.interpretar(phase, respuesta({"human_help": texto}),
                                                   contexto=copy.deepcopy(ctx)),
                                     {"human_help": texto})
        for texto in ("[F1] [F2]", " ", ""):
            for phase, ctx in fases:
                with self.subTest(texto=texto, phase=phase), self.assertRaises(ValueError):
                    d.interpretar(phase, respuesta({"human_help": texto}), contexto=copy.deepcopy(ctx))
        with self.assertRaises(ValueError):
            d.interpretar("proponer", respuesta({"human_help": 3}), contexto=copy.deepcopy(BASE))

    def test_ayuda_con_cita_valida_y_ajena(self):
        ayuda = {"human_help": "¿Puede aclarar la leyenda de [F2]?"}
        self.assertEqual(d.interpretar("proponer", respuesta(ayuda), contexto=copy.deepcopy(BASE)), ayuda)
        with self.assertRaises(ValueError):
            d.interpretar("proponer", respuesta({"human_help": "Revisar [F9]."}), contexto=copy.deepcopy(BASE))


class FormatosHistoricos(unittest.TestCase):
    def test_v1_conservado_pero_no_original_nuevo(self):
        v1 = {k: v for k, v in original().items() if k not in ("schema_version", "activities")}
        result = validate_proposal(v1)
        self.assertNotIn("schema_version", result)
        self.assertNotIn("activities", result)
        with self.assertRaises(ValueError):
            validate_original(v1)
        with self.assertRaises(ValueError):
            d.interpretar("proponer", respuesta(v1), contexto=copy.deepcopy(BASE))

    def test_apertura_con_v1_no_inventa_actividades(self):
        v1 = {k: v for k, v in original().items() if k not in ("schema_version", "activities")}
        ctx = abierto(own_sequence=2)
        ctx["proposals"][0]["proposal"] = v1
        self.assertEqual(json.loads(d.criticar(ctx)[1]["content"]), ctx)


class DivisionSimulada(unittest.TestCase):
    def setUp(self):
        self.node = dict(version=1, question_id="P-THETA", text=BASE["question"],
                         general_objective=BASE["general"], specific_objectives=BASE["specific"],
                         assumptions=[])
        drafts = c.trial_proposals(self.node, criteria="Criterio ficticio de la ronda.",
                                   background="Antecedente ficticio.")
        self.entries = [dict(actor=actor, sequence=i + 1, proposal=proposal)
                        for i, (actor, proposal) in enumerate(drafts)]

    def test_pareja_simulada_contrasta_alternativas(self):
        self.assertEqual([e["actor"] for e in self.entries], list(c.TRIAL_AGENTS))
        for entry in self.entries:
            validate_proposal(entry["proposal"])
        left, right = (e["proposal"]["branches"] for e in self.entries)
        self.assertEqual(left[0], right[0])
        self.assertNotEqual(left[1]["text"], right[1]["text"])

    def test_discusion_cruzada_y_division_con_aportes(self):
        method, resources = self.entries
        turns = c.trial_discussion(method, resources)
        self.assertEqual(len(turns), 3)
        self.assertEqual(turns[0]["target"], method["sequence"])
        self.assertEqual(turns[0]["actor_id"], resources["actor"])
        self.assertEqual(turns[2]["action"], "refutar")
        self.assertEqual(turns[2]["target"], resources["sequence"])
        for entry in self.entries:
            division = c.trial_division(entry, scope="Turbera simulada.")
            self.assertEqual(len(division["children"]), 2)
            for child, branch in zip(division["children"], entry["proposal"]["branches"], strict=True):
                self.assertEqual(child["text"], branch["text"])
                self.assertEqual(child["contribution"], branch["contribution"])
                self.assertEqual(child["general_objective"], branch["contribution"])
                self.assertTrue(child["specific_objectives"])
                self.assertTrue(child["closure_criteria"])

    def test_discusion_rechaza_alternativas_identicas(self):
        method, resources = self.entries
        repetido = copy.deepcopy(resources)
        repetido["proposal"]["branches"][1]["text"] = method["proposal"]["branches"][1]["text"]
        with self.assertRaises(ValueError):
            c.trial_discussion(method, repetido)


if __name__ == "__main__":
    unittest.main()

