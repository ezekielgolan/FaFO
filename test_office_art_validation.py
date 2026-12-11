"""Integration checks with invented marks, not genuine handwriting or Sofia samples."""
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from office_art_references import ReferenceMatcher

try:
    import cv2
    import numpy as np
except ImportError:
    cv2 = None


class IntegrationTests(unittest.TestCase):
    @unittest.skipUnless(cv2 is not None, 'requires OpenCV')
    def test_separation_uses_winning_strokes_and_entire_label(self):
        matcher = ReferenceMatcher(None)
        matcher.errors.clear()
        words = [(10, 10, 40, 40), (50, 10, 110, 40)]
        for winning_box in (words[0], (42, 18, 48, 30)):
            matcher.matchers = {
                'signature': Mock(check=Mock(return_value=(dict(status='passed', matched_box=winning_box),
                                                            [winning_box, (150, 150, 230, 230)]))),
                'sticker': Mock(check=Mock(return_value=(dict(status='passed', ocr='passed', lettering='passed'), words))),
            }
            with patch('office_art_references.read_gray', return_value=np.zeros((300, 300), np.uint8)):
                assigned, checks, _ = matcher.compare(Path('photo.jpg'))
            self.assertFalse(assigned)
            self.assertEqual(checks['separate_regions']['status'], 'uncertain')

    @unittest.skipUnless(cv2 is not None, 'requires OpenCV')
    def test_passing_supplied_crop_never_changes_assignment_or_exit_status(self):
        from office_art_validation import validate_offline

        with TemporaryDirectory() as directory:
            base = Path(directory)
            photo = base / 'case.png'
            cv2.imwrite(str(photo), np.full((120, 180), 245, np.uint8))
            matcher = Mock()
            matcher.matchers = {'signature': Mock()}
            matcher.matchers['signature'].compare_known_crop.return_value = {'status': 'matched'}
            sig = {'status': 'uncertain', 'candidate_boxes': [(20, 20, 70, 40)], 'image_size': [180, 120],
                   'localization': 'candidates_found', 'stroke_match': 'uncertain'}
            checks = {'signature': sig, 'sticker': {'status': 'passed', 'ocr': 'passed', 'lettering': 'passed'},
                      'separate_regions': {'status': 'uncertain'}}
            matcher.compare.return_value = (False, checks, 'sampled')
            cases = {key: photo for key in ('positive', 'signature_only', 'negative')}
            projects = {'Art': {'office_art_references': {'signature': [], 'sticker': []}}}
            dest = base / 'diagnostics'
            with patch('project_sort.load_descriptions', return_value=projects), \
                    patch('office_art_validation.ReferenceMatcher', return_value=matcher):
                result = validate_offline(base / 'catalog', cases, signature_crops={'positive': photo}, inspect_dir=dest)
            self.assertFalse(result['passed'])
            row = result['cases']['positive']
            self.assertIsNone(row['suggested_project'])
            self.assertFalse(row['passed'])
            self.assertEqual(row['supplied_crop_only']['status'], 'matched')
            self.assertEqual(row['stages']['stroke_match'], 'uncertain')
            self.assertEqual(dest.stat().st_mode & 0o777, 0o700)
            overlay = cv2.imread(str(dest / 'positive.png'))
            self.assertEqual(overlay.shape[:2], (120, 180))
            self.assertGreater(int(overlay[40, 60].max()) - int(overlay[40, 60].min()), 100)

    @unittest.skipUnless(cv2 is not None, 'requires OpenCV')
    def test_offline_cases_with_recorded_word_geometry(self):
        from office_art_validation import validate_offline
        from test_office_art_font import COMPETING, TARGET, line_render, write_model
        from test_office_art_signature import scribble
        from test_office_art_sticker import ANNA_BOX, ANGELIS_BOX, sticker_words

        with TemporaryDirectory() as directory:
            base = Path(directory)
            model_dir = write_model(base / 'font-model', TARGET, [COMPETING])
            signature = scribble(7)
            cv2.imwrite(str(base / 'sig.png'), signature)
            # A synthetic target-font label: the typeface verdict comes from the
            # glyph model, never from a photograph of the sticker.
            label = np.full((120, 300), 246, np.uint8)
            for text, box in (('Anna', ANNA_BOX), ('Angelis', ANGELIS_BOX)):
                left, top, width, height = box
                rendered = cv2.resize(line_render(text, TARGET), (width, height),
                                      interpolation=cv2.INTER_AREA)
                region = label[top:top + height, left:left + width]
                region[rendered > 40] = 30
            cv2.imwrite(str(base / 'label.png'), label)
            catalog = base / 'catalog.json'
            catalog.write_text(json.dumps([dict(name='Anna Angelis - Office Art', note='Requires two marks.',
                office_art_references=dict(signature=['sig.png'], sticker=['label.png']))]))
            cases = {}
            for i, key in enumerate(('positive', 'signature_only', 'negative')):
                photo = np.full((400, 800), 230+i, np.uint8)
                if i < 2:
                    photo[40:140, 40:280] = np.minimum(photo[40:140, 40:280], signature)
                if i == 0:
                    # Same lettering on a different background, so the legacy
                    # catalog sticker crop is not an exact copy of this photo.
                    placed = np.full_like(label, 228)
                    placed[label < 128] = 30
                    photo[220:340, 400:700] = placed
                cases[key] = base / (key + '.png')
                cv2.imwrite(str(cases[key]), photo)
            # Stub the native OCR results for localization and for the exact
            # rectified line. The controls return no OCR words at any rotation.
            def quad_words(offset):
                words = sticker_words(offset)
                for word in words:
                    x, y, w, h = (word[k] for k in ('left', 'top', 'width', 'height'))
                    word['corners'] = ((x, y), (x+w, y), (x+w, y+h), (x, y+h))
                return words
            geom = iter([quad_words((400, 220))])
            with patch.dict(os.environ, {'OFFICE_ART_FONT_MODEL': str(model_dir)}), \
                    patch('office_art_sticker.vision_words', side_effect=lambda img: next(geom, [])), \
                    patch('office_art_sticker.vision_lines', return_value=[('Anna Angelis', 0.97)]) as reread:
                report = validate_offline(catalog, cases, signature_crops={'positive': base / 'sig.png'},
                                          inspect_dir=base / 'inspection')
            reread.assert_called_once()
            rectified = reread.call_args.args[0]
            self.assertLess(rectified.shape[0], 120)
            self.assertLess(rectified.shape[1], 300)
            self.assertTrue(report['passed'], json.dumps(report))
            row = report['cases']['positive']
            self.assertEqual(row['stages'], dict(ocr='passed', lettering='passed',
                font='brother_sofia', signature_localization='candidates_found',
                stroke_match='passed', region_separation='passed'))
            self.assertTrue(row['supplied_crop_only']['diagnostic_only'])
            self.assertEqual(report['cases']['negative']['stages']['stroke_match'], 'not_checked')

            # A correct reading on the large image never stands in for a
            # wrong spelling read from the actual crop the model would score.
            geom = iter([quad_words((400, 220))])
            with patch.dict(os.environ, {'OFFICE_ART_FONT_MODEL': str(model_dir)}), \
                    patch('office_art_sticker.vision_words', side_effect=lambda img: next(geom, [])), \
                    patch('office_art_sticker.vision_lines', return_value=[('Anna Angelus', 0.97)]):
                rejected = validate_offline(catalog, cases)
            self.assertFalse(rejected['passed'])
            self.assertEqual(rejected['cases']['positive']['stages']['ocr'], 'passed')
            self.assertEqual(rejected['cases']['positive']['stages']['font'], 'unknown')
            self.assertEqual(rejected['cases']['positive']['stages']['stroke_match'], 'passed')

            # Without a validated local model the same positive fails closed.
            geom = iter([quad_words((400, 220))])
            with patch.dict(os.environ, {}, clear=True), \
                    patch('office_art_sticker.vision_words', side_effect=lambda img: next(geom, [])):
                closed = validate_offline(catalog, cases)
            self.assertFalse(closed['passed'])
            self.assertEqual(closed['cases']['positive']['stages']['ocr'], 'passed')
            self.assertEqual(closed['cases']['positive']['stages']['font'], 'not_configured')
            self.assertEqual(closed['cases']['positive']['stages']['lettering'], 'not_configured')

    @unittest.skipUnless(cv2 is not None and sys.platform == 'darwin', 'requires OpenCV and macOS Apple Vision')
    def test_real_offline_worker_and_held_out_crop_rejection(self):
        # Render every input independently, with different paper levels; no photo is
        # used to create the references. The test font and line are stand-ins only.
        from test_office_art_font import COMPETING, TARGET, write_model

        def label(image, at):
            cv2.putText(image, 'Anna Angelis', at, TARGET, 1.45, 30, 2, cv2.LINE_AA)

        def stroke(image, x, y):
            points = [(10, 40), (32, 15), (26, 49), (49, 29), (65, 42), (88, 14),
                      (77, 45), (115, 23), (157, 34), (187, 25)]
            cv2.polylines(image, [np.int32(points) + np.int32([x, y])], False, 40, 3, cv2.LINE_AA)

        with TemporaryDirectory() as directory:
            base = Path(directory)
            for mark, width, gray in [('signature', 215, 246), ('sticker', 400, 244)]:
                ref = np.full((85, width), gray, np.uint8)
                stroke(ref, 0, 0) if mark == 'signature' else label(ref, (20, 59))
                cv2.imwrite(str(base / f'{mark}.png'), ref)
            model_dir = write_model(base / 'font-model', TARGET, [COMPETING])
            catalog = base / 'catalog.json'
            catalog.write_text(json.dumps([{'name': 'Anna Angelis - Office Art', 'note': 'Both marks required.',
                                            'office_art_references': {'sticker': ['sticker.png'],
                                                                      'signature': ['signature.png']}}]))
            cmd = [sys.executable, str(Path(__file__).with_name('fafo_local_worker.py')), 'test-office-art',
                   '--catalog', str(catalog), '--independent-references']
            for index, case in enumerate(('positive', 'signature-only', 'negative')):
                photo = np.full((400, 900), 228 + index, np.uint8)
                if index != 2:
                    stroke(photo, 40, 50)
                if index == 0:
                    label(photo, (510, 300))
                path = base / (case + '.png')
                cv2.imwrite(str(path), photo)
                cmd.extend(['--' + case, str(path)])
            files_before = {p.name: p.read_bytes() for p in base.iterdir()}
            env = {**os.environ, 'OFFICE_ART_FONT_MODEL': str(model_dir)}
            run = subprocess.run(cmd, capture_output=True, text=True, timeout=120, env=env)
            self.assertEqual(run.returncode, 0, run.stderr or run.stdout)
            self.assertEqual(files_before, {p.name: p.read_bytes() for p in base.iterdir()})
            results = json.loads(run.stdout)['cases']
            self.assertEqual(results['positive']['checks']['sticker']['lettering'], 'passed')
            self.assertEqual(results['signature_only']['checks']['signature']['status'], 'passed')
            self.assertIsNone(results['negative']['suggested_project'])
            # Same readable words, but a different manufactured test typeface.
            from office_art_sticker import StickerMatcher
            different = np.full((120, 600), 238, np.uint8)
            cv2.putText(different, 'Anna Angelis', (20, 65), cv2.FONT_HERSHEY_SCRIPT_COMPLEX,
                        1.45, 22, 2, cv2.LINE_AA)
            with patch.dict(os.environ, {'OFFICE_ART_FONT_MODEL': str(model_dir)}):
                lettering, _ = StickerMatcher().check(different)
            self.assertEqual((lettering['ocr'], lettering['font']), ('passed', 'other_font'))
            held_out = cv2.imread(str(base / 'positive.png'), cv2.IMREAD_GRAYSCALE)
            cv2.imwrite(str(base / 'signature.png'), held_out[50:125, 40:250])
            reused = subprocess.run(cmd, capture_output=True, text=True, timeout=30, env=env)
            self.assertEqual(reused.returncode, 2)
            self.assertIn('held-out photo', reused.stderr)
