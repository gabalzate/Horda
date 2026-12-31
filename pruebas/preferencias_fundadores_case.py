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
        for name in ('Vega', 'Lira', 'Iris'):
            options = html.split(f'name="model_{name}"', 1)[1].split('</select>', 1)[0]
            check.assertIn('value="" selected', options)
        for model in ('gemma4', 'qwen4-35b-a3b'):
            label = 'included with subscription' if lang == 'en' else 'incluido con suscripción'
            check.assertIn(f'{model} ({label})', html)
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
    planned['tokens_Iris'] = str(2**63 - 1)
    check.assertEqual(submit(browser, endpoint, planned).status_code, 302)
    for invalid in ('HIGH', 'unsupported', ['low', 'high']):
        check.assertEqual(submit(browser, endpoint, planned | dict(effort_Atlas=invalid)).status_code, 400)
    from html import unescape
    import json
    for lang in ('es', 'en'):
        response = activation_tab(browser, lang).get(b)
        check.assertEqual(response.status_code, 200)
        body = response.content.decode()
        section = body.split('name="model_Atlas"', 1)[0].rsplit('<section', 1)[1] + body.split('name="model_Atlas"', 1)[1].split('</section>', 1)[0]
        check.assertIn('2000000 tokens', section)
        check.assertIn('Una intervención de cada uno' if lang == 'es' else 'One turn each', section)
        check.assertIn('puede generar cargos' if lang == 'es' else 'may incur charges', section)
        for obsolete in ('créditos', 'credits', 'model-guide', '42,000000', '42.000000'):
            check.assertNotIn(obsolete, section.lower())
        for name in ('Atlas', 'Nara', 'Vega', 'Lira', 'Iris'):
            preview = body.split(f'<code data-preview="{name}">', 1)[1].split('</code>', 1)[0]
            wire = json.loads(unescape(preview))
            check.assertEqual(wire['model'], planned['model_' + name])
            check.assertEqual(wire.get('reasoning_effort'), planned.get('effort_' + name))
            check.assertEqual(wire['max_tokens'], int(planned['tokens_' + name]))
            label = ('no es un presupuesto real de salida' if lang == 'es' else
                     'not an actual output budget')
            check.assertIn(label, body.split(f'<code data-preview="{name}">')[0].rsplit('<details>', 1)[1])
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
    pair = {k: v for k, v in planned.items() if k.endswith(('_Atlas', '_Nara'))}
    pair['model_Atlas'] = 'gemma4'
    for name in ('Vega', 'Lira', 'Iris'):
        select = body.split(f'name="model_{name}"', 1)[1].split('</select>', 1)[0]
        check.assertIn('<option value="">', select)
        check.assertNotIn(f'required name="model_{name}"', body)
        check.assertNotIn(f'required min="1" step="1" name="tokens_{name}"', body)
    for payload in (planned | pair | dict(model_Vega='', effort_Vega='high', model_Lira='', model_Iris=''), pair):
        check.assertEqual(submit(fresh, endpoint, payload).status_code, 302)
        saved = plan_titular(owner)
        check.assertEqual(set(saved), {'Atlas', 'Nara'})
        for lang, notices in [('es', ('máximo acumulado', 'tarifas y cobertura', 'capacidades')),
                              ('en', ('cumulative token cap', 'rates and coverage', 'capabilities'))]:
            body = activation_tab(fresh, lang).get(b).content.decode()
            for notice in notices:
                check.assertIn(notice, body)
            check.assertNotIn('for planning only' if lang == 'en' else 'solo sirve para planificación', body)
        check.assertIn('value="gemma4" selected', body)
        check.assertNotIn('data-preview="Atlas"', body)
        for name in ('Vega', 'Lira', 'Iris'):
            check.assertNotIn(f'data-preview="{name}"', body)
            check.assertIn(f'name="tokens_{name}" value=""', body)
            options = body.split(f'name="model_{name}"', 1)[1].split('</select>', 1)[0]
            check.assertIn('value="" selected', options)
        for change in (dict(model_Nara=''), dict(model_Iris='invalid'),
                       dict(model_Iris='hy4', tokens_Iris='-1'), dict(model_Iris=['', ''])):
            check.assertEqual(submit(fresh, endpoint, pair | change).status_code, 400)
            check.assertEqual(plan_titular(owner), saved)
    grouped = pair | dict(tokens_Atlas='9.223.372.036.854.775.807')
    check.assertEqual(submit(fresh, endpoint, grouped).status_code, 302)
    saved = plan_titular(owner)
    check.assertEqual(saved['Atlas']['tokens'], 2**63 - 1)
    for invalid in ('9.223.372.036.854.775.808', '12.34', '1,000', '1..234', '0.000'):
        check.assertEqual(submit(fresh, endpoint, grouped | dict(tokens_Atlas=invalid)).status_code, 400)
        check.assertEqual(plan_titular(owner), saved)
    check.assertEqual(body.count('data-founder-tokens name="tokens_') +
                      body.count('data-founder-tokens pattern='), 5)
    check.assertEqual(body.count('data-founder-tokens'), 25)  # 5 previsiones, 18 topes y 2 selectores JS.
    check.assertEqual(plan_titular(outsider), {})
    other = client()
    other.force_login(outsider)
    check.assertNotIn('value="123456"', other.get(foreign).content.decode())


if __name__ == "__main__":
    run(Path(sys.argv[1]))
