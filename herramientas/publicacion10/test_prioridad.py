"""La Horda · Selección de lotes con datos locales ficticios."""
from copy import deepcopy
import unittest
from unittest.mock import patch

from herramientas.decima import bloques, clientes
from herramientas.publicacion10.prioridad import seleccionar


class PrioridadTests(unittest.TestCase):
    def setUp(self):
        self.meta = dict(done={}, queue={}, omitted={}, seen={}, decisions={})
        self.grupos = {}
        self.preparados = {}
        self.enterContext(patch.object(bloques, "JOBS", {}))

    def agregar(self, key, rol="opus", ruta=None, grupo=None, **kwargs):
        self.meta["done"][key] = dict(role=rol, time=len(self.meta["done"]),
                                      changed={ruta: "base"} if ruta else {}, **kwargs)
        self.grupos.setdefault(grupo or key, []).append(key)
        if grupo:
            self.preparados[key] = grupo

    def lote(self, *, cierre=False):
        return seleccionar(self.meta, self.grupos, self.meta["done"], self.preparados, cierre=cierre)

    def test_capacidad_y_enteros(self):
        for i in range(12):
            self.agregar(f"O{i}", ruta=f"{i}.py", grupo=f"U{i // 3}")
            self.agregar(f"Q{i}", "qwen4")
        self.assertEqual(self.lote(), ["U0", "Q0", "Q1"])
        self.assertEqual(self.lote(cierre=True), ["U0", "U1", "U2"] + [f"Q{i}" for i in range(6)])

    def test_cada_taller_cuenta_una_vez(self):
        bloques.JOBS.update({
            "opus": [("O04", "", ("o.py",)), ("O05", "", ("x.py",))],
            "claude-kit": [("K02", "", ("k.py",))],
            "claude-autonomia": [("R02", "", ("r.py",))],
        })
        self.agregar("O01", ruta="x.py", grupo="U1")
        self.agregar("O02", ruta="o.py", grupo="U2")
        self.agregar("R01", "claude-autonomia", "r.py", grupo="U2")
        self.agregar("K01", "claude-kit", "k.py", grupo="U3")
        antes = deepcopy((self.meta, self.grupos, self.preparados))
        self.assertEqual(self.lote(), ["U2", "U3"])
        self.assertEqual(antes, (self.meta, self.grupos, self.preparados))

    def test_reservas_compartidas_y_tareas_omitidas(self):
        bloques.JOBS["opus"] = [("O04", "", ("a.py", "b.py")), ("O05", "", ("c.py",))]
        self.agregar("X", ruta="x.py", grupo="U")
        self.agregar("Y", ruta="y.py", grupo="U")
        self.agregar("Z", ruta="z.py", grupo="U")
        self.agregar("A", ruta="a.py")
        self.agregar("B", ruta="b.py")
        self.assertEqual(self.lote(), ["U"])  # O05 está disponible.
        self.meta["omitted"]["O05"] = "Fuera de alcance"
        self.assertEqual(self.lote(), ["A", "B"])
        self.meta["seen"].update(A=1, B=1)
        self.assertEqual(self.lote(), ["U"])

    def test_dos_lectores_con_cupo_y_sin_contar_heredadas(self):
        self.agregar("Q0", "qwen4", heredada=True)
        for rol in clientes.READERS:
            for i in range(4):
                self.agregar(f"{rol}-{i}", rol)
        self.assertEqual(self.lote(), ["qwen4-0", "deepseek-0"])

    def test_espera_por_numero_de_entregas(self):
        bloques.JOBS["opus"] = [("O99", "", ("libre.py",))]
        self.agregar("K", "claude-kit", "k.py", grupo="U1")
        for i in range(12):
            self.agregar(f"O{i}")
        self.assertEqual(self.lote()[0], "O0")
        self.meta["queue"]["opus"] = {"job": "O99"}
        self.assertEqual(self.lote()[0], "U1")

    def test_antiguedad_rota_si_hay_pendientes(self):
        self.agregar("N9-O01", heredada=True)
        self.agregar("N9-O02", heredada=True)
        self.agregar("O03", ruta="x.py", grupo="U")
        self.meta["seen"].update({"N9-O01": 2, "N9-O02": 2})
        for i in range(3):
            self.meta["done"][f"I{i}"] = dict(role=clientes.LEAD, batch_ids=["N9-O01"])
        self.assertEqual(self.lote()[0], "N9-O02")
