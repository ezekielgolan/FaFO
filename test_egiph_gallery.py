"""Synthetic candidate samples and mocked Responses calls; no private files or network."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from dry_run_content import Sample, image_part
from egiph_gallery import GALLERY_URL, MEDIA, PROJECT
from project_sort import apply_review, plan


SLIDES = {'EGIPH-GALLERY-1': MEDIA + 'one.jpg', 'EGIPH-GALLERY-2': MEDIA + 'two.png'}
DETAILS = 'red crescent above the left eye; three blue squares beneath the muzzle'
CLUE = 'EGIPH-GALLERY-2: ' + DETAILS


def response(index, clue=CLUE, project=PROJECT, evidence='project_specific'):
    choice = dict(id=str(index), project=project, evidence=evidence, reason='Observed shapes match.',
                  visual_clue=clue, catalog_clause='', sample_clue='')
    return SimpleNamespace(output_text=json.dumps({'choices': [choice]}))


class GalleryAssessmentTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.catalog = self.root / 'projects.json'
        self.entry = dict(name=PROJECT, note='The works and their derivative works can be found in the carousel at '
                          + GALLERY_URL, urls=[GALLERY_URL])
        self.enterContext(patch.dict('os.environ', OPENAI_API_KEY='test'))
        self.gallery = self.enterContext(patch('project_sort.gallery_images', return_value=SLIDES))
        self.matcher = self.enterContext(patch('project_sort.classify_images'))
        self.create = self.enterContext(patch('project_sort.OpenAI')).return_value.responses.create
        self.sample = self.enterContext(patch('dry_run_content.sample_content',
                                              return_value=Sample('image', images=(b'candidate',))))

    def assess(self, *names, other=False):
        entries = [self.entry]
        if other:
            entries.append(dict(name='Other', note='A different project.'))
        self.catalog.write_text(json.dumps(entries))
        for name in names:
            (self.root / name).touch()
        return plan(self.root, description_file=self.catalog)['rows']

    def test_only_one_candidate_and_labelled_public_images_in_each_request(self):
        self.entry.update(office_art_references={'signature': ['../obsolete.png']}, office_art_vision_enabled=True)
        self.sample.side_effect = [Sample('gif', images=(b'first', b'private second frame')),
                                   Sample('image', images=(b'second',))]
        self.create.side_effect = [response(1, 'EGIPH-GALLERY-9: ' + DETAILS), response(2)]
        first, second = self.assess('a.gif', 'b.png')
        self.matcher.assert_not_called()
        self.gallery.assert_called_once_with()
        self.assertEqual(self.create.call_count, 2)
        self.assertEqual(first['project'], '')
        self.assertEqual(second['project'], PROJECT)
        self.assertEqual(second['reason'], CLUE)
        self.assertTrue(second['suggestion_only'])
        (self.root / PROJECT).mkdir()
        with self.assertRaisesRegex(ValueError, 'review only'):
            apply_review(self.root, [second])
        self.assertTrue((self.root / 'b.png').exists())
        for call, candidate in zip(self.create.call_args_list, (b'first', b'second')):
            messages = call.kwargs['input']
            self.assertEqual(len(messages), 1)
            content = messages[0]['content']
            urls = [part['image_url'] for part in content if part['type'] == 'input_image']
            self.assertEqual(urls, [image_part(candidate)['image_url'], *SLIDES.values()])
            self.assertNotIn('obsolete', str(messages))
            for i, part in enumerate(content):
                if part.get('image_url') in SLIDES.values():
                    self.assertEqual(SLIDES[content[i - 1]['text']], part['image_url'])
            self.assertIn('recognizable derivative', call.kwargs['instructions'])

    def test_live_cli_never_offers_to_apply_a_gallery_suggestion(self):
        import io
        import runpy
        from contextlib import redirect_stdout

        script = Path(__file__).with_name('files and folders organizer.py')
        self.catalog.write_text(json.dumps([self.entry]))
        (self.root / PROJECT).mkdir()
        candidate = self.root / 'candidate.jpg'
        candidate.touch()
        self.create.return_value = response(1)
        args = [str(script), '--projects', '--root', str(self.root), '--descriptions', str(self.catalog)]
        output = io.StringIO()
        with patch('sys.argv', args), patch('builtins.input', return_value='y') as confirm, redirect_stdout(output):
            runpy.run_path(str(script), run_name='__main__')
        confirm.assert_not_called()
        self.assertIn('suggestion only: ' + CLUE, output.getvalue())
        self.assertTrue(candidate.exists())

    def test_requires_specific_visual_evidence(self):
        for clue in ('', DETAILS, 'EGIPH-GALLERY-2:', 'EGIPH-GALLERY-2: matching style; artist signature',
                     'EGIPH-GALLERY-2: same red crescent; same red crescent'):
            with self.subTest(clue=clue):
                self.create.return_value = response(1, clue)
                self.assertFalse(self.assess('image.jpg')[0]['project'])
        self.create.return_value = response(1, evidence='insufficient')
        self.assertFalse(self.assess('image.jpg')[0]['project'])

    def test_no_embedded_images_or_office_art_in_unrelated_batches(self):
        self.sample.side_effect = [Sample('pdf_pages', images=(b'page',)),
                                   Sample('video_frames', images=(b'video',)), Sample('text', text='unrelated'),
                                   Sample('image', images=(b'candidate',))]
        self.create.side_effect = [response(3), response(4)]
        rows = self.assess('a.pdf', 'b.mov', 'c.txt', 'd.jpg', other=True)
        self.assertEqual([row['project'] for row in rows], ['', '', '', PROJECT])
        self.assertEqual([row['content_status'] for row in rows[:2]], ['not_checked'] * 2)
        self.assertEqual(self.create.call_count, 2)
        text = self.create.call_args_list[0].kwargs['input']
        self.assertNotIn(PROJECT, str(text))
        self.assertNotIn('input_image', str(text))

    def test_gallery_failure_keeps_other_projects_and_refreshes_next_time(self):
        self.gallery.side_effect = [{}, {}, SLIDES]
        self.create.side_effect = [response(1), response(1, project='Other'), response(1)]
        self.assertFalse(self.assess('a.png', other=True)[0]['project'])
        self.assertNotIn(PROJECT, str(self.create.call_args.kwargs['input']))
        self.assertEqual(self.assess('a.png', other=True)[0]['project'], 'Other')
        self.assertEqual(self.assess('a.png', other=True)[0]['project'], PROJECT)
        self.assertEqual(self.gallery.call_count, 3)
        self.matcher.assert_not_called()

    def test_gallery_only_without_references_never_sends_an_image(self):
        self.gallery.return_value = {}
        self.assertFalse(self.assess('a.png')[0]['project'])
        self.create.assert_not_called()
        self.matcher.assert_not_called()

    def test_note_or_lookalike_url_does_not_enable_remote_vision(self):
        for urls in ([], GALLERY_URL, [GALLERY_URL + '/other']):
            self.entry['urls'] = urls
            self.assertFalse(self.assess('a.png')[0]['project'])
        self.create.assert_not_called()
        self.gallery.assert_not_called()
        self.sample.assert_not_called()
