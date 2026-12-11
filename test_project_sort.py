import io
import json
import runpy
import subprocess
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

from dry_run_content import SHEET, WORD

import web_app
from project_sort import MEMORY, apply_review, main, plan


class FilingTests(unittest.TestCase):
    @patch.dict('os.environ', OPENAI_API_KEY='test')
    @patch('project_sort.OpenAI')
    def test_dry_run_sends_key_people_as_project_context(self, client):
        descriptions = self.root / 'projects.json'
        descriptions.write_text(json.dumps([
            dict(name='Sound', note='Audio editing and mix revision notes', key_people=[
                dict(name=' Alex Rivera ', aliases=[' Alex R. '], role=' Sound editor '),
                dict(name='Jamie Lake'),
            ]),
            dict(name='Archive', note='Reference material'),
        ]))
        (self.root / 'take.txt').write_text('Mix revision notes from sound editor Alex Rivera')
        create = client.return_value.responses.create
        create.return_value.output_text = json.dumps({'choices': [
            dict(id='1', project='Sound', evidence='project_specific', sample_clue='mix revision notes',
                 reason='The sound editor discusses mix revisions.'),
        ]})
        self.assertEqual(plan(self.root, description_file=descriptions)['rows'][0]['project'], 'Sound')
        kwargs = create.call_args.kwargs
        header = kwargs['input'][0]['content'][0]['text']
        projects = json.loads(header.split('\n', 1)[1])['projects']
        self.assertEqual(projects['Sound']['key_people'], [
            dict(name='Alex Rivera', aliases=['Alex R.'], role='Sound editor'),
            dict(name='Jamie Lake', aliases=[], role=''),
        ])
        self.assertNotIn('key_people', projects['Archive'])
        self.assertIn('a name in personal', kwargs['instructions'])
        self.assertIn('concrete link to its work', kwargs['instructions'])

    @patch.dict('os.environ', OPENAI_API_KEY='test')
    @patch('project_sort.OpenAI')
    def test_catalog_leaves_weak_and_unsubstantiated_choices_unassigned(self, client):
        descriptions = self.root / 'projects.json'
        descriptions.write_text(json.dumps([
            dict(name='Music', note='Recording and mixing tracks for the Midnight album',
                 key_people=[dict(name='Alex Rivera', role='Mix engineer')]),
            dict(name='FaFO', note='Project-first file classification and review'),
            dict(name='Art', note='Artwork commissioned for a specific client'),
        ]))
        samples = [
            ('bank.txt', 'Account confirmation for Alex Rivera.', 'Music', 'insufficient',
             'The name is an account-holder reference, not evidence of work on the album.'),
            ('network.txt', 'Restart network discovery.', 'FaFO', 'insufficient',
             'Network discovery is a generic utility, not evidence of work on the organizer.'),
            ('painting.txt', 'A colorful animal painting.', 'Art', 'insufficient',
             'Style alone does not connect the artwork to the client.'),
            ('take.txt', 'Alex Rivera: updated mix for the Midnight album.', 'Music', 'project_specific',
             'The sample discusses mixing the album named in the catalog.'),
            ('unknown.txt', 'General project notes.', 'Music', None, 'No identifiable link to the album.'),
        ]
        choices = []
        for i, (filename, text, project, evidence, reason) in enumerate(samples, 1):
            (self.root / filename).write_text(text)
            choice = dict(id=str(i), project=project, reason=reason)
            if evidence is not None:
                choice['evidence'] = evidence
            if filename == 'take.txt':
                choice['sample_clue'] = 'Midnight album'
            choices.append(choice)
        client.return_value.responses.create.return_value.output_text = json.dumps(dict(choices=choices))
        rows = plan(self.root, description_file=descriptions)['rows']
        self.assertEqual([row['project'] for row in rows], ['', '', '', 'Music', ''])
        self.assertEqual([row['reason'] for row in rows[:4]], [sample[-1] for sample in samples[:3]] +
                          ['A phrase about the project’s work appears in both the content sample and the catalog.'])
        self.assertTrue(all((self.root / sample[0]).is_file() for sample in samples))
        instructions = client.return_value.responses.create.call_args.kwargs['instructions']
        self.assertIn('name an observed detail in the sample', instructions)
        self.assertIn('generic bank transfers or amounts do not imply rental income', instructions)
        self.assertIn('omit that candidate', instructions)
        self.assertIn('"insufficient" and an empty project', instructions)

    @patch.dict('os.environ', OPENAI_API_KEY='test')
    @patch('project_sort.OpenAI')
    def test_catalog_compares_stl_candidates_regardless_of_order(self, client):
        descriptions = self.root / 'projects.json'
        clause = 'Accepts general-purpose STL files.'
        descriptions.write_text(json.dumps([
            dict(name='LSZ-Solid', note='Designs the Green Architecture Playground canopy.'),
            dict(name='3D printing', note=clause),
            dict(name='Fabrication', note=clause),
        ]))
        (self.root / 'take.txt').unlink()
        mesh = self.root / 'gallery.stl'
        mesh.write_text('solid bracket\nvertex 0 0 0\nvertex 0 5 0\nvertex 5 0 0\nendsolid bracket\n')
        generic = dict(id='1', project='3D printing', evidence='format_match', catalog_clause=clause,
                       reason='The catalog explicitly accepts general-purpose STL files.')
        unsupported = dict(id='1', project='LSZ-Solid', evidence='project_specific',
                           reason='The excerpt mentions a binary STL mesh file, consistent with 3D design and printing work.')
        specific = dict(unsupported, visual_clue='A distinctive canopy layout matching the playground design.',
                        reason='The preview shows the distinctive playground canopy layout.')
        create = client.return_value.responses.create
        for candidates, expected in [([generic, unsupported], generic), ([unsupported, generic], generic),
                                     ([specific, generic], specific), ([generic, specific], specific)]:
            with self.subTest(candidates=candidates):
                create.return_value.output_text = json.dumps(dict(choices=candidates))
                row, = plan(self.root, description_file=descriptions)['rows']
                self.assertEqual((row['project'], row['reason']), (expected['project'], expected['reason']))
        other_format_match = dict(generic, project='Fabrication')
        for candidates in ([generic, other_format_match], [other_format_match, generic]):
            create.return_value.output_text = json.dumps(dict(choices=candidates))
            row, = plan(self.root, description_file=descriptions)['rows']
            self.assertEqual((row['project'], row['reason']),
                             ('', 'Equally supported matches: 3D printing, Fabrication.'))
        for invalid_clause in ('Accepts general-purpose OBJ files.', 'files.'):
            create.return_value.output_text = json.dumps(dict(choices=[dict(generic, catalog_clause=invalid_clause)]))
            row, = plan(self.root, description_file=descriptions)['rows']
            self.assertEqual(row['project'], '')
        self.assertIn('compare the sample against every project description', create.call_args.kwargs['instructions'])
        schema = create.call_args.kwargs['text']['format']
        self.assertTrue(schema['strict'])
        candidate = schema['schema']['properties']['choices']['items']
        self.assertIn('id', candidate['required'])
        self.assertEqual(candidate['properties']['evidence']['enum'], ['project_specific', 'format_match', 'insufficient'])
        self.assertTrue(mesh.is_file())

    @patch.dict('os.environ', OPENAI_API_KEY='test')
    @patch('project_sort.OpenAI')
    def test_catalog_ranks_valid_candidates_even_when_one_omits_its_id(self, client):
        descriptions = self.root / 'projects.json'
        clause = 'Accepts general-purpose STL files.'
        descriptions.write_text(json.dumps([
            dict(name='LSZ-Solid', note='Designs the playground canopy.'),
            dict(name='3D printing', note=clause),
        ]))
        (self.root / 'take.txt').unlink()
        (self.root / 'mesh.stl').write_text('solid bracket\nvertex 0 0 0\nvertex 0 5 0\nvertex 5 0 0\nendsolid bracket\n')
        choices = [dict(project='LSZ-Solid', evidence='project_specific', reason='A stray candidate.'),
                   dict(id='1', project='LSZ-Solid', evidence='project_specific', reason='It is an STL.'),
                   dict(id=1, project='3D printing', evidence='format_match', catalog_clause=clause,
                        reason='The catalog accepts generic STL files.')]
        client.return_value.responses.create.return_value.output_text = json.dumps(dict(choices=choices))
        result = plan(self.root, description_file=descriptions)
        row, = result['rows']
        self.assertEqual((result['notice'], row['project']), ('', '3D printing'))

    @patch.dict('os.environ', OPENAI_API_KEY='test')
    @patch('project_sort.OpenAI')
    def test_catalog_explains_bad_batch_and_continues(self, client):
        descriptions = self.root / 'projects.json'
        descriptions.write_text('[{"name":"Sound","note":"Audio editing"}]')
        (self.root / 'take.txt').write_text('Audio editing')
        for i in range(20):
            (self.root / f'sample-{i:02}.txt').write_text('Audio editing')
        create = client.return_value.responses.create
        create.side_effect = [
            type('Response', (), {'output_text': '{"choices": {}}'})(),
            type('Response', (), {'output_text': '{"choices":[{"id":"21","project":"Sound",'
                                               '"evidence":"project_specific","sample_clue":"Audio editing","reason":"Audio editing work."}]}'})(),
        ]
        result = plan(self.root, description_file=descriptions)
        self.assertEqual(create.call_count, 2)
        self.assertIn('files 1–20: invalid candidate response', result['notice'])
        self.assertEqual(result['rows'][0]['reason'], 'AI suggestions unavailable for this batch.')
        self.assertEqual(result['rows'][20]['project'], 'Sound')

    @patch.dict('os.environ', OPENAI_API_KEY='test')
    @patch('project_sort.OpenAI')
    def test_spreadsheet_requires_a_sampled_project_clue(self, client):
        (self.root / 'take.txt').unlink()
        descriptions = self.root / 'projects.json'
        clause = 'Accepts general-purpose XLSX files.'
        descriptions.write_text(json.dumps([
            dict(name='AirBnb', note=f'Host payout records for Cedar Cabin. {clause}'),
            dict(name='Personal', note='Personal identity and household records.'),
        ]))
        workbook = self.root / 'transfers.xlsx'
        create = client.return_value.responses.create
        candidate = dict(id='1', project='AirBnb', evidence='project_specific',
                         reason='The transfers could be rental payments.')
        for cell, choice, expected in [
            ('Bank transfer', candidate, ''),
            ('Bank transfer', dict(candidate, sample_clue='Bank transfer'), ''),
            ('Bank transfer', dict(candidate, sample_clue='Cedar Cabin'), ''),
            ('Bank transfer', dict(candidate, evidence='format_match', catalog_clause=clause), ''),
            ('CEDAR CABIN reservation payout', dict(candidate, sample_clue='Cedar Cabin',
                                                   reason='This is a payout for a listed property.'), 'AirBnb'),
        ]:
            with self.subTest(cell=cell, choice=choice):
                with ZipFile(workbook, 'w') as archive:
                    archive.writestr('xl/worksheets/sheet1.xml',
                                     f'<worksheet xmlns="{SHEET[1:-1]}"><sheetData><row>'
                                     f'<c t="inlineStr"><is><t>{cell}</t></is></c>'
                                     '</row></sheetData></worksheet>')
                create.return_value.output_text = json.dumps(dict(choices=[choice]))
                row, = plan(self.root, description_file=descriptions)['rows']
                self.assertEqual(row['project'], expected)
                self.assertEqual(row['content_status'], 'sampled')
                self.assertNotIn(cell, row['reason'])
                self.assertTrue(workbook.is_file())

    @patch.dict('os.environ', OPENAI_API_KEY='test')
    @patch('project_sort.OpenAI')
    def test_document_rejects_invented_or_name_only_project_links(self, client):
        descriptions = self.root / 'projects.json'
        descriptions.write_text(json.dumps([
            dict(name='Exhibit', note='Anna Example coordinates the Harbor Exhibit.',
                 key_people=[dict(name='Anna Example', aliases=['A. Example'])]),
        ]))
        candidate = dict(id='1', project='Exhibit', evidence='project_specific',
                         reason='The document is connected to the exhibit coordinator.')
        for text, clue, expected in [
            ('Unrelated account statement.', 'Harbor Exhibit', ''),
            ('Account confirmation for Anna Example.', 'Anna Example', ''),
            ('The Harbor Exhibit installation schedule.', 'Harbor Exhibit', 'Exhibit'),
        ]:
            with self.subTest(clue=clue, expected=expected):
                (self.root / 'take.txt').write_text(text)
                client.return_value.responses.create.return_value.output_text = json.dumps({
                    'choices': [dict(candidate, sample_clue=clue)],
                })
                row, = plan(self.root, description_file=descriptions)['rows']
                self.assertEqual(row['project'], expected)
                self.assertNotEqual(row['reason'], candidate['reason'])

    @patch.dict('os.environ', OPENAI_API_KEY='test')
    @patch('project_sort.OpenAI')
    def test_word_document_rejects_a_merely_plausible_commission(self, client):
        (self.root / 'take.txt').unlink()
        descriptions = self.root / 'projects.json'
        clause = 'The Blue Heron mural commission brief is a DOCX document.'
        descriptions.write_text(json.dumps([dict(name='Office Art', note=clause)]))
        candidate = dict(id='1', project='Office Art', evidence='project_specific', sample_clue='Blue Heron mural',
                         reason='The document is consistent with the commission.')
        document = self.root / 'vendor.docx'
        generic = 'Our artisan workshop makes products to customer specifications.'
        for text, choice, expected in [
            (generic, candidate, ''),
            (generic, dict(candidate, evidence='format_match', catalog_clause=clause, sample_clue=''), ''),
            ('Installation dates for the Blue Heron mural.', candidate, 'Office Art'),
        ]:
            with self.subTest(evidence=choice['evidence'], expected=expected):
                with ZipFile(document, 'w') as archive:
                    archive.writestr('word/document.xml',
                                     f'<w:document xmlns:w="{WORD[1:-1]}"><w:body><w:p><w:r>'
                                     f'<w:t>{text}</w:t></w:r></w:p></w:body></w:document>')
                client.return_value.responses.create.return_value.output_text = json.dumps({'choices': [choice]})
                row, = plan(self.root, description_file=descriptions)['rows']
                self.assertEqual((row['content_source'], row['content_status'], row['project']),
                                 ('docx', 'sampled', expected))
                self.assertNotEqual(row['reason'], candidate['reason'])

    def test_dry_run_rejects_malformed_key_people(self):
        descriptions = self.root / 'projects.json'
        for people in [None, 'Alex', ['Alex'], [{}], [dict(name='  ')],
                       [dict(name='Alex', aliases='A')], [dict(name='Alex', aliases=[123])],
                       [dict(name='Alex', role=123)]]:
            with self.subTest(people=people):
                descriptions.write_text(json.dumps([dict(name='Sound', note='Audio editing', key_people=people)]))
                with self.assertRaisesRegex(ValueError, 'Sound: .*key_people'):
                    plan(self.root, use_ai=False, description_file=descriptions)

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
            (self.root / f'sample-{i:02}.txt').write_text('Sound editing')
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
        self.assertIn('20 with readable content, 0 skipped', stderr.getvalue())
        self.assertTrue(all(row['content_status'] == 'sampled' for row in json.loads(stdout.getvalue())['suggestions']))
        self.assertEqual(sorted(self.root.iterdir()), files_before)

    @patch.dict('os.environ', OPENAI_API_KEY='test')
    @patch('project_sort.OpenAI')
    def test_dry_run_does_not_ask_ai_to_guess_from_unreadable_files(self, client):
        descriptions = self.root / 'projects.json'
        descriptions.write_text('[{"name":"Sound","note":"Audio editing"}]')
        (self.root / 'take.txt').unlink()
        (self.root / 'Sound.zip').touch()
        result = plan(self.root, description_file=descriptions)
        row, = result['rows']
        self.assertEqual((row['project'], row['content_status']), ('', 'unsupported'))
        client.return_value.responses.create.assert_not_called()

    @patch.dict('os.environ', OPENAI_API_KEY='test')
    @patch('project_sort.OpenAI')
    def test_adjacent_images_do_not_share_signature_evidence(self, client):
        import pymupdf

        (self.root / 'take.txt').unlink()
        descriptions = self.root / 'projects.json'
        descriptions.write_text('[{"name":"Mural","note":"Commissioned gallery mural"}]')
        with pymupdf.open() as doc:
            page = doc.new_page()
            page.get_pixmap().save(self.root / 'a-photo.jpeg')
            page.insert_text((20, 40), 'Signed gallery mural 2026')
            page.get_pixmap().save(self.root / 'b-artwork.png')

        def classify(**kwargs):
            content = kwargs['input'][0]['content']
            entries = [json.loads(part['text']) for part in content[1:] if part['type'] == 'input_text']
            # Simulate a model crediting every id with the signature if it sees the signed artwork.
            choices = [dict(id=e['id'], project='Mural', evidence='project_specific', reason='Dated mural signature.')
                       for e in entries] if any(e['format'] == 'png' for e in entries) else []
            return type('Response', (), {'output_text': json.dumps(dict(choices=choices))})()

        create = client.return_value.responses.create
        create.side_effect = classify
        photo, artwork = plan(self.root, description_file=descriptions)['rows']
        self.assertEqual((photo['project'], artwork['project']), ('', 'Mural'))
        self.assertNotEqual(photo['reason'], artwork['reason'])
        self.assertEqual(create.call_count, 2)

    @patch.dict('os.environ', OPENAI_API_KEY='test')
    @patch('project_sort.OpenAI')
    def test_dry_run_sends_image_contents_with_anonymous_id(self, client):
        import pymupdf

        (self.root / 'take.txt').unlink()
        descriptions = self.root / 'projects.json'
        descriptions.write_text('[{"name":"Sound","note":"Audio editing"}]')
        with pymupdf.open() as doc:
            doc.new_page(width=32, height=32).get_pixmap().save(self.root / 'misleading.png')
        create = client.return_value.responses.create
        create.return_value.output_text = json.dumps({'choices': [
            dict(id='1', project='Sound', evidence='project_specific', reason='The image identifies an audio editing project.'),
        ]})
        image_row = plan(self.root, description_file=descriptions)['rows'][0]
        self.assertEqual((image_row['project'], image_row['content_source']), ('Sound', 'image'))
        content = create.call_args.kwargs['input'][0]['content']
        self.assertEqual(json.loads(content[1]['text']), dict(id='1', format='png', excerpt=''))
        self.assertTrue(content[2]['image_url'].startswith('data:image/jpeg;base64,'))
        self.assertNotIn('misleading.png', str(content))

    @patch.dict('os.environ', OPENAI_API_KEY='test')
    @patch('project_sort.OpenAI')
    def test_catalog_samples_stl_without_sending_filename_or_moving_it(self, client):
        descriptions = self.root / 'projects.json'
        descriptions.write_text('[{"name":"Prints","note":"Foundation bracket design"}]')
        mesh = self.root / 'private name.stl'
        mesh.write_text('solid bracket\nvertex 0 0 0\nvertex 0 5 0\nvertex 5 0 0\nendsolid bracket\n')
        create = client.return_value.responses.create
        create.return_value.output_text = '{"choices":[]}'
        row = plan(self.root, description_file=descriptions)['rows'][0]
        self.assertEqual((row['content_source'], row['content_status'], row['project']), ('stl', 'sampled', ''))
        payload = create.call_args.kwargs['input'][0]['content']
        self.assertIn('STL mesh', json.loads(payload[1]['text'])['excerpt'])
        self.assertEqual(payload[2]['type'], 'input_image')
        self.assertNotIn(mesh.name, str(payload))
        self.assertTrue(mesh.is_file())

    @patch.dict('os.environ', OPENAI_API_KEY='test')
    @patch('project_sort.OpenAI')
    def test_cli_exports_reasons_only_for_valid_choices_and_skips(self, client):
        descriptions = self.root / 'projects.json'
        descriptions.write_text('[{"name":"Sound","note":"Audio editing, sound editing and intro remix"}]')
        (self.root / 'ambiguous.txt').write_text('General notes')
        (self.root / 'unknown.zip').touch()
        (self.root / 'wrong.txt').write_text('No known project')
        (self.root / 'no-reason.txt').write_text('Sound editing')
        create = client.return_value.responses.create
        create.return_value.output_text = json.dumps({'choices': [
            dict(id='1', project='', reason='The sample has no audio editing clues.'),
            dict(id='2', project='Sound', evidence='project_specific', sample_clue='Sound editing', reason=['not text']),
            dict(id='3', project='Sound', evidence='project_specific', sample_clue='Intro remix',
                 reason='  The sample discusses remixing.  '),
            dict(id='4', project='Sound', reason='This skipped file must not use an AI reason.'),
            dict(id='5', project='Unknown project', reason='Invalid choice.'),
        ]})
        stdout = io.StringIO()
        with patch.object(sys, 'argv', ['project_sort.py', '--root', str(self.root), '--descriptions',
                                       str(descriptions)]), redirect_stdout(stdout):
            self.assertEqual(main(), 0)
        rows = {row['file']: (row['project'], row['reason']) for row in json.loads(stdout.getvalue())['suggestions']}
        self.assertEqual(rows, {
            'ambiguous.txt': (None, 'The sample has no audio editing clues.'),
            'no-reason.txt': (None, 'The suggestion did not identify a concrete link to the project.'),
            'take.txt': ('Sound', 'A phrase about the project’s work appears in both the content sample and the catalog.'),
            'unknown.zip': (None, 'This file type is not supported for content sampling.'),
            'wrong.txt': (None, None),
        })
        self.assertIn('"reason":"..."', create.call_args.kwargs['instructions'])
        self.assertTrue((self.root / 'take.txt').is_file())
        self.assertFalse((self.root / MEMORY).exists())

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
        descriptions.write_text(json.dumps([dict(name='Sound', note='Audio editing and intro remix', urls=['https://example.com'])]))
        (self.root / MEMORY).write_text('Not valid JSON; this must not be read')
        (self.root / 'unknown.txt').touch()
        create = client.return_value.responses.create
        create.return_value.output_text = json.dumps({'choices': [
            dict(id='1', project='Sound', evidence='project_specific', sample_clue='Intro remix',
                 reason='The sample discusses an intro remix.'),
            # An unsolicited choice for a skipped file must be ignored.
            dict(id='2', project='Sound', evidence='project_specific', reason='This file must be ignored.'),
        ]})
        result = plan(self.root, description_file=descriptions)
        self.assertEqual(result['notice'], '')
        self.assertEqual([(row['file'], row['project']) for row in result['rows']],
                         [('take.txt', 'Sound'), ('unknown.txt', '')])
        self.assertEqual([row['content_status'] for row in result['rows']], ['sampled', 'empty'])
        header, evidence = create.call_args.kwargs['input'][0]['content']
        self.assertEqual(json.loads(header['text'].split('\n', 1)[1]), {
            'projects': {'Sound': {'description': 'Audio editing and intro remix', 'folders': ['']}},
        })
        self.assertEqual(json.loads(evidence['text']), dict(id='1', format='txt', excerpt='Intro remix'))
        self.assertNotIn('take.txt', str(create.call_args.kwargs['input']))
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

    @patch.dict('os.environ', OPENAI_API_KEY='test')
    @patch('project_sort.OpenAI')
    def test_cli_catalog_dry_and_live_runs_use_the_same_plan(self, openai):
        descriptions = self.root / 'projects.json'
        descriptions.write_text(json.dumps([dict(name='Music', note='Audio editing and remix notes',
                                                 key_people=[dict(name='Alex Rivera')])]))
        (self.root / 'take.txt').write_text('Remix notes from Alex Rivera')
        create = openai.return_value.responses.create
        create.return_value.output_text = json.dumps({'choices': [
            dict(id='1', project='Music', evidence='project_specific', sample_clue='Remix notes',
                 reason='A collaborator discusses remixing.'),
        ]})
        argv = [str(web_app.SCRIPT), '--projects', '--root', str(self.root), '--descriptions', str(descriptions)]
        dry, live = io.StringIO(), io.StringIO()
        with patch.object(sys, 'argv', [*argv, '--dry-run']), patch('builtins.input') as confirm, redirect_stdout(dry):
            runpy.run_path(str(web_app.SCRIPT), run_name='__main__')
            confirm.assert_not_called()
        self.assertTrue((self.root / 'take.txt').is_file())
        self.assertFalse((self.root / MEMORY).exists())
        with patch.object(sys, 'argv', argv), patch('builtins.input', return_value='y') as confirm, redirect_stdout(live):
            runpy.run_path(str(web_app.SCRIPT), run_name='__main__')
            confirm.assert_called_once()
        self.assertEqual(len(create.call_args_list), 2)
        self.assertEqual(*create.call_args_list)
        self.assertIn('Alex Rivera', str(create.call_args.kwargs['input']))
        self.assertEqual(dry.getvalue(), 'take.txt -> Music/take.txt\n')
        self.assertEqual(live.getvalue(), dry.getvalue() + 'Moved 1 files.\n')
        self.assertFalse((self.root / 'take.txt').exists())
        self.assertEqual((self.root / 'Music/take.txt').read_text(), 'Remix notes from Alex Rivera')
        self.assertFalse((self.root / MEMORY).exists())

    def test_cli_dry_run(self):
        (self.root / 'empty').mkdir()
        for flags in [['--projects'], ['--organize-only', '--prune-empty-dirs', '--dedupe-apply']]:
            subprocess.run([sys.executable, str(web_app.SCRIPT), '--root', str(self.root), '--dry-run', *flags],
                           env={'HOME': str(self.root)}, check=True, capture_output=True)
        self.assertTrue((self.root / 'empty').is_dir())
        self.assertTrue((self.root / 'take.txt').is_file())
