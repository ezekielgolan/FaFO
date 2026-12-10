from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from fafo_local_worker import assess, poll, workspace_origin
from local_jobs import enqueue, main
from web_app import app


class LocalJobsTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(TemporaryDirectory())
        self.folder = Path(tmp)
        self.token = 'a' * 64
        self.enterContext(patch.dict(os.environ, FAFO_JOB_STORE=tmp, FAFO_MAC_WORKER_TOKEN=self.token))
        self.client = app.test_client()

    def post(self, action, body):
        return self.client.post('/api/mac-worker/' + action, json=body,
                                headers={'Authorization': 'Bearer ' + self.token})

    def test_roundtrip_runs_read_only_assessment_and_returns_status_only(self):
        root = self.folder / 'input'
        root.mkdir()
        source = root / 'skip.zip'
        source.write_bytes(b'test fixture')
        reports = self.folder / 'reports'
        reports.mkdir()
        catalog = self.folder / 'projects.json'
        catalog.write_text('[{"name":"Prints","note":"General-purpose STL meshes"}]')
        job_id = enqueue('assessment')
        self.assertEqual(enqueue('assessment'), job_id)
        calls = []

        def post(action, body):
            calls.append((action, body))
            response = self.post(action, body)
            self.assertEqual(response.status_code, 200)
            return response.json

        with patch.dict(os.environ, OPENAI_API_KEY='test-not-a-credential'):
            poll(post, lambda job: assess(root, catalog, reports, job))
        self.assertEqual(calls, [('claim', {'tasks': ['assessment']}),
                                 ('complete', {'id': job_id, 'status': 'succeeded'})])
        self.assertIn('skip.zip', (reports / job_id / 'assessment.json').read_text())
        self.assertEqual(list(root.iterdir()), [source])
        self.assertEqual(source.read_bytes(), b'test fixture')
        self.assertEqual(self.post('claim', {'tasks': ['assessment']}).json, {'job': None})
        self.assertEqual(self.post('complete', {'id': job_id, 'status': 'succeeded'}).status_code, 409)

    def test_opt_in_roundtrip_returns_only_aggregates_and_reads_them_by_job(self):
        job_id = enqueue('assessment')
        catalog = self.folder / 'projects.json'
        catalog.write_text('[{"name":"3D printing","note":"Private catalog detail"}]')
        data = {'suggestions': [
            {'file': '/private/one.STL', 'project': '3D printing', 'reason': 'sensitive text'},
            {'file': 'nested/two.stl', 'project': '3D printing'},
            {'file': 'private.unknown-extension', 'project': 'uncatalogued label'},
            {'file': 'three.stl', 'project': None},
        ]}
        expected = [dict(file_type='other', project=None, count=1),
                    dict(file_type='stl', project=None, count=1),
                    dict(file_type='stl', project='3D printing', count=2)]

        def fake_assessment(*args, stdout, **kwargs):
            json.dump(data, stdout)

        def post(action, body):
            if action == 'complete':
                self.assertEqual(body, {'id': job_id, 'status': 'succeeded', 'summary': expected})
            response = self.post(action, body)
            self.assertEqual(response.status_code, 200)
            return response.json

        with patch('fafo_local_worker.subprocess.run', side_effect=fake_assessment):
            poll(post, lambda job: assess(self.folder, catalog, self.folder, job, share_summary=True))
        self.assertEqual(json.loads((self.folder / job_id / 'assessment.json').read_text()), data)
        output = StringIO()
        with patch('sys.argv', ['local_jobs.py', 'summary', job_id]), redirect_stdout(output):
            main()
        self.assertEqual(json.loads(output.getvalue()), expected)

    def test_rejects_private_fields_and_malformed_summaries(self):
        job_id = enqueue('assessment')
        self.post('claim', {'tasks': ['assessment']})
        row = dict(file_type='stl', project='3D printing', count=1)
        for summary in (None, [dict(row, file='secret.stl')], [dict(row, project='/private/name')],
                        [dict(row, file_type='private-extension')], [dict(row, count=True)], [row, row]):
            with self.subTest(summary=summary):
                self.assertEqual(self.post('complete', {'id': job_id, 'status': 'succeeded',
                                                        'summary': summary}).status_code, 400)
        self.assertEqual(self.post('complete', {'id': job_id, 'status': 'failed', 'summary': [row]}).status_code, 400)
        self.assertEqual(self.post('complete', {'id': job_id, 'status': 'succeeded'}).status_code, 200)
        with patch('sys.argv', ['local_jobs.py', 'summary', job_id]), self.assertRaises(SystemExit) as result:
            with patch('sys.stderr', new_callable=StringIO):
                main()
        self.assertEqual(result.exception.code, 1)

    def test_rejects_unauthorized_and_unapproved_jobs(self):
        job_id = enqueue('assessment')
        path = '/api/mac-worker/claim'
        self.assertEqual(self.client.post(path, json={'tasks': ['assessment']}).status_code, 401)
        self.assertEqual(self.post('claim', {'tasks': ['shell']}).status_code, 400)
        self.assertEqual(self.post('complete', {'id': job_id, 'status': 'succeeded', 'report': 'private'}).status_code, 400)
        with self.assertRaises(ValueError):
            enqueue('shell')
        self.assertEqual(self.post('claim', {'tasks': ['assessment']}).json['job']['id'], job_id)
        self.assertIsNone(self.post('claim', {'tasks': ['assessment']}).json['job'])

    def test_expired_claim_is_not_retried_or_completed(self):
        with patch('local_jobs.time.time', return_value=100000):
            job_id = enqueue('assessment')
            self.assertEqual(self.post('claim', {'tasks': ['assessment']}).json['job']['id'], job_id)
        with patch('local_jobs.time.time', return_value=104000):
            self.assertEqual(self.post('claim', {'tasks': ['assessment']}).json, {'job': None})
            self.assertEqual(self.post('complete', {'id': job_id, 'status': 'succeeded'}).status_code, 409)
            self.assertNotEqual(enqueue('assessment'), job_id)

    def test_worker_rejects_arguments_and_unknown_tasks(self):
        for job in ({'id': 'f' * 32, 'task': 'shell'},
                    {'id': 'f' * 32, 'task': 'assessment', 'root': '/'}):
            with self.subTest(job=job):
                run = Mock()
                with self.assertRaises(ValueError):
                    poll(Mock(return_value={'job': job}), run)
                run.assert_not_called()

    def test_worker_requires_https_without_credentials(self):
        self.assertEqual(workspace_origin('https://workspace.example/'), 'https://workspace.example')
        for url in ('http://workspace.example', 'https://user@workspace.example', 'https://workspace.example/path'):
            with self.subTest(url=url), self.assertRaises(ValueError):
                workspace_origin(url)


if __name__ == '__main__':
    unittest.main()
