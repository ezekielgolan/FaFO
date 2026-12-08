import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import web_app
from project_sort import MEMORY, apply_review, plan


class FilingTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / 'Music' / 'Mixes').mkdir(parents=True)
        (self.root / 'Music/Mixes/intro.wav').touch()
        (self.root / 'take.txt').write_text('Intro remix')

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
