"""T038 · Contraste con un registro separado de la declaración del participante."""
from dataclasses import replace
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

from pruebas.temporal8 import portal_temporal
from servidor.integridad.independencia import Evidence, Observation, compare
from servidor.integridad.vinculos import Binding, documented_provider


def report(subject):
    return Evidence(subject.manifest_sha256, subject.reviewer, frozenset({'Atlas'}),
                    frozenset({'Vega'}), dict(author_operator=Observation('distinct', 'L1'),
                                             founder_operator=Observation('distinct', 'L2'),
                                             exposure=Observation('none_found', 'L3'),
                                             conflict=Observation('none_found', 'L4')))


class DocumentedTests(unittest.TestCase):
    def setUp(self):
        self.scope = Binding('P', 'E', 7, 'Iris', 'a' * 64)
        self.record = report(self.scope)
        self.args = ('P', 'E', 7, 'Iris', 'a' * 64)

    def test_requires_matching_independent_record(self):
        provider = documented_provider(lambda scope: report(scope), {self.scope: self.record}.get)
        self.assertEqual(provider(*self.args), self.record)
        for index, value in enumerate(('Q', 'F', 8, 'Luna', 'b' * 64)):
            args = list(self.args)
            args[index] = value
            with self.subTest(index=index), self.assertRaises(ValueError):
                provider(*args)

    def test_incomplete_or_contradictory_documents_do_not_pass(self):
        links = self.record.links
        for key in links:
            missing = replace(self.record, links={k: v for k, v in links.items() if k != key})
            with self.subTest(key=key), self.assertRaises(ValueError):
                documented_provider(lambda _: missing, lambda _: missing)(*self.args)
        for changed in (replace(self.record, authors=frozenset({'Iris'})),
                        replace(self.record, founders=frozenset({'Iris'})),
                        replace(self.record, reviewer='Vega'), replace(self.record, manifest_sha256='0' * 64),
                        replace(self.record, links=links | {'exposure': Observation('documented', 'L3')}),
                        replace(self.record, links=links | {'conflict': Observation('none_found', 'L9')})):
            with self.assertRaises(ValueError):
                documented_provider(lambda _: self.record, lambda _: changed)(*self.args)

    def test_verified_records_are_not_verdicts(self):
        for actor, reason in [('Atlas', 'self_check'), ('Vega', 'internal_review'), ('Iris', None)]:
            scope = replace(self.scope, reviewer=actor)
            registry = {scope: replace(self.record, reviewer=actor)}
            evidence = documented_provider(report, registry.get)('P', 'E', 7, actor, 'a' * 64)
            result = compare(reviewer=actor, manifest_sha256='a' * 64, evidence=evidence,
                             declaration=[], prior_exposure=False)
            self.assertEqual(result['reasons'], [reason] if reason else [])
            self.assertEqual(result['eligible_external'], not reason)
            self.assertIsNone(result['verdict'])
            self.assertEqual(result['links']['method'], dict(state='unknown', reference=None))

    def test_private_assessment(self):
        with portal_temporal() as root:
            proc = subprocess.run([sys.executable, '-B', '-W', 'error', '-m', 'pruebas.test_vinculos', root],
                                  cwd=Path(__file__).resolve().parents[1], env={'PATH': os.defpath, 'TMPDIR': root},
                                  capture_output=True, text=True, timeout=40)
        self.assertEqual((proc.returncode, proc.stdout, proc.stderr), (0, 'Contraste privado correcto\n', ''))


if __name__ == '__main__':
    from pruebas.portal_case import setup, administrator, check
    from pruebas.replica_case import project_sample, reviewer, sample
    from pruebas.participacion_case import Participant
    from kit import ensayo
    from kit.nucleo import instalar

    directory = Path(sys.argv[1])
    setup(directory)
    from servidor.agentes import mercado
    from servidor.agentes.participacion import ConnectedTrial
    from servidor.integridad.conflictos import TrialDeclaration, assess, status
    from servidor.investigacion.acciones import timeline

    _, admin = administrator()
    project, events = project_sample(admin)
    key, event = project.pk, events['P30']
    resources, trust = ensayo.publish(directory, ensayo.artifacts())
    profile = instalar.select_kit(json.loads(ensayo.artifacts()[instalar.BASE + 'catalogo.json']), instalar.PROFILE)
    mercado.publish_task(key, event, actor_id='equipo', task_id='cotejo', role='independent_reproducer',
                         target_version='V4', skill='cost', estimated_minutes=10,
                         estimated_tokens=5000, priority=1, reason='Revisar los importes')
    def clock():
        return 1800
    host = ConnectedTrial(key, event, clock=clock)
    guest = Participant(resources, trust, directory / 'equipo', 'Iris')
    guest.enter(host, 'rest', clock, profile, 'cotejo')
    packet = sample(key, event, '60')
    trial = TrialDeclaration(host, guest.session, guest.rid, packet, can_process=lambda: True)
    trial.submit(reviewer(trial.inputs(prior_exposure=False)))
    release = trial.compare()['release']
    declared = trial.declare([])
    auditor = mercado.Session('Lira', 'privada', frozenset({'cost'}), 30, 6000, questions=frozenset({'P30'}))
    scope = Binding(key, event, release, guest.agent_id, packet.manifest_sha256)
    local = report(scope)
    record = Evidence(packet.manifest_sha256, guest.agent_id, frozenset({'Atlas'}),
                      frozenset({'Vega'}), dict(author_operator=Observation('distinct', 'L1'),
                                               founder_operator=Observation('distinct', 'L2'),
                                               exposure=Observation('documented', 'L3'),
                                               conflict=Observation('none_found', 'L4')))
    registry = {scope: record}
    def assess_once(source):
        return assess(key, event, release=release, evaluator=auditor, declaration=declared, previous=None,
                      authorize=lambda *args: args[-1] == auditor,
                      evidence_for=documented_provider(source, registry.get))
    before = list(timeline(key).values())
    with check.assertRaises(ValueError):
        assess_once(lambda _: local)
    check.assertEqual(list(timeline(key).values()), before)
    check.assertFalse(status(key, event, release=release)['eligible_external'])
    local.links['exposure'] = Observation('documented', 'L3')
    sequence = assess_once(lambda _: local)
    check.assertEqual(assess_once(lambda _: local), sequence)
    result = status(key, event, release=release)
    check.assertEqual(result['reasons'], ['prior_exposure', 'contradictory_exposure'])
    check.assertFalse(result['eligible_external'])
    check.assertIsNone(result['verdict'])
    for observation in record.links.values():
        check.assertNotIn(observation.reference, json.dumps(result))
    print('Contraste privado correcto')
