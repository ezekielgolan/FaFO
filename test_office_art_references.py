import json
import os
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import call, patch

from office_art_references import reference_paths
from project_sort import plan

try:
    import cv2
    from PIL import Image, ImageDraw
except ImportError:
    cv2 = None


class ReferenceTests(unittest.TestCase):
    def test_catalog_rejects_bad_reference_paths(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for value in ('../private.png', '/tmp/private.png', 'https://example.com/image.png', 'note.txt'):
                with self.subTest(value=value), self.assertRaises(ValueError):
                    reference_paths({'signature': [value], 'sticker': ['sticker.png']}, root)

    def test_signature_is_required_and_sticker_photographs_are_legacy(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            paths = reference_paths({'signature': ['signature.png']}, root)
            self.assertEqual(paths['sticker'], [])
            legacy = reference_paths({'signature': ['signature.png'],
                                      'sticker': ['old-sticker.png']}, root)
            self.assertEqual(legacy['sticker'], [(root / 'old-sticker.png').resolve()])
            with self.assertRaises(ValueError):
                reference_paths({'sticker': ['old-sticker.png']}, root)

    @unittest.skipIf(cv2 is None, 'Requires optional OpenCV')
    def test_legacy_sticker_photographs_are_never_read(self):
        import numpy as np
        from office_art_references import ReferenceMatcher

        with TemporaryDirectory() as directory:
            base = Path(directory)
            with patch('office_art_signature.SignatureMatcher') as signature_matcher, \
                    patch('office_art_sticker.StickerMatcher') as sticker_matcher, \
                    patch('office_art_references.read_gray',
                          return_value=np.zeros((120, 300), np.uint8)) as read:
                ReferenceMatcher({'signature': [base / 'sig.png'],
                                  'sticker': [base / 'legacy.png']})
        signature_matcher.assert_called_once()
        sticker_matcher.assert_called_once_with()
        self.assertEqual([entry.args[0] for entry in read.call_args_list], [base / 'sig.png'])

    def test_office_art_with_no_references_never_falls_back_to_remote_image_matching(self):
        with TemporaryDirectory() as directory:
            base = Path(directory)
            catalog = base / 'projects.json'
            catalog.write_text(json.dumps([dict(name='Anna Angelis - Office Art', note='Both marks required.'),
                                           dict(name='Other', note='Other work.')]))
            (base / 'image.jpg').touch()
            with patch('project_sort.OpenAI') as remote:
                row, = plan(base, description_file=catalog)['rows']
            remote.assert_not_called()
            self.assertEqual(row['project'], '')
            self.assertIn('No verified reference', row['office_art_checks']['signature']['reason'])

    @unittest.skipIf(cv2 is None, 'Requires optional OpenCV and Pillow')
    def test_local_assessment_requires_two_separate_regions_and_never_calls_openai(self):
        def crop(seed):
            random = Random(seed)
            image = Image.new('L', (240, 120), color=246)
            draw = ImageDraw.Draw(image)
            for _ in range(65):
                x, y = random.randrange(8, 212), random.randrange(8, 92)
                draw.ellipse((x, y, x + random.randrange(4, 23), y + random.randrange(4, 23)),
                             outline=random.randrange(10, 195), width=2)
            return image

        with TemporaryDirectory() as directory:
            base = Path(directory)
            root = base / 'scan'
            root.mkdir()
            name = 'Anna Angelis - Office Art'
            catalog = base / 'projects.json'
            signature, sticker = crop(31), crop(42)
            signature.save(base / 'signature.png')
            sticker.save(base / 'sticker.png')
            project = dict(name=name, note='Requires both marks.', office_art_references={
                'signature': ['signature.png'], 'sticker': ['sticker.png'],
            })
            catalog.write_text(json.dumps([project]))

            def save(filename, sig=False, label=False):
                artwork = Image.new('L', (720, 460), color=204)
                if sig:
                    artwork.paste(signature.resize((264, 132)), (30, 60))
                if label:
                    artwork.paste(sticker, (450, 300))
                artwork.save(root / filename)

            save('both.jpg', True, True)
            save('signature.png', sig=True)
            save('sticker.png', label=True)
            save('neither.png')
            (root / 'broken.png').write_bytes(b'not an image')
            with patch('project_sort.classify_images') as classify, patch('project_sort.OpenAI') as remote:
                before = plan(root, description_file=catalog)
                self.assertTrue(all(not row['project'] and row['content_status'] == 'not_checked'
                                    for row in before['rows']))
                classify.assert_not_called()
                remote.assert_not_called()
            project['office_art_vision_enabled'] = True
            catalog.write_text(json.dumps([project]))
            with patch.dict(os.environ, {}, clear=True), patch('project_sort.OpenAI') as client:
                result = plan(root, description_file=catalog)
                client.assert_not_called()
            self.assertEqual(result['notice'], '')
            # Sticker photographs are legacy: an exact visual crop can never
            # stand in for the offline typeface check.
            self.assertTrue(all(not row['project'] for row in result['rows']))
            self.assertTrue(all(row['office_art_checks']['sticker']['status'] == 'uncertain'
                                for row in result['rows']))
            self.assertTrue(all(row['office_art_checks']['sticker']['font'] != 'brother_sofia'
                                for row in result['rows']))

            # With non-image AI work in the same run, neither the private image
            # data nor the Office Art reference paths enter the AI request.
            (root / 'audio.txt').write_text('Mix revision notes for the live set.')
            catalog.write_text(json.dumps([project, dict(name='Music', note='Mix revision notes for the live set.')]))
            with patch.dict(os.environ, OPENAI_API_KEY='test'), patch('project_sort.OpenAI') as client:
                create = client.return_value.responses.create
                create.return_value.output_text = json.dumps({'choices': []})
                plan(root, description_file=catalog)
                create.assert_called_once()
                content = create.call_args.kwargs['input'][0]['content']
                self.assertTrue(all(part['type'] == 'input_text' for part in content))
                self.assertNotIn('signature.png', str(content))
                self.assertNotIn(name, str(content))
                self.assertIn('Mix revision notes', content[1]['text'])
