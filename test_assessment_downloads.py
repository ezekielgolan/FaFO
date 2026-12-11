from contextlib import closing
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import Mock, patch

import pymupdf

from assessment_downloads import LINK_TTL, issue_link
from fafo_local_worker import poll, render_pdf
from local_jobs import connect, enqueue
from web_app import app


class AssessmentDownloadTests(unittest.TestCase):
    def setUp(self):
        self.reports = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.auth = {'Authorization': 'Bearer ' + 'a' * 64}
        self.enterContext(patch.dict(os.environ, FAFO_JOB_STORE=str(self.reports / 'queue'),
                                     FAFO_MAC_WORKER_TOKEN='a' * 64))
        self.client = app.test_client()
        self.assessment_id = enqueue('assessment')
        self.post('claim', {'tasks': ['assessment']})
        self.assertEqual(self.post('complete', {'id': self.assessment_id, 'status': 'succeeded'})['status'], 'succeeded')

    def post(self, action, body, *, pdf=None):
        if pdf is None:
            response = self.client.post('/api/mac-worker/' + action, json=body, headers=self.auth)
        else:
            response = self.upload(body['id'], pdf)
        self.assertEqual(response.status_code, 200)
        return response.json

    def upload(self, job_id, pdf, *, authorized=True):
        headers = self.auth if authorized else {}
        return self.client.post('/api/mac-worker/complete', data=pdf, content_type='application/pdf',
                                headers={**headers, 'X-FaFO-Job': job_id})

    def make_link(self, job_id):
        with closing(connect()) as db, db:
            return issue_link(db, job_id, int(time.time())).split('#')[1]

    def test_approved_worker_renders_existing_report_and_link_redeems_exactly_once(self):
        folder = self.reports / self.assessment_id
        folder.mkdir()
        source = folder / 'assessment.json'
        report = json.dumps({'suggestions': [{'file': 'secret.stl', 'project': 'Prints', 'reason': 'A private reason.'}]})
        source.write_text(report)
        job_id = enqueue('assessment-pdf', self.assessment_id)
        self.assertEqual(enqueue('assessment-pdf', self.assessment_id), job_id)
        self.assertEqual(self.post('claim', {'tasks': ['assessment']}), {'job': None})
        poll(self.post, run_pdf=lambda target: render_pdf(self.reports, target))
        self.assertEqual(source.read_text(), report)
        self.assertEqual(list(folder.iterdir()), [source])
        token = self.make_link(job_id)
        with self.assertRaises(ValueError):
            self.make_link(job_id)
        self.assertEqual(self.client.get('/assessment-download').status_code, 200)
        self.assertEqual(self.client.post('/assessment-download', data='A' * 43).status_code, 410)
        response = self.client.post('/assessment-download', data=token)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers['Cache-Control'], 'no-store')
        self.assertIn('attachment', response.headers['Content-Disposition'])
        with pymupdf.open(stream=response.data, filetype='pdf') as doc:
            text = doc[0].get_text()
        self.assertIn('secret.stl', text)
        self.assertIn('A private reason.', text)
        self.assertEqual(self.client.post('/assessment-download', data=token).status_code, 410)
        with closing(connect()) as db:
            self.assertIsNone(db.execute('SELECT 1 FROM assessment_downloads WHERE job_id=?', (job_id,)).fetchone())

    def test_successful_assessment_automatically_queues_and_links_pdf(self):
        job_id = enqueue('assessment')
        source = self.reports / job_id / 'assessment.json'
        ready = Mock()

        def assess_fixture(target):
            self.assertEqual(target, job_id)
            source.parent.mkdir()
            source.write_text(json.dumps({'suggestions': [{'file': 'sample.stl', 'project': None}]}))

        def post(action, body, *, pdf=None, issue_link=False):
            if pdf is None:
                return self.post(action, body)
            self.assertTrue(issue_link)
            response = self.client.post('/api/mac-worker/complete', data=pdf, content_type='application/pdf',
                                        headers={**self.auth, 'X-FaFO-Job': body['id'], 'X-FaFO-Issue-Link': '1'})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers['Cache-Control'], 'no-store')
            return response.json

        def render(target):
            self.assertEqual(target, job_id)
            return render_pdf(self.reports, target)

        poll(post, assess_fixture, run_pdf=render, link_ready=ready)
        ready.assert_not_called()
        poll(post, run_pdf=render, link_ready=ready)
        ready.assert_called_once()
        target, path = ready.call_args.args
        self.assertEqual(target, job_id)
        route, token = path.split('#')
        with closing(connect()) as db:
            row = db.execute('''SELECT expires, token_hash FROM assessment_downloads JOIN assessment_pdf_jobs
                                USING (job_id) WHERE assessment_id=?''', (job_id,)).fetchone()
        self.assertNotEqual(row['token_hash'], token)
        self.assertLessEqual(row['expires'] - int(time.time()), LINK_TTL)
        self.assertEqual(self.client.post(route, data='A' * 43).status_code, 410)
        response = self.client.post(route, data=token)
        self.assertEqual(response.status_code, 200)
        with pymupdf.open(stream=response.data, filetype='pdf') as doc:
            self.assertIn('sample.stl', doc[0].get_text())
        self.assertEqual(self.client.post(route, data=token).status_code, 410)
        self.assertTrue(source.is_file())

    def test_failed_assessment_does_not_queue_pdf(self):
        enqueue('assessment')
        render = Mock()
        ready = Mock()
        poll(self.post, Mock(side_effect=ValueError), run_pdf=render, link_ready=ready)
        self.assertEqual(self.post('claim', {'tasks': ['assessment-pdf']}), {'job': None})
        render.assert_not_called()
        ready.assert_not_called()

    def test_multilingual_report_fits_worker_upload_limit(self):
        folder = self.reports / self.assessment_id
        folder.mkdir()
        suggestions = [
            {'file': f'{index}-מסמך.stl', 'project': 'Prints', 'reason': 'טקסט 中文 sample reason'}
            for index in range(13)
        ]
        (folder / 'assessment.json').write_text(json.dumps({'suggestions': suggestions}), encoding='utf-8')
        content = render_pdf(self.reports, self.assessment_id)
        with pymupdf.open(stream=content, filetype='pdf') as doc:
            self.assertEqual(len(doc), 2)
            for page in doc:
                self.assertIn('中文', page.get_text())
                self.assertIn('sample reason', page.get_text())

    def test_expired_link_and_unauthorized_or_wrong_job_upload(self):
        with self.assertRaises(ValueError):
            enqueue('assessment-pdf', 'f' * 32)
        job_id = enqueue('assessment-pdf', self.assessment_id)
        pdf = b'%PDF-1.7\n%%EOF\n'
        self.assertEqual(self.upload(job_id, pdf, authorized=False).status_code, 401)
        self.assertEqual(self.upload(job_id, pdf).status_code, 409)
        self.assertEqual(self.post('claim', {'tasks': ['assessment-pdf']})['job']['assessment_id'], self.assessment_id)
        self.assertEqual(self.upload(job_id, b'not a PDF').status_code, 400)
        self.assertEqual(self.upload(self.assessment_id, pdf).status_code, 409)
        self.assertEqual(self.upload(job_id, pdf).status_code, 200)
        token = self.make_link(job_id)
        with patch('assessment_downloads.time.time', return_value=int(time.time()) + LINK_TTL):
            self.assertEqual(self.client.post('/assessment-download', data=token).status_code, 410)

    def test_worker_rejects_paths_even_when_pdf_is_approved(self):
        run = Mock()
        job = {'id': 'e' * 32, 'task': 'assessment-pdf', 'assessment_id': '../private'}
        with self.assertRaises(ValueError):
            poll(Mock(return_value={'job': job}), run_pdf=run)
        run.assert_not_called()
        folder = self.reports / self.assessment_id
        folder.mkdir()
        external = self.reports / 'unrelated.json'
        external.write_text('{"suggestions": []}')
        (folder / 'assessment.json').symlink_to(external)
        with self.assertRaises(ValueError):
            render_pdf(self.reports, self.assessment_id)
