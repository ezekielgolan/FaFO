"""Integration checks with invented marks, not genuine handwriting or Sofia samples."""
import json
from pathlib import Path
import shutil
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

    @unittest.skipUnless(cv2 is not None and shutil.which('tesseract'), 'requires OpenCV and local Tesseract')
    def test_real_offline_worker_and_held_out_crop_rejection(self):
        # Render every input independently, with different paper levels; no photo is
        # used to create the references. The test font and line are stand-ins only.
        def label(image, at):
            cv2.putText(image, 'Anna Angelis', at, cv2.FONT_HERSHEY_SIMPLEX, 1.45, 30, 2, cv2.LINE_AA)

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
            run = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
            self.assertEqual(run.returncode, 0, run.stderr or run.stdout)
            self.assertEqual(files_before, {p.name: p.read_bytes() for p in base.iterdir()})
            results = json.loads(run.stdout)['cases']
            self.assertEqual(results['positive']['checks']['sticker']['lettering'], 'passed')
            self.assertEqual(results['signature_only']['checks']['signature']['status'], 'passed')
            self.assertIsNone(results['negative']['suggested_project'])
            # Same readable words, but a different manufactured test typeface.
            from office_art_sticker import StickerMatcher
            different = np.full((120, 600), 238, np.uint8)
            cv2.putText(different, 'Anna Angelis', (20, 65), cv2.FONT_HERSHEY_TRIPLEX, 1.45, 22, 2, cv2.LINE_AA)
            lettering, _ = StickerMatcher([cv2.imread(str(base / 'sticker.png'), 0)]).check(different)
            self.assertEqual((lettering['ocr'], lettering['lettering']), ('passed', 'uncertain'))
            held_out = cv2.imread(str(base / 'positive.png'), cv2.IMREAD_GRAYSCALE)
            cv2.imwrite(str(base / 'signature.png'), held_out[50:125, 40:250])
            reused = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
            self.assertEqual(reused.returncode, 2)
            self.assertIn('held-out photo', reused.stderr)
