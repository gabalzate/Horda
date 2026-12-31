from pathlib import Path
import sys

from pruebas.portal_case import activation_tab, administrator, check, client, setup, submit


def run(directory):
    setup(directory)
    from django.contrib.auth import get_user_model
    from servidor.administracion.proyectos import activate

    browser, owner = administrator()
    outsider = get_user_model().objects.create_superuser(username="otro")
    def page(who, place):
        project = activate(user=who, question="¿Qué recorrido comparar?", context=place)
        return f"/gestion/p/{project.pk}/fundadores/"

    a, b, foreign = (page(owner, "Sauces"), page(owner, "Acacias"), page(outsider, "Pinos"))
    endpoint = a + "preferencias/"
    data = {}
    for i, name in enumerate(("Atlas", "Nara", "Vega", "Lira", "Iris")):
        data["model_" + name] = "qwen4-max"
        data["tokens_" + name] = str(123456 + i)
    for lang, heading, local in (("en", "Founder planning preferences", "Local simulation"),
                                 ("es", "Preferencias de planificación", "Ensayo local")):
        response = activation_tab(browser, lang).get(a)
        check.assertEqual(response.status_code, 200)
        html = response.content.decode()
        check.assertIn(heading, html)
        check.assertIn(local, html)
        for name, model in (("Atlas", "deepseek-v4-flash"), ("Nara", "qwen4-max")):
            options = html.split(f'name="model_{name}"', 1)[1].split('</select>', 1)[0]
            check.assertIn(f'value="{model}" selected', options)
        check.assertEqual(html.count('<option value="" selected>—</option>'), 3)
    check.assertEqual(browser.get(endpoint).status_code, 405)
    check.assertEqual(browser.post(endpoint, data).status_code, 403)
    check.assertEqual(submit(browser, endpoint, data).status_code, 302)
    for change in (dict(reasoning="high"), dict(tokens_Iris="0"), dict(tokens_Iris="1.5"),
                   dict(model_Atlas="unsupported"), dict(tokens_Nara=["1","2"])):
        check.assertEqual(submit(browser, endpoint, data | change).status_code, 400)
    check.assertEqual(submit(browser, foreign + "preferencias/", data).status_code, 403)
    check.assertNotIn('name="model_Nara"', browser.get(foreign).content.decode())
    html = browser.get(b).content.decode()
    for name in ("Atlas", "Nara", "Vega", "Lira", "Iris"):
        check.assertIn(f'name="tokens_{name}" value="{data["tokens_" + name]}"', html)
    check.assertEqual(html.count('value="qwen4-max" selected'), 5)
    check.assertNotIn('Modelo fijo de ejecución', html)
    check.assertIn('Previsión editable por turno: 123456', html)
    # El formulario anterior, sin esfuerzo, mantiene el valor del proveedor.
    check.assertIn('name="effort_Atlas"', html)
    check.assertNotIn('reasoning_effort', html)
    choices = ('none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max')
    for value in choices:
        check.assertIn(f'value="{value}"', html)
    planned = data | dict(effort_Atlas='high', effort_Nara='none', tokens_Atlas='1000000',
                          model_Atlas='deepseek-v4-flash', tokens_Nara='1000000')
    check.assertEqual(submit(browser, endpoint, planned).status_code, 302)
    for invalid in ('HIGH', 'unsupported', ['low', 'high']):
        check.assertEqual(submit(browser, endpoint, planned | dict(effort_Atlas=invalid)).status_code, 400)
    from html import unescape
    import json
    for lang, total in [('es', '42,000000'), ('en', '42.000000')]:
        response = activation_tab(browser, lang).get(b)
        check.assertEqual(response.status_code, 200)
        body = response.content.decode()
        check.assertIn(total, body)
        check.assertIn('Créditos por millón de tokens' if lang == 'es' else 'Credits per million tokens', body)
        for price in ('10.5', '0.21', '42', '70.65', '3.55', '212'):
            check.assertIn(f'<strong>{price.replace(".", ",") if lang == "es" else price}</strong>', body)
        for name, effort in [('Atlas', 'high'), ('Nara', 'none')]:
            preview = body.split(f'<code data-preview="{name}">', 1)[1].split('</code>', 1)[0]
            wire = json.loads(unescape(preview))
            check.assertEqual(wire['model'], planned['model_' + name])
            check.assertEqual(wire['reasoning_effort'], effort)
            check.assertEqual(wire['max_tokens'], 1024)
            check.assertNotIn('Sauces', preview)
            check.assertNotIn('Acacias', preview)
    browser.logout()
    fresh = client()
    fresh.force_login(owner)
    check.assertIn('value="1000000"', fresh.get(b).content.decode())
    from servidor.administracion.preferencias_fundadores import plan_titular
    check.assertEqual(plan_titular(owner), {
        n: dict(model=planned['model_' + n], effort=planned.get('effort_' + n, ''),
                tokens=int(planned['tokens_' + n])) for n in ('Atlas', 'Nara', 'Vega', 'Lira', 'Iris')
    })
    check.assertEqual(plan_titular(outsider), {})
    other = client()
    other.force_login(outsider)
    check.assertNotIn('value="123456"', other.get(foreign).content.decode())


if __name__ == "__main__":
    run(Path(sys.argv[1]))
