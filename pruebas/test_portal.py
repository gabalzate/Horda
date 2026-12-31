"""Aislar la web de ensayo del resto de motores, configuraciones y cuentas."""
from importlib.util import find_spec
import os
from pathlib import Path
from shutil import which
import subprocess
import sys
import unittest

from pruebas.temporal8 import portal_temporal


@unittest.skipUnless(find_spec("django"), "Falta Django")
class PortalTests(unittest.TestCase):
    def run_case(self, module, *args, timeout=40):
        with portal_temporal() as root:
            output = subprocess.run(
                [sys.executable, "-B", "-W", "error", "-m", module, root, *args],
                cwd=Path(__file__).resolve().parents[1], env={"PATH": os.defpath, "TMPDIR": root},
                capture_output=True, text=True, timeout=timeout,
            )
        self.assertEqual(output.returncode, 0, output.stderr)
        return output.stdout.strip()

    def test_activate(self):
        output = self.run_case("pruebas.portal_case")
        self.assertIn("2 proyectos · 2 raíces · 2 configuraciones", output)
        self.assertIn("3 nombres inválidos · doble envío · dos pestañas · un estudio nuevo", output)
        self.assertIn("dos arranques simultáneos · una ronda de ensayo · dos propuestas reservadas", output)

    def test_trial_start(self):
        output = self.run_case("pruebas.demo_case", "--arranque")
        self.assertIn("2 proyectos homónimos · 2 rondas · 4 originales · 1 apertura explícita · 0 tareas", output)
        self.assertIn("2 hojas disponibles · 2 convocatorias · 1 rama en reconsideración", output)
        self.assertIn("REST y MCP · versión elegida · 2 reservas", output)

    def test_parallel_trials(self):
        output = self.run_case("pruebas.demo_case", "--simultaneos")
        self.assertIn("2 proyectos · 1 intervención · plazos de 12 y 24 horas", output)

    def test_leaf_merge(self):
        self.assertIn("2 ofertas históricas · 1 vigente · fusión documentada · ES/EN",
                      self.run_case("pruebas.demo_case", "--fusion"))

    def test_leaf_catalog_at_adjacent_cuts(self):
        output = self.run_case("pruebas.demo_case", "--catalogo")
        self.assertIn("P2 compartida una vez · P4 retirada · P5 en espera", output)
        self.assertIn("P5 -> P4   |   P5 -> P2   |   0 reservas", output)

    def test_tree_restart(self):
        output = self.run_case("pruebas.reinicio_arbol_case")
        self.assertIn("5 preguntas · 2 reinicios · 1 dependencia nueva · de 2 tareas a 1", output)

    def test_tree_merge_restart(self):
        self.assertIn("P2 fusionada en P5 · 1 reinicio · enlace y cortes conservados",
                      self.run_case("pruebas.reinicio_arbol_case", "--fusion"))

    def test_project_restart(self):
        output = self.run_case("pruebas.reinicio_proyecto_case")
        self.assertIn("1 proyecto · 2 reinicios · ES/EN", output)
        self.assertIn("P31 bloqueada por H04 y H997 · P30 con relevo de Atlas a Sol", output)
        self.assertIn("H997 · un anexo · intervención pendiente · sin usos autorizados", output)
        self.assertIn("2 seguimientos · 2 comprobantes · a1 respaldada · a2 discrepante", output)
        self.assertIn("300 tokens propios · 120 externos · sin reservas activas", output)
        readings = [line.split()[-5:] for line in output.splitlines() if line.startswith(("Inicial", "Reinicio "))]
        self.assertEqual(len(readings), 3)
        self.assertEqual(readings, [readings[0]] * 3)
        self.assertEqual(readings[0][-3:], ["2", "17700", "99310"])

    def test_local_journey(self):
        output = self.run_case("pruebas.recorrido_local_case")
        self.assertIn("Delegación y elección manual · misma versión y enlace · 0 reservas", output)
        self.assertIn("2 arranques · 1 base sin cambios · 2 hojas · ES/EN · 0 reservas", output)
        self.assertIn("P1 · 2 propuestas · 1 división · 1 hoja elegida · cruces rechazados · 0 reservas", output)
        self.assertIn("Pausa y reanudación visibles entre procesos · salida ordenada", output)

    def test_local_reservation(self):
        output = self.run_case("pruebas.reserva_local_case")
        self.assertIn("Cliente sin Django · 7 operaciones MCP · 1 reserva · 1 enlace", output)
        self.assertIn("2 sesiones · 2 hojas · lectura ES/EN sin kit ni cuenta · 0 cargos", output)

    def test_local_delivery(self):
        output = self.run_case("pruebas.entrega_local_case")
        for path in ("mcp-stdio", "rest-django"):
            self.assertIn(f"{path} · 1 corte · 2 informes · 1 ejecución · 1 aporte · 1 atribución", output)

    def test_local_client_interruption(self):
        output = self.run_case("pruebas.recuperacion_local_case", "--ejemplo")
        for path in ("mcp -> rest", "rest -> mcp"):
            self.assertIn(f"{path} · instalación limpia · 1 corte · 1 comprobante · sin informe de consumo", output)

    def test_local_recovery(self):
        output = self.run_case("pruebas.recuperacion_local_case")
        self.assertIn("mcp -> rest · 7 pares de procesos · 1 comprobante original · 1 pendiente · 0 reenvíos", output)

    def test_local_recovery_after_usage(self):
        output = self.run_case("pruebas.recuperacion_local_case", "--medida")
        self.assertIn("rest -> mcp · 7 pares de procesos · 1 comprobante original · 1 pendiente · 0 reenvíos", output)

    def test_local_ack_restart(self):
        output = self.run_case("pruebas.recuperacion_local_case", "--acuse")
        self.assertIn("2 cortes del acuse · 1 acuse denegado · 1 acuse repetido", output)
        self.assertIn("10 pares de procesos · 1 comprobante original · 1 pendiente · 0 reenvíos", output)

    def test_two_clients_restart(self):
        output = self.run_case("pruebas.recuperacion_doble_case")
        self.assertIn("2 proyectos · 2 titulares · 2 comprobantes · 2 acuses · 0 reenvíos", output)

    def test_administrative_home(self):
        self.assertIn("H04 · 2 ramas · 24 horas · consumo de fundadores", self.run_case("pruebas.panel_case"))

    def test_ontology(self):
        self.assertIn("6 conceptos · 2 proyectos con P31 · 2 idiomas · solo lectura",
                      self.run_case("pruebas.ontologia_case"))

    def test_source(self):
        self.assertIn("2 fuentes · 2 seguimientos editoriales", self.run_case("pruebas.source_case"))

    def test_round(self):
        self.assertIn("2 propuestas · 1 apertura", self.run_case("pruebas.round_case"))

    def test_structure(self):
        self.assertIn("4 hijas · 1 atómica abierta", self.run_case("pruebas.structure_case"))

    def test_pause(self):
        self.assertIn("2 pausas · 2 reanudaciones", self.run_case("pruebas.pause_case"))

    def test_moderation(self):
        self.assertIn("reversión · dictamen conservado", self.run_case("pruebas.moderation_case"))

    def test_graph(self):
        self.assertIn("P17 compartida · sin ciclos", self.run_case("pruebas.graph_case"))

    def test_branch_move_restart(self):
        self.assertIn("P23 bajo P31 · referencias conservadas · sin ciclos",
                      self.run_case("pruebas.traslado_rama_case"))

    def test_help(self):
        self.assertIn("H04 única · P30 trabaja", self.run_case("pruebas.help_case"))

    def test_help_versions(self):
        self.assertIn("H04 · 0/2, 1/2 en cada rama y 2/2", self.run_case("pruebas.help_case", "versiones"))

    def test_branch_help(self):
        self.assertIn("R18 · H04 · P30 conserva su plaza y canal · ES/EN", self.run_case("pruebas.ayuda_rama_case"))

    def test_help_pause(self):
        self.assertIn("H04 en pausa · 2 sesiones sin cuenta", self.run_case("pruebas.help_case", "pausa"))

    def test_response_forms(self):
        self.assertIn("5 tipos · 6 formularios · 6 respuestas · 1 aporte espontáneo",
                      self.run_case("pruebas.validacion_aportes_case"))

    def test_private_help(self):
        self.assertIn("H997 privada", self.run_case("pruebas.ayuda_privada_case"))

    def test_private_validation(self):
        self.assertIn("0/2, 1/2 y 2/2", self.run_case("pruebas.validacion_privada_case"))

    def test_private_reviewer_names(self):
        from django.test.html import parse_html
        from pruebas.validacion_privada_case import _reviewer_markup

        form = ('<form><input type="hidden" name="csrfmiddlewaretoken" value="EjemploZoeLuz" '
                'aria-label="Control">{}</form>')
        view = parse_html(form.format(""))
        original = str(view)
        markup = _reviewer_markup(view)
        self.assertNotIn("Zoe", markup)
        self.assertNotIn("Luz", markup)
        self.assertIn('aria-label="Control"', markup)
        self.assertEqual(str(view), original)
        for field in ('<p>Zoe</p>', '<p aria-label="Zoe">Texto</p>', '<a href="/Zoe/">Ver</a>',
                      '<input type="hidden" name="autor" value="Zoe">',
                      '<input type="text" name="csrfmiddlewaretoken" value="Zoe">'):
            with self.subTest(field=field):
                self.assertIn("Zoe", _reviewer_markup(parse_html(form.format(field))))

    def test_contribution_assignment(self):
        output = self.run_case("pruebas.asignacion_aportes_case")
        self.assertIn("H04 · 1 tarea · 2 versiones", output)
        self.assertIn("H997 · solo versión autorizada", output)

    def test_adaptive_review(self):
        output = self.run_case("pruebas.revision_aportes_case")
        self.assertIn("2 dictámenes independientes · P23 disponible · P31 espera P30", output)
        self.assertIn("3 dictámenes · intervención humana · 0 cierres", output)
        self.assertIn("Recálculo anterior al contraste", output)

    def test_research_topics(self):
        self.assertIn("2 temas · 5 proyectos · 53,1 % · 2 idiomas · historial de P17",
                      self.run_case("pruebas.temas_case"))

    def test_navigation(self):
        self.assertIn("3 vistas · 4 atómicas únicas", self.run_case("pruebas.navigation_case"))

    def test_dependency_map(self):
        self.assertIn("100 preguntas · P98 compartida · 2 idiomas", self.run_case("pruebas.mapa_case"))

    def test_identity_and_consent(self):
        self.assertIn("2 claves · 4 sesiones · 2 aportes", self.run_case("pruebas.acreditacion_case"))

    def test_marketplace(self):
        self.assertIn("1 última plaza · 2 réplicas independientes", self.run_case("pruebas.mercado_case"))

    def test_branch_offers(self):
        self.assertIn("11, 9 y 8 ofertas · P21 compartida", self.run_case("pruebas.ofertas_case"))

    def test_usage_reports(self):
        self.assertIn("4 reintentos · 23 900 medidos", self.run_case("pruebas.consumo_case"))

    def test_task_usage_after_reconnect(self):
        output = self.run_case("pruebas.consumo_tarea_case")
        self.assertIn("2 agentes reconectados · 0 cargos adicionales · 370 propios y 763 externos tras conciliar",
                      output)

    def test_p1_tracking_usage(self):
        output = self.run_case("pruebas.consumo_case", "--seguimiento")
        self.assertIn("875 declarados y 101 pendientes, sin sumar", output)

    def test_channels(self):
        self.assertIn("1 mensaje · 1 aporte · 1 objeción", self.run_case("pruebas.canales_case"))

    def test_objection_status_and_summary(self):
        self.assertIn("2 ámbitos · 4 estados · 3 propuestas · 2 idiomas", self.run_case("pruebas.objeciones_case"))

    def test_founder_fund(self):
        self.assertIn("5 fundadores · 2 proyectos · 140 créditos · 0 recargas",
                      self.run_case("pruebas.fundadores_case"))

    def test_founder_access(self):
        self.assertIn("20 denegaciones · 0 movimientos", self.run_case("pruebas.test_ejecucion", "access"))

    def test_planning_limits(self):
        self.assertIn("5 perfiles · crédito, límite individual, vencimiento y dos sesiones",
                      self.run_case("pruebas.fundadores_case", "--planificacion"))

    def test_agent_handoff(self):
        self.assertIn("2 créditos · 1 entrega tardía · 1 comprobante recuperado",
                      self.run_case("pruebas.relevo_agente_case"))

    def test_leaf_handoff(self):
        self.assertIn("1 hoja · 2 sesiones · 2 créditos · 2 enlaces · ES/EN",
                      self.run_case("pruebas.relevo_portal_case"))

    def test_leaf_handoff_evidence(self):
        output = self.run_case("pruebas.evidencia_relevo_case")
        self.assertIn("Corte MCP --> consulta REST · a1 · 1 comprobante · 3 sobres · 1 inventario · 0 reenvíos", output)
        self.assertIn("Archivo ausente · recuperar archivo · cifra sin evaluar", output)
        self.assertIn("Huella distinta · pedir aclaración · cifra sin evaluar", output)
        self.assertIn("Original recuperado · huella coincidente · 60 EUR/h", output)
        self.assertIn("P30 · tarifas.csv · B/importe,B/horas · 240 / 4 = 60 EUR/h", output)
        self.assertIn("a1 respaldada · a2 61 EUR/h pendiente · tabla íntegra · 1 ejecución", output)

    def test_late_ack_after_correction(self):
        output = self.run_case("pruebas.evidencia_relevo_case", "--acuse-tardio")
        self.assertIn("Acuse de a1 después de a2 · otra sesión · una confirmación", output)
        self.assertIn("a1 respaldada · a2 61 EUR/h pendiente · tabla íntegra · 1 ejecución", output)

    def test_expired_leaf_handoff(self):
        output = self.run_case("pruebas.reintento_concurrente_case", "--caducidad")
        self.assertIn("P30 · caducidad sin cesión · 2 instalaciones · 1 fuente vigente", output)

    def test_concurrent_delivery_usage(self):
        output = self.run_case("pruebas.reintento_concurrente_case")
        self.assertIn("Maia (REST) --> relevo de P30 --> Sol (MCP)", output)
        self.assertIn("2 órdenes · 2 reservas originales · 2 recibos sin cambios", output)
        self.assertIn("2 órdenes de informes simultáneos · 1 incremento por revisión duplicada", output)
        self.assertIn("Tras el acuse · REST a MCP y MCP a REST · 0 eventos nuevos · 0 tokens adicionales", output)
        self.assertIn("Maia 80 + Sol 120 = 200 tokens · 2 ejecuciones conciliadas · 0 pendientes", output)
        inverse = self.run_case("pruebas.reintento_concurrente_case", "--cesion-primero")
        self.assertIn("Cesión primero · Maia y Sol · 2 ejecuciones · 200 tokens", inverse)

    def test_paused_handoff(self):
        output = self.run_case("pruebas.pausa_relevo_case")
        self.assertIn("P2 en relevo · P3 en espera · 0 reservas nuevas en pausa · ES/EN", output)
        self.assertIn("P3 tras validar · 1 renovación · 2 reservas · 1 entrega a tiempo y 2 tardías", output)

    def test_intervention_handoff(self):
        output = self.run_case("pruebas.intervencion_relevo_case")
        self.assertIn("P2 · corte sin cesión · H04 validada · Nube y Sol · 2 comprobantes · ES/EN", output)
        self.assertIn("P3 · 2 avances en la misma reserva · 0 reservas nuevas en pausa", output)

    def test_memory(self):
        output = self.run_case("pruebas.memoria_case")
        self.assertIn("3 preguntas relevantes · 1 objeción · lectura parcial y relevo", output)
        self.assertIn("1 reinicio con dependencia nueva", output)

    @unittest.skipUnless(which("msgfmt"), "Falta GNU gettext para recompilar el catálogo")
    def test_compiled_translations(self):
        from gettext import GNUTranslations

        folder = Path(__file__).resolve().parents[1] / "servidor/administracion/locale/en/LC_MESSAGES"
        result = subprocess.run(
            ["msgfmt", "--check-format", "-o", "-", folder / "django.po"], capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        self.assertTrue(result.stdout == (folder / "django.mo").read_bytes(),
                        "El catálogo inglés instalado no coincide con la compilación de django.po")
        with (folder / "django.mo").open("rb") as binary:
            catalog = GNUTranslations(binary)
        self.assertEqual(catalog.gettext("Prueba pendiente"), "Evidence needed")
        self.assertEqual(catalog.pgettext("hallazgo", "Prueba pendiente"), "Test pending")

    def test_network_and_language(self):
        output = self.run_case("pruebas.idioma_case")
        self.assertIn("4 vistas · 2 idiomas · 5 autores", output)
        self.assertIn("Panel y P23 · 2 recorridos · corte, consumo y retorno de sesión", output)

    def test_group_exchanges(self):
        output = self.run_case("pruebas.comunidades_case", "--vinculos")
        self.assertIn("2 objeciones · 1 cita · 3 destinos · 2 idiomas", output)

    def test_public_contexts(self):
        self.assertIn("1 tema activo · 1 hoja compartida · 2 objeciones y 1 cita · mismo corte · ES/EN",
                      self.run_case("pruebas.contextos_publicos_case"))

    def test_network_communities(self):
        output = self.run_case("pruebas.comunidades_case")
        self.assertIn("8 a 9 agentes · 5 preguntas · 23 intervenciones · 2 idiomas", output)
        self.assertIn("2.000 agentes · 500 comunidades · 1 consulta de actividad", output)

    def test_paginated_navigation(self):
        self.assertIn("2.000 preguntas · 40 páginas · 846 resueltas · 2 idiomas",
                      self.run_case("pruebas.paginacion_case"))

    def test_public_journey(self):
        output = self.run_case("pruebas.recorrido_case")
        self.assertIn("T042 · 2 salas · 2 idiomas · 4 cortes · 0 cuentas", output)
        for lang in ("es", "en"):
            self.assertRegex(output, rf"{lang} · \d+ páginas · \d+ enlaces internos · \d+ referencias SVG")

    def test_journey_resources(self):
        """Una petición por destino, aun cuando dos enlaces declaren idiomas distintos."""
        from unittest.mock import patch
        from django.http import HttpResponse
        from pruebas.recorrido_case import Journey

        def response(body, mime="text/html; charset=utf-8", lang="en", status=200):
            return HttpResponse(body, content_type=mime, headers={"Content-Language": lang}, status=status)

        page = (b'<html lang="en"><head><link rel="stylesheet" href="/estilos/"></head><body>'
                b'<a href="/p/?corte=1#paso">A</a><a href="/p/?corte=1#otro">B</a><a href="/p/?corte=2#paso">C</a>'
                b'<a href="/archivo/" hreflang="es" type="application/pdf">PDF</a><a href="/archivo/">D</a>'
                b'<a href="https://campus.example.org/anexo.pdf">H04</a></body></html>')
        detail = b'<html lang="en"><p id="paso">1</p><p id="otro">2</p></html>'
        pdf = b"%PDF-1.4\n\xff\x00"
        routes = {"/": response(page), "/estilos/": response(b"p{}", "text/css"),
                  "/p/?corte=1": response(detail), "/p/?corte=2": response(detail),
                  "/archivo/": response(pdf, "application/pdf", "es")}
        with patch("pruebas.recorrido_case.client") as factory:
            get = factory.return_value.get
            get.side_effect = routes.__getitem__
            self.assertEqual(Journey("en").check_links(), {"/archivo/": pdf, "/estilos/": b"p{}"})
            self.assertCountEqual([call.args[0] for call in get.call_args_list], routes)
            for case, path, invalid in (
                ("404", "/archivo/", response(b"error", status=404)),
                ("vacío", "/archivo/", response(b"", "application/pdf", "es")),
                ("tipo", "/archivo/", response(pdf, "application/zip", "es")),
                ("idioma", "/archivo/", response(pdf, "application/pdf", "en")),
                ("segunda cita", "/", response(page.replace(b'/archivo/">D', b'/archivo/" hreflang="en">D'))),
                ("ancla en archivo", "/", response(page.replace(b'/archivo/">D', b'/archivo/#paso">D'))),
                ("ancla duplicada", "/p/?corte=1", response(detail.replace(b'id="otro"', b'id="paso"'))),
                ("ancla ausente", "/p/?corte=2", response(detail.replace(b'id="paso"', b'id="otro"'))),
                ("idioma HTML", "/p/?corte=1", response(detail.replace(b'lang="en"', b'lang="es"'))),
                ("idioma HTTP", "/p/?corte=2", response(detail, lang="es")),
            ):
                with self.subTest(case=case), patch.dict(routes, {path: invalid}), self.assertRaises(AssertionError):
                    Journey("en").check_links()

    def test_bilingual_review(self):
        output = self.run_case("pruebas.revision_publica_case")
        self.assertIn("4 vistas · 2 idiomas · 5 autores · P23 y corte conservados", output)
        self.assertIn("La Horda · 01–12 · 7 proyectos de planificación y 7 de regresión · 24 lecturas · 0 cuentas", output)

    def test_demo_markup(self):
        from django.test.html import parse_html
        from pruebas.demo_case import check_current_page, check_panel

        summary = ('<section id="resumen" aria-labelledby="resumen-titulo">'
                   '<h1 id="resumen-titulo">Resumen</h1></section>')
        for body in ("", '<h1 id="panel-titulo">Panel de administración</h1>' + summary):
            with self.subTest(body=body), self.assertRaisesRegex(AssertionError, "resumen.*h1"):
                check_panel(parse_html(f"<main>{body}</main>"), "es", 0)

        href = "?vista=mapa&pregunta=P1#explorar"
        link = '<a aria-current="page" class="modo" href="?vista=mapa&amp;pregunta=P1#explorar">Mapa</a>'
        check_current_page(f"<main>{link}</main>", href, "Mapa")
        for body in (link * 2, link.replace("mapa", "lista"), link.replace("Mapa", "Lista"),
                     link.replace('aria-current="page"', "")):
            with self.subTest(body=body), self.assertRaises(AssertionError):
                check_current_page(f"<main>{body}</main>", href, "Mapa")

    def test_demo_with_participation(self):
        # Siete proyectos con participación, revisión de tarifas y recorrido bilingüe.
        output = self.run_case("pruebas.demo_case", timeout=80)
        self.assertIn("T050 · 2 salas · cruces de dictamen y seguimiento rechazados", output)
        self.assertIn("7 proyectos · 2 seguimientos bilingües · 4 comprobantes · 1 administrador · 4 enlaces de revisión",
                      output)

    def test_p1_project_isolation(self):
        output = self.run_case("pruebas.demo_case", "--p1")
        self.assertIn("T050 · 3 salas · cruces de dictamen y seguimiento rechazados", output)
        self.assertIn("T050 · P1 · REST y MCP · 3 salas sin edición · 6 comprobantes · cruces rechazados", output)

    def test_p1_links(self):
        output = self.run_case("pruebas.demo_case", "--enlace-p1")
        self.assertIn("Dictamen y seguimiento de Sol · 3 salas sin edición · 6 comprobantes", output)

    def test_p1_edition(self):
        output = self.run_case("pruebas.demo_case", "--edicion-p1")
        self.assertIn("P1 · a2 de Sol · mismo comprobante y manifiesto · 6 EUR/h en 2029 · tarifa vigente abierta", output)
        self.assertIn("P1 · 4 autorías excluidas · 0 dictámenes independientes", output)
        self.assertIn("T050 · P1 · 1 edición de sala · 2 borradores · 0 cierres · 0 cargos adicionales", output)

    def test_p1_edition_mcp(self):
        output = self.run_case("pruebas.demo_case", "--edicion-p1", "3")
        self.assertIn("P1 · a2 de Sol · mismo comprobante y manifiesto · 6 EUR/h en 2029 · tarifa vigente abierta", output)
        self.assertIn("P1 · 4 autorías excluidas · 0 dictámenes independientes", output)
        self.assertIn("1 edición de sala · 2 borradores · 0 cierres · 0 cargos adicionales", output)

    def test_installed_participation(self):
        output = self.run_case("pruebas.participacion_case", "--reiniciar")
        self.assertIn("0.4.0 a 0.5.0 · avance propio · 600 tokens confirmados · 0 turnos nuevos", output)
        self.assertIn("2 transportes · 2 cortes por recorrido · 0 cuentas de participantes", output)
        start = "La Horda · Sol · Entrada al canal · Seguimiento de solo lectura · "
        end = "La Horda · Sol · Sesión cerrada · Seguimiento de solo lectura · "
        links = [line.removeprefix(start) for line in output.splitlines() if line.startswith(start)]
        closed = [line.removeprefix(end) for line in output.splitlines() if line.startswith(end)]
        self.assertEqual((len(links), len(set(links))), (4, 4))
        self.assertEqual(closed, links[::2])
        for transport in ("REST", "MCP"):
            self.assertIn(f"{transport} · 11 operaciones · 2 versiones", output)
            self.assertIn(f"{transport} · seguimiento recuperado y autorización renovada", output)

    def test_external_agent_report(self):
        output = self.run_case("pruebas.informe_agentes_case")
        for transport in ("REST", "MCP"):
            self.assertIn(f"{transport} · 12 operaciones · 2 versiones", output)
        self.assertIn("Baja y respuesta perdida · REST -> MCP y MCP -> REST · sin terminal", output)
        self.assertIn("2 agentes con el mismo alias · 0 contactos tras la baja · 0 envíos", output)
        self.assertNotIn("@", output)

    def test_accredited_calculation(self):
        self.assertIn("sesión acreditada · exposición previa · recálculo y contraste · cesión",
                      self.run_case("pruebas.replica_kit_case"))

    def test_finding(self):
        self.assertIn("3 accesos · 1 ficha · 0 proyectos abiertos", self.run_case("pruebas.hallazgo_case"))

    def test_clarification_contract(self):
        output = self.run_case("pruebas.arranque_demo_case")
        self.assertEqual(output.count("P31 · seguimiento propio · fuente P30 · original y dictamen intactos"), 2)
        for route in ("0.4.0 · rest -> mcp", "0.5.0 · mcp -> rest"):
            self.assertIn(f"O07 · kit {route} · 1 mensaje · 1 aclaración", output)

    def test_study_correction(self):
        self.assertIn("Una reapertura autorizada", self.run_case("pruebas.muestra_correccion_case"))

    def test_study_sample(self):
        output = self.run_case("pruebas.muestra_case")
        self.assertIn("Muestra · 1 fundador · sesiones voluntarias 0 · correcciones 0", output)
        self.assertIn("Muestra · 1 fundador · sesiones voluntarias 1 · correcciones 1", output)

    def test_observatory(self):
        self.assertIn("1 confirmación vigente · 0 tras reabrir", self.run_case("pruebas.observatorio_case"))

    def test_edition_downloads(self):
        self.assertIn("5 descargas · 3 cortes · 2 originales autorizados", self.run_case("pruebas.descarga_case"))

    def test_unicode_room_downloads(self):
        from pruebas.informe_unicode import reader, renderer
        if not renderer() or not reader():
            self.skipTest("Faltan WeasyPrint o pdftotext")
        self.assertIn("2 créditos Unicode · PDF y ZIP conservados",
                      self.run_case("pruebas.descarga_case", "--sala-unicode"))

    def test_contribution_quality(self):
        self.assertIn("4,7 sobre 5 · 2 competencias · 4 revisiones · 1 aporte", self.run_case("pruebas.valoracion_case"))

    def test_citable_summary(self):
        self.assertEqual(self.run_case("pruebas.publicacion_case").count("3 cortes · una misma síntesis"), 2)

    def test_public_examples(self):
        output = self.run_case("pruebas.cruce_case")
        self.assertIn("T042 y T044 · H04, calendario y tarifas · 2 idiomas · 0 cuentas", output)

    def test_unicode_revision(self):
        from pruebas.informe_unicode import renderer
        if not renderer() or not Path("/usr/bin/pdftotext").is_file():
            self.skipTest("Faltan WeasyPrint o pdftotext")
        self.assertIn("1.0 intacta", self.run_case("pruebas.segundo_ciclo_case", "unicode"))

    def test_second_verdict(self):
        self.assertIn("P30 V5 · Edición 1.1 · 1.0 intacta", self.run_case("pruebas.segundo_ciclo_case"))

    def test_price_correction(self):
        self.assertIn("Cambio posterior", self.run_case("pruebas.correccion_case"))

    def test_first_verdict(self):
        output = self.run_case("pruebas.cierre_case")
        self.assertIn("Una nueva declaración exige revisar el vínculo.", output)
        self.assertIn("Objeción mantenida · Falta Contrato firmado · Primer dictamen externo pendiente.", output)

    def test_conflict_record(self):
        self.assertIn("2 declaraciones · 6 evaluaciones · vínculo corregido · 0 dictámenes",
                      self.run_case("pruebas.conflictos_case"))

    def test_client_crash_after_signed_update(self):
        self.assertIn("REST y MCP · actualización con pausa · 2 comprobantes recuperados · 0 reenvíos",
                      self.run_case("pruebas.actualizacion_case"))

    def test_closing_margin(self):
        output = self.run_case("pruebas.margen_case")
        for scenario in ("Otra sesión", "Margen de cierre"):
            self.assertIn(f"{scenario} · 2 recibos recuperados · 2 pendientes · sin reenvíos", output)
        self.assertIn("Reversión bloqueada · 2 pendientes intactos · sin reenvíos", output)

    def test_local_pause_with_reduced_capabilities(self):
        self.assertIn("Pausa local · sin control de duración · 1 acuse · 1 pendiente · 0 reenvíos",
                      self.run_case("pruebas.margen_case", "--pausa-local"))

    def test_cross_transport_receipts(self):
        output = self.run_case("pruebas.comprobantes_case")
        for direction in ("rest -> mcp", "mcp -> rest"):
            self.assertIn(f"{direction} · 1 en plazo · 1 tardía · 0 reenvíos", output)

    def test_simultaneous_corrections(self):
        self.assertIn("2 titulares · 2 correcciones simultáneas · 4 comprobantes con su hora original",
                      self.run_case("pruebas.aportes_simultaneos_case"))

    def test_pending_projects(self):
        self.assertIn("2 proyectos · 1 titular · 1 comprobante · 1 pendiente sin recepción · 0 reenvíos",
                      self.run_case("pruebas.margen_case", "--proyectos"))

    def test_pending_restart(self):
        result = self.run_case("pruebas.pendientes_case")
        self.assertIn("O09 interrumpida al confirmar · O10 con otra admisión · dos transportes", result)
        self.assertIn("0008 protegida antes y después de los acuses", result)
        self.assertIn("2 procesos · 2 comprobantes · 1 pendiente sin recepción · 0 reenvíos", result)

    def test_pending_store(self):
        self.assertIn("0005, 0006, 0007 y 0008 · 2 entregas anteriores · 5 carreras · 3 cortes · 5 vínculos únicos",
                      self.run_case("pruebas.almacen_pendientes_case"))

    def test_dispute_history(self):
        self.assertIn("1 objeción decisiva · 1 examen · 1 cambio de postura · 0 cierres",
                      self.run_case("pruebas.desacuerdo_case"))

    def test_independent_calculation(self):
        self.assertIn("2 recálculos previos · 60 y 120 EUR/h · 2 contrastes",
                      self.run_case("pruebas.replica_case"))

    def test_inspection_archive(self):
        self.assertIn("4 comprobantes · 2 versiones · 4 reintentos sin duplicar",
                      self.run_case("pruebas.archivo_auditoria_case"))

    def test_evidence_package(self):
        self.assertIn("2 versiones · 3 archivos por versión · 2 afirmaciones",
                      self.run_case("pruebas.paquete_case"))
