import os
import unittest
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np

import office_art_sticker
from office_art_sticker import (StickerMatcher, adjacent_pair, adjacent_pairs,
                                line_angle, parse_vision_words, vision_command,
                                vision_words)

try:
    import cv2
except ImportError:
    cv2 = None

ANNA_BOX = (20, 40, 90, 36)          # (left, top, width, height)
ANGELIS_BOX = (118, 40, 110, 36)    # gap of 8 px between the two words


def word(text, box, number, conf=96.0, line=1):
    left, top, width, height = box
    return dict(text=text, left=left, top=top, width=width, height=height,
                conf=conf, line=line, word_num=number)


def sticker_words(offset=(0, 0), conf=96.0):
    dx, dy = offset
    return [
        word('Anna', (ANNA_BOX[0] + dx, ANNA_BOX[1] + dy, ANNA_BOX[2], ANNA_BOX[3]), 1, conf),
        word('Angelis', (ANGELIS_BOX[0] + dx, ANGELIS_BOX[1] + dy,
                         ANGELIS_BOX[2], ANGELIS_BOX[3]), 2, conf),
    ]


def fake_vision(responses):
    """Hand out scripted Apple Vision word lists in call order and record the images."""
    calls = []

    def run(image):
        calls.append(image)
        if not responses:
            return []
        response = responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response

    return run, calls


def strokes(seed, width, height):
    """Deterministic scratch 'letterforms': ink (255) on a blank patch."""
    random = Random(seed)
    patch = np.zeros((height, width), np.uint8)
    for _ in range(60):
        x, y = random.randrange(1, width - 1), random.randrange(1, height - 1)
        for _ in range(8):
            x = min(max(x + random.choice((-1, 0, 1)), 1), width - 2)
            y = min(max(y + random.choice((-1, 0, 1)), 1), height - 2)
            patch[y, x] = 255
            patch[min(y + 1, height - 1), x] = 255
    return patch


def sticker_image(anna_seed, angelis_seed, background, ink=0,
                  size=(120, 300), offset=(0, 0)):
    """A synthetic 'sticker': two lettering patches inside the OCR word boxes."""
    height, width = size
    image = np.full((height, width), background, np.uint8)
    dx, dy = offset
    for box, seed in ((ANNA_BOX, anna_seed), (ANGELIS_BOX, angelis_seed)):
        left, top, box_width, box_height = box
        patch = strokes(seed, box_width, box_height)
        region = image[top + dy:top + dy + box_height, left + dx:left + dx + box_width]
        region[...] = np.where(patch, ink, region)
    return image


def tilted(image, degrees, background):
    """Rotate an image's content in-plane and return it with the warp matrix."""
    height, width = image.shape
    matrix = cv2.getRotationMatrix2D((width / 2.0, height / 2.0), degrees, 1.0)
    rotated = cv2.warpAffine(image, matrix, (width, height), flags=cv2.INTER_LINEAR,
                             borderMode=cv2.BORDER_CONSTANT, borderValue=float(background))
    return rotated, matrix


def tilted_box(box, matrix):
    """Axis-aligned bounds of a word box after the warp in ``tilted``."""
    left, top, width, height = box
    corners = ((left, top), (left + width, top),
               (left + width, top + height), (left, top + height))
    points = [(matrix[0, 0] * x + matrix[0, 1] * y + matrix[0, 2],
               matrix[1, 0] * x + matrix[1, 1] * y + matrix[1, 2]) for x, y in corners]
    xs, ys = zip(*points)
    left, top = min(xs), min(ys)
    return (int(round(left)), int(round(top)),
            int(round(max(xs) - left)), int(round(max(ys) - top)))


def helper_script(directory, body, status=0):
    """Write a small stand-in for the prebuilt Apple Vision helper binary."""
    path = Path(directory) / 'vision_ocr_words'
    path.write_text('#!/bin/sh\ncat >/dev/null\n' + body + f'\nexit {status}\n')
    path.chmod(0o755)
    return str(path)


WORDS_JSON = ('{"words":[{"text":"Anna","left":0.1,"top":0.6,"width":0.25,'
               '"height":0.2,"conf":0.97,"line":0,"word":0}]}')


class NoTesseractTests(unittest.TestCase):
    def test_module_has_no_tesseract_fallback(self):
        # No OCR engine other than the native Apple Vision helper may be invoked.
        for name in ('office_art_sticker.py', 'vision_ocr_words.swift'):
            source = Path(__file__).with_name(name).read_text()
            self.assertNotRegex(source, r"""['"]tesseract['"]""")


class VisionParsingTests(unittest.TestCase):
    """Vision reports normalized bottom-left boxes; the matcher needs pixels."""

    def payload(self, *records):
        return {'width': 200, 'height': 100, 'words': list(records)}

    def test_maps_normalized_boxes_onto_pixel_top_left_coordinates(self):
        words = parse_vision_words(
            self.payload({'text': 'Anna', 'left': 0.1, 'top': 0.6,
                          'width': 0.25, 'height': 0.2, 'conf': 0.97,
                          'line': 0, 'word': 0}),
            (100, 200))
        self.assertEqual(len(words), 1)
        self.assertEqual(words[0]['text'], 'Anna')
        self.assertEqual(words[0]['left'], 20)
        self.assertEqual(words[0]['top'], 20)  # (1 - 0.6 - 0.2) * 100
        self.assertEqual(words[0]['width'], 50)
        self.assertEqual(words[0]['height'], 20)
        self.assertEqual(words[0]['conf'], 97.0)  # percent, for MIN_WORD_CONFIDENCE

    def test_orders_words_into_reading_order(self):
        words = parse_vision_words(
            self.payload({'text': 'Angelis', 'left': 0.59, 'top': 0.6, 'width': 0.55,
                          'height': 0.3, 'conf': 0.9, 'line': 0, 'word': 1},
                         {'text': 'Anna', 'left': 0.1, 'top': 0.5, 'width': 0.45,
                          'height': 0.3, 'conf': 0.9, 'line': 0, 'word': 0},
                         {'text': 'first', 'left': 0.05, 'top': 0.9, 'width': 0.2,
                          'height': 0.05, 'conf': 0.9, 'line': -1, 'word': 0}),
            (100, 200))
        self.assertEqual([entry['text'] for entry in words], ['first', 'Anna', 'Angelis'])
        self.assertEqual([entry['line'] for entry in words], [-1, 0, 0])
        self.assertEqual([entry['left'] for entry in words], [10, 20, 118])

    def test_skips_malformed_records(self):
        words = parse_vision_words(
            self.payload('not a record',
                         {'text': '', 'left': 0.1, 'top': 0.6, 'width': 0.2,
                          'height': 0.2, 'conf': 0.9, 'line': 0, 'word': 0},
                         {'text': 'Anna'},  # missing geometry
                         {'text': 'Anna', 'left': 'x', 'top': 0.6, 'width': 0.2,
                          'height': 0.2, 'conf': 0.9, 'line': 0, 'word': 0},
                         {'text': 'ok', 'left': 0.1, 'top': 0.6, 'width': 0.2,
                          'height': 0.2, 'conf': 0.5, 'line': 1, 'word': 4}),
            (100, 200))
        self.assertEqual([entry['text'] for entry in words], ['ok'])
        self.assertEqual(words[0]['word_num'], 4)  # "word" key maps onto word_num

    def test_unusable_payloads_yield_no_words(self):
        shape = (100, 200)
        self.assertEqual(parse_vision_words({}, shape), [])
        self.assertEqual(parse_vision_words({'words': None}, shape), [])
        self.assertEqual(parse_vision_words([], shape), [])


class VisionCommandTests(unittest.TestCase):
    def test_prebuilt_helper_from_the_environment_wins(self):
        with patch.dict(os.environ, {'OFFICE_ART_VISION_OCR': '/opt/bin/vision_ocr_words'}):
            self.assertEqual(vision_command(), ['/opt/bin/vision_ocr_words'])

    def test_missing_helper_script_is_reported(self):
        with patch.dict(os.environ, {'OFFICE_ART_VISION_OCR': ''}), \
                patch.object(office_art_sticker, 'VISION_HELPER', 'missing_helper.swift'):
            with self.assertRaises(RuntimeError) as raised:
                vision_command()
        self.assertIn('missing', str(raised.exception))

    def test_missing_swift_runtime_is_reported(self):
        with patch.dict(os.environ, {'OFFICE_ART_VISION_OCR': ''}), \
                patch('shutil.which', return_value=None):
            with self.assertRaises(RuntimeError) as raised:
                vision_command()
        self.assertIn('swift', str(raised.exception))


@unittest.skipIf(cv2 is None, 'Requires optional OpenCV')
class VisionWordsTests(unittest.TestCase):
    """The OCR bridge runs the local helper as a subprocess, PNG in, JSON out."""

    def test_runs_the_prebuilt_helper_and_maps_its_words(self):
        with TemporaryDirectory() as directory:
            path = helper_script(directory, "printf '%s' " + "'" + WORDS_JSON + "'")
            with patch.dict(os.environ, {'OFFICE_ART_VISION_OCR': path}):
                words = vision_words(np.zeros((100, 200), np.uint8))
        self.assertEqual(len(words), 1)
        self.assertEqual(words[0]['text'], 'Anna')
        self.assertEqual((words[0]['left'], words[0]['top'],
                          words[0]['width'], words[0]['height']), (20, 20, 50, 20))
        self.assertEqual(words[0]['conf'], 97.0)

    def test_failing_helper_is_reported(self):
        with TemporaryDirectory() as directory:
            path = helper_script(directory, 'echo oops >&2', status=3)
            with patch.dict(os.environ, {'OFFICE_ART_VISION_OCR': path}):
                with self.assertRaises(RuntimeError):
                    vision_words(np.zeros((100, 200), np.uint8))

    def test_garbled_helper_output_is_reported(self):
        with TemporaryDirectory() as directory:
            path = helper_script(directory, "printf '%s' 'not json'")
            with patch.dict(os.environ, {'OFFICE_ART_VISION_OCR': path}):
                with self.assertRaises(RuntimeError):
                    vision_words(np.zeros((100, 200), np.uint8))


class AdjacencyTests(unittest.TestCase):
    def test_exact_adjacent_pair_is_found(self):
        first, second = adjacent_pair(sticker_words())
        self.assertEqual((first['text'], second['text']),
                        office_art_sticker.EXPECTED_WORDS)
        # Never bridge words skipped by Vision or dropped for low confidence.
        skipped = [sticker_words()[0], dict(sticker_words()[1], word_num=7)]
        self.assertIsNone(adjacent_pair(skipped))

    def test_reversed_order_or_wrong_lettering_is_rejected(self):
        # 'Angelis' physically left of 'Anna' reads the wrong way round and is
        # rejected; reading order comes from box geometry, not word_num labels.
        words = [word('Angelis', ANNA_BOX, 1), word('Anna', ANGELIS_BOX, 2)]
        self.assertIsNone(adjacent_pair(words))
        self.assertIsNone(adjacent_pair([word('Anna', ANNA_BOX, 1),
                                         word('Angelia', ANGELIS_BOX, 2)]))
        self.assertIsNone(adjacent_pair([word('AnnA', ANNA_BOX, 1),
                                         word('Angelis', ANGELIS_BOX, 2)]))

    def test_name_only_is_rejected(self):
        self.assertIsNone(adjacent_pair([word('Anna', ANNA_BOX, 1)]))

    def test_words_on_different_lines_or_far_apart_are_rejected(self):
        different_line = sticker_words()
        different_line[1] = dict(different_line[1], line=2)
        self.assertIsNone(adjacent_pair(different_line))
        far = [word('Anna', ANNA_BOX, 1), word('Angelis', (300, 40, 110, 36), 2)]
        self.assertIsNone(adjacent_pair(far))

    def test_a_word_between_the_two_names_is_rejected(self):
        words = [word('Anna', ANNA_BOX, 1),
                 word('the', (112, 40, 4, 36), 2),
                 word('Angelis', ANGELIS_BOX, 3)]
        self.assertEqual(list(adjacent_pairs(words)), [])

    def test_words_without_vertical_overlap_are_rejected(self):
        words = [word('Anna', ANNA_BOX, 1), word('Angelis', (118, 75, 110, 36), 2)]
        self.assertEqual(list(adjacent_pairs(words)), [])


class LineAngleTests(unittest.TestCase):
    def test_level_boxes_have_no_tilt(self):
        self.assertEqual(line_angle(ANNA_BOX, ANGELIS_BOX), 0.0)

    def test_negligible_tilt_is_ignored(self):
        second = (200, 1, 100, 10)  # atan2(1, 250) is well below MIN_SKEW_DEGREES
        self.assertEqual(line_angle((0, 0, 100, 10), second), 0.0)

    def test_tilt_is_measured_from_the_box_centres(self):
        angle = line_angle((0, 0, 100, 10), (200, 10, 100, 10))
        self.assertAlmostEqual(angle, 2.862405, places=4)  # atan2(10, 200)

    def test_tilt_beyond_the_bounded_range_is_not_straightened(self):
        second = (200, 90, 100, 10)  # about 24 degrees
        self.assertEqual(line_angle((0, 0, 100, 10), second), 0.0)

    def test_boxes_without_forward_progress_have_no_tilt(self):
        self.assertEqual(line_angle((200, 0, 100, 10), (0, 0, 100, 10)), 0.0)


class FakeFontModel:
    """Test double: proves wiring only, never Brother Sofia accuracy."""

    def __init__(self, verdict='brother_sofia', reason='The lettering was set in Brother Sofia.'):
        self.verdict = verdict
        self.reason = reason
        self.regions = []

    def classify(self, region):
        self.regions.append(region)
        return {'verdict': self.verdict, 'reason': self.reason,
                'target_score': 0.9 if self.verdict == 'brother_sofia' else 0.4,
                'best_other': 'Competing font', 'best_other_score': 0.3,
                'margin': 0.1, 'glyph_count': 11}


@unittest.skipIf(cv2 is None, 'Requires optional OpenCV')
class StickerMatcherTests(unittest.TestCase):
    def test_text_found_and_target_font_passes(self):
        candidate = sticker_image(3, 5, 60)
        model = FakeFontModel()
        run, calls = fake_vision([sticker_words()])
        with patch('office_art_sticker.vision_words', run):
            matcher = StickerMatcher(model)
            diagnostic, boxes = matcher.check(candidate)
        self.assertEqual(len(calls), 1)  # one OCR scan; no reference photos are read
        self.assertEqual(diagnostic['status'], 'passed')
        self.assertEqual(diagnostic['ocr'], 'passed')
        self.assertEqual(diagnostic['lettering'], 'passed')
        self.assertEqual(diagnostic['font'], 'brother_sofia')
        self.assertEqual(diagnostic['rotation'], 0)
        self.assertEqual(diagnostic['skew_degrees'], 0.0)
        self.assertEqual(boxes, [(20, 40, 110, 76), (118, 40, 228, 76)])
        self.assertEqual(diagnostic['word_boxes'], boxes)
        self.assertEqual(len(model.regions), 1)
        self.assertEqual(model.regions[0].ndim, 2)
        self.assertEqual(int(model.regions[0][0, 0]), 255)
        self.assertTrue(((model.regions[0] > 0) & (model.regions[0] < 255)).any())

    def test_a_competing_font_verdict_is_uncertain(self):
        candidate = sticker_image(3, 5, 60)
        model = FakeFontModel('other_font', 'The lettering matches another typeface more closely than Brother Sofia.')
        run, _ = fake_vision([sticker_words()])
        with patch('office_art_sticker.vision_words', run):
            diagnostic, boxes = StickerMatcher(model).check(candidate)
        self.assertEqual(diagnostic['status'], 'uncertain')
        self.assertEqual(diagnostic['ocr'], 'passed')
        self.assertEqual(diagnostic['lettering'], 'uncertain')
        self.assertEqual(diagnostic['font'], 'other_font')
        self.assertEqual(diagnostic['reason'], model.reason)
        self.assertEqual(boxes, [(20, 40, 110, 76), (118, 40, 228, 76)])

    def test_wrong_lettering_never_runs_the_font_check(self):
        candidate = sticker_image(3, 5, 60)
        model = FakeFontModel()
        responses = [[word('Anna', ANNA_BOX, 1), word('Marcus', ANGELIS_BOX, 2)]]
        run, _ = fake_vision(responses)
        with patch('office_art_sticker.vision_words', run):
            diagnostic, boxes = StickerMatcher(model).check(candidate)
        self.assertEqual(diagnostic['status'], 'uncertain')
        self.assertIn('was not recognized', diagnostic['reason'])
        self.assertEqual(diagnostic['font'], 'not_checked')
        self.assertEqual(boxes, [])
        self.assertEqual(model.regions, [])

    def test_name_only_candidate_fails(self):
        candidate = sticker_image(3, 5, 60)
        model = FakeFontModel()
        run, _ = fake_vision([[word('Anna', ANNA_BOX, 1)]])
        with patch('office_art_sticker.vision_words', run):
            diagnostic, boxes = StickerMatcher(model).check(candidate)
        self.assertEqual(diagnostic['status'], 'uncertain')
        self.assertIn('was not recognized', diagnostic['reason'])
        self.assertEqual(boxes, [])
        self.assertEqual(model.regions, [])

    def test_unclear_letter_shapes_are_uncertain(self):
        candidate = np.full((120, 300), 128, np.uint8)  # uniform gray, no ink
        model = FakeFontModel()
        run, _ = fake_vision([sticker_words()])
        with patch('office_art_sticker.vision_words', run):
            diagnostic, boxes = StickerMatcher(model).check(candidate)
        self.assertEqual(diagnostic['status'], 'uncertain')
        self.assertIn('not clear enough', diagnostic['reason'])
        self.assertEqual(diagnostic['font'], 'unknown')
        self.assertEqual(boxes, [(20, 40, 110, 76), (118, 40, 228, 76)])
        self.assertEqual(model.regions, [])

    def test_missing_font_model_fails_closed(self):
        candidate = sticker_image(3, 5, 60)
        run, _ = fake_vision([sticker_words()])
        with patch.dict(os.environ, {'OFFICE_ART_FONT_MODEL': ''}), \
                patch('office_art_sticker.vision_words', run):
            diagnostic, boxes = StickerMatcher().check(candidate)
        self.assertEqual(diagnostic['ocr'], 'passed')
        self.assertEqual(diagnostic['status'], 'uncertain')
        self.assertEqual(diagnostic['lettering'], 'not_configured')
        self.assertEqual(diagnostic['font'], 'not_configured')
        self.assertIn('Brother Sofia model not configured', diagnostic['reason'])
        self.assertEqual(boxes, [(20, 40, 110, 76), (118, 40, 228, 76)])

    def test_rotated_candidate_is_detected_and_boxes_map_back(self):
        upright = sticker_image(7, 11, 60)
        candidate = np.rot90(upright, 1)  # sticker photographed sideways
        self.assertEqual(candidate.shape, (300, 120))
        model = FakeFontModel()
        responses = [
            [word('vnna', (10, 10, 80, 30), 1)],              # rotation 0: unreadable
            sticker_words(),                                  # rotation 90: upright again
        ]
        run, calls = fake_vision(responses)
        with patch('office_art_sticker.vision_words', run):
            diagnostic, boxes = StickerMatcher(model).check(candidate)
        self.assertEqual(len(calls), 2)
        self.assertEqual(diagnostic['status'], 'passed')
        self.assertEqual(diagnostic['rotation'], 90)
        # Axis-aligned bounds of the two words back in the original frame,
        # computed by hand for a 90 degree clockwise un-rotation.
        self.assertEqual(boxes, [(40, 190, 76, 280), (40, 72, 76, 182)])
        self.assertEqual(len(model.regions), 1)

    def test_skewed_photos_are_straightened_by_geometry_and_still_pass(self):
        candidate, matrix = tilted(sticker_image(3, 5, 60), 5.0, 60)
        model = FakeFontModel()
        responses = [[word('Anna', tilted_box(ANNA_BOX, matrix), 1),
                      word('Angelis', tilted_box(ANGELIS_BOX, matrix), 2)]]
        run, _ = fake_vision(responses)
        with patch('office_art_sticker.vision_words', run):
            diagnostic, _boxes = StickerMatcher(model).check(candidate)
        self.assertEqual(diagnostic['status'], 'passed')
        # The tilt read off the two word boxes is reported and was undone
        # (about -5 degrees: the positive warp lifted the right-hand word).
        self.assertLessEqual(abs(diagnostic['skew_degrees'] + 5.0), 1.0)
        self.assertEqual(len(model.regions), 1)

    def test_oppositely_skewed_photos_still_pass_after_straightening(self):
        candidate, matrix = tilted(sticker_image(3, 5, 60), -5.0, 60)
        model = FakeFontModel()
        responses = [[word('Anna', tilted_box(ANNA_BOX, matrix), 1),
                      word('Angelis', tilted_box(ANGELIS_BOX, matrix), 2)]]
        run, _ = fake_vision(responses)
        with patch('office_art_sticker.vision_words', run):
            diagnostic, _boxes = StickerMatcher(model).check(candidate)
        self.assertEqual(diagnostic['status'], 'passed')
        self.assertGreater(diagnostic['skew_degrees'], 3.0)  # the tilt runs the other way

    def test_low_confidence_ocr_is_ignored(self):
        candidate = sticker_image(3, 5, 60)
        model = FakeFontModel()
        run, _ = fake_vision([sticker_words(conf=5.0)])
        with patch('office_art_sticker.vision_words', run):
            diagnostic, boxes = StickerMatcher(model).check(candidate)
        self.assertEqual(diagnostic['status'], 'uncertain')
        self.assertEqual(boxes, [])
        self.assertEqual(model.regions, [])

    def test_missing_vision_helper_is_reported_not_raised(self):
        candidate = sticker_image(3, 5, 60)
        model = FakeFontModel()
        run, _ = fake_vision([OSError('Apple Vision is unavailable locally')])
        with patch('office_art_sticker.vision_words', run):
            diagnostic, boxes = StickerMatcher(model).check(candidate)
        self.assertEqual(diagnostic['status'], 'uncertain')
        self.assertIn('OCR could not run locally', diagnostic['reason'])
        self.assertEqual(diagnostic['font'], 'not_checked')
        self.assertEqual(boxes, [])

    def test_invalid_inputs_are_rejected(self):
        matcher = StickerMatcher(FakeFontModel())
        for bad in (np.full((120, 300), 3.0, np.float32),
                    np.zeros((120, 300, 3), np.uint8),
                    np.zeros((10, 10), np.uint8)):
            with self.subTest(bad=bad.shape):
                with self.assertRaises(ValueError):
                    matcher.check(bad)
        with self.assertRaises(ValueError):
            matcher.check(np.zeros((120, 300)).tolist())


if __name__ == '__main__':
    unittest.main()
