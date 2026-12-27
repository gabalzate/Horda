"""T008. Inventarios ficticios para el cálculo local de La Horda."""
from io import StringIO
import json
import unittest
from unittest.mock import patch

from despliegue.capacidad import evaluar, main


def ejemplo():
    lectura = dict(base_privada=True, archivo_privado=True, evento="E1", version_evento=1,
                   archivo="F1", version_archivo=2, bytes=47, sha256="a" * 64)
    return dict(
        origen="simulacion", fecha_utc="2024-02-29", basic_activo=True, adicional_centimos_eur=0,
        limite=dict(cpu_m=1500, ram_mib=3500, disco_mib=9000, pods=5, pvc=4),
        uso=dict(cpu_m=100, ram_mib=500, disco_mib=1000, pods=1, pvc=2),
        demanda=dict(web=dict(replicas=2, cpu_m=300, ram_mib=500),
                     tareas=dict(replicas=1, cpu_m=200, ram_mib=500),
                     postgresql=dict(replicas=1, cpu_m=600, ram_mib=1500),
                     disco_mib=8000, pvc=2),
        lecturas=dict(web=lectura, tareas=lectura.copy()),
    )


class CapacidadTests(unittest.TestCase):
    def informe(self, datos, estado):
        salida = evaluar(datos)
        self.assertEqual(salida["estado"], estado)
        self.assertIs(salida["autoriza_despliegue"], False)
        return salida

    def test_ajuste_exacto_y_un_solo_almacen(self):
        salida = self.informe(ejemplo(), "compatible_segun_declaracion")
        self.assertEqual(salida["origen"], "simulacion")
        for nombre, total in dict(cpu_m=1400, ram_mib=3000, disco_mib=8000, pods=4, pvc=2).items():
            self.assertEqual(salida["saldo"][nombre], dict(libre=total, demanda=total))

    def test_una_unidad_sobre_cada_limite(self):
        for campo in ejemplo()["uso"]:
            with self.subTest(campo=campo):
                datos = ejemplo()
                datos["uso"][campo] += 1
                self.assertEqual(self.informe(datos, "incompatible")["conflictos"], [campo])

    def test_datos_incompletos_y_conflicto_demostrable(self):
        self.informe({}, "desconocida")
        for campo in ejemplo():
            with self.subTest(campo=campo):
                datos = ejemplo()
                datos[campo] = None
                self.assertTrue(self.informe(datos, "desconocida")["faltan"])
        datos = ejemplo()
        del datos["demanda"]["web"]["cpu_m"]
        datos["uso"]["cpu_m"] = None
        datos["limite"]["cpu_m"] = 799
        salida = self.informe(datos, "incompatible")
        self.assertIn("demanda.web.cpu_m", salida["faltan"])
        self.assertEqual(salida["saldo"]["cpu_m"], dict(libre=None, demanda=None))
        self.assertIn("cpu_m", salida["conflictos"])

    def test_incremento_de_un_centimo_o_plan_inactivo(self):
        for campo, valor in (("adicional_centimos_eur", 1), ("basic_activo", False)):
            salida = self.informe(dict(ejemplo(), **{campo: valor}), "incompatible")
            self.assertEqual(salida["conflictos"], [campo])

    def test_minimos_de_roles_sin_replicas_confirmadas(self):
        datos = ejemplo()
        datos["demanda"]["web"]["replicas"] = None
        self.informe(datos, "desconocida")
        datos["limite"].update(pods=3, cpu_m=900)
        salida = self.informe(datos, "incompatible")
        self.assertCountEqual(salida["conflictos"], ["pods", "cpu_m"])
        self.assertIsNone(salida["saldo"]["pods"]["demanda"])
        self.assertIsNone(salida["saldo"]["cpu_m"]["demanda"])
        datos["demanda"]["web"]["ram_mib"] = 0
        self.assertIn("demanda.web.ram_mib", self.informe(datos, "incompatible")["conflictos"])
        sin_pg = ejemplo()
        sin_pg["demanda"]["postgresql"] = {}
        sin_pg["limite"]["pods"] -= 1
        self.informe(sin_pg, "desconocida")
        sin_pg["demanda"]["postgresql"]["ram_mib"] = 5
        self.assertIn("pods", self.informe(sin_pg, "incompatible")["conflictos"])

    def test_dos_roles_y_postgresql_ya_contabilizado(self):
        for rol in ("web", "tareas", "postgresql"):
            datos = ejemplo()
            datos["demanda"][rol] = dict(replicas=0, cpu_m=0, ram_mib=0)
            estado = "compatible_segun_declaracion" if rol == "postgresql" else "incompatible"
            self.informe(datos, estado)
        datos["demanda"]["postgresql"]["ram_mib"] = 1
        self.informe(datos, "incompatible")

    def test_comparacion_de_ambas_lecturas(self):
        for campo, valor in dict(base_privada=False, archivo_privado=False, evento="E2",
                                 version_evento=2, archivo="F2", version_archivo=1, bytes=46,
                                 sha256="b" * 64).items():
            with self.subTest(campo=campo):
                datos = ejemplo()
                datos["lecturas"]["web"][campo] = valor
                salida = self.informe(datos, "incompatible")
                self.assertEqual(salida["conflictos"], ["lecturas." + campo])
                datos["lecturas"]["web"][campo] = None
                self.informe(datos, "desconocida")
        datos = ejemplo()
        for lectura in datos["lecturas"].values():
            lectura["base_privada"] = False
        self.informe(datos, "incompatible")

    def test_tipos_unidades_y_fecha(self):
        for cambio in (dict(fecha_utc="2023-02-29"), dict(fecha_utc="9999-12-31"),
                       dict(fecha_utc="20240229"), dict(adicional_centimos_eur=False),
                       dict(adicional_centimos_eur=0.01), dict(uso=dict(cpu_m=-1)),
                       dict(uso=dict(cpu=2)), dict(basic_activo=1),
                       dict(lecturas=dict(tareas=dict(sha256="z" * 64))),
                       dict(lecturas=dict(web=dict(version_evento=0))),
                       dict(demanda=dict(web=dict(replicas=True)))):
            with self.subTest(cambio=cambio), self.assertRaises(ValueError):
                evaluar(dict(ejemplo(), **cambio))

    def test_entrada_json_no_reproduce_datos_privados(self):
        for texto in ('{"uso":{"pods":1,"pods":2}}', '[]', 'null', '{"clave":"dato-privado"}',
                      '{"lecturas":{"tareas":{"archivo":"/dato-privado"}}}', '{"uso":{"cpu_m":NaN}}'):
            with self.subTest(texto=texto), patch("sys.stdin", StringIO(texto)), \
                    patch("sys.stdout", new_callable=StringIO) as salida:
                self.assertEqual(main(), 2)
                self.assertEqual(json.loads(salida.getvalue()),
                                 dict(error="inventario_invalido", autoriza_despliegue=False))
        datos = dict(ejemplo(), origen="medicion")
        with patch("sys.stdin", StringIO(json.dumps(datos))), patch("sys.stdout", new_callable=StringIO) as salida:
            self.assertEqual(main(), 0)
            self.assertEqual(json.loads(salida.getvalue()), evaluar(datos))
