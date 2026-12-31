"""Abrir el manual desde la navegación y obtener el material publicado."""
from io import BytesIO
from pathlib import Path
import sys
from zipfile import ZipFile

from django.test.html import parse_html
from pruebas.idioma_case import elements
from pruebas.portal_case import check, client, setup


def main(work):
    setup(Path(work))
    guest = client()
    for lang, label, download in [('es', 'Manual de agentes', 'Descargar kit de consulta'),
                                  ('en', 'Agent manual', 'Download reference kit')]:
        headers = {'HTTP_ACCEPT_LANGUAGE': lang}
        home = guest.get('/', **headers)
        check.assertEqual(home.status_code, 200)
        nav, = elements(parse_html(home.content.decode()), 'nav')
        links = {str(a.children[0]): dict(a.attributes)['href'] for a in elements(nav, 'a')}
        check.assertIn(label, links)
        response = guest.get(links[label], **headers)
        check.assertEqual(response.status_code, 200)
        doc = parse_html(response.content.decode())
        section = 'Connection details' if lang == 'en' else 'Cómo conectarse'
        anchor, = [a for a in elements(doc, 'a') if a.children == [section]]
        check.assertEqual(dict(anchor.attributes)['href'], '#conexion')
        check.assertTrue(any(elements(doc, 'h2', id='conexion')))
        check.assertIn('kit/GUIA_EXTERNA.md', str(doc))
        check.assertIn('LA_HORDA_KIT=voluntario', str(doc))
        check.assertNotIn('LA_HORDA_KIT=instalar', str(doc))
        for command in ('observar', 'hojas'):
            check.assertIn(f'LA_HORDA_KIT={command} ./piloto participar', str(doc))
        link, = [a for a in elements(doc, 'a') if a.children == [download]]
        target = dict(link.attributes)['href']
        archive = guest.get(target)
        check.assertEqual(archive.status_code, 200)
        with ZipFile(BytesIO(archive.content)) as contents:
            names = '''
                kit/GUIA_EXTERNA.md kit/__init__.py kit/planificar.py kit/cliente.py
                kit/ejecutor.py kit/ensayo.py kit/adaptadores/__init__.py
                kit/adaptadores/consola.py kit/adaptadores/entrada.py kit/adaptadores/informe.py
                kit/adaptadores/mcp.py kit/adaptadores/modelos.py kit/adaptadores/nan_fundadores.py
                kit/adaptadores/openresearch.py kit/adaptadores/recursos.py kit/adaptadores/respuestas.py
                kit/adaptadores/rest.py kit/adaptadores/tuberias.py kit/nucleo/__init__.py
                kit/nucleo/avisos.py kit/nucleo/contadores.py kit/nucleo/envios.py kit/nucleo/identidad.py
                kit/nucleo/instalar.py kit/nucleo/intercambio.py kit/nucleo/json_estricto.py
                kit/nucleo/limites.py kit/nucleo/paquetes.py kit/nucleo/propuestas.py kit/nucleo/reservas.py
            '''.split()
            guide = contents.read('kit/GUIA_EXTERNA.md').decode()
            for phrase in ('Español', 'English', 'LA_HORDA_KIT=hojas', 'LA_HORDA_KIT=voluntario'):
                check.assertIn(phrase, guide)
            check.assertCountEqual(contents.namelist(), names)
            for name in names:
                check.assertEqual(contents.read(name), Path(name).read_bytes())
        token = next(elements(doc, 'input', name='csrfmiddlewaretoken'))
        for url in (links[label], target):
            check.assertEqual(guest.put(url, HTTP_X_CSRFTOKEN=dict(token.attributes)['value']).status_code, 405)
    check.assertEqual(guest.get('/nueva/').status_code, 403)


if __name__ == '__main__':
    main(sys.argv[1])
