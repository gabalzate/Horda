import importlib.util
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


def _load_isolated():
    """Cargar actividad.py real con dobles mínimos, sin configurar Django."""
    root = Path(__file__).resolve().parents[1]
    admin = root / "servidor" / "administracion"
    research = root / "servidor" / "investigacion"
    saved = {}
    missing = object()

    def package(name, *paths):
        module = types.ModuleType(name)
        module.__path__ = [str(path) for path in paths]
        return module

    def stub(name, **attrs):
        module = types.ModuleType(name)
        module.__dict__.update(attrs)
        return module

    def forbidden(*args, **kwargs):
        raise AssertionError("No debe usarse en la prueba aislada")

    class Http404(Exception):
        pass

    class NotAuthorized(Exception):
        pass

    django = package("django")
    db = package("django.db")
    models = stub("django.db.models", Case=forbidden, Q=forbidden, When=forbidden)
    db.models = models
    django.db = db
    utils = package("django.utils")
    translation = stub(
        "django.utils.translation", get_language=lambda: "es",
        gettext=lambda text: text, gettext_noop=lambda text: text,
        pgettext=lambda context, text: text)
    utils.translation = translation
    django.utils = utils
    http = stub("django.http", Http404=Http404)
    urls = stub("django.urls", reverse=forbidden)
    servidor = package("servidor", root / "servidor")
    administracion = package("servidor.administracion", admin)
    investigacion = package("servidor.investigacion", research)
    proyectos = stub(
        "servidor.administracion.proyectos", NotAuthorized=NotAuthorized,
        require_administrator=forbidden, require_owner=forbidden)
    activacion = stub(
        "servidor.administracion.activacion_real", CONFIG="real.config",
        _modo_perfiles=forbidden, _nombres_proyecto=forbidden, presencia=forbidden)
    fundadores = stub(
        "servidor.administracion.fundadores", real_info=forbidden,
        REAL_REASONS={
            "profiles_unavailable": (
                "Falta la configuración de Atlas y Nara para el modo real en este proyecto.",
                "The real-mode setup for Atlas and Nara is missing in this project."),
            "paused": (
                "El proyecto está en pausa.",
                "The project is paused."),
        })
    acciones = stub("servidor.investigacion.acciones", timeline=forbidden)
    grafo = stub("servidor.investigacion.grafo", snapshot=forbidden)
    navegacion = stub(
        "servidor.investigacion.navegacion", public_cut=forbidden, translate_nodes=forbidden)
    administracion.proyectos = proyectos
    administracion.activacion_real = activacion
    administracion.fundadores = fundadores
    investigacion.acciones = acciones
    investigacion.grafo = grafo
    investigacion.navegacion = navegacion
    servidor.administracion = administracion
    servidor.investigacion = investigacion
    modules = {
        "django": django, "django.db": db, "django.db.models": models,
        "django.http": http, "django.urls": urls, "django.utils": utils,
        "django.utils.translation": translation, "servidor": servidor,
        "servidor.administracion": administracion,
        "servidor.administracion.proyectos": proyectos,
        "servidor.administracion.activacion_real": activacion,
        "servidor.administracion.fundadores": fundadores,
        "servidor.investigacion": investigacion,
        "servidor.investigacion.acciones": acciones,
        "servidor.investigacion.grafo": grafo,
        "servidor.investigacion.navegacion": navegacion,
    }
    for name, module in modules.items():
        saved[name] = sys.modules.get(name, missing)
        sys.modules[name] = module

    def restore():
        for name, previous in saved.items():
            if previous is missing:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = previous

    try:
        spec = importlib.util.spec_from_file_location(
            "servidor.administracion.actividad", admin / "actividad.py")
        if spec is None or spec.loader is None:
            raise RuntimeError("No se pudo cargar actividad.py")
        actividad = importlib.util.module_from_spec(spec)
        name = "servidor.administracion.actividad"
        saved[name] = sys.modules.get(name, missing)
        sys.modules[name] = actividad
        administracion.actividad = actividad
        spec.loader.exec_module(actividad)
    except BaseException:
        restore()
        raise
    return (actividad, activacion), saved, restore


MODELS = {"Atlas": "deepseek-v4-flash", "Nara": "qwen4-max"}
NAMES = {"Atlas", "Nara"}
PRESENT = [
    {"name": "Atlas", "model": "deepseek-v4-flash"},
    {"name": "Nara", "model": "qwen4-max"},
]


class EstadoPanel15Tests(unittest.TestCase):
    project = SimpleNamespace(pk=17, root_id=5)
    user = SimpleNamespace(pk=3)

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        (cls._activity, cls._activation), cls._saved, cls._restore = _load_isolated()

    @classmethod
    def tearDownClass(cls):
        cls._restore()
        super().tearDownClass()

    def _modules(self):
        return self._activity, self._activation

    def test_presencia_sin_configuracion_no_autoriza_ni_habilita_inicio(self):
        actividad, activacion_real = self._modules()
        with patch.object(activacion_real, "_modo_perfiles", return_value=MODELS), \
                patch.object(activacion_real, "_nombres_proyecto", return_value=NAMES), \
                patch.object(activacion_real, "presencia", return_value=PRESENT) as presence, \
                patch("servidor.administracion.fundadores.real_info",
                      side_effect=AssertionError("No debe consultar el permiso")):
            result = actividad._panel_connection(self.project, self.user, 41, configured=False)
        self.assertIs(result["configured"], False)
        self.assertIs(result["ready"], False)
        self.assertIs(result["active"], False)
        self.assertEqual(result["reason_text"], "")
        self.assertIs(result["manage"], True)
        self.assertTrue(all(profile["online"] for profile in result["profiles"]))
        presence.assert_called_once_with(self.project.pk, user=self.user)

    def test_diagnostico_configurado_conserva_ready_active_y_reason(self):
        actividad, activacion_real = self._modules()
        info = {
            "ready": False,
            "active": True,
            "reason_text": "El proyecto está en pausa.",
            "profiles": [
                {"name": "Atlas", "model": "deepseek-v4-flash", "online": True},
                {"name": "Nara", "model": "qwen4-max", "online": False},
            ],
        }
        with patch.object(activacion_real, "_modo_perfiles", return_value=MODELS), \
                patch.object(activacion_real, "_nombres_proyecto", return_value=NAMES), \
                patch.object(activacion_real, "presencia",
                             side_effect=AssertionError("No debe consultar presencia")) as presence, \
                patch("servidor.administracion.fundadores.real_info", return_value=info):
            result = actividad._panel_connection(self.project, self.user, 41, configured=True)
        self.assertIs(result["configured"], True)
        self.assertIs(result["ready"], False)
        self.assertIs(result["active"], True)
        self.assertEqual(result["reason_text"], "El proyecto está en pausa.")
        self.assertEqual([profile["online"] for profile in result["profiles"]], [True, False])
        presence.assert_not_called()

    def test_perdida_del_diagnostico_no_filtra_configuracion_ni_permiso(self):
        actividad, activacion_real = self._modules()
        with patch.object(activacion_real, "_modo_perfiles", return_value=MODELS), \
                patch.object(activacion_real, "_nombres_proyecto", return_value=NAMES), \
                patch.object(activacion_real, "presencia",
                             side_effect=AssertionError("No debe usar presencia")) as presence, \
                patch("servidor.administracion.fundadores.real_info", return_value=None):
            result = actividad._panel_connection(self.project, self.user, 41, configured=True)
        self.assertIsNone(result)
        presence.assert_not_called()

    def test_diagnostico_historico_sin_ready_no_autoriza_ni_expone_permit(self):
        actividad, activacion_real = self._modules()
        profiles = [
            {"name": "Atlas", "model": "deepseek-v4-flash", "online": True},
            {"name": "Nara", "model": "qwen4-max", "online": True},
        ]
        for items, online in ((profiles, [True, True]), ([], [False, False])):
            with self.subTest(perfiles=len(items)):
                historico = {
                    "active": False,
                    "profiles": items,
                    "reason_text": "",
                    "permit": {"private": "privado"},
                }
                with patch.object(activacion_real, "_modo_perfiles", return_value=MODELS), \
                        patch.object(activacion_real, "_nombres_proyecto", return_value=NAMES), \
                        patch.object(activacion_real, "presencia",
                                     side_effect=AssertionError("No debe usar presencia")) as presence, \
                        patch("servidor.administracion.fundadores.real_info", return_value=historico):
                    result = actividad._panel_connection(self.project, self.user, 41, configured=True)
                presence.assert_not_called()
                self.assertIs(result["configured"], True)
                self.assertIs(result["ready"], False)
                self.assertIs(result["active"], False)
                self.assertEqual(result["reason_text"], "")
                self.assertIs(result["manage"], True)
                self.assertNotIn("permit", result)
                self.assertEqual([profile["online"] for profile in result["profiles"]], online)

    def test_diagnostico_sin_perfiles_no_filtra_estado_ni_permiso(self):
        actividad, activacion_real = self._modules()
        lost = {
            "ready": True,
            "active": True,
            "reason_text": "Permiso vigente",
            "profiles": [],
        }
        with patch.object(activacion_real, "_modo_perfiles", return_value=MODELS), \
                patch.object(activacion_real, "_nombres_proyecto", return_value=NAMES), \
                patch.object(activacion_real, "presencia",
                             side_effect=AssertionError("No debe usar presencia")) as presence, \
                patch("servidor.administracion.fundadores.real_info", return_value=lost):
            result = actividad._panel_connection(self.project, self.user, 41, configured=True)
        self.assertIs(result["configured"], True)
        self.assertIs(result["ready"], False)
        self.assertIs(result["active"], False)
        self.assertEqual(result["reason_text"], "")
        self.assertIs(result["manage"], True)
        self.assertEqual([profile["online"] for profile in result["profiles"]], [False, False])
        presence.assert_not_called()

    def test_diagnostico_exige_la_pareja_completa_de_atlas_y_nara(self):
        for names, profile in (
            ({"Atlas"}, {"name": "Atlas", "model": "deepseek-v4-flash", "online": True}),
            ({"Nara"}, {"name": "Nara", "model": "qwen4-max", "online": True}),
        ):
            with self.subTest(nombres=names):
                result = self._diagnostico({
                    "ready": True,
                    "active": True,
                    "reason_text": "Permiso vigente",
                    "profiles": [profile],
                }, names=names)
                self.assertIs(result["configured"], True)
                self.assertIs(result["ready"], False)
                self.assertIs(result["active"], False)
                self.assertEqual(result["reason_text"], "")
                self.assertIs(result["manage"], True)
                self.assertEqual(len(result["profiles"]), 1)
                self.assertEqual(result["profiles"][0]["name"], profile["name"])
                self.assertFalse(result["profiles"][0]["online"])

    def test_proyecto_incompleto_con_diagnostico_completo_no_acredita_pareja(self):
        completos = [
            {"name": "Atlas", "model": "deepseek-v4-flash", "online": True},
            {"name": "Nara", "model": "qwen4-max", "online": True},
        ]
        for names, presente in (({"Atlas"}, "Atlas"), ({"Nara"}, "Nara")):
            with self.subTest(nombres=names):
                result = self._diagnostico({
                    "ready": True,
                    "active": True,
                    "reason_text": "Permiso vigente",
                    "profiles": completos,
                }, names=names)
                self.assertIs(result["configured"], True)
                self.assertIs(result["ready"], False)
                self.assertIs(result["active"], False)
                self.assertEqual(result["reason_text"], "")
                self.assertIs(result["manage"], True)
                self.assertEqual(len(result["profiles"]), 1)
                self.assertEqual(result["profiles"][0]["name"], presente)
                self.assertFalse(result["profiles"][0]["online"])

    def test_error_controlado_sin_perfiles_conserva_motivo_publico(self):
        result = self._diagnostico({
            "ready": False,
            "active": False,
            "reason": "profiles_unavailable",
            "reason_text": "Falta la configuración de Atlas y Nara para el modo real en este proyecto.",
            "profiles": [],
        })
        self.assertIs(result["configured"], True)
        self.assertIs(result["ready"], False)
        self.assertIs(result["active"], False)
        self.assertEqual(
            result["reason_text"],
            "Falta la configuración de Atlas y Nara para el modo real en este proyecto.")
        self.assertIs(result["manage"], True)
        self.assertEqual([p["online"] for p in result["profiles"]], [False, False])

    def test_error_controlado_sin_ready_no_habilita_permiso(self):
        result = self._diagnostico({
            "active": True,
            "reason": "paused",
            "reason_text": "El proyecto está en pausa.",
            "profiles": [],
        })
        self.assertIs(result["ready"], False)
        self.assertIs(result["active"], False)
        self.assertEqual(result["reason_text"], "El proyecto está en pausa.")
        self.assertIs(result["manage"], True)
        self.assertEqual([p["online"] for p in result["profiles"]], [False, False])

    def test_diagnostico_sin_ready_no_se_acepta(self):
        result = self._diagnostico({
            "active": True,
            "reason_text": "",
            "profiles": [
                {"name": "Atlas", "model": "deepseek-v4-flash", "online": True},
                {"name": "Nara", "model": "qwen4-max", "online": True},
            ],
        })
        self.assertIs(result["ready"], False)
        self.assertIs(result["active"], False)
        self.assertEqual([p["online"] for p in result["profiles"]], [False, False])

    def test_diagnostico_configurado_puede_estar_listo_sin_permiso_activo(self):
        actividad, activacion_real = self._modules()
        info = {
            "ready": True,
            "active": False,
            "reason_text": "",
            "profiles": [
                {"name": "Atlas", "model": "deepseek-v4-flash", "online": True},
                {"name": "Nara", "model": "qwen4-max", "online": True},
            ],
        }
        with patch.object(activacion_real, "_modo_perfiles", return_value=MODELS), \
                patch.object(activacion_real, "_nombres_proyecto", return_value=NAMES), \
                patch.object(activacion_real, "presencia",
                             side_effect=AssertionError("No debe consultar presencia")) as presence, \
                patch("servidor.administracion.fundadores.real_info", return_value=info):
            result = actividad._panel_connection(self.project, self.user, 41, configured=True)
        self.assertIs(result["configured"], True)
        self.assertIs(result["ready"], True)
        self.assertIs(result["active"], False)
        self.assertEqual(result["reason_text"], "")
        self.assertEqual([profile["online"] for profile in result["profiles"]], [True, True])
        presence.assert_not_called()

    def test_cambio_de_presencia_no_autoriza_ni_adelanta_el_corte(self):
        actividad, activacion_real = self._modules()
        cut = 40

        class Query:
            def filter(self, **kwargs):
                return SimpleNamespace(exists=lambda: False)

        with patch.object(activacion_real, "_modo_perfiles", return_value=MODELS), \
                patch.object(activacion_real, "_nombres_proyecto", return_value=NAMES), \
                patch.object(activacion_real, "presencia", side_effect=[[], PRESENT]) as presence, \
                patch.object(actividad, "timeline", return_value=Query()) as timeline:
            before = actividad._panel_connection(self.project, self.user, cut)
            after = actividad._panel_connection(self.project, self.user, cut)
        self.assertEqual(timeline.call_count, 2)
        for recorded in timeline.call_args_list:
            self.assertEqual(recorded.args, (self.project.pk,))
            self.assertEqual(recorded.kwargs, {"event_id": self.project.root_id, "until": cut})
        self.assertEqual(presence.call_count, 2)
        for snapshot in (before, after):
            self.assertIs(snapshot["configured"], False)
            self.assertIs(snapshot["ready"], False)
            self.assertIs(snapshot["active"], False)
        self.assertIs(before["manage"], False)
        self.assertIs(after["manage"], True)
        self.assertEqual([profile["online"] for profile in before["profiles"]], [False, False])
        self.assertEqual([profile["online"] for profile in after["profiles"]], [True, True])

    def _diagnostico(self, info, *, names=NAMES):
        actividad, activacion_real = self._modules()
        with patch.object(activacion_real, "_modo_perfiles", return_value=MODELS), \
                patch.object(activacion_real, "_nombres_proyecto", return_value=names), \
                patch.object(activacion_real, "presencia",
                             side_effect=AssertionError("No debe consultar presencia")) as presence, \
                patch("servidor.administracion.fundadores.real_info", return_value=info):
            result = actividad._panel_connection(self.project, self.user, 41, configured=True)
        presence.assert_not_called()
        return result

    def test_diagnosticos_invalidos_no_acreditan_disponibilidad_ni_permiso(self):
        buenos = [
            {"name": "Atlas", "model": "deepseek-v4-flash", "online": True},
            {"name": "Nara", "model": "qwen4-max", "online": True},
        ]
        casos = {
            "desconocidos": [
                {"name": "Otro", "model": "deepseek-v4-flash", "online": True},
                {"name": "Ajeno", "model": "qwen4-max", "online": True},
            ],
            "modelo_incorrecto": [
                {"name": "Atlas", "model": "otro-modelo", "online": True},
                {"name": "Nara", "model": "qwen4-max", "online": True},
            ],
            "registro_invalido": [buenos[0], None],
            "duplicado": [buenos[0], buenos[0]],
            "perfil_extra": [*buenos, {"name": "Otro", "model": "deepseek-v4-flash", "online": True}],
            "online_textual": [
                {"name": "Atlas", "model": "deepseek-v4-flash", "online": "false"},
                buenos[1],
            ],
        }
        for nombre, profiles in casos.items():
            with self.subTest(caso=nombre):
                result = self._diagnostico({
                    "ready": True,
                    "active": True,
                    "reason_text": "Permiso vigente",
                    "profiles": profiles,
                })
                self.assertIs(result["configured"], True)
                self.assertIs(result["ready"], False)
                self.assertIs(result["active"], False)
                self.assertEqual(result["reason_text"], "")
                self.assertEqual([p["online"] for p in result["profiles"]], [False, False])

    def test_indicadores_no_booleanos_no_se_convierten_en_verdad(self):
        result = self._diagnostico({
            "ready": "false",
            "active": "false",
            "reason_text": "No es un permiso",
            "profiles": [
                {"name": "Atlas", "model": "deepseek-v4-flash", "online": False},
                {"name": "Nara", "model": "qwen4-max", "online": False},
            ],
        })
        self.assertIs(result["ready"], False)
        self.assertIs(result["active"], False)
        self.assertEqual(result["reason_text"], "")
        self.assertEqual([p["online"] for p in result["profiles"]], [False, False])

    def test_diagnostico_valido_desconectado_conserva_motivo(self):
        result = self._diagnostico({
            "ready": False,
            "active": False,
            "reason_text": "Atlas y Nara deben estar conectados.",
            "profiles": [
                {"name": "Atlas", "model": "deepseek-v4-flash", "online": False},
                {"name": "Nara", "model": "qwen4-max", "online": False},
            ],
        })
        self.assertIs(result["ready"], False)
        self.assertIs(result["active"], False)
        self.assertEqual(result["reason_text"], "Atlas y Nara deben estar conectados.")
        self.assertEqual([p["online"] for p in result["profiles"]], [False, False])

    def test_research_panel_en_vivo_contrasta_configuracion_al_corte_y_posterior(self):
        actividad, activacion_real = self._modules()
        cut = 40

        def movement(number):
            return actividad._Movement(
                number, "real.config", None, None, self.project.root_id, None, None, None, None, None,
                None, None, None, None, None, None, None, None, None)

        info = {
            "ready": True,
            "active": False,
            "reason_text": "",
            "profiles": [
                {"name": "Atlas", "model": "deepseek-v4-flash", "online": True},
                {"name": "Nara", "model": "qwen4-max", "online": True},
            ],
        }
        with patch.object(actividad, "require_owner", return_value=None), \
                patch.object(activacion_real, "_modo_perfiles", return_value=MODELS), \
                patch.object(activacion_real, "_nombres_proyecto", return_value=NAMES), \
                patch.object(activacion_real, "presencia",
                             side_effect=AssertionError("No debe consultar presencia")) as presence, \
                patch.object(actividad, "timeline",
                             side_effect=AssertionError("No debe consultar timeline")) as timeline, \
                patch("servidor.administracion.fundadores.real_info", return_value=info) as real_info:
            at_cut = actividad.research_panel(
                self.project, self.user, cut, {}, lambda question, number: None,
                live=True, movements=[movement(cut)])
        connection = at_cut["connection"]
        self.assertIs(connection["configured"], True)
        self.assertIs(connection["ready"], True)
        self.assertIs(connection["active"], False)
        self.assertEqual([p["online"] for p in connection["profiles"]], [True, True])
        real_info.assert_called_once_with(self.project, self.user)
        presence.assert_not_called()
        timeline.assert_not_called()

        class Query:
            def __init__(self):
                self.filters = []

            def filter(self, **kwargs):
                self.filters.append(kwargs)
                return SimpleNamespace(exists=lambda: False)

        query = Query()
        with patch.object(actividad, "require_owner", return_value=None), \
                patch.object(activacion_real, "_modo_perfiles", return_value=MODELS), \
                patch.object(activacion_real, "_nombres_proyecto", return_value=NAMES), \
                patch.object(activacion_real, "presencia", return_value=PRESENT) as presence, \
                patch.object(actividad, "timeline", return_value=query) as timeline, \
                patch("servidor.administracion.fundadores.real_info",
                      side_effect=AssertionError("No debe consultar el permiso")) as real_info:
            after_cut = actividad.research_panel(
                self.project, self.user, cut, {}, lambda question, number: None,
                live=True, movements=[movement(cut + 1)])
        connection = after_cut["connection"]
        self.assertIs(connection["configured"], False)
        self.assertIs(connection["ready"], False)
        self.assertIs(connection["active"], False)
        self.assertEqual([p["online"] for p in connection["profiles"]], [True, True])
        timeline.assert_called_once_with(self.project.pk, event_id=self.project.root_id, until=cut)
        self.assertEqual(query.filters, [{"kind": activacion_real.CONFIG}])
        presence.assert_called_once_with(self.project.pk, user=self.user)
        real_info.assert_not_called()

    def test_hitos_y_panel_reutilizan_ausencia_de_configuracion_del_mismo_corte(self):
        actividad, activacion = self._modules()
        cut = 40
        # Solo la raíz al corte acredita la configuración. Una rama y un
        # asiento futuro no habilitan el diagnóstico del permiso.
        rows = [(n, "real.config", None, None, event, *([None] * 12))
                for n, event in ((cut, "otra-rama"), (cut + 1, self.project.root_id))]
        with patch.object(actividad, "require_owner", return_value=None), \
                patch.object(actividad, "_research_rows", return_value=rows) as read, \
                patch.object(activacion, "_modo_perfiles", return_value=MODELS), \
                patch.object(activacion, "_nombres_proyecto", return_value=NAMES), \
                patch.object(activacion, "presencia", return_value=PRESENT) as presence:
            movements = actividad._panel_movements(self.project, cut)
            self.assertEqual(list(actividad._milestone_rows(movements)), [])
            panel = actividad.research_panel(self.project, self.user, cut, {}, None,
                                             live=True, movements=movements)
        read.assert_called_once_with(self.project, cut)
        presence.assert_called_once_with(self.project.pk, user=self.user)
        self.assertFalse(panel["connection"]["configured"])
        self.assertFalse(panel["connection"]["ready"])
        self.assertFalse(panel["connection"]["active"])

    def test_una_porcion_no_descarta_la_configuracion_omitida(self):
        actividad, activacion = self._modules()
        cut = 40
        rows = [(cut, "real.config", None, None, self.project.root_id, *([None] * 12))]
        with patch.object(actividad, "require_owner", return_value=None), \
                patch.object(actividad, "_research_rows", return_value=rows), \
                patch.object(activacion, "_modo_perfiles", return_value=MODELS), \
                patch.object(activacion, "_nombres_proyecto", return_value=NAMES), \
                patch.object(actividad, "timeline") as timeline, \
                patch("servidor.administracion.fundadores.real_info", return_value=None) as real_info:
            timeline.return_value.filter.return_value.exists.return_value = True
            partial = actividad._panel_movements(self.project, cut)[:-1]
            panel = actividad.research_panel(self.project, self.user, cut, {}, None,
                                             live=True, movements=partial)
        timeline.assert_called_once_with(self.project.pk, event_id=self.project.root_id, until=cut)
        real_info.assert_called_once_with(self.project, self.user)
        self.assertIsNone(panel["connection"])

    def test_no_reutiliza_lectura_de_otro_proyecto_o_corte(self):
        actividad, activacion = self._modules()
        cut = 40
        rows = [(cut, "real.config", None, None, self.project.root_id, *([None] * 12))]
        other = SimpleNamespace(pk=18, root_id=self.project.root_id)
        for project, number in ((other, cut), (self.project, cut - 1)):
            with self.subTest(project=project.pk, cut=number), \
                    patch.object(actividad, "require_owner", return_value=None), \
                    patch.object(actividad, "_research_rows", side_effect=[rows, []]) as read, \
                    patch.object(activacion, "_modo_perfiles", return_value=MODELS), \
                    patch.object(activacion, "_nombres_proyecto", return_value=NAMES), \
                    patch.object(activacion, "presencia", return_value=[]):
                movements = actividad._panel_movements(self.project, cut)
                panel = actividad.research_panel(project, self.user, number, {}, None,
                                                 live=True, movements=movements)
                self.assertEqual(read.call_count, 2)
                read.assert_called_with(project, number)
                self.assertFalse(panel["connection"]["configured"])

    def test_corte_historico_no_consulta_diagnostico_privado(self):
        actividad, _ = self._modules()
        with patch.object(actividad, "require_owner", return_value=None), \
                patch.object(actividad, "_panel_connection",
                             side_effect=AssertionError("No debe consultar diagnóstico")) as connection, \
                patch.object(actividad, "research_rounds", return_value=[]):
            result = actividad.research_panel(
                self.project, self.user, 41, {}, lambda question, number: None,
                live=False, movements=[])
        self.assertIsNone(result["connection"])
        connection.assert_not_called()
