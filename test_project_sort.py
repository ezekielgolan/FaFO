import io
import json
import subprocess
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import web_app
from project_sort import MEMORY, apply_review, main, plan


class FilingTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / 'Music' / 'Mixes').mkdir(parents=True)
        (self.root / 'Music/Mixes/intro.wav').touch()
        (self.root / 'take.txt').write_text('Intro remix')

    @patch.dict('os.environ', OPENAI_API_KEY='test')
    @patch('project_sort.OpenAI')
    def test_cli_reports_progress_for_five_batches_without_moving_files(self, client):
        descriptions = self.root / 'projects.json'
        descriptions.write_text('[{"name":"Sound","note":"Audio editing"}]')
        for i in range(99):
            (self.root / f'sample-{i:02}.png').touch()
        files_before = sorted(self.root.iterdir())
        stdout, stderr = io.StringIO(), io.StringIO()
        create = client.return_value.responses.create

        def check_live_progress(**kwargs):
            batch_num = create.call_count
            self.assertIn(f'Checking files {(batch_num - 1) * 20 + 1}–{batch_num * 20} of 100', stderr.getvalue())
            self.assertEqual(stdout.getvalue(), '')
            return type('Response', (), {'output_text': '{"choices":[]}'})()

        create.side_effect = check_live_progress
        with patch.object(sys, 'argv', ['project_sort.py', '--root', str(self.root), '--descriptions',
                                         str(descriptions), '--progress']), redirect_stdout(stdout), redirect_stderr(stderr):
            self.assertEqual(main(), 0)
        self.assertEqual(create.call_count, 5)
        self.assertEqual(len(json.loads(stdout.getvalue())['suggestions']), 100)
        self.assertEqual(stderr.getvalue().count('Batch complete: 0 suggested, 20 unassigned.'), 5)
        self.assertIn('1 with text excerpts, 19 by filename only', stderr.getvalue())
        self.assertEqual(sorted(self.root.iterdir()), files_before)

    def test_manual_correction_and_repeat(self):
        r = plan(self.root, False)['rows'][0]
        self.assertEqual(apply_review(self.root, [r]), 0)
        r.update(project='Music', folder='Mixes', corrected=True)
        self.assertEqual(apply_review(self.root, [r]), 1)
        self.assertEqual((self.root / 'Music/Mixes/take.txt').read_text(), 'Intro remix')
        self.assertEqual(json.loads((self.root / MEMORY).read_text())[0]['folder'], 'Mixes')
        self.assertFalse(plan(self.root, False)['rows'])

    @patch.dict('os.environ', OPENAI_API_KEY='test')
    @patch('project_sort.OpenAI')
    def test_ai_uses_filed_examples_and_validates_choices(self, client):
        create = client.return_value.responses.create
        create.return_value.output_text = '{"choices":[{"file":"take.txt","project":"Music","folder":"Mixes"}]}'
        self.assertEqual(plan(self.root)['rows'][0]['folder'], 'Mixes')
        self.assertIn('intro.wav', create.call_args.kwargs['input'])
        self.assertIn('Intro remix', create.call_args.kwargs['input'])
        create.return_value.output_text = create.return_value.output_text.replace('Mixes', '../etc')
        self.assertEqual(plan(self.root)['rows'][0]['project'], '')

    @patch.dict('os.environ', OPENAI_API_KEY='test')
    @patch('project_sort.OpenAI')
    def test_description_only_skips_examples_and_history(self, client):
        descriptions = self.root / 'projects.json'
        descriptions.write_text(json.dumps([dict(name='Sound', note='Audio editing', urls=['https://example.com'])]))
        (self.root / MEMORY).write_text('Not valid JSON; this must not be read')
        (self.root / 'unknown.txt').touch()
        create = client.return_value.responses.create
        create.return_value.output_text = json.dumps({'choices': [
            dict(file='take.txt', project='Sound', folder=''),
            dict(file='unknown.txt', project='Music', folder='Mixes'),
        ]})
        result = plan(self.root, description_file=descriptions)
        self.assertEqual(result['notice'], '')
        self.assertEqual([(row['file'], row['project']) for row in result['rows']],
                         [('take.txt', 'Sound'), ('unknown.txt', '')])
        prefix, payload = create.call_args.kwargs['input'].split('\n', 1)
        self.assertIn('JSON', prefix)
        self.assertEqual(json.loads(payload), {
            'projects': {'Sound': {'description': 'Audio editing', 'folders': ['']}},
            'files': [dict(file='take.txt', excerpt='Intro remix'), dict(file='unknown.txt', excerpt='')],
        })
        self.assertTrue((self.root / 'take.txt').is_file())

    @patch.dict('os.environ', OPENAI_API_KEY='test')
    @patch('project_sort.OpenAI')
    def test_review_saves_reason_for_confirmed_suggestion_and_reuses_it(self, openai):
        create = openai.return_value.responses.create
        create.return_value.output_text = json.dumps({'choices': [dict(file='take.txt', project='Music', folder='Mixes')]})
        with patch.object(web_app, 'WORKSPACE', self.root):
            client = web_app.app.test_client()
            review = client.post('/api/projects/review', json=dict(root='.'))
            row = review.json['rows'][0]
            self.assertEqual((row['project'], row['folder']), ('Music', 'Mixes'))
            lesson = dict(file='take.txt', project='Music', folder='Mixes', reason='This is a remix, not a raw recording.')
            row.update(reason='  ' + lesson['reason'] + '  ', corrected=False)
            result = client.post('/api/projects/apply', json=dict(root='.', rows=[row]))
            self.assertEqual(result.json, {'moved': 1})
            self.assertEqual(json.loads((self.root / MEMORY).read_text()), [lesson])
            (self.root / 'another.txt').touch()
            self.assertEqual(client.post('/api/projects/review', json=dict(root='.')).status_code, 200)
            self.assertEqual(json.loads(create.call_args.kwargs['input'])['corrections'], [lesson])

    def test_blank_reason_is_optional_and_invalid_reason_does_not_move_file(self):
        row = plan(self.root, False)['rows'][0]
        row.update(project='Music', folder='Mixes')
        for reason in [123, 'x' * 501]:
            with self.assertRaises(ValueError):
                apply_review(self.root, [{**row, 'reason': reason}])
            self.assertTrue((self.root / 'take.txt').is_file())
        self.assertEqual(apply_review(self.root, [{**row, 'reason': '   '}]), 1)
        self.assertFalse((self.root / MEMORY).exists())

    def test_invalid_stale_and_colliding_plans(self):
        r = plan(self.root, False)['rows'][0]
        for overrides in [dict(file='../outside'), dict(version='stale'), dict(project='Music', folder='../outside')]:
            with self.assertRaises(ValueError):
                apply_review(self.root, [{**r, **overrides}])
        (self.root / 'Music/take.txt').write_text('Original')
        with self.assertRaises(ValueError):
            apply_review(self.root, [{**r, 'project': 'Music'}])
        self.assertEqual((self.root / 'Music/take.txt').read_text(), 'Original')

    def test_web_root_boundary(self):
        with patch.object(web_app, 'WORKSPACE', self.root):
            client = web_app.app.test_client()
            for root in ['..', '/tmp', 'missing']:
                self.assertEqual(client.post('/api/projects/review', json=dict(root=root)).status_code, 400)

    def test_cli_dry_run(self):
        (self.root / 'empty').mkdir()
        for flags in [['--projects'], ['--organize-only', '--prune-empty-dirs', '--dedupe-apply']]:
            subprocess.run([sys.executable, str(web_app.SCRIPT), '--root', str(self.root), '--dry-run', *flags],
                           env={'HOME': str(self.root)}, check=True, capture_output=True)
        self.assertTrue((self.root / 'empty').is_dir())
        self.assertTrue((self.root / 'take.txt').is_file())
