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

    def test_the_same_text_in_the_target_font_is_identified(self):
        verdict = self.model().classify(line_render('Anna Angelis', TARGET))
        self.assertEqual(verdict['verdict'], 'brother_sofia')
        self.assertGreaterEqual(verdict['target_score'], 0.60)
        self.assertGreaterEqual(verdict['margin'], 0.06)

    def test_the_same_text_in_a_competing_font_is_not_brother_sofia(self):
        verdict = self.model().classify(line_render('Anna Angelis', COMPETING))
        self.assertEqual(verdict['verdict'], 'other_font')
        self.assertIn('Competing 1', verdict['reason'])

    def test_a_visually_similar_competitor_makes_the_verdict_unknown(self):
        verdict = self.model(competitor_fonts=(TARGET,)).classify(line_render('Anna Angelis', TARGET))
        self.assertEqual(verdict['verdict'], 'unknown')
        self.assertIn('not clear enough', verdict['reason'])

    def test_an_unreadable_crop_is_unknown(self):
        model = self.model()
        blank = np.full((60, 400), 128, np.uint8)
        self.assertEqual(model.classify(blank)['verdict'], 'unknown')
        noise = np.random.default_rng(4).integers(0, 256, (60, 400), dtype=np.uint8)
        self.assertEqual(model.classify(noise)['verdict'], 'unknown')

    def test_different_text_does_not_get_the_target_verdict(self):
        verdict = self.model().classify(line_render('Anna Smith', TARGET))
        self.assertEqual(verdict['verdict'], 'unknown')
        self.assertIn('could not be split', verdict['reason'])

    def test_invalid_regions_are_rejected(self):
        model = self.model()
        for bad in (np.full((60, 400), 0.5, np.float32),
                    np.zeros((60, 400, 3), np.uint8),
                    np.zeros((4, 400), np.uint8),
                    np.zeros((60, 400), np.int32)):
            with self.subTest(shape=bad.shape, dtype=bad.dtype):
                with self.assertRaises(ValueError):
                    model.classify(bad)
