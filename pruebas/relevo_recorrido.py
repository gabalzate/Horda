"""Participación voluntaria en una de las hojas publicadas por el recorrido del titular."""


def verificar(c, root, project):
    """Comprobar la recuperación en la misma investigación tras perder la respuesta."""
    from django.test import Client
    from kit.nucleo import instalar
    from pruebas.test_voluntario_investigacion import (
        _check_handoff_credit, _recover_volunteer, _start_volunteer, _yield_leaf,
    )
    from servidor.investigacion.grafo import snapshot

    grafo = snapshot(project.pk)
    avance = _yield_leaf(c, instalar.private(root / "cedente"), project.pk, "rest")
    instalacion = instalar.private(root / "voluntario")
    turno = _start_volunteer(c, instalacion, project.pk, "rest", progress=avance)
    hoja = turno["data"]["leaf"]
    c.assertEqual(hoja["project_id"], project.pk)
    c.assertIn(hoja["question_id"], grafo.children["P1"])
    nodo = grafo.nodes[hoja["question_id"]]
    c.assertEqual(nodo["decision"], "atomic")
    c.assertEqual(hoja["event_id"], nodo["event_id"])
    comprobante = _recover_volunteer(c, instalacion, turno, "rest")
    _check_handoff_credit(c, turno)
    enlace = comprobante["tracking_url"]
    c.assertTrue(enlace.startswith(f"/p/{project.pk}/seguimiento/"))
    c.assertEqual(Client().get(enlace).status_code, 200)
    return comprobante
