"""T022, T025 y T026 · Catálogo local con referencias y perfiles ficticios."""

from copy import deepcopy
import unittest
from unittest.mock import patch

from servidor.agentes import catalogo


def fixture_settings():
    return {"founders": {"profiles": [
        {"name": "Atlas", "initial_model": "modelo-pago"},
        {"name": "Nara", "initial_model": "modelo-pago"},
        {"name": "Vega", "initial_model": "modelo-libre"},
        {"name": "Lira", "initial_model": "modelo-libre"},
        {"name": "Iris", "initial_model": "modelo-pago"},
    ]}}


PAID = dict(version="ensayo-1", input=200000, cache=500000, output=1000000)
FREE = dict(version="ensayo-1", input=0, cache=0, output=0)
WINDOW = dict(now=10, period_start=0, period_end=100)


class CatalogoFundadores(unittest.TestCase):
    def setUp(self):
        patcher = patch.object(catalogo, "effective_settings", return_value=fixture_settings())
        self.addCleanup(patcher.stop)
        patcher.start()

    def test_cinco_perfiles_persistentes(self):
        found = catalogo.profiles()
        self.assertEqual(set(found), {"Atlas", "Nara", "Vega", "Lira", "Iris"})
        self.assertEqual(found["Vega"], "modelo-libre")

    def test_perfiles_invalidos(self):
        for profiles in (
            [{"name": "Atlas", "initial_model": "m"}],
            [{"name": "Atlas", "initial_model": "m"}] * 5,
            [{"name": n, "initial_model": ""} for n in ("A", "B", "C", "D", "E")],
        ):
            with patch.object(catalogo, "effective_settings",
                              return_value={"founders": {"profiles": profiles}}):
                with self.assertRaises(ValueError):
                    catalogo.profiles()

    def test_formato_de_tarifa(self):
        self.assertEqual(catalogo.validate_rate(PAID), PAID)
        self.assertEqual(catalogo.validate_rate(FREE), FREE)
        for invalid in (
            {}, {"version": "v", "input": 0, "cache": 0},
            dict(PAID, version=""), dict(PAID, version="   "),
            dict(PAID, version="x" * 129), dict(PAID, version=None),
            dict(PAID, version="manual"), dict(PAID, version="a\0b"), dict(PAID, input=2**63),
            dict(PAID, output=-1), dict(PAID, output=True),
            dict(PAID, output=1.5), dict(PAID, extra=0),
            dict(PAID, scale=True), dict(PAID, scale=100.0), dict(PAID, scale=1),
            dict(FREE, version="manual", scale=100),
        ):
            with self.assertRaises(ValueError):
                catalogo.validate_rate(invalid)

    def test_modelos_ajenos_a_la_plantilla(self):
        with self.assertRaises(ValueError):
            catalogo.validate_rates({"modelo-ajeno": FREE}, {"modelo-pago"})
        with self.assertRaises(ValueError):
            catalogo.validate_rates([], {"modelo-pago"})

    def test_saldo_desconocido_no_es_tarifa_cero(self):
        view = catalogo.applicable(rates={"modelo-pago": PAID, "modelo-libre": FREE}, **WINDOW)
        for row in view.values():
            self.assertFalse(row["authorizes_inference"])
            self.assertEqual(row["balance"], catalogo.UNKNOWN_BALANCE)
            self.assertFalse(row["provider_valid"])
        self.assertEqual(view["Atlas"]["rate_state"], "unverified_rate")
        self.assertIsNone(view["Atlas"]["provider"])
        self.assertEqual(view["Vega"]["rate_state"], catalogo.ZERO_RATE)
        self.assertEqual(view["Vega"]["reason"], "zero_rate_no_balance")
        self.assertEqual(view["Vega"]["rate"], FREE)

    def test_origen_verificado_de_tarifa_cero_no_acredita_saldo(self):
        source = dict(provider="Ficticio", start=5, end=90, rate=FREE.copy())
        with patch.object(catalogo, "PROVIDER_RATES", {("modelo-libre", FREE["version"]): source}):
            for mode, provider in (("real", "Ficticio"), ("manual", None)):
                with self.subTest(mode=mode):
                    row = catalogo.applicable(rates={"modelo-libre": FREE}, mode=mode, **WINDOW)["Vega"]
                    self.assertEqual(row["provider"], provider)
                    self.assertEqual(row["provider_valid"], provider is not None)
                    self.assertEqual(row["rate_state"], catalogo.ZERO_RATE)
                    self.assertEqual(row["balance"], catalogo.UNKNOWN_BALANCE)
                    self.assertFalse(row["authorizes_inference"])

    def test_tarifa_ausente_inhabilita_el_modelo(self):
        view = catalogo.applicable(rates={"modelo-pago": PAID}, **WINDOW)
        self.assertEqual(view["Vega"]["rate_state"], "missing_rate")
        self.assertEqual(view["Vega"]["reason"], "unverified_rate")
        self.assertIsNone(view["Vega"]["rate"])
        self.assertFalse(view["Vega"]["authorizes_inference"])

    def test_manual_separado_del_real(self):
        with self.assertRaises(ValueError):
            catalogo.applicable(rates={"modelo-pago": PAID}, mode="manual", **WINDOW)
        with self.assertRaises(ValueError):
            catalogo.applicable(rates={"modelo-libre": dict(FREE, scale=100)}, mode="manual", **WINDOW)
        view = catalogo.applicable(rates={"modelo-libre": FREE}, mode="manual", **WINDOW)
        self.assertEqual(view["Vega"]["reason"], "manual_zero_rate")
        self.assertFalse(view["Vega"]["authorizes_inference"])
        self.assertEqual(view["Vega"]["balance"], catalogo.UNKNOWN_BALANCE)
        with self.assertRaises(ValueError):
            catalogo.applicable(rates={}, mode="otro", **WINDOW)

    def test_vigencia_y_origen_independientes_de_la_declaracion(self):
        source = dict(provider="Ficticio", start=5, end=90, rate=PAID.copy())
        with patch.object(catalogo, "PROVIDER_RATES", {("modelo-pago", "ensayo-1"): source}):
            for instant in (0, 4, 5, 89, 90, 99, 100):
                with self.subTest(now=instant):
                    view = catalogo.applicable(rates={"modelo-pago": PAID, "modelo-libre": PAID},
                                               now=instant, period_start=0, period_end=80)
                    valid = 5 <= instant < 80
                    self.assertEqual(view["Atlas"]["provider_valid"], valid)
                    self.assertEqual(view["Atlas"]["rate_state"], "verified_rate" if valid else "unverified_rate")
                    self.assertEqual(view["Atlas"]["provider"], "Ficticio" if valid else None)
                    self.assertFalse(view["Vega"]["provider_valid"])
                    self.assertFalse(view["Atlas"]["authorizes_inference"])
            for price in (dict(PAID, version="inventada"), dict(PAID, output=5)):
                row = catalogo.applicable(rates={"modelo-pago": price}, **WINDOW)["Atlas"]
                self.assertEqual(row["rate_state"], "unverified_rate")
                self.assertFalse(row["provider_valid"])
        for bad in (dict(now=True), dict(period_start=-1), dict(period_end=None), dict(period_end=0)):
            with self.assertRaises(ValueError):
                catalogo.applicable(rates={}, **(WINDOW | bad))

    def test_referencia_incompleta_se_rechaza_sin_inferir_vigencia(self):
        source = dict(provider="Ficticio", start=5, end=90, rate=PAID.copy())
        for field in source:
            incomplete = source.copy()
            del incomplete[field]
            with self.subTest(field=field), patch.object(
                    catalogo, "PROVIDER_RATES", {("modelo-pago", PAID["version"]): incomplete}):
                with self.assertRaisesRegex(ValueError, "Referencia de proveedor incompleta"):
                    catalogo.applicable(rates={"modelo-pago": PAID}, **WINDOW)

    def test_manual_a_cero_nunca_acredita_proveedor(self):
        price = dict(FREE, version="manual")
        source = dict(provider="Ficticio", start=0, end=100, rate=price)
        with patch.object(catalogo, "PROVIDER_RATES", {("modelo-libre", "manual"): source}):
            for mode in ("real", "manual"):
                row = catalogo.applicable(rates={"modelo-libre": price}, mode=mode, **WINDOW)["Vega"]
                self.assertFalse(row["provider_valid"])
                self.assertFalse(row["authorizes_inference"])
                self.assertEqual(row["reason"], "manual_zero_rate")

    def test_cambio_de_tarifa_sin_cambiar_version(self):
        source = dict(provider="Ficticio", start=0, end=100, rate=PAID.copy())
        rates = {"modelo-pago": PAID.copy(), "modelo-libre": FREE.copy()}
        with patch.object(catalogo, "PROVIDER_RATES", {("modelo-pago", "ensayo-1"): source}):
            first = catalogo.applicable(rates=rates, **WINDOW)["Atlas"]
            rates["modelo-pago"]["output"] += 1
            second = catalogo.applicable(rates=rates, **WINDOW)["Atlas"]
        self.assertEqual(first["rate"], PAID)
        self.assertEqual((first["rate_state"], first["provider"]), ("verified_rate", "Ficticio"))
        self.assertTrue(first["provider_valid"])
        self.assertEqual(second["rate"], dict(PAID, output=PAID["output"] + 1))
        self.assertEqual(second["rate_state"], "unverified_rate")
        self.assertFalse(second["provider_valid"])
        self.assertIsNone(second["provider"])
        self.assertFalse(first["authorizes_inference"] or second["authorizes_inference"])

    def test_relevo_de_modelo_sin_heredar_la_tarifa(self):
        source = dict(provider="Ficticio", start=0, end=100, rate=PAID.copy())
        rates = {"modelo-pago": PAID, "modelo-libre": FREE}
        changed = fixture_settings()
        changed["founders"]["profiles"][0]["initial_model"] = "modelo-nuevo"
        with patch.object(catalogo, "PROVIDER_RATES", {("modelo-pago", "ensayo-1"): source}):
            first = catalogo.applicable(rates=rates, **WINDOW)
            with patch.object(catalogo, "effective_settings", return_value=changed):
                blocked = catalogo.applicable(rates=rates, **WINDOW)
                self.assertEqual(set(blocked), set(first))
                self.assertEqual(blocked["Atlas"]["rate_state"], "missing_rate")
                self.assertIsNone(blocked["Atlas"]["rate"])
                self.assertIsNone(blocked["Atlas"]["provider"])
                self.assertFalse(blocked["Atlas"]["authorizes_inference"])
                # Ni siquiera el mismo precio y versión acreditan otro modelo.
                same_price = catalogo.applicable(rates=rates | {"modelo-nuevo": PAID}, **WINDOW)
                self.assertEqual(same_price["Atlas"]["rate_state"], "unverified_rate")
                self.assertIsNone(same_price["Atlas"]["provider"])
                self.assertFalse(same_price["Atlas"]["provider_valid"])
                self.assertFalse(same_price["Atlas"]["authorizes_inference"])
                new_rate = dict(PAID, version="ensayo-2")
                second = catalogo.applicable(rates=rates | {"modelo-nuevo": new_rate}, **WINDOW)
        self.assertEqual((first["Atlas"]["model"], first["Atlas"]["rate"]), ("modelo-pago", PAID))
        self.assertTrue(first["Atlas"]["provider_valid"])
        self.assertEqual((second["Atlas"]["model"], second["Atlas"]["rate"]), ("modelo-nuevo", new_rate))
        self.assertEqual(second["Atlas"]["rate_state"], "unverified_rate")
        self.assertIsNone(second["Atlas"]["provider"])
        self.assertFalse(second["Atlas"]["authorizes_inference"])
        self.assertEqual(second["Nara"], first["Nara"])

    def test_relevo_de_fuentes_contiguas_con_misma_version_y_precio(self):
        rates = {"modelo-pago": PAID.copy(), "modelo-libre": PAID.copy()}
        sources = {
            ("modelo-pago", "ensayo-1"): dict(provider="Ficticio-A", start=0, end=50, rate=PAID.copy()),
            ("modelo-libre", "ensayo-1"): dict(provider="Ficticio-B", start=50, end=100, rate=PAID.copy()),
        }
        original = deepcopy((rates, sources))

        # A los 100 termina la segunda acreditación. El periodo sigue abierto.
        def view(instant):
            return catalogo.applicable(rates=rates, now=instant, period_start=0, period_end=120)

        with patch.object(catalogo, "PROVIDER_RATES", sources):
            for instant, first, second in (
                (49, "Ficticio-A", None), (50, None, "Ficticio-B"),
                (99, None, "Ficticio-B"), (100, None, None),
            ):
                with self.subTest(now=instant):
                    rows = view(instant)
                    for name in ("Atlas", "Nara", "Iris", "Vega", "Lira"):
                        row = rows[name]
                        provider = second if name in ("Vega", "Lira") else first
                        self.assertEqual(row["provider"], provider)
                        self.assertIs(row["provider_valid"], provider is not None)
                        self.assertEqual(row["rate_state"], "verified_rate" if provider else "unverified_rate")
                        self.assertEqual(row["reason"], catalogo.UNKNOWN_BALANCE if provider else "unverified_rate")
                        self.assertEqual(row["rate"], PAID)
                        self.assertEqual(row["balance"], catalogo.UNKNOWN_BALANCE)
                        self.assertIs(row["authorizes_inference"], False)

            rows = view(49)
            before = deepcopy(rows)
            rows["Atlas"]["rate"]["output"] += 1
            rows["Atlas"]["provider"] = "Intruso"
            self.assertEqual(rows["Nara"], before["Nara"])
            self.assertEqual((rates, sources), original)
            self.assertEqual(view(49), before)

    def test_dos_perfiles_mismo_modelo_en_periodos_parcialmente_solapados(self):
        source = dict(provider="Ficticio", start=10, end=50, rate=PAID.copy())
        rates = {"modelo-pago": PAID.copy(), "modelo-libre": FREE.copy()}
        original = deepcopy((rates, source))

        # Dos periodos de proyecto que solapan parcialmente la vigencia 10..50:
        # el primero caduca antes que el proveedor y el segundo después.
        def view(now, start, end):
            return catalogo.applicable(rates=rates, now=now,
                                       period_start=start, period_end=end)

        def assert_unknown(rows):
            for row in rows.values():
                self.assertEqual(row["balance"], catalogo.UNKNOWN_BALANCE)
                self.assertIs(row["authorizes_inference"], False)

        with patch.object(catalogo, "PROVIDER_RATES", {("modelo-pago", PAID["version"]): source}):
            for now, start, end, provider, reason in (
                (9, 0, 40, None, "unverified_rate"),
                (10, 0, 40, "Ficticio", catalogo.UNKNOWN_BALANCE),
                (39, 0, 40, "Ficticio", catalogo.UNKNOWN_BALANCE),
                (40, 0, 40, None, "period_inactive"),
                (39, 30, 60, "Ficticio", catalogo.UNKNOWN_BALANCE),
                (49, 30, 60, "Ficticio", catalogo.UNKNOWN_BALANCE),
                (50, 30, 60, None, "unverified_rate"),
                (60, 30, 60, None, "period_inactive"),
            ):
                with self.subTest(now=now, period=(start, end)):
                    rows = view(now, start, end)
                    assert_unknown(rows)
                    for name in ("Atlas", "Nara", "Iris"):
                        row = rows[name]
                        self.assertEqual(row["model"], "modelo-pago")
                        self.assertEqual(row["rate"], PAID)
                        self.assertIs(row["provider_valid"], provider is not None)
                        self.assertEqual(row["provider"], provider)
                        self.assertEqual(row["rate_state"],
                                         "verified_rate" if provider else "unverified_rate")
                        self.assertEqual(row["reason"], reason)

            # Atlas se lee en el primer periodo y Nara en el segundo, en el
            # tramo común 30..40 donde ambos están vigentes con el proveedor.
            before_a, before_b = deepcopy(view(35, 0, 40)), deepcopy(view(35, 30, 60))
            self.assertEqual(before_a["Atlas"], before_b["Nara"])
            rows_a, rows_b = view(35, 0, 40), view(35, 30, 60)
            self.assertIsNot(rows_a["Atlas"]["rate"], rows_a["Nara"]["rate"])
            self.assertIsNot(rows_a["Atlas"]["rate"], rows_b["Nara"]["rate"])
            self.assertIsNot(rows_a["Atlas"]["rate"], rates["modelo-pago"])
            self.assertIsNot(rows_a["Atlas"]["rate"], source["rate"])
            rows_a["Atlas"]["rate"]["output"] += 1
            rows_a["Atlas"]["rate"]["version"] = "alterada"
            rows_a["Atlas"]["provider"] = "Intruso"
            rows_a["Atlas"]["balance"] = "saldo"
            for row in (rows_a["Nara"], rows_b["Nara"], rows_b["Atlas"]):
                self.assertEqual(row["rate"], PAID)
                self.assertEqual(row["provider"], "Ficticio")
                self.assertEqual(row["balance"], catalogo.UNKNOWN_BALANCE)
            self.assertEqual((rates, source), original)
            # Futuras lecturas en ambos periodos, incluidas sus caducidades.
            self.assertEqual(view(35, 0, 40), before_a)
            self.assertEqual(view(35, 30, 60), before_b)
            self.assertEqual(view(40, 0, 40)["Atlas"]["reason"], "period_inactive")
            expired = view(50, 30, 60)["Nara"]
            self.assertEqual((expired["provider"], expired["rate_state"], expired["rate"]),
                             (None, "unverified_rate", PAID))
            self.assertEqual(expired["balance"], catalogo.UNKNOWN_BALANCE)
            self.assertEqual((rates, source), original)

    def test_desacople_de_la_politica_real(self):
        # La plantilla ficticia carece de claves de presupuesto o saldo del
        # proceso y sigue siendo comprobable: el ensayo no autoriza gasto.
        view = catalogo.applicable(rates={"modelo-libre": FREE}, **WINDOW)
        self.assertEqual(view["Atlas"]["balance"], catalogo.UNKNOWN_BALANCE)
        self.assertFalse(view["Atlas"]["authorizes_inference"])


if __name__ == "__main__":
    unittest.main()
