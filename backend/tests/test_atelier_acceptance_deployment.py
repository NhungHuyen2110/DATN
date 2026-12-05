"""Pure deployment payload rehearsal; Docker API, source relay and input are mocks."""
import copy
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import atelier_acceptance_deployment as deployment


def source():
    return {'Id': deployment.AI, 'Image': deployment.IMAGE, 'State': {'Running': True},
            'Config': {'Image': deployment.IMAGE, 'Env': ['BASELINE=synthetic-existing-value',
                       'LUMIERE_AI_DIAGNOSTICS_TOKEN=synthetic-private-token'], 'User': '10001',
                       'WorkingDir': '/srv/AI', 'Cmd': ['uvicorn', 'api:app', '--port', '8000'],
                       'Entrypoint': None, 'Healthcheck': {'Test': ['CMD', 'python', '-V']},
                       'Volumes': None, 'Labels': {'com.docker.compose.project': 'prior', 'custom': 'retain'}},
            'HostConfig': {'AutoRemove': False, 'ContainerIDFile': '', 'Links': None,
                           'NetworkMode': 'baseline', 'Memory': 3221225472, 'NanoCpus': 2000000000,
                           'RestartPolicy': {'Name': 'unless-stopped', 'MaximumRetryCount': 0},
                           'Binds': ['synthetic-models:/models:ro'], 'PortBindings': {}, 'Mounts': [],
                           'OomKillDisable': False},
            'Mounts': [{'Type': 'bind', 'Source': 'synthetic-models', 'Destination': '/models', 'RW': False}],
            'NetworkSettings': {'Networks': {'baseline': {}}}}


class DeploymentPreparationTests(unittest.TestCase):
    def test_source_drift_before_apply_is_rejected_without_runtime_write(self):
        entry = {'source': 'AI/atelier_generation.py', 'new_file': False,
                 'old_sha256': deployment.digest(b'synthetic-baseline'), 'uid': 0, 'gid': 0, 'mode': 0o755}
        with patch.object(deployment, 'inspect', return_value={'State': {'Running': False}}), \
             patch.object(deployment, 'frozen', return_value={'AI': [entry]}), \
             patch.object(deployment, 'read_source', return_value=(b'synthetic-drift', {'uid': 0, 'gid': 0, 'mode': 0o755})), \
             patch.object(deployment.sd, 'api') as api:
            with self.assertRaises(AssertionError): deployment.copy_source('synthetic-id', 'AI')
            api.assert_not_called()

    def test_payload_preserves_environment_source_image_model_startup_and_limits(self):
        old = source(); before = copy.deepcopy(old)
        body = deployment.create_payload(old, 'synthetic-only-key', 'b' * 64, 'a' * 32)
        self.assertEqual(old, before)
        self.assertEqual(body['Env'][:len(old['Config']['Env'])], old['Config']['Env'])
        self.assertEqual({e.partition('=')[0] for e in body['Env'][len(old['Config']['Env']):]}, deployment.ADDITIONS)
        self.assertEqual(body['Image'], old['Image'])
        for key in ['User', 'WorkingDir', 'Cmd', 'Entrypoint', 'Healthcheck']:
            self.assertEqual(body[key], old['Config'][key])
        for key in ['Binds', 'Memory', 'NanoCpus', 'RestartPolicy', 'PortBindings']:
            self.assertEqual(body['HostConfig'][key], old['HostConfig'][key])
        self.assertEqual(body['HostConfig']['NetworkMode'], 'none')
        self.assertEqual(body['HostConfig']['Mounts'][-1]['Target'], '/atelier-acceptance')
        self.assertNotIn('synthetic-only-key', json.dumps({k: v for k, v in body.items() if k != 'Env'}))

    def test_invalid_scope_key_source_image_or_existing_override_rejected(self):
        for fault in ['key', 'scope', 'image', 'existing', 'duplicate_scope', 'too_many_scopes']:
            with self.subTest(fault=fault):
                old = source(); key, scope = 'synthetic-only-key', 'b' * 64
                if fault == 'key': key = 'invalid key'
                if fault == 'scope': scope = ''
                if fault == 'image': old['Image'] = 'sha256:wrong'
                if fault == 'existing': old['Config']['Env'].append('GROQ_API_KEY=synthetic-conflicting-key')
                if fault == 'duplicate_scope': scope = 'b' * 64 + ',' + 'b' * 64
                if fault == 'too_many_scopes': scope = ','.join(str(i) * 64 for i in range(5))
                with self.assertRaises(AssertionError): deployment.create_payload(old, key, scope, 'a' * 32)

    def test_stopped_candidate_parity_detects_unapproved_mutation(self):
        old = source()
        payload = deployment.create_payload(old, 'synthetic-only-key', 'b' * 64, 'a' * 32)
        new = {'Image': deployment.IMAGE, 'State': {'Running': False}, 'Config': {k: v for k, v in payload.items() if k != 'HostConfig'},
               'HostConfig': payload['HostConfig'], 'NetworkSettings': {'Networks': {'none': {}}},
               'Mounts': copy.deepcopy(old['Mounts']) + [{'Type': 'bind', 'Source': str(deployment.STATE), 'Destination': '/atelier-acceptance', 'RW': True}]}
        with patch.object(deployment, 'inspect', return_value=old), patch.object(deployment, 'read', return_value={'run': 'a' * 32}):
            self.assertTrue(deployment.parity(new)['only_approved_ai_environment_additions'])
            for target, field, value in [('Config', 'User', '0'), ('HostConfig', 'Memory', 0),
                                          ('Config', 'Env', new['Config']['Env'] + ['UNAPPROVED=1'])]:
                altered = copy.deepcopy(new); altered[target][field] = value
                with self.subTest(field=field), self.assertRaises(AssertionError): deployment.parity(altered)

    def test_provision_uses_only_ai_stopped_create_and_saves_no_key_or_identity(self):
        receipts, calls = {}, []
        pair = {'customer_sessions': [{'customer_id': 11, 'session_binding': 'c' * 64}]}
        with tempfile.TemporaryDirectory() as temp:
            state = Path(temp) / 'state'
            def api(method, path, body):
                calls.append((method, path))
                self.assertEqual(body['HostConfig']['NetworkMode'], 'none')
                return {'Id': 'synthetic-new-ai-id'}
            with patch.object(deployment, 'frozen'), patch.object(deployment, 'inspect', return_value=source()), \
                 patch.object(deployment, 'STATE', state), patch.object(deployment, 'OUT', Path(temp)), \
                 patch.object(deployment.sys, 'stdin', io.StringIO(json.dumps(pair))), \
                 patch.dict(deployment.os.environ, {'GROQ_API_KEY': 'synthetic-only-key'}, clear=True), \
                 patch.object(deployment.sd, 'api', side_effect=api), \
                 patch.object(deployment, 'save', side_effect=lambda name, value: receipts.update({name: value})), \
                 patch.object(deployment, 'copy_source') as relay, patch.object(deployment, 'parity', return_value={'safe': True}):
                deployment.provision()
            self.assertEqual(calls, [('POST', '/containers/create?name=' + deployment.NEW_NAME)])
            relay.assert_called_once_with('synthetic-new-ai-id', 'AI')
            self.assertEqual(list(state.iterdir()), [])  # Unarmed, no budget initialized.
            artifacts = json.dumps(receipts)
            for private in ['synthetic-only-key', 'synthetic-private-token', 'c' * 64, 'customer_id']:
                self.assertNotIn(private, artifacts)
