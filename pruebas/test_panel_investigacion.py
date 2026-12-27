# La Horda | P13 · Panel de investigación en la vista administrativa.
#
# Un proceso hijo configura Django con SQLite temporal y LocMemCache, crea un
# proyecto ficticio con el formulario del portal y lee la vista administrativa
# en cada etapa. El transporte del panel es el cliente local de Django.
# La prueba cubre la lectura de movimientos ficticios. Toda conexión de red
# queda sustituida por un registro que falla y debe terminar vacío.
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]

CHILD = r'''
import hashlib, json, pathlib, re, socket, sys, time, traceback
from html.parser import HTMLParser
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

ROOT, TMP = map(pathlib.Path, sys.argv[1:3])
sys.path.insert(0, str(ROOT))

network = []
def forbidden(*args, **kwargs):
    network.append('connect')
    raise OSError('Red desactivada en la prueba')
socket.socket.connect = socket.socket.connect_ex = socket.create_connection = forbidden

from django.conf import settings
apps = sorted({'.'.join(path.parent.relative_to(ROOT).parts)
               for path in (ROOT / 'servidor').rglob('models.py')})
settings.configure(
    DEBUG=False, SECRET_KEY='ficticio', ALLOWED_HOSTS=['testserver'], ROOT_URLCONF='servidor.urls',
    INSTALLED_APPS=['django.contrib.contenttypes', 'django.contrib.auth', 'django.contrib.sessions',
                    'django.contrib.messages', 'django.contrib.staticfiles', *apps],
    DATABASES={'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': str(TMP / 'panel.sqlite3')}},
    CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'panel'}},
    DEFAULT_AUTO_FIELD='django.db.models.BigAutoField', USE_TZ=True, TIME_ZONE='UTC',
    LANGUAGE_CODE='es', LANGUAGES=[('es', 'Español'), ('en', 'English')],
    LOCALE_PATHS=[str(path) for path in (ROOT / 'servidor').rglob('locale') if path.is_dir()],
    STATIC_URL='/static/', LOGIN_URL='login', LOGIN_REDIRECT_URL='home', LOGOUT_REDIRECT_URL='home',
    PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'],
    MIDDLEWARE=['django.contrib.sessions.middleware.SessionMiddleware',
                'django.middleware.locale.LocaleMiddleware',
                'django.middleware.common.CommonMiddleware',
                'django.middleware.csrf.CsrfViewMiddleware',
                'django.contrib.auth.middleware.AuthenticationMiddleware',
                'django.contrib.messages.middleware.MessageMiddleware'],
    TEMPLATES=[{'BACKEND': 'django.template.backends.django.DjangoTemplates', 'APP_DIRS': True,
                'DIRS': [str(path) for path in (ROOT / 'servidor' / 'templates',) if path.is_dir()],
                'OPTIONS': {'context_processors': [
                    'django.template.context_processors.request',
                    'django.template.context_processors.i18n',
                    'django.contrib.auth.context_processors.auth',
                    'django.contrib.messages.context_processors.messages']}}])
import django
django.setup()
from django.core.management import call_command
call_command('migrate', run_syncdb=True, verbosity=0)

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.template.loader import render_to_string
from django.test import Client
from django.utils.translation import override
from servidor.administracion import activacion_real, actividad
from servidor.administracion.models import Project
from servidor.agentes import catalogo, presupuesto_real
from servidor.investigacion.acciones import append, editing, timeline

SECRETS = ('ORIGINAL-PRIVADO-UNO', 'ORIGINAL-PRIVADO-DOS')
CONTROLS = ('id="conexion-fundadores"','data-ronda=', '/real/conectar/', '/real/iniciar/', '/fundadores/#modo-real')
AGENTS = {name: hashlib.sha256(name.encode()).hexdigest() for name in catalogo.FOUNDERS}
ATLAS, NARA = AGENTS['Atlas'], AGENTS['Nara']


class Form(HTMLParser):
    """Valores que enviaría un navegador desde el formulario con esa acción."""
    def __init__(self, action):
        super().__init__()
        self.action, self.inside, self.data = action, False, {}
        self.select = self.area = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'form':
            self.inside = attrs.get('action') == self.action
        elif not self.inside:
            return
        elif tag == 'input' and attrs.get('name'):
            kind = attrs.get('type', 'text')
            if kind not in ('submit', 'button') and (kind not in ('checkbox', 'radio') or 'checked' in attrs):
                self.data[attrs['name']] = attrs.get('value') or ''
        elif tag == 'textarea':
            self.area = attrs['name']
            self.data[self.area] = ''
        elif tag == 'select':
            self.select = attrs['name']
        elif tag == 'option' and self.select:
            if self.select not in self.data or 'selected' in attrs:
                self.data[self.select] = attrs.get('value', '')

    def handle_data(self, data):
        if self.area:
            self.data[self.area] += data

    def handle_endtag(self, tag):
        if tag == 'form':
            self.inside = False
        elif tag == 'textarea':
            self.area = None
        elif tag == 'select':
            self.select = None


def form(html, action):
    parser = Form(action)
    parser.feed(html)
    return parser.data


def expect(condition, detail=''):
    if not condition:
        raise AssertionError(detail)


def session(user=None):
    client = Client(enforce_csrf_checks=True)
    if user:
        client.force_login(user)
    return client


users = get_user_model().objects
owner = users.create_superuser(username='titular', password='ficticia', email='titular@example.invalid')
other = users.create_superuser(username='otro', password='ficticia', email='otro@example.invalid')
portal = session(owner)
state = {}


def page(*, transporte=portal.get, **query):
    response = transporte(state['url'], query)
    expect(response.status_code == 200, response.status_code)
    return response.content.decode()


def founders(html):
    match = re.search(r'<section[^>]*id="fundadores".*?data-fin-fundadores="\d+"', html, re.S)
    expect(match, 'Falta la sección de fundadores')
    return match[0]


def cut(html):
    return int(re.search(r'data-corte="(\d+)"', founders(html))[1])


def script(html, name):
    return json.loads(re.search(r'<script id="%s"[^>]*>(.*?)</script>' % name, html, re.S)[1])


def online(html):
    return dict(re.findall(r'data-perfil="(\w+)" data-conectado="([01])"', html))


def neutral(events, *numbers):
    """El flujo conserva la posición sin anunciar la apertura o el comentario no acreditado."""
    for number in numbers:
        item, = [event for event in events if event['orden'] == number]
        expect(item['ultimaActividad'] == dict(es='Movimiento', en='Movement'), item)
        expect(item['fase'] == dict(es='movimiento', en='movement'), item)
        expect(item['actor'] is None and 'apuntes' not in item and 'bloqueo' not in item, item)


def record(kind, actor, data, reason='Movimiento ficticio'):
    with editing(state['project'].pk) as project:
        return append(project, project.root_id, kind=kind, actor_id=actor, reason=reason, data=data).sequence


# No publicar una apertura vacía, una respuesta O07 incompleta ni una hoja
# inexistente en el grafo del portal. El transporte de lectura aporta esos
# metadatos al panel, sin activar el motor. El servidor sigue asignando el
# proyecto, el evento y los cortes de cada lectura en la base privada.
read_rows = actividad._research_rows


def panel_transport(project, cut):
    yield from read_rows(project, cut)
    rows = timeline(project.pk, until=cut).filter(kind__startswith='panel.')
    for n, kind, *fields in actividad._research_fields(rows):
        yield n, kind.removeprefix('panel.'), *fields


def setup():
    data = form(portal.get('/nueva/').content.decode(), '/nueva/')
    data['question'] = 'Pregunta ficticia del panel'
    response = portal.post('/nueva/', data)
    expect(response.status_code == 302, response.status_code)
    state['project'] = project = Project.objects.select_related('root').get()
    state['url'] = f'/gestion/p/{project.pk}/'


def connection():
    before = page()
    expect(online(before) == {'Atlas': '0', 'Nara': '0'}, online(before))
    now = int(time.time())
    activacion_real.registrar_presencia(
        [dict(name=name, model=model, agent_id=AGENTS[name], expires_at=now + 240)
         for name, model in presupuesto_real.perfiles().items()], identidades=AGENTS, now=now)
    after = page()
    expect(online(after) == {'Atlas': '1', 'Nara': '1'}, online(after))
    expect(cut(after) == cut(before), 'Consultar la presencia no debe mover el corte')
    expect(ATLAS not in after and NARA not in after, 'La identidad acreditada llegó a la página')
    kinds = set(timeline(state['project'].pk).values_list('kind', flat=True))
    expect(not kinds & {'real.config', 'real.intent', 'real.permit'}, kinds)


def disconnect():
    before = page()
    cache.delete(activacion_real.PRESENCE_KEY + ':Nara')
    after = page()
    expect(online(before) == {'Atlas': '1', 'Nara': '1'}, online(before))
    expect(online(after) == {'Atlas': '1', 'Nara': '0'}, online(after))
    expect(cut(after) == cut(before), 'La pérdida de presencia movió el corte')
    expect(script(after, 'actividad-feed') == script(before, 'actividad-feed'))


def closed():
    project = state['project']
    if not timeline(project.pk, event_id=project.root_id).filter(kind='round.start').exists():
        record('round.start', project.root.author_id, {})
    state['originals'] = {}
    for actor, secret in zip((ATLAS, NARA), SECRETS):
        state['originals'][actor] = record('round.initial', actor, dict(proposal=dict(schema_version=2, answer=secret)))
        fragment = founders(page())
        expect(fragment.count('Original cerrado') == len(state['originals']), fragment)
        expect(secret not in fragment and actor not in fragment, 'Depósito sin abrir')
    html = page()
    state['closed'] = cut(html)
    section = founders(html)
    expect(section.count('data-tipo="proposal"') == 2 and section.count('Original cerrado') == 2, section)
    expect('data-abierta="0"' in section, section)
    for private in (*SECRETS, ATLAS, NARA):
        expect(private not in html, 'Dato del original cerrado en la vista')


def permissions():
    project = state['project']
    visitor = session()
    denied = visitor.get(state['url'])
    expect(denied.status_code in (302, 403), denied.status_code)
    public = visitor.get(f'/p/{project.pk}/')
    expect(public.status_code == 200, public.status_code)
    stranger = session(other)
    foreign = stranger.get(state['url'])
    expect(foreign.status_code == 403, foreign.status_code)
    for response in (denied, public, foreign, stranger.get(f'/p/{project.pk}/')):
        body = response.content.decode()
        for private in (*SECRETS, *CONTROLS, ATLAS, NARA):
            expect(private not in body, private)
    # Ocultar el enlace no basta. El servidor también rechaza la acción.
    stranger.get('/nueva/')
    token = stranger.cookies['csrftoken'].value
    response = stranger.post(f'/gestion/p/{project.pk}/real/conectar/', dict(csrfmiddlewaretoken=token))
    expect(response.status_code == 403, response.status_code)
    expect(not timeline(project.pk).filter(kind='real.config').exists(), 'Otro titular guardó una conexión')


def opened():
    record('panel.round.reveal', state['project'].root.author_id, {})
    html = page()
    section = founders(html)
    expect('data-abierta="1"' in section and section.count('Original abierto') == 2, section)
    expect('Original cerrado' not in section and ATLAS in section and NARA in section, section)
    expect(cut(html) > state['closed'], cut(html))


def critique():
    for actor, original, action, reason in ((NARA, ATLAS, 'refutar', 'Disenso ficticio visible'),
                                            (ATLAS, NARA, 'ampliar', 'Ampliación ficticia visible')):
        target = state['originals'][original]
        record('panel.round.comment', actor, dict(target=target, action=action, reason=reason, evidence='Ficticia'), reason)
    section = founders(page())
    dissent = re.findall(r'<li data-tipo="dissent">.*?</li>', section, re.S)
    expect(len(dissent) == 1 and 'Disenso ficticio visible' in dissent[0] and NARA in dissent[0], section)
    comments = re.findall(r'<li data-tipo="critique">.*?</li>', section, re.S)
    expect(len(comments) == 1 and 'Ampliación ficticia visible' in comments[0], section)
    for row, original in ((dissent[0], ATLAS), (comments[0], NARA)):
        expect(f"→ #{state['originals'][original]}" in row and 'Evidencia · Ficticia' in row, row)


def change_language(html, language, query):
    selector = form(html, '/idioma/')
    destination = urlsplit(selector['next'])
    expect(destination.path == state['url'], destination)
    params = parse_qs(destination.query)
    expect(all(params.get(k) == [v] for k, v in query.items()), params)
    response = portal.post('/idioma/', dict(selector, language=language))
    expect(response.status_code == 302, response.status_code)
    target = urlsplit(response['Location'])
    expect(target.path == destination.path and parse_qs(target.query) == params, target)
    result = portal.get(response['Location'])
    expect(result.status_code == 200, result.status_code)
    return result.content.decode()


def language_branch_time():
    query = dict(desde='1', pregunta='P1')
    spanish = page(**query)
    english = change_language(spanish, 'en', query)
    for html, language in ((spanish, 'es'), (english, 'en')):
        expect(f'data-idioma="{language}"' in founders(html), language)
        expect(script(html, 'actividad-pregunta') == 'P1', language)
    expect(cut(spanish) == cut(english), 'El idioma cambió el corte')
    expect(script(spanish, 'actividad-feed') == script(english, 'actividad-feed'), 'El idioma cambió el historial')
    for html, labels in ((english, ('Opened original', 'Dissent · Refutes', 'Critique · Extends',
                                    'Offer published', 'Founder connection')),
                         (spanish, ('Original abierto', 'Disenso · Refuta', 'Crítica · Amplía',
                                    'Oferta publicada', 'Conexión de los fundadores'))):
        for label in labels:
            expect(label in html, label)
    # El corte anterior a la apertura sigue cerrado, también en inglés.
    history = dict(query, hasta=str(state['closed']))
    past = page(**history)
    section = founders(past)
    expect(cut(past) == state['closed'] and section.count('Sealed original') == 2, section)
    expect(ATLAS not in section and NARA not in section and 'Dissent' not in section, section)
    expect('id="conexion-fundadores"' not in past, 'La presencia actual no pertenece a un corte histórico')
    back = change_language(past, 'es', history)
    expect(cut(back) == state['closed'] and founders(back).count('Original cerrado') == 2)
    expect('id="actividad-viva"' not in back and 'id="conexion-fundadores"' not in back)


def offer():
    before = cut(page())
    record('panel.market.publish', state['project'].root.author_id, dict(
        task_id='leaf-ficticia', task_version='t1', target_version='V1', question_id='P1', leaf_cut=before,
        skill='analisis', role='research', estimated_minutes=30, estimated_tokens=1000, slots=1))
    section = founders(page())
    offers = re.findall(r'<li data-tipo="offer">.*?</li>', section, re.S)
    expect(len(offers) == 1 and 'Oferta publicada' in offers[0] and 'leaf-ficticia · t1' in offers[0], section)


def stored_round():
    """Contrastar la consulta de producción directamente, sin el transporte del HTML."""
    project = state['project']
    nodes = {'P1': {'event_id': project.root_id}}

    def entries(cut):
        return actividad.research_rounds(project, cut, nodes)[0]['entries']

    def fragment(cut, user, language):
        with override(language):
            panel = actividad.research_panel(project, user, cut, nodes, lambda q, n: None, live=False)
            return render_to_string('portal/control.html#research_rounds',
                                    dict(board=dict(research=panel), lang=language)).strip()

    first = state['closed']
    expect(all(not row['actor'] for row in entries(first)))
    opened_at = record('round.reveal', project.root.author_id, {})
    expect([row['actor'] for row in entries(opened_at)] == [ATLAS, NARA])
    record('round.comment', ATLAS, dict(action='corregir', target=state['originals'][NARA],
                                         reason='Corrección ficticia', evidence='Dato A'))
    comment = record('round.comment', NARA, dict(action='refutar', target=state['originals'][ATLAS],
                                                  reason='Disenso ficticio', evidence='Dato B'))
    auction = record('market.publish', project.root.author_id, dict(
        task_id='leaf-diferida', task_version='t1', leaf_cut=comment, visible_from=comment + 2))
    expect([row['type'] for row in entries(auction)] == ['proposal', 'proposal', 'critique', 'dissent'])
    visible = record('round.comment', NARA, dict(action='refutar', target=state['originals'][NARA],
                                                  reason='Autocrítica descartada'))
    expect([row['type'] for row in entries(visible)] == ['proposal', 'proposal', 'critique', 'dissent', 'offer'])
    expect(entries(visible)[-1]['number'] == visible)
    for lang, labels in (('es', ('Original abierto', 'Crítica · Corrige', 'Disenso · Refuta', 'Oferta publicada')),
                         ('en', ('Opened original', 'Critique · Corrects', 'Dissent · Refutes', 'Offer published'))):
        html = fragment(visible, owner, lang)
        expect(html.count(labels[0]) == 2 and all(label in html for label in labels), html)
        expect(not fragment(visible, other, lang), 'Detalle de una ronda ajena')
    new = record('round.initial', NARA, dict(proposal=dict(answer='Nuevo original cerrado')))
    proposals = [row for row in entries(new) if row['type'] == 'proposal']
    expect(len(proposals) == 1 and proposals[0]['actor'] is None and proposals[0]['href'] is None)
    expect(all(not row['actor'] for row in entries(first)))


def branch_links():
    """Al elegir P1 con el mismo corte, las fichas deben recordar la nueva selección."""
    from html import unescape

    project = state['project']
    whole = page(desde='1')
    selected = page(desde='1', pregunta='P1')
    expect(cut(whole) == cut(selected))
    saved = portal.session['activity_periods']
    for html, branch in ((whole, ''), (selected, 'P1')):
        section = founders(html)
        expect(f'data-rama="{branch}"' in section and 'data-desde="1"' in section)
        links = re.findall(r'<li data-tipo="proposal">[^<]*<a href="([^"]+)"', section)
        expect(len(links) == 2, 'Faltan las dos fichas tras la apertura')
        for href in links:
            params = parse_qs(urlsplit(unescape(href)).query)
            expect('desde' not in params and 'hasta' not in params)
            key, = params['panel']
            pk, period = saved[key]
            expect(pk == project.pk and period['desde'] == 1 and period.get('pregunta', '') == branch)


def observatory():
    """La consulta en vivo del ensayo no prepara ni lee el permiso real."""
    project = state['project']
    query = dict(desde='1', pregunta='P1', consumo='semana')
    with patch('servidor.administracion.fundadores.real_info',
               side_effect=AssertionError('Diagnóstico de permiso sin configuración')):
        html = page(**query)
    expect('id="observatorio"' in html and 'id="actividad-viva"' in html)
    expect(script(html, 'actividad-pregunta') == 'P1')
    expect(script(html, 'actividad-corte') == cut(html))
    connection = re.search(r'<div id="conexion-fundadores"[^>]+>', html)
    expect(connection, 'Falta la conexión en la consulta en vivo')
    for name, value in dict(proyecto=project.pk, idioma='es', corte=cut(html), perfiles=2).items():
        expect(f'data-{name}="{value}"' in connection[0], name)
    expect(online(html) == {'Atlas': '1', 'Nara': '0'})
    # La presencia de hoy no debe consultarse al volver a un periodo cerrado.
    history = dict(query, hasta=str(state['closed']))
    with patch.object(activacion_real, 'presencia', side_effect=AssertionError('Latido en el histórico')):
        past = page(**history)
        english = change_language(past, 'en', history)
        back = change_language(english, 'es', history)
    for body in (past, english, back):
        expect('id="observatorio"' in body and 'id="actividad-viva"' not in body)
        expect('id="conexion-fundadores"' not in body)
        expect(cut(body) == state['closed'])
        expect(not any(secret in body for secret in (*SECRETS, ATLAS, NARA)))


def panel_return_owner():
    """Una referencia de sesión no otorga el enlace de retorno a otro titular."""
    from django.test import RequestFactory

    project = state['project']
    request = RequestFactory().get('/p/' + str(project.pk) + '/')
    request.session = {}
    query = dict(pregunta='P1', desde=1, hasta=state['closed'])
    key = actividad.remember_panel(request, project, query)
    request.GET = {'panel': key}
    for user in (other, owner):
        request.user = user
        context = {'position_query': {'pregunta': 'P1'}}
        actividad.panel_return(request, project, context)
        if user == other:
            expect(context == {'position_query': {'pregunta': 'P1'}}, context)
        else:
            url = urlsplit(context['panel_url'])
            expect(url.path == state['url'] and url.fragment == 'observatorio')
            expect(parse_qs(url.query) == {k: [str(v)] for k, v in query.items()})
            expect(context['position_query']['panel'] == key)


def isolated_round():
    """No abrir dos veces al mismo autor ni publicar motivos sin destino válido."""
    project = state['project']
    nodes = {'P1': {'event_id': project.root_id}}
    def entries(cut):
        return [entry for row in actividad.research_rounds(project, cut, nodes)
                for entry in row['entries'] if entry['type'] != 'offer']

    # Una decisión aislada del ensayo ya figura en el observatorio.
    decision = (1, 'tree.decision', project.root.author_id, 'P1', project.root_id,
                None, None, 'atomic', *([None] * 9))
    with patch.object(actividad, '_research_rows', return_value=[decision]):
        expect(not entries(1), 'La decisión sola se presentó como una ronda')

    record('round.start', project.root.author_id, {})
    for _ in range(2):
        record('round.initial', ATLAS, dict(proposal=dict(answer='Depósito aislado')))
    invalid = record('round.reveal', project.root.author_id, {})
    sealed = entries(invalid)
    expect(len(sealed) == 2 and all(not row['actor'] and not row['href'] for row in sealed))
    record('round.start', project.root.author_id, {})
    first = record('round.initial', ATLAS, dict(proposal=dict(answer='Propuesta A')))
    record('round.initial', NARA, dict(proposal=dict(answer='Propuesta B')))
    record('round.reveal', project.root.author_id, {})
    for extra in ({}, {'target': state['originals'][ATLAS]}, {'target': first, 'action': 'otra'}):
        comment = dict(action='refutar', reason='Motivo descartado', evidence='Dato descartado')
        comment.update(extra)
        number = record('round.comment', NARA, comment)
        expect([row['type'] for row in entries(number)] == ['proposal', 'proposal'])
    valid = record('round.comment', NARA, dict(
        action='refutar', target=first, reason='Disenso vigente', evidence='Dato vigente'))
    expect(entries(valid)[-1]['detail'] == 'Disenso vigente')
    expect(entries(invalid) == sealed)


def pilot_connection():
    """El latido cambia solo la conexión, incluso con la misma rama y periodo."""
    query = dict(pregunta='P1', desde='0', consumo='semana')
    profiles = [dict(name=name, model=model, agent_id=AGENTS[name], expires_at=int(time.time()) + 60)
                for name, model in presupuesto_real.perfiles().items()]
    with patch.object(activacion_real, 'presencia', side_effect=[[], profiles, []]) as presence:
        pages = [page(transporte=portal.get, **query) for _ in range(3)]
    expect(presence.call_count == 3)
    expect(len({cut(body) for body in pages}) == 1)
    expect([online(body) for body in pages] == [
        {'Atlas': '0', 'Nara': '0'}, {'Atlas': '1', 'Nara': '1'}, {'Atlas': '0', 'Nara': '0'}])
    for i, body in enumerate(pages):
        box = re.search(r'<div id="conexion-fundadores".*?</div>', body, re.S)[0]
        expect(('fundadores/#modo-real' in box) == (i == 1), box)
        expect('Sin conectar' not in box and ATLAS not in box and NARA not in box)
        expect('id="observatorio"' in body and 'id="actividad-viva"' in body)
        expect(script(body, 'actividad-feed') == script(pages[0], 'actividad-feed'))
        expect('data-consumo="semana"' in founders(body) and 'data-rama="P1"' in founders(body))
        expect(founders(body) == founders(pages[0]), 'El latido cambió los hitos o sus enlaces')


def configured_connection():
    """Un diagnóstico incompleto retira la presencia conservando el acceso del titular."""
    project = state['project']
    profiles = [dict(name=name, model=model, online=True, agent_id=AGENTS[name], limit=1000)
                for name, model in presupuesto_real.perfiles().items()]
    states = [dict(active=False, profiles=items, reason_text='', permit={'private': 'privado'})
              for items in (profiles, [])]
    with patch.object(actividad, 'timeline') as history, patch(
            'servidor.administracion.fundadores.real_info', side_effect=states) as status:
        history.return_value.filter.return_value.exists.return_value = True
        for expected in (True, False):
            result = actividad._panel_connection(project, owner, 1)
            expect(result['manage'] and len(result['profiles']) == 2)
            expect(all(set(p) == {'name', 'model', 'online'} and p['online'] is expected
                       for p in result['profiles']))
            expect('permit' not in result)
        expect(actividad.research_panel(project, other, 1, {}, None, live=True) is None)
        expect(status.call_count == 2)


def selected_round():
    """Dos ramas con el mismo corte, otra versión y un comentarista ajeno."""
    project = state['project']
    nodes = {'P1': {'event_id': project.root_id}, 'P2': {'event_id': 'hija-ficticia'}}

    def row(n, kind, actor, question='P1', **data):
        event = data.pop('event', nodes[question]['event_id'])
        return (n, kind, actor, question, event, *(data.get(k) for k in (
            'action', 'reason', 'decision', 'visible_from', 'leaf_cut', 'task_id', 'task_version',
            'role', 'phase', 'planning_start', 'target', 'evidence')))

    rows = [
        row(1, 'round.initial', ATLAS),
        row(2, 'round.initial', NARA),
        row(3, 'round.reveal', project.root.author_id),
        row(4, 'round.comment', 'ajeno', action='refutar', target=1, reason='Texto ajeno'),
        row(5, 'round.comment', NARA, action='refutar', target=1, reason='Disenso de P1'),
        row(6, 'round.initial', ATLAS, 'P2'),
        row(7, 'round.initial', NARA, 'P2', visible_from=10),
        row(8, 'round.reveal', project.root.author_id, 'P2'),
        row(9, 'round.reveal', project.root.author_id, 'P2', event='anterior'),
        row(10, 'market.publish', ATLAS, 'P2', leaf_cut=9, task_id='oferta-hija', task_version='t1'),
    ]

    def read(branch):
        with patch.object(actividad, '_research_rows', return_value=rows):
            return actividad.research_panel(project, owner, 10, nodes, lambda q, n: f'/{q}/{n}',
                                            branch=branch, live=False)['rounds']

    root, child = read(None)
    expect(read('P1') == [root] and read('P2') == [child] and not read('P3'))
    expect(root['opened'] and [e['type'] for e in root['entries']] == ['proposal', 'proposal', 'dissent'])
    expect(root['entries'][-1]['detail'] == 'Disenso de P1')
    expect(not child['opened'] and [e['type'] for e in child['entries']] == ['proposal', 'proposal', 'offer'])
    expect(all(not e['actor'] and not e['href'] for e in child['entries'][:2]))
    rows.append(row(11, 'round.reveal', project.root.author_id, 'P2'))
    expect(read('P2') == [child], 'El corte anticipó una apertura futura')


def no_network():
    expect(not network, network)


def shared_read():
    """La ronda reutiliza la lectura del observatorio sin consultar otro corte."""
    project = state['project']
    nodes = {'P1': {'event_id': project.root_id}}
    closed = state['closed']
    rows = actividad._panel_movements(project, closed)
    expect([row.number for row in rows if row.kind == 'round.initial'] == list(state['originals'].values()))
    with patch.object(actividad, 'timeline', side_effect=AssertionError('Segunda lectura del proyecto')), \
            patch.object(activacion_real, 'presencia', return_value=[]) as presence:
        marks = list(actividad._milestone_rows(rows))
        panel = actividad.research_panel(project, owner, closed, nodes, None,
                                          live=True, branch='P1', movements=rows)
    presence.assert_called_once_with(project.pk, user=owner)
    expect(not any(row[1] == 'market.publish' or row[1].startswith('real.') for row in marks))
    expect([n for n, kind, *_ in marks if kind == 'round.initial'] == list(state['originals'].values()))
    entries = panel['rounds'][0]['entries']
    expect(len(entries) == 2 and all(not row['actor'] and not row['href'] for row in entries))
    expect(not any(secret in repr(rows) for secret in SECRETS), 'La consulta cargó un depósito')


def live_round_trip():
    """Mismo proyecto, rama y periodo antes y después de cambiar el idioma en vivo."""
    query = dict(desde='1', pregunta='P1', consumo='semana')
    spanish = page(transporte=portal.get, **query)
    english = change_language(spanish, 'en', query)
    back = change_language(english, 'es', query)
    for body in (spanish, english, back):
        section = founders(body)
        expect('data-rama="P1"' in section and 'data-desde="1"' in section and 'data-consumo="semana"' in section)
        expect(online(body) == online(spanish) and cut(body) == cut(spanish))
        expect(script(body, 'actividad-feed') == script(spanish, 'actividad-feed'))
        expect('data-entradas="5"' in section and 'data-abierta="1"' in section)
        expect(re.findall(r'<li data-tipo="(\w+)">', section) ==
               ['proposal', 'proposal', 'dissent', 'critique', 'offer'])
        expect(not any(secret in body for secret in SECRETS))
    expect('Evidence · Ficticia' in founders(english) and 'Evidencia · Ficticia' in founders(back))
    expect(founders(spanish) == founders(back))


def observatory_days():
    """El intervalo UTC es histórico incluso cuando incluye el último movimiento."""
    project = state['project']
    day = project.activated_at.date().isoformat()
    query = dict(pregunta='P1', fecha_desde=day, fecha_hasta=day, consumo='mes')
    with patch.object(activacion_real, 'presencia', side_effect=AssertionError('Presencia en histórico')):
        spanish = page(transporte=portal.get, **query)
        english = change_language(spanish, 'en', query)
        back = change_language(english, 'es', query)
    for html in (spanish, english, back):
        expect('id="observatorio"' in html and 'id="actividad-viva"' not in html)
        expect('id="conexion-fundadores"' not in html and 'id="actividad-feed"' not in html)
        expect('data-rama="P1"' in founders(html) and 'data-consumo="mes"' in founders(html))
        expect(cut(html) == cut(spanish))
        expect(not any(secret in html for secret in SECRETS))


def public_links():
    """El corte público es anterior a la apertura y solo permite volver a la ficha."""
    from html import unescape

    project = state['project']
    with patch.object(actividad, 'public_cut', return_value=(None, {1: project.activated_at})):
        html = page(transporte=portal.get, pregunta='P1', desde='1', consumo='semana')
    paths = re.findall(r'<li data-tipo="proposal">[^<]*<a href="([^"]+)"', founders(html))
    expect(len(paths) == 2)
    for path in paths:
        url = urlsplit(unescape(path))
        params = parse_qs(url.query)
        expect(url.fragment == 'ficha' and params['corte'] == ['1'], url)
        expect(params['pregunta'] == ['P1'] and 'desde' not in params and 'consumo' not in params)
        saved = portal.session['activity_periods'][params['panel'][0]]
        expect(saved == [project.pk, dict(pregunta='P1', desde=1, consumo='semana')], saved)


def deferred_opening():
    """El flujo y los hitos tampoco anticipan una apertura aplazada."""
    project = state['project']
    nodes = {'P1': {'event_id': project.root_id}}
    deposits = [r for r in actividad._panel_movements(project, state['closed']) if r.kind == 'round.initial']
    first, second = deposits
    n = second.number
    rows = deposits + [
        first._replace(number=n+1, kind='round.reveal', visible=n+3),
        second._replace(number=n+2, kind='round.comment', target=first.number,
                        action='refutar', reason='Texto prematuro'),
    ]
    group, = actividad.research_rounds(project, n+2, nodes, movements=rows)
    expect(not group['opened'] and len(group['entries']) == 2)
    expect(all(not row['actor'] and not row['href'] for row in group['entries']))
    expect(not list(actividad._founder_projection(actividad._milestone_rows(rows), lambda _: True)['milestones']))
    with patch.object(actividad, 'timeline') as transport:
        transport.return_value.filter.return_value.order_by.return_value.values_list.return_value = [
            (r.number, r.kind, r.actor, r.at, r.question, r.event_id, dict(visible_from=r.visible)) for r in rows]
        events = actividad.feed(project, n+2, 'P1')
    expect([item['orden'] for item in events] == [first.number, second.number, n+1, n+2])
    expect(all(item['actor'] is None for item in events))
    neutral(events, n+1, n+2)
    expect('Texto prematuro' not in repr(events))
    opened, = actividad.research_rounds(project, n+3, nodes, movements=rows)
    expect(opened['opened'] and [item['actor'] for item in opened['entries']] == [ATLAS, NARA])
    # Un tercer depósito con un corte ambiguo tampoco permite abrir solo dos.
    malformed = deposits + [first._replace(number=n+1, actor='tercero', visible=True),
                            first._replace(number=n+2, kind='round.reveal')]
    closed, = actividad.research_rounds(project, n+3, nodes, movements=malformed)
    expect(not closed['opened'] and all(not item['actor'] for item in closed['entries']))


def deferred_deposit():
    """Un tercer depósito aplazado no permite una apertura parcial en un corte anterior."""
    project = state['project']
    nodes = {'P1': {'event_id': project.root_id}}
    rows = actividad._panel_movements(project, state['closed'])
    first, second = [row for row in rows if row.kind == 'round.initial']
    n = second.number
    rows.extend([first._replace(number=n+1, actor='autor-diferido', visible=n+3),
                 first._replace(number=n+2, kind='round.reveal', actor=project.root.author_id)])
    with patch.object(actividad, '_research_rows', return_value=rows):
        for end, count in ((n+2, 2), (n+3, 3)):
            group, = actividad.research_rounds(project, end, nodes)
            expect(not group['opened'] and len(group['entries']) == count)
            expect(all(not item['actor'] and not item['href'] for item in group['entries']))
            marks = actividad._milestone_rows(actividad._panel_movements(project, end))
            expect(not any(kind == 'round.reveal' for _, kind, *_ in marks))


def private_feed():
    """Los asientos de configuración y permiso pueden mover el corte sin identificar al titular."""
    project = state['project']
    kinds = ('real.config', 'real.intent', 'real.permit', 'real.revoke')
    rows = [(n, kind, 'titular-privado', project.activated_at, 'P1', project.root_id,
             dict(identities={'Atlas': ATLAS}, execution_id='ejecucion-privada', individual={NARA: 500}))
            for n, kind in enumerate(kinds, 1)]
    with patch.object(actividad, 'timeline') as transport:
        transport.return_value.filter.return_value.order_by.return_value.values_list.return_value = rows
        events = actividad.feed(project, len(rows), 'P1')
    expect([item['orden'] for item in events] == [1, 2, 3, 4])
    expect(all(item['actor'] is None for item in events))
    expect(not any(key in json.dumps(events) for key in (ATLAS, NARA, 'titular-privado', 'ejecucion-privada')))


def released_usage():
    """La medición de P30 sobrevive a la baja. Si hubo una ronda, se muestra sin autor."""
    project = state['project']
    at = project.activated_at
    reserve = ('market.reserve', 'Vega', dict(reservation_id='plaza-privada'))
    release = ('market.release', 'Vega', dict(reservation_id='plaza-privada'))
    usage = dict(task_id='tarea-p30', task_version='t1', tokens=120, complete=True)
    report = ('market.report', 'Vega', usage)
    start = ('round.start', 'titular', {})
    reveal = ('round.reveal', 'titular', {})
    deposits = [('round.initial', actor, {}) for actor in (ATLAS, NARA)]

    def read(branch, *moves):
        rows = [(n, kind, actor, at, 'P30', 'evento-p30', data)
                for n, (kind, actor, data) in enumerate(moves, 1)]
        with patch.object(actividad, 'timeline') as transport:
            transport.return_value.filter.return_value.order_by.return_value.values_list.return_value = rows
            events = actividad.feed(project, len(rows), branch)
        expect('plaza-privada' not in json.dumps(events), events)
        return events

    elsewhere = ('market.reserve', 'Otro', dict(reservation_id='otra'))
    # Los originales cerrados y las plazas de otros autores no son de Vega.
    for prior in ([('tree.move', 'titular', {})], [start], [reveal], [start, *deposits, reveal],
                  [start, *deposits], [start, elsewhere], [start, *deposits, elsewhere]):
        moves = [*prior, reserve, release, report]
        events = read('P30', *moves)
        expect(len(events) == len(moves), events)
        place, closed, measured = events[-3:]
        alias = f'plaza-{len(prior) + 1}'
        expect(place['apuntes'][0]['clave'] == alias, events)
        expect(closed['apuntes'] == [dict(clase='reserva', clave=alias, retirar=True)], events)
        measure, = measured['apuntes']
        expect((measure['clase'], measure['clave'], measure['valor'], measure['unidad'], measure['completa'])
               == ('medida', 'tarea-p30:t1', 120, 'tokens', True), measure)
        if prior[0][0] != 'tree.move':
            expect(not any(name in json.dumps(events) for name in ('Vega', 'Otro', ATLAS, NARA)), events)
        expect(not read('P31', *moves), 'La medición pasó a otra rama')

    # Sin prueba de que el consumo sea ajeno a una propuesta, tampoco se muestra.
    founder = (*reserve[:2], dict(reserve[2], founder=True))
    call = ('market.publish', 'titular', dict(task_id='tarea-p30', task_version='t1', role='round_proposal'))
    own = ('round.initial', 'Vega', {})
    named = ('round.initial', ATLAS, dict(task_id='tarea-p30', task_version='t1'))
    second = ('market.reserve', 'Vega', dict(reservation_id='segunda'))
    for moves in (
        [start, own, deposits[1], reserve, release, report],
        # Una apertura con un solo original se descarta y no autoriza la lectura.
        [start, own, reveal, reserve, release, report],
        [start, named, reserve, release, report],
        [start, second, reserve, release, report],
        [start, reserve, report],
        [start, founder, release, report],
        [start, call, reserve, release, report],
        [start, reserve, release, ('market.report', 'Otro', usage)],
        [start, reserve, release, ('market.report', 'Vega', dict(usage, phase='proponer'))],
    ):
        events = read('P30', *moves)
        expect(events[-1]['orden'] == len(moves) and 'apuntes' not in events[-1], events)
        expect(events[-1]['actor'] is None, events)
        expect(not any(name in json.dumps(events) for name in ('Vega', 'Otro', ATLAS, NARA)), events)


def foreign_history():
    """Ser titular de otro proyecto tampoco permite sondear este ni consultar sus cortes."""
    from django.db import transaction

    with transaction.atomic():
        check_foreign_access()
        transaction.set_rollback(True)


def check_foreign_access():
    stranger = session(other)
    data = form(stranger.get('/nueva/').content.decode(), '/nueva/')
    data['question'] = 'Otro proyecto ficticio independiente'
    response = stranger.post('/nueva/', data)
    expect(response.status_code == 302, response.status_code)
    foreign = Project.objects.select_related('root').exclude(pk=state['project'].pk).get()
    expect(foreign.root.author_id != state['project'].root.author_id)
    expect(stranger.get(f'/gestion/p/{foreign.pk}/').status_code == 200)
    query = dict(pregunta='P1', desde='1', consumo='semana')
    for language in ('en', 'es'):
        for client in (stranger, session()):
            for params in (query, dict(query, hasta=str(state['closed']))):
                denied = client.get(state['url'], params, HTTP_ACCEPT_LANGUAGE=language)
                expect(denied.status_code in (302, 403), denied.status_code)
                html = denied.content.decode()
                for marker in (*CONTROLS, *SECRETS, ATLAS, NARA, 'id="actividad-feed"', 'id="pauses"',
                               'Disenso ficticio visible', 'leaf-ficticia'):
                    expect(marker not in html, marker)


def observatory_navigation():
    """El salto a una verificación existe desde su solicitud, sin adelantar el dictamen."""
    from types import SimpleNamespace
    from django.utils.translation import gettext

    project = state['project']
    cases = []
    for key, public, number in [('publica', True, 2), ('privada', False, 5)]:
        request = SimpleNamespace(sequence=number, data=dict(public=public, request_id=key))
        accepted = SimpleNamespace(sequence=number+2, data=dict(response_sequence=number+1))
        cases.append(dict(request=request, accepted=accepted))
    rows = [
        (1, project.activated_at, 'round.start', 'P1', None, None, None, None, None),
        (2, project.activated_at, 'help.request', 'P1', None, 'publica', None, None, None),
        (4, project.activated_at, 'help.review', 'P1', None, 'publica', None, None, None),
        (7, project.activated_at, 'help.review', 'P1', None, 'privada', None, None, None),
        (8, project.activated_at, 'round.reveal', 'P1', None, None, None, None, 9),
        (9, project.activated_at, 'tree.decision', 'P1', 'split', None, None, None, None),
    ]
    for lang in ('es', 'en'):
        for end in (0, 2, 4, 8, 9):
            with patch.object(actividad, 'timeline') as transport, override(lang):
                transport.return_value.filter.return_value.values_list.return_value = rows
                picker = actividad.milestones(project, 0, end, cases)
                marks = {item['number']: item for item in picker['marks']}
                context = lang, end, picker
                expect(list(marks) == [0, 1, 2, 4, 7, 8, 9], context)
                expect(picker['start']['number'] == 0 and picker['end']['number'] == end, context)
                expect(picker['switch'] == (dict(key='publica', before=2, after=4) if end >= 2 else None), context)
                # La apertura #8 está aplazada hasta #9.
                for number, label, ref, visible in (
                    (1, 'Activación', 'P1', 1),
                    (2, 'Solicitud de ayuda abierta', 'publica', 2),
                    (4, 'Respuesta validada', 'publica', 4),
                    (7, 'Respuesta revisada', 'P1', 7),
                    (8, 'Debate abierto', 'P1', 9),
                    (9, 'Decisión de estructura', 'P1', 9),
                ):
                    shown = end >= visible
                    expect(marks[number]['label'] == gettext(label if shown else 'Movimiento'), context)
                    expect(marks[number].get('ref') == (ref if shown else None), context)
                    expect(('ref' in marks[number]) == shown, context)
                expect('privada' not in repr(picker), context)


def observatory_switch():
    """Entre varias solicitudes, el salto usa la última verificación cuya solicitud ya existía."""
    from types import SimpleNamespace
    from django.utils.translation import gettext

    project = state['project']
    at = project.activated_at
    cases = []
    # Misma distribución que H04 en el observatorio: corte #46 y dictamen #49.
    for key, asked, answered, reviewed in (('H01', 10, 19, 20), ('H04', 40, 47, 49), ('H05', 50, 51, 52)):
        cases.append(dict(
            request=SimpleNamespace(sequence=asked, data=dict(public=True, request_id=key)),
            accepted=SimpleNamespace(sequence=reviewed, data=dict(response_sequence=answered))))
    # Una solicitud pública sin verificar no ofrece ningún salto.
    cases.append(dict(request=SimpleNamespace(sequence=12, data=dict(public=True, request_id='H02')),
                      accepted=None))
    rows = [(n, at, kind, 'P1', None, uid, None, None, None) for n, kind, uid in (
        (1, 'round.start', None), (10, 'help.request', 'H01'), (12, 'help.request', 'H02'),
        (20, 'help.review', 'H01'), (30, 'market.reserve', None), (40, 'help.request', 'H04'),
        (46, 'market.report', None), (47, 'help.response', 'H04'), (49, 'help.review', 'H04'),
        (50, 'help.request', 'H05'), (52, 'help.review', 'H05'))]
    first = dict(key='H01', before=18, after=20)
    fourth = dict(key='H04', before=46, after=49)
    for lang in ('es', 'en'):
        for end, switch in ((1, None), (30, first), (46, fourth), (49, fourth)):
            with override(lang), patch.object(actividad, 'timeline') as transport:
                transport.return_value.filter.return_value.values_list.return_value = rows
                picker = actividad.milestones(project, 0, end, cases)
                marks = {item['number']: item for item in picker['marks']}
                context = lang, end, picker
                expect(picker['switch'] == switch, context)
                expect(list(marks) == [0, *(row[0] for row in rows)], context)
                expect(marks[49]['label'] == gettext('Respuesta validada' if end == 49 else 'Movimiento'), context)
                expect(('ref' in marks[49]) == (end == 49), context)
                # Una solicitud futura no se menciona en el selector.
                expect(('H04' in repr(picker)) == (end >= 40) and 'H05' not in repr(picker), context)


def observatory_destinations():
    """El selector conserva los destinos posteriores sin anunciar su tipo ni su rama."""
    from django.utils.translation import gettext

    project = state['project']
    end = state['closed']
    at = project.activated_at
    rows = [
        (1, at, 'round.start', 'P1', None, None, None, None, None),
        (2, at, 'round.initial', 'P1', None, None, None, None, None),
        (3, at, 'round.reveal', 'P1', None, None, None, None, None),
        (4, at, 'market.publish', 'P2', None, None, None, 1, 4),
        (5, at, 'market.publish', 'P3', None, None, None, 1, 6),
        (6, at, 'tree.decision', 'P1', 'split', None, None, None, None),
    ]
    for lang in ('es', 'en'):
        for position in (0, 2, 4, 5, 6):
            with override(lang), patch.object(actividad, 'timeline') as transport:
                transport.return_value.filter.return_value.values_list.return_value = rows
                picker = actividad.milestones(project, 0, position, [])
                marks = {item['number']: item for item in picker['marks']}
                context = lang, position, picker
                expect(list(marks) == list(range(7)), context)
                expect(picker['start']['number'] == 0 and picker['end']['number'] == position, context)
                expect(picker['switch'] is None, context)
                task = gettext('Tarea publicada') + ' · ' + gettext('Propuestas independientes')
                # La oferta #5 forma parte de un lote visible desde #6.
                for number, label, ref, visible in (
                    (3, gettext('Debate abierto'), 'P1', 3), (4, task, 'P2', 4), (5, task, 'P3', 6),
                    (6, gettext('Decisión de estructura'), 'P1', 6),
                ):
                    shown = position >= visible
                    expect(marks[number]['label'] == (label if shown else gettext('Movimiento')), context)
                    expect(marks[number].get('ref') == (ref if shown else None), context)
                    expect(('ref' in marks[number]) == shown, context)
        with override(lang):
            panel = actividad.research_panel(project, owner, end, {'P1': dict(event_id=project.root_id)},
                                              None, live=False, branch='P1')
            group, = panel['rounds']
            expect(not group['opened'] and len(group['entries']) == 2)
            expect(all(not e['actor'] and not e['href'] for e in group['entries']))


def deferred_branch():
    """Un extremo del periodo no adelanta la rama de una hija todavía cerrada."""
    from django.utils.translation import gettext

    project = state['project']
    at = project.activated_at
    for kind in ('round.start', 'round.initial', 'round.comment'):
        rows = [
            (1, at, 'round.start', 'P1', None, None, None, None, None),
            (2, at, kind, 'P-hija', None, None, None, None, 3),
            (3, at, 'tree.decision', 'P1', 'split', None, None, None, None),
        ]
        for lang in ('es', 'en'):
            for since, end in ((0, 2), (2, 2), (2, 3), (0, 3)):
                with override(lang), patch.object(actividad, 'timeline') as transport:
                    transport.return_value.filter.return_value.values_list.return_value = rows
                    picker = actividad.milestones(project, since, end, [])
                    marks = {item['number']: item for item in picker['marks']}
                    context = kind, lang, since, end, picker
                    expect(list(marks) == [0, 1, 2, 3], context)
                    expect(picker['start']['number'] == since and picker['end']['number'] == end, context)
                    expect(marks[2]['label'] == gettext('Movimiento'), context)
                    expect(marks[2].get('ref') == ('P-hija' if end == 3 else None), context)
                    expect(('P-hija' in repr(picker)) == (end == 3), context)


def stored_milestones():
    """La consulta real del selector conserva el salto sin adelantar el dictamen ni un lote."""
    from types import SimpleNamespace
    from django.db import transaction
    from django.utils.translation import gettext

    project = state['project']
    author = project.root.author_id
    key = 'H-ficticia'
    with transaction.atomic():
        call = record('help.request', author, dict(request_id=key, public=True))
        answer = record('help.response', author, dict(request_id=key))
        review = record('help.review', author, dict(request_id=key, response_sequence=answer))
        revision = record('tree.revision', author, dict(visible_from=review + 2))
        last = record('round.start', author, {})
        expect(last == review + 2, last)
        cases = [dict(request=SimpleNamespace(sequence=call, data=dict(public=True, request_id=key)),
                      accepted=SimpleNamespace(sequence=review, data=dict(response_sequence=answer)))]
        for lang in ('es', 'en'):
            for end in (call - 1, call, review, revision, last):
                with override(lang):
                    picker = actividad.milestones(project, 0, end, cases)
                    marks = {item['number']: item for item in picker['marks']}
                    context = lang, end, marks
                    expect(picker['switch'] == (
                        dict(key=key, before=call, after=review) if end >= call else None), context)
                    for number, label, ref, visible in (
                        (call, 'Solicitud de ayuda abierta', key, call),
                        (review, 'Respuesta validada', key, review),
                        (revision, 'Pregunta reformulada', 'P1', last),
                    ):
                        shown = end >= visible
                        expect(marks[number]['label'] == gettext(label if shown else 'Movimiento'), context)
                        expect(marks[number].get('ref') == (ref if shown else None), context)
        transaction.set_rollback(True)


def stored_release():
    """120 tokens persistidos tras liberar una plaza, con dos originales aún cerrados."""
    from django.db import transaction

    project = state['project']
    with transaction.atomic():
        reserve = record('market.reserve', 'Vega', dict(reservation_id='plaza-privada'))
        release = record('market.release', 'Vega', dict(reservation_id='plaza-privada'))
        report = record('market.report', 'Vega', dict(
            task_id='tarea-p13', task_version='t1', tokens=120, complete=True))
        before = actividad.feed(project, release, 'P1')
        events = actividad.feed(project, report, 'P1')
        expect(events[:len(before)] == before, 'El informe reescribió el historial')
        rows = {item['orden']: item for item in events}
        alias = f'plaza-{reserve}'
        expect(rows[reserve]['apuntes'][0]['clave'] == alias, events)
        expect(rows[release]['apuntes'] == [dict(clase='reserva', clave=alias, retirar=True)], events)
        measure, = rows[report]['apuntes']
        expect((measure['clase'], measure['clave'], measure['valor'], measure['unidad'], measure['completa'])
               == ('medida', 'tarea-p13:t1', 120, 'tokens', True), measure)
        body = json.dumps(events)
        expect(not any(value in body for value in ('plaza-privada', 'Vega', ATLAS, NARA, *SECRETS)), body)
        others = {item['orden'] for item in actividad.feed(project, report, 'P2')}
        expect(others.isdisjoint((reserve, release, report)), 'La medición pasó a otra rama')
        transaction.set_rollback(True)


def sealed_comment():
    """El mismo depósito espera la apertura en la ficha, los hitos y el flujo."""
    from django.db import transaction

    project = state['project']
    nodes = {'P1': {'event_id': project.root_id}}
    target = state['originals'][ATLAS]
    with transaction.atomic():
        early = record('round.comment', NARA, dict(target=target, action='refutar',
                                                   reason='Motivo prematuro', evidence='Dato prematuro'))
        feed = actividad.feed(project, early, 'P1')
        neutral(feed, early)
        expect(not any(item['actor'] in (ATLAS, NARA) for item in feed))
        expect('prematuro' not in repr(feed))
        rows = actividad._panel_movements(project, early)
        expect(not any(n == early for n, *_ in actividad._milestone_rows(rows)))
        group, = actividad.research_rounds(project, early, nodes, movements=rows)
        expect(not group['opened'] and len(group['entries']) == 2)
        expect(all(not row['actor'] and not row['href'] for row in group['entries']))
        record('round.reveal', project.root.author_id, {})
        valid = record('round.comment', NARA, dict(target=target, action='refutar',
                                                   reason='Motivo posterior', evidence='Dato posterior'))
        after = actividad.feed(project, valid, 'P1')
        expect(after[:len(feed)] == feed and after[-1]['orden'] == valid)
        neutral(after, early)
        expect(after[-1]['actor'] == NARA and after[-1]['ultimaActividad']['es'] == 'Comentario registrado')
        rows = actividad._panel_movements(project, valid)
        expect([n for n, kind, *_ in actividad._milestone_rows(rows) if kind == 'round.comment'] == [valid])
        group, = actividad.research_rounds(project, valid, nodes, movements=rows)
        expect(group['opened'] and group['entries'][-1]['detail'] == 'Motivo posterior')
        expect('prematuro' not in repr(group))
        transaction.set_rollback(True)


def rejected_opening():
    """Los autores de una apertura inválida tampoco pasan a la siguiente ronda."""
    project = state['project']
    nodes = {'P1': dict(event_id=project.root_id)}
    a, b = [r for r in actividad._panel_movements(project, state['closed']) if r.kind == 'round.initial']
    n = b.number
    hidden = 'autor-de-la-ronda-descartada'
    rows = [a._replace(actor=hidden), b._replace(actor=hidden),
            b._replace(number=n+1, kind='round.reveal', actor=hidden),
            b._replace(number=n+2, kind='round.comment', actor=hidden, target=a.number,
                       action='refutar', reason='Motivo de la ronda descartada')]

    def read():
        marks = actividad._founder_projection(actividad._milestone_rows(rows), lambda actor: True)
        group, = actividad.research_rounds(project, rows[-1].number, nodes, movements=rows)
        with patch.object(actividad, 'timeline') as transport:
            transport.return_value.filter.return_value.order_by.return_value.values_list.return_value = [
                (r.number, r.kind, r.actor, r.at, r.question, r.event_id, {}) for r in rows]
            events = actividad.feed(project, rows[-1].number, 'P1')
        expect(hidden not in repr((group, marks, events)))
        return group, marks['milestones'], events

    group, marks, before = read()
    expect(not group['opened'] and not marks and len(group['entries']) == 2)
    expect([e['orden'] for e in before] == [a.number, b.number, n+1, n+2])
    neutral(before, n+1, n+2)
    rows.extend([a._replace(number=n+3), b._replace(number=n+4),
                 a._replace(number=n+5, kind='round.reveal', actor=project.root.author_id)])
    group, marks, after = read()
    expect(group['opened'] and [e['actor'] for e in group['entries']] == [ATLAS, NARA])
    expect(len(marks) == 1 and marks[0]['actor'] == ATLAS + ' · ' + NARA)
    expect(after[:len(before)] == before and after[-1]['orden'] == n+5)


def incomplete_opening():
    """Un depósito aislado no puede identificar a su autor a través de los hitos."""
    project = state['project']
    nodes = {'P1': dict(event_id=project.root_id)}
    first, second = [r for r in actividad._panel_movements(project, state['closed'])
                     if r.kind == 'round.initial']
    n = second.number
    reveal = first._replace(number=n+1, kind='round.reveal')
    comment = second._replace(number=n+3, kind='round.comment', action='refutar',
                              reason='Motivo todavía cerrado', target=first.number)
    for deposits, attempts in (
        ([first], [reveal]),
        ([first, second], [reveal._replace(visible=True), reveal._replace(number=n+2)]),
    ):
        rows = [*deposits, *attempts, comment]
        group, = actividad.research_rounds(project, comment.number, nodes, movements=rows)
        projection = actividad._founder_projection(actividad._milestone_rows(rows), lambda _: True)
        expect(not group['opened'] and len(group['entries']) == len(deposits))
        expect(not projection['milestones'])
        with patch.object(actividad, 'timeline') as transport:
            transport.return_value.filter.return_value.order_by.return_value.values_list.return_value = [
                (r.number, r.kind, r.actor, r.at, r.question, r.event_id, dict(visible_from=r.visible))
                for r in rows]
            events = actividad.feed(project, comment.number, 'P1')
        expect([e['orden'] for e in events] == [r.number for r in rows])
        neutral(events, *(r.number for r in (*attempts, comment)))
        for private in (ATLAS, NARA, comment.reason):
            expect(private not in repr((group, projection, events)))


def observatory_return():
    """La ficha pública recupera la selección de cada lectura del mismo corte."""
    from html import unescape

    project = state['project']
    references = set()
    for branch in ('', 'P1'):
        query = dict(desde='1', consumo='semana')
        if branch:
            query['pregunta'] = branch
        html = page(transporte=portal.get, **query)
        key = re.search(r'data-retorno="([a-f0-9]{32})"', founders(html))[1]
        references.add(key)
        href = unescape(re.search(r'<div class="obs-links">\s*<a href="([^"]+)"', html)[1])
        destination = urlsplit(href)
        expect(destination.path == f'/p/{project.pk}/' and parse_qs(destination.query) == {'panel': [key]})
        response = portal.get(href)
        expect(response.status_code == 200, response.status_code)
        links = re.findall(r'href="([^"]+#observatorio)"', response.content.decode())
        urls = [urlsplit(unescape(link)) for link in links]
        expect(any(url.path == state['url'] and parse_qs(url.query) == {k: [v] for k, v in query.items()}
                   for url in urls), 'El observatorio perdió la selección al regresar')
    expect(len(references) == 2)


def observatory_checkpoints():
    """El histórico conserva ambos extremos sin reconstruir el flujo vivo."""
    for end in ('0', str(state['closed'])):
        query = dict(desde='0', hasta=end, consumo='semana', pregunta='P1')
        with patch.object(actividad, 'feed', side_effect=AssertionError('Sondeo de un periodo cerrado')):
            spanish = page(transporte=portal.get, **query)
            english = change_language(spanish, 'en', query)
            back = change_language(english, 'es', query)
        for html in (spanish, english, back):
            expect('id="observatorio"' in html and cut(html) == int(end))
            expect('id="actividad-feed"' not in html and 'id="conexion-fundadores"' not in html)
            expect(founders(html).count('data-tipo="proposal"') == (0 if end == '0' else 2))
            expect(not any(value in html for value in (*SECRETS, ATLAS, NARA)))


def observatory_isolation():
    """La presencia y las fichas de P13 no cambian el observatorio del ensayo."""
    from html import unescape

    def navigation(body):
        start = body.index('id="observatorio"')
        end = body.index('id="actividad-proyecto"', start)
        fragment = body[start:end]
        expect(not any(key in fragment for key in (*CONTROLS, *SECRETS, ATLAS, NARA, 'leaf-ficticia')))
        # Comparar destinos y opciones, sin depender de tokens CSRF del formulario.
        return [unescape(value) for value in re.findall(
            r'(?:href="[^"]*"|<option\b[^>]*>[^<]*|<form\b[^>]*>)', fragment)]

    query = dict(desde='1', pregunta='P1', consumo='semana')
    for language in ('es', 'en'):
        client = session(owner)

        def read():
            return page(transporte=lambda url, params: client.get(url, params, HTTP_ACCEPT_LANGUAGE=language),
                        **query)

        with patch.object(actividad, 'research_panel', return_value=None):
            original = read()
        live = read()
        expect('data-ronda="P1"' in founders(live) and 'data-ronda="P1"' not in founders(original))
        links = navigation(original)
        expect(links and links == navigation(live), language)
        expect(script(original, 'actividad-feed') == script(live, 'actividad-feed'))
        expect(cut(live) == cut(original))


def revisit_sealed():
    """Seguir el enlace real desde el debate, incluido un sondeo que se saltó la apertura."""
    from html import unescape

    query = dict(desde='1', pregunta='P1', consumo='semana')
    live = page(transporte=portal.get, **query)
    for lang, label, sealed in (('en', 'View before opening', 'Sealed original'),
                                ('es', 'Ver antes de la apertura', 'Original cerrado')):
        live = change_language(live, lang, query)
        link = re.search(r'<a href="([^"]+)" data-antes-apertura="(\d+)">([^<]+)</a>', founders(live))
        expect(link and link[3] == label, 'Falta el regreso al depósito cerrado')
        target = urlsplit(unescape(link[1]))
        history = dict(query, hasta=link[2])
        expect(int(link[2]) == state['closed'] and target.fragment == 'fundadores', target)
        expect(target.path == state['url'] and parse_qs(target.query) == {k: [v] for k, v in history.items()})
        with patch.object(activacion_real, 'presencia', side_effect=AssertionError('Latido en histórico')):
            response = portal.get(unescape(link[1]))
        expect(response.status_code == 200, response.status_code)
        body = response.content.decode()
        expect(founders(body).count(sealed) == 2 and cut(body) == state['closed'])
        expect('data-antes-apertura=' not in body and 'id="actividad-feed"' not in body)
        expect('crearSondeo(' not in body and 'id="conexion-fundadores"' not in body)
        expect(not any(secret in body for secret in (*SECRETS, ATLAS, NARA, 'leaf-ficticia')))
        for client in (session(), session(other)):
            denied = client.get(unescape(link[1]))
            expect(denied.status_code in (302, 403))
            expect(not any(key in denied.content.decode() for key in (*CONTROLS, *SECRETS, ATLAS, NARA)))
    late = page(transporte=portal.get, **dict(query, desde=str(cut(live))))
    expect('data-antes-apertura=' not in founders(late), 'Enlace a un periodo invertido')


def duplicate_reveal():
    """Una segunda apertura no atribuye otro actor ni interrumpe la crítica válida."""
    project = state['project']
    first, second = [r for r in actividad._panel_movements(project, state['closed'])
                     if r.kind == 'round.initial']
    n = second.number
    opened = first._replace(number=n+1, kind='round.reveal', actor=project.root.author_id)
    duplicate = opened._replace(number=n+2, actor='autor-no-acreditado')
    comment = second._replace(number=n+3, kind='round.comment', action='refutar',
                              target=first.number, reason='Disenso tras la apertura')
    rows = [first, second, opened, duplicate, comment]
    marks = list(actividad._milestone_rows(rows))
    expect([m[0] for m in marks] == [first.number, n, n+1, n+3])
    with patch.object(actividad, 'timeline') as transport:
        transport.return_value.filter.return_value.order_by.return_value.values_list.return_value = [
            (r.number, r.kind, r.actor, r.at, r.question, r.event_id, {}) for r in rows]
        events = actividad.feed(project, comment.number, 'P1')
    expect([e['orden'] for e in events] == [r.number for r in rows])
    neutral(events, duplicate.number)
    expect([e['orden'] for e in events if e['orden'] != duplicate.number] == [m[0] for m in marks])
    group, = actividad.research_rounds(project, comment.number, {'P1': dict(event_id=project.root_id)},
                                        movements=rows)
    expect(group['sealed_cut'] == n and group['entries'][-1]['type'] == 'dissent')
    expect(duplicate.actor not in repr((group, events, marks)))
    rows[1] = second._replace(visible=opened.number)
    same_cut, = actividad.research_rounds(project, comment.number, {'P1': dict(event_id=project.root_id)},
                                           movements=rows)
    expect(same_cut['opened'] and 'sealed_cut' not in same_cut)


def deferred_start():
    """La última propuesta de una ronda y la primera de otra no forman pareja."""
    project = state['project']
    nodes = {'P1': dict(event_id=project.root_id)}
    first, second = [r for r in actividad._panel_movements(project, state['closed'])
                     if r.kind == 'round.initial']
    n = second.number
    for kind in ('round.start', 'tree.revision'):
        rows = [
            first, first._replace(number=n, kind=kind, visible=n+3, actor=project.root.author_id),
            second._replace(number=n+1),
            first._replace(number=n+2, kind='round.reveal', actor=project.root.author_id),
        ]
        expect(not actividad.research_rounds(project, n+2, nodes, movements=rows),
               'Se mezclaron dos rondas antes de hacerse visible la convocatoria')
        group, = actividad.research_rounds(project, n+3, nodes, movements=rows)
        entry, = group['entries']
        expect(not group['opened'] and entry['number'] == n+1 and entry['actor'] is None)
        expect(not entry['href'] and 'opened_at' not in group)
        expect(not any(k == 'round.reveal' for _, k, *_ in actividad._milestone_rows(rows)))
        # Dos autores distintos tampoco adelantan la publicación del lote.
        start = rows[1]._replace(visible=n+4)
        pair = [start, rows[2], first._replace(number=n+2), rows[-1]._replace(number=n+3)]
        expect(not any(k == 'round.reveal' for _, k, *_ in actividad._milestone_rows(pair)))
        group, = actividad.research_rounds(project, n+4, nodes, movements=pair)
        expect(not group['opened'] and len(group['entries']) == 2)
        expect(all(e['actor'] is None and e['href'] is None for e in group['entries']))


def public_batch():
    """El momento público de una oferta puede pertenecer a otra publicación."""
    from html import unescape

    project = state['project']
    query = dict(desde='1', pregunta='P1', consumo='semana')
    end = cut(page(**query))
    rows = actividad._panel_movements(project, end)
    comment, offer = rows[-2:]
    expect(comment.kind == 'round.comment' and offer.task == 'leaf-ficticia' and offer.number == end)
    batch = [*rows[:-2], offer._replace(number=comment.number, leaf_cut=comment.number-1, visible=end),
             comment._replace(number=end)]
    with patch.object(actividad, '_panel_movements', return_value=batch), \
            patch.object(actividad, 'public_cut', return_value=(None, {end: project.activated_at})):
        body = page(transporte=portal.get, **query)
    href, = re.findall(r'<li data-tipo="offer">[^<]*<a href="([^"]+)"', founders(body))
    target = urlsplit(unescape(href))
    params = parse_qs(target.query)
    expect(target.path == f'/p/{project.pk}/' and target.fragment == 'ficha', target)
    expect(set(params) == {'pregunta', 'corte', 'panel'} and params['corte'] == [str(end)])
    expect(params['pregunta'] == ['P1'] and 'leaf-ficticia' not in href)


def return_to_live():
    """Recorrer los dos sentidos con el selector del observatorio sin mover los límites."""
    from html import unescape

    query = dict(desde='1', pregunta='P1', consumo='semana')
    for lang, label in (('es', 'Volver a la actividad en vivo'), ('en', 'Return to live activity')):
        client = session(owner)
        def read(url, params=None):
            response = client.get(url, params, HTTP_ACCEPT_LANGUAGE=lang)
            expect(response.status_code == 200, response.status_code)
            return response.content.decode()

        live = read(state['url'], query)
        opened = int(re.search(r'data-apertura="(\d+)"', founders(live))[1])
        expect(state['closed'] < opened <= cut(live))
        link = re.search(r'<a href="([^"]+)" data-antes-apertura=', founders(live))
        past = read(unescape(link[1]))
        expect(cut(past) == state['closed'] and 'data-apertura=' not in founders(past))
        expect(not any(marker in past for marker in (*SECRETS, ATLAS, NARA, 'leaf-ficticia')))
        resume = re.search(r'<a href="([^"]+)" data-volver-en-vivo>([^<]+)</a>', founders(past))
        expect(resume and resume[2] == label)
        href = unescape(resume[1])
        target = urlsplit(href)
        expect(target.path == state['url'] and target.fragment == 'fundadores')
        expect(parse_qs(target.query) == {k: [v] for k, v in query.items()})
        again = read(href)
        expect(founders(again) == founders(live) and online(again) == online(live))
        expect(script(again, 'actividad-feed') == script(live, 'actividad-feed'))


def historical_branch():
    """Seleccionar P1 en el histórico no debe activar la proyección del sondeo."""
    from django.test.utils import setup_test_environment, teardown_test_environment

    setup_test_environment()
    try:
        for lang in ('es', 'en'):
            client = session(owner)
            query = dict(desde='1', hasta=str(state['closed']), consumo='semana')
            def read(**extra):
                response = client.get(state['url'], dict(query, **extra), HTTP_ACCEPT_LANGUAGE=lang)
                expect(response.status_code == 200, response.status_code)
                return response.context['board']

            whole, branch = read(), read(pregunta='P1')
            # El seguimiento general lee la instantánea al corte sin activar sondeo.
            snapshot = whole['feed']
            expect(snapshot and not whole['live'] and whole['live_pending'] is None)
            expect(snapshot == actividad.feed(state['project'].pk, state['closed']))
            expect(all(0 < row['orden'] <= state['closed'] for row in snapshot))
            expect(not any(row['actor'] in (ATLAS, NARA) for row in snapshot))
            expect(branch['pregunta'] == 'P1' and not branch['live'])
            expect(branch['start']['number'] == 1 and branch['end']['number'] == state['closed'])
            expect(not branch['feed'] and branch['live_pending'] is None)
            expect(branch['next_action'] is None and branch['display_action'] is None)
            expect(list(whole['marks']) == list(branch['marks']))
            expect(whole['chart'] == branch['chart'] and whole['window'] == branch['window'])
    finally:
        teardown_test_environment()


def collect(*stages):
    for stage in stages:
        try:
            stage()
            results[stage.__name__] = ''
        except Exception:
            results[stage.__name__] = traceback.format_exc()


results = {}
collect(setup, pilot_connection, connection, closed, permissions)
collect(observatory_navigation, observatory_switch, sealed_comment)
collect(observatory_destinations, deferred_branch)
collect(stored_milestones, stored_release)
collect(rejected_opening)
collect(incomplete_opening, observatory_return)
collect(observatory_checkpoints)
collect(historical_branch)
collect(duplicate_reveal)
collect(deferred_start)
collect(shared_read, deferred_deposit, private_feed, released_usage)
collect(deferred_opening)
with patch.object(actividad, '_research_rows', panel_transport):
    collect(opened, critique, offer, language_branch_time, disconnect)
    collect(branch_links)
    collect(live_round_trip)
    collect(foreign_history)
    collect(public_links, observatory_days)
    collect(observatory_isolation, revisit_sealed)
    collect(public_batch, return_to_live)
collect(observatory, panel_return_owner, stored_round, isolated_round, selected_round, configured_connection, no_network)
print(json.dumps(results))
'''


def _hijo(codigo, *argumentos):
    """Entorno mínimo: no hereda secretos, PYTHONPATH, PYTHONOPTIMIZE ni ajustes de Django."""
    entorno = {'PATH': os.defpath, 'LANG': 'C.UTF-8', 'PYTHONIOENCODING': 'utf-8',
               'PYTHONDONTWRITEBYTECODE': '1', 'LA_HORDA_SOLO_FICTICIOS': '1'}
    return subprocess.run([sys.executable, '-c', codigo, *map(str, argumentos)], env=entorno,
                          cwd=ROOT, capture_output=True, encoding='utf-8', timeout=240)


class PanelInvestigacionTests(unittest.TestCase):
    """Cada prueba comprueba una etapa del mismo recorrido por la vista administrativa."""

    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory(prefix='horda_panel_') as carpeta:
            resultado = _hijo(CHILD, ROOT, carpeta)
        if resultado.returncode:
            raise AssertionError(resultado.stdout + resultado.stderr)
        cls.etapas = json.loads(resultado.stdout.strip().splitlines()[-1])

    def _etapa(self, nombre):
        for etapa in ('setup', nombre):
            if self.etapas[etapa]:
                self.fail(f"Fallo en {etapa}\n{self.etapas[etapa]}")

    def test_conexion_sin_mover_el_corte_ni_autorizar(self):
        self._etapa('connection')

    def test_convocatoria_aplazada_separa_los_originales(self):
        self._etapa('deferred_start')

    def test_oferta_en_lote_sin_enlace_a_otra_publicacion(self):
        self._etapa('public_batch')

    def test_ida_y_vuelta_al_directo_con_rama_periodo_e_idioma(self):
        self._etapa('return_to_live')

    def test_rama_historica_sin_accion_viva_ni_cambios_en_el_observatorio(self):
        self._etapa('historical_branch')

    def test_regreso_desde_el_debate_al_corte_cerrado_en_ambos_idiomas(self):
        self._etapa('revisit_sealed')

    def test_navegacion_del_observatorio_independiente_de_las_fichas(self):
        self._etapa('observatory_isolation')

    def test_segunda_apertura_sin_atribucion_ni_cambio_de_corte_cerrado(self):
        self._etapa('duplicate_reveal')

    def test_observatorio_desde_el_inicio_con_destinos_publicos(self):
        self._etapa('observatory_navigation')

    def test_salto_entre_varias_solicitudes_sin_anunciar_las_futuras(self):
        self._etapa('observatory_switch')

    def test_apertura_incompleta_o_ambigua_en_ficha_hitos_y_flujo(self):
        self._etapa('incomplete_opening')

    def test_retorno_desde_la_investigacion_a_cada_seleccion_del_observatorio(self):
        self._etapa('observatory_return')

    def test_observatorio_desde_cero_sin_sondear_el_historial(self):
        self._etapa('observatory_checkpoints')

    def test_selector_bilingue_con_destinos_posteriores_y_originales_cerrados(self):
        self._etapa('observatory_destinations')

    def test_selector_sin_adelantar_la_rama_de_una_hija_cerrada(self):
        self._etapa('deferred_branch')

    def test_selector_persistido_con_salto_y_reformulacion_aplazada(self):
        self._etapa('stored_milestones')

    def test_medicion_persistida_tras_la_baja_con_originales_cerrados(self):
        self._etapa('stored_release')

    def test_apertura_descartada_no_atribuye_autores_en_la_ronda_siguiente(self):
        self._etapa('rejected_opening')

    def test_comentario_anterior_a_la_apertura_sin_atribucion_en_ninguna_lectura(self):
        self._etapa('sealed_comment')

    def test_hitos_y_ronda_comparten_lectura_del_corte(self):
        self._etapa('shared_read')

    def test_observatorio_por_dias_en_ambos_idiomas_sin_sondeo(self):
        self._etapa('observatory_days')

    def test_fichas_sin_fragmentos_de_movimientos_privados(self):
        self._etapa('public_links')

    def test_apertura_diferida_sin_atribucion_anticipada_en_flujo_ni_hitos(self):
        self._etapa('deferred_opening')

    def test_recorrido_vivo_bilingue_con_rama_y_periodo_de_consumo(self):
        self._etapa('live_round_trip')

    def test_visitante_y_titular_de_otro_proyecto_sin_sondeo_ni_historico(self):
        self._etapa('foreign_history')

    def test_apertura_parcial_ante_deposito_aplazado(self):
        self._etapa('deferred_deposit')

    def test_cambios_de_permiso_sin_identidad_ni_configuracion_en_el_flujo(self):
        self._etapa('private_feed')

    def test_medicion_tras_liberar_la_plaza_sin_datos_privados(self):
        self._etapa('released_usage')

    def test_latido_aislado_del_observatorio_y_del_fondo_del_ensayo(self):
        self._etapa('pilot_connection')

    def test_perdida_del_diagnostico_sin_filtrar_configuracion_ni_permiso(self):
        self._etapa('configured_connection')

    def test_rama_version_autor_y_visibilidad_del_segundo_original(self):
        self._etapa('selected_round')

    def test_perdida_de_presencia_sin_nuevo_movimiento(self):
        self._etapa('disconnect')

    def test_dos_originales_cerrados_sin_texto_ni_autor(self):
        self._etapa('closed')

    def test_visitante_y_otro_titular_sin_controles_ni_datos(self):
        self._etapa('permissions')

    def test_dos_originales_tras_la_apertura(self):
        self._etapa('opened')

    def test_critica_y_disenso(self):
        self._etapa('critique')

    def test_idioma_rama_y_tiempo_conservados(self):
        self._etapa('language_branch_time')

    def test_oferta(self):
        self._etapa('offer')

    def test_lectura_persistida_apertura_oferta_diferida_y_nuevo_deposito(self):
        self._etapa('stored_round')

    def test_observatorio_del_ensayo_y_periodo_en_ambos_idiomas(self):
        self._etapa('observatory')

    def test_fichas_de_la_rama_con_el_mismo_corte(self):
        self._etapa('branch_links')

    def test_regreso_al_observatorio_exclusivo_del_titular(self):
        self._etapa('panel_return_owner')

    def test_apertura_con_autores_distintos_y_critica_de_la_ronda_vigente(self):
        self._etapa('isolated_round')

    def test_sin_conexiones_de_red(self):
        self._etapa('no_network')

    def test_no_configura_django_al_importar(self):
        resultado = _hijo(
            'import importlib.util, sys\n'
            'spec = importlib.util.spec_from_file_location("panel_bajo_prueba", sys.argv[1])\n'
            'spec.loader.exec_module(importlib.util.module_from_spec(spec))\n'
            'print("django" in sys.modules)', pathlib.Path(__file__).resolve())
        self.assertEqual(resultado.returncode, 0, resultado.stderr)
        self.assertEqual(resultado.stdout.strip(), 'False')


if __name__ == '__main__':
    unittest.main()
