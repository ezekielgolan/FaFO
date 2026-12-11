"""Offline typeface-verifier tests.

The glyph prototypes here are synthetic renderings of two different local
Hershey fonts.  They exercise the verifier's geometry, model loading and
decision wiring; they are not Brother Sofia samples and make no claim about
Brother Sofia accuracy.  Real accuracy is only established with the verified
glyph assets and the held-out blind test described in README.md.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

import office_art_font
from office_art_font import (FontModelNotConfigured, expected_letters, load_model,
                             segment_glyphs)

try:
    import cv2
except ImportError:
    cv2 = None

TARGET = cv2.FONT_HERSHEY_DUPLEX if cv2 is not None else None
COMPETING = cv2.FONT_HERSHEY_SIMPLEX if cv2 is not None else None


def glyph_render(char, font, scale=2.0, thickness=2):
    """Render one glyph as ink (255) on black."""
    (width, height), baseline = cv2.getTextSize(char, font, scale, thickness)
    image = np.zeros((height + baseline + 24, width + 24), np.uint8)
    cv2.putText(image, char, (12, 12 + height), font, scale, 255, thickness, cv2.LINE_AA)
    return image


def line_render(text, font, scale=2.0, thickness=2, spacing=6):
    """Render a whole line with one font, preserving glyph proportions."""
    letters = [char for char in text if not char.isspace()]
    sizes = [cv2.getTextSize(char, font, scale, thickness) for char in letters]
    width = sum(size[0][0] for size in sizes) + spacing * (len(sizes) - 1) + 24
    height = max(size[0][1] for size in sizes) + max(size[1] for size in sizes) + 24
    image = np.zeros((height, width), np.uint8)
    x = 12
    for char in text:
        if char.isspace():
            x += spacing * 3
            continue
        (glyph_width, glyph_height), _baseline = cv2.getTextSize(char, font, scale, thickness)
        cv2.putText(image, char, (x, 12 + glyph_height), font, scale, 255, thickness, cv2.LINE_AA)
        x += glyph_width + spacing
    return image


def write_model(directory, target_font, competitor_fonts, *, source='brother-p-touch-design-and-print-2',
                verified=True, margin=0.06, min_target_score=0.60):
    """Write a model directory of synthetic glyph renders for wiring tests."""
    directory = Path(directory)
    letters = expected_letters()

    def save(prefix, font):
        glyphs = {}
        for char in letters:
            relative = f'{prefix}/{char}.png'
            path = directory / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            cv2.imwrite(str(path), glyph_render(char, font))
            glyphs[char] = relative
        return glyphs

    manifest = {
        'target': {'name': 'Brother Sofia', 'source': source, 'verified': verified,
                   'glyphs': save('target', target_font)},
        'competitors': [{'name': f'Competing {index}', 'glyphs': save(f'competing-{index}', font)}
                        for index, font in enumerate(competitor_fonts, 1)],
        'margin': margin,
        'min_target_score': min_target_score,
    }
    (directory / 'model.json').write_text(json.dumps(manifest))
    return directory


@unittest.skipIf(cv2 is None, 'Requires optional OpenCV')
class ModelLoadingTests(unittest.TestCase):
    def test_missing_model_fails_closed_with_the_explicit_message(self):
        with patch.dict(os.environ, {'OFFICE_ART_FONT_MODEL': ''}):
            with self.assertRaises(FontModelNotConfigured) as raised:
                load_model()
        self.assertIn('Brother Sofia model not configured', str(raised.exception))

    def test_missing_or_unreadable_manifest_fails_closed(self):
        with TemporaryDirectory() as directory:
            with self.assertRaises(FontModelNotConfigured):
                load_model(directory)
            (Path(directory) / 'model.json').write_text('not json')
            with self.assertRaises(FontModelNotConfigured):
                load_model(directory)

    def test_target_must_be_attested_as_a_verified_brother_render(self):
        with TemporaryDirectory() as directory:
            write_model(directory, TARGET, [COMPETING], source='google-fonts')
            with self.assertRaises(FontModelNotConfigured):
                load_model(directory)
            write_model(directory, TARGET, [COMPETING], verified=False)
            with self.assertRaises(FontModelNotConfigured):
                load_model(directory)

    def test_competing_fonts_are_required(self):
        with TemporaryDirectory() as directory:
            write_model(directory, TARGET, [])
            with self.assertRaises(FontModelNotConfigured):
                load_model(directory)

    def test_glyph_paths_must_stay_inside_the_model(self):
        with TemporaryDirectory() as directory:
            write_model(directory, TARGET, [COMPETING])
            manifest = json.loads((Path(directory) / 'model.json').read_text())
            manifest['target']['glyphs']['A'] = '../outside.png'
            (Path(directory) / 'model.json').write_text(json.dumps(manifest))
            with self.assertRaises(FontModelNotConfigured):
                load_model(directory)

    def test_a_missing_glyph_file_fails_closed(self):
        with TemporaryDirectory() as directory:
            write_model(directory, TARGET, [COMPETING])
            (Path(directory) / 'target' / 'g.png').unlink()
            with self.assertRaises(FontModelNotConfigured):
                load_model(directory)


@unittest.skipIf(cv2 is None, 'Requires optional OpenCV')
class SegmentationTests(unittest.TestCase):
    def test_line_is_split_into_individual_glyphs(self):
        with TemporaryDirectory() as directory:
            model = load_model(write_model(directory, TARGET, [COMPETING]))
            region = line_render('Anna Angelis', TARGET)
            from office_art_font import _ink_mask
            glyphs = segment_glyphs(_ink_mask(region, cv2, np), np)
        self.assertEqual(len(glyphs), len(expected_letters()))
        self.assertEqual(model.name, 'Brother Sofia')


@unittest.skipIf(cv2 is None, 'Requires optional OpenCV')
class FontVerdictTests(unittest.TestCase):
    def setUp(self):
        self._temporary = TemporaryDirectory()
        self.addCleanup(self._temporary.cleanup)

    def model(self, target_font=TARGET, competitor_fonts=(COMPETING,), **options):
        return load_model(write_model(self._temporary.name, target_font,
                                      list(competitor_fonts), **options))

    def classify_with_vision(self, model, region, payload):
        # Stub only the native process in Linux; assert that it received the
        # exact crop pixels, with no larger source image or upstream OCR.
        response = subprocess.CompletedProcess([], 0, stdout=json.dumps(payload).encode())
        with patch.dict(os.environ, {'OFFICE_ART_VISION_OCR': '/test/vision_ocr_words'}), \
                patch('office_art_sticker.subprocess.run', return_value=response) as run:
            result = model.classify(region)
        run.assert_called_once()
        png = np.frombuffer(run.call_args.kwargs['input'], dtype=np.uint8)
        np.testing.assert_array_equal(cv2.imdecode(png, cv2.IMREAD_GRAYSCALE), region)
        return result

    def test_direct_check_requires_both_exact_spelling_and_the_target_font(self):
        model = self.model()
        for text, font, expected in (('Anna Angelis', TARGET, 'brother_sofia'),
                                     ('Anna Angelus', TARGET, 'unknown'),
                                     ('Anna Angelis', COMPETING, 'other_font')):
            with self.subTest(text=text, font=font):
                verdict = self.classify_with_vision(model, line_render(text, font),
                                                    {'lines': [{'text': text, 'conf': 0.97}]})
                self.assertEqual(verdict['verdict'], expected)
                if expected == 'brother_sofia':
                    self.assertGreaterEqual(verdict['target_score'], 0.60)
                    self.assertGreaterEqual(verdict['margin'], 0.06)
                elif expected == 'unknown':
                    self.assertIn('exactly', verdict['reason'])
                    self.assertNotIn('target_score', verdict)

    @unittest.skipUnless(sys.platform == 'darwin', 'requires macOS Apple Vision')
    def test_native_vision_rejects_the_misspelling_in_the_same_synthetic_font(self):
        model = self.model()
        for text, expected in (('Anna Angelis', 'brother_sofia'), ('Anna Angelus', 'unknown')):
            with self.subTest(text=text):
                verdict = model.classify(cv2.bitwise_not(line_render(text, TARGET)))
                self.assertEqual(verdict['verdict'], expected, verdict['reason'])
                if expected == 'unknown':
                    self.assertNotIn('target_score', verdict)

    def test_a_visually_similar_competitor_makes_the_verdict_unknown(self):
        model = self.model(competitor_fonts=(TARGET,))
        verdict = self.classify_with_vision(model, line_render('Anna Angelis', TARGET),
                                            {'lines': [{'text': 'Anna Angelis', 'conf': 0.97}]})
        self.assertEqual(verdict['verdict'], 'unknown')
        self.assertIn('not clear enough', verdict['reason'])

    def test_missing_or_ambiguous_vision_readings_fail_closed(self):
        model = self.model()
        region = line_render('Anna Angelis', TARGET)
        exact = {'text': 'Anna Angelis', 'conf': 0.97}
        for payload in ({'words': []}, {'lines': []}, {'lines': [exact, exact]},
                        {'lines': [exact, None]}, {'lines': [dict(exact, conf=0.2)]},
                        {'lines': [dict(exact, text='Anna Angelis!')]},
                        {'lines': [dict(exact, text='Angelis Anna')]}):
            with self.subTest(payload=payload):
                verdict = self.classify_with_vision(model, region, payload)
                self.assertEqual(verdict['verdict'], 'unknown')
                self.assertNotIn('target_score', verdict)

    def test_unavailable_vision_fails_closed(self):
        with patch('office_art_sticker.vision_command', side_effect=OSError):
            verdict = self.model().classify(line_render('Anna Angelis', TARGET))
        self.assertEqual(verdict['verdict'], 'unknown')
        self.assertIn('could not be checked', verdict['reason'])

    def test_invalid_regions_are_rejected(self):
        model = self.model()
        for bad in (np.full((60, 400), 0.5, np.float32),
                    np.zeros((60, 400, 3), np.uint8),
                    np.zeros((4, 400), np.uint8),
                    np.zeros((60, 400), np.int32)):
            with self.subTest(shape=bad.shape, dtype=bad.dtype):
                with self.assertRaises(ValueError):
                    model.classify(bad)
