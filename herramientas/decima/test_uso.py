"""Comprobar recorridos operativos, vigencia de pruebas y límites de archivos."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from herramientas.decima import clientes, taller, uso


class PruebasDeUso(TestCase):
    def test_recorrido_por_version(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        meta = dict(done={"I01":dict(role="astra-1")},published={"pruebas/test.py":"a","kit/cliente.py":"b"})
        note = uso.path("activar")
        (root/note.parent).mkdir(parents=True)
        text = "USO activar LOCAL pruebas/test.py kit/cliente.py"
        uso.record(root,meta,"I01",text)
        self.assertNotIn("usage_steps",meta)
        (root/note).write_text("Prueba desde el portal y el cliente")
        uso.record(root,meta,"I01","USO activar LOCAL pruebas/test.py")
        self.assertNotIn("usage_steps",meta)
        uso.record(root,meta,"I01",text)
        self.assertIn("1/6",uso.report(root,meta)[0])
        meta["published"]["kit/cliente.py"]="c"
        self.assertIn("0/6",uso.report(root,meta)[0])
        self.assertIn("Revisar versión",uso.report(root,meta)[1])
        uso.record(root,meta,"I01",text.replace("LOCAL","BLOQUEADO"))
        self.assertIn("Bloqueado",uso.report(root,meta)[1])
        (root/note).write_text("Otra versión")
        self.assertIn("Revisar versión",uso.report(root,meta)[1])

    def test_limites_por_cola_contados_en_bytes(self):
        for role, limit in [('kimi',150000),('deepseek-datos',150000),
                            ('qwen4-max',150000),('max-integridad',115000)]:
            self.assertEqual(clientes.source_limit(role),limit)
            with patch.object(taller,"blob",side_effect=lambda root, key: b"x"*(limit-2) if key=="a" else "é".encode()):
                self.assertEqual(len(taller._sources(None,role,{"a.py":"a","b.py":"b"})),2)
                with self.assertRaises(taller.TooLarge):
                    taller._sources(None,role,{"a.py":"a","b.py":"b","c.py":"b"})
