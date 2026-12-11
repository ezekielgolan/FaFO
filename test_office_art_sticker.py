import os
import unittest
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np

import office_art_sticker
from office_art_sticker import (SHAPE_THRESHOLD, StickerMatcher, adjacent_pair,
                                adjacent_pairs, line_angle, parse_vision_words,
                                vision_command, vision_words)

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


@unittest.skipIf(cv2 is None, 'Requires optional OpenCV')
class StickerMatcherTests(unittest.TestCase):
    def test_reference_ocr_validation_rejects_wrong_lettering(self):
        reference = sticker_image(3, 5, 230)
        responses = [[word('Anna', ANNA_BOX, 1), word('Smith', ANGELIS_BOX, 2)]]
        run, calls = fake_vision(responses)
        with patch('office_art_sticker.vision_words', run):
            with self.assertRaises(ValueError) as raised:
                StickerMatcher([reference])
        self.assertIn('Reference OCR validation failed', str(raised.exception))
        # The bounded rotation search scans all four rotations before giving up.
        self.assertEqual(len(calls), 4)

    def test_reference_ocr_validation_rejects_unclear_letter_shapes(self):
        blank = np.full((120, 300), 128, np.uint8)  # uniform gray, no ink anywhere
        responses = [sticker_words()]
        run, _ = fake_vision(responses)
        with patch('office_art_sticker.vision_words', run):
            with self.assertRaises(ValueError) as raised:
                StickerMatcher([blank])
        self.assertIn('not clear enough', str(raised.exception))

    def test_matching_lettering_passes_and_returns_candidate_boxes(self):
        reference = sticker_image(3, 5, 230)
        # Same letterforms, same layout, but a different background: only the
        # shapes may be compared, never the surrounding background.
        candidate = sticker_image(3, 5, 60, size=(400, 500), offset=(60, 150))
        responses = [sticker_words(), sticker_words(offset=(60, 150))]
        run, calls = fake_vision(responses)
        with patch('office_art_sticker.vision_words', run):
            matcher = StickerMatcher([reference])
            diagnostic, boxes = matcher.check(candidate)
        self.assertEqual(len(calls), 2)  # one reference validation, one candidate scan
        self.assertEqual(diagnostic['status'], 'passed')
        self.assertIn('letter shapes match', diagnostic['reason'])
        self.assertGreaterEqual(diagnostic['shape_score'], 0.6)
        self.assertEqual(diagnostic['rotation'], 0)
        self.assertEqual(diagnostic['skew_degrees'], 0.0)  # level boxes, nothing to straighten
        self.assertEqual(boxes, [(80, 190, 170, 226), (178, 190, 288, 226)])
        self.assertEqual(diagnostic['word_boxes'], boxes)
        for left, top, right, bottom in boxes:
            self.assertTrue(0 <= left < right <= 500 and 0 <= top < bottom <= 400)

    def test_rotated_candidate_is_detected_and_boxes_map_back(self):
        reference = sticker_image(7, 11, 230)
        upright = sticker_image(7, 11, 60)
        candidate = np.rot90(upright, 1)  # sticker photographed sideways
        self.assertEqual(candidate.shape, (300, 120))
        responses = [
            sticker_words(),                                  # reference validation
            [word('vnna', (10, 10, 80, 30), 1)],              # rotation 0: unreadable
            sticker_words(),                                  # rotation 90: upright again
        ]
        run, calls = fake_vision(responses)
        with patch('office_art_sticker.vision_words', run):
            matcher = StickerMatcher([reference])
            diagnostic, boxes = matcher.check(candidate)
        self.assertEqual(len(calls), 3)
        self.assertEqual(diagnostic['status'], 'passed')
        self.assertEqual(diagnostic['rotation'], 90)
        # Axis-aligned bounds of the two words back in the original frame,
        # computed by hand for a 90 degree clockwise un-rotation.
        self.assertEqual(boxes, [(40, 190, 76, 280), (40, 72, 76, 182)])

    def test_skewed_photos_are_straightened_by_geometry_and_still_pass(self):
        # Both photos are tilted the same way; each is straightened from the
        # geometry of its own OCR word boxes before the letterforms are compared.
        reference, ref_matrix = tilted(sticker_image(3, 5, 230), 5.0, 230)
        candidate, cand_matrix = tilted(sticker_image(3, 5, 60), 5.0, 60)
        responses = [
            [word('Anna', tilted_box(ANNA_BOX, ref_matrix), 1),
             word('Angelis', tilted_box(ANGELIS_BOX, ref_matrix), 2)],
            [word('Anna', tilted_box(ANNA_BOX, cand_matrix), 1),
             word('Angelis', tilted_box(ANGELIS_BOX, cand_matrix), 2)],
        ]
        run, calls = fake_vision(responses)
        with patch('office_art_sticker.vision_words', run):
            matcher = StickerMatcher([reference])
            diagnostic, _boxes = matcher.check(candidate)
        self.assertEqual(len(calls), 2)
        self.assertEqual(diagnostic['status'], 'passed')
        self.assertIn('letter shapes match', diagnostic['reason'])
        self.assertGreaterEqual(diagnostic['shape_score'], SHAPE_THRESHOLD)
        # The tilt read off the two word boxes is reported and was undone
        # (about -5 degrees: the positive warp lifted the right-hand word).
        self.assertLessEqual(abs(diagnostic['skew_degrees'] + 5.0), 1.0)

    def test_oppositely_skewed_photos_still_match_after_straightening(self):
        reference, ref_matrix = tilted(sticker_image(3, 5, 230), 5.0, 230)
        candidate, cand_matrix = tilted(sticker_image(3, 5, 60), -5.0, 60)
        responses = [
            [word('Anna', tilted_box(ANNA_BOX, ref_matrix), 1),
             word('Angelis', tilted_box(ANGELIS_BOX, ref_matrix), 2)],
            [word('Anna', tilted_box(ANNA_BOX, cand_matrix), 1),
             word('Angelis', tilted_box(ANGELIS_BOX, cand_matrix), 2)],
        ]
        run, _ = fake_vision(responses)
        with patch('office_art_sticker.vision_words', run):
            matcher = StickerMatcher([reference])
            diagnostic, _boxes = matcher.check(candidate)
        self.assertEqual(diagnostic['status'], 'passed')
        self.assertGreaterEqual(diagnostic['shape_score'], SHAPE_THRESHOLD)
        self.assertGreater(diagnostic['skew_degrees'], 3.0)  # the tilt runs the other way

    def test_wrong_lettering_fails_without_boxes(self):
        reference = sticker_image(3, 5, 230)
        candidate = sticker_image(3, 5, 60)
        responses = [sticker_words(),
                     [word('Anna', ANNA_BOX, 1), word('Marcus', ANGELIS_BOX, 2)]]
        run, _ = fake_vision(responses)
        with patch('office_art_sticker.vision_words', run):
            matcher = StickerMatcher([reference])
            diagnostic, boxes = matcher.check(candidate)
        self.assertEqual(diagnostic['status'], 'uncertain')
        self.assertIn('was not recognized', diagnostic['reason'])
        self.assertEqual(boxes, [])

    def test_name_only_candidate_fails(self):
        reference = sticker_image(3, 5, 230)
        candidate = sticker_image(3, 5, 60)
        responses = [sticker_words(), [word('Anna', ANNA_BOX, 1)]]
        run, _ = fake_vision(responses)
        with patch('office_art_sticker.vision_words', run):
            matcher = StickerMatcher([reference])
            diagnostic, boxes = matcher.check(candidate)
        self.assertEqual(diagnostic['status'], 'uncertain')
        self.assertIn('was not recognized', diagnostic['reason'])
        self.assertEqual(boxes, [])

    def test_matching_words_with_wrong_letter_shapes_fail(self):
        reference = sticker_image(3, 5, 230)
        candidate = sticker_image(23, 27, 60)  # different scratch letterforms
        responses = [sticker_words(), sticker_words()]
        run, _ = fake_vision(responses)
        with patch('office_art_sticker.vision_words', run):
            matcher = StickerMatcher([reference])
            diagnostic, boxes = matcher.check(candidate)
        self.assertEqual(diagnostic['status'], 'uncertain')
        self.assertIn('do not match the reference sticker', diagnostic['reason'])
        self.assertLess(diagnostic['shape_score'], 0.6)
        # The lettering was still located, so its boxes are reported.
        self.assertEqual(boxes, [(20, 40, 110, 76), (118, 40, 228, 76)])

    def test_unreadable_candidate_letter_shapes_are_uncertain(self):
        reference = sticker_image(3, 5, 230)
        candidate = np.full((120, 300), 128, np.uint8)  # blank, nothing to compare
        responses = [sticker_words(), sticker_words()]
        run, _ = fake_vision(responses)
        with patch('office_art_sticker.vision_words', run):
            matcher = StickerMatcher([reference])
            diagnostic, boxes = matcher.check(candidate)
        self.assertEqual(diagnostic['status'], 'uncertain')
        self.assertIn('not clear enough to compare', diagnostic['reason'])
        self.assertEqual(boxes, [(20, 40, 110, 76), (118, 40, 228, 76)])

    def test_low_confidence_ocr_is_ignored(self):
        reference = sticker_image(3, 5, 230)
        candidate = sticker_image(3, 5, 60)
        responses = [sticker_words(), sticker_words(conf=5.0)]
        run, _ = fake_vision(responses)
        with patch('office_art_sticker.vision_words', run):
            matcher = StickerMatcher([reference])
            diagnostic, boxes = matcher.check(candidate)
        self.assertEqual(diagnostic['status'], 'uncertain')
        self.assertEqual(boxes, [])

    def test_missing_vision_helper_is_reported_not_raised(self):
        reference = sticker_image(3, 5, 230)
        candidate = sticker_image(3, 5, 60)
        responses = [sticker_words(), OSError('Apple Vision is unavailable locally')]
        run, _ = fake_vision(responses)
        with patch('office_art_sticker.vision_words', run):
            matcher = StickerMatcher([reference])
            diagnostic, boxes = matcher.check(candidate)
        self.assertEqual(diagnostic['status'], 'uncertain')
        self.assertIn('OCR could not run locally', diagnostic['reason'])
        self.assertEqual(boxes, [])

    def test_reference_validation_needs_the_vision_helper(self):
        reference = sticker_image(3, 5, 230)
        with patch('office_art_sticker.vision_words',
                   side_effect=OSError('Apple Vision is unavailable locally')):
            with self.assertRaises(OSError):
                StickerMatcher([reference])

    def test_invalid_inputs_are_rejected(self):
        reference = sticker_image(3, 5, 230)
        run, _ = fake_vision([sticker_words()])
        with patch('office_art_sticker.vision_words', run):
            matcher = StickerMatcher([reference])
            bad_references = [
                ([], 'empty list'),
                ([np.zeros((10, 10), np.uint8)], 'too small'),
                ([np.full((120, 300), 3.0, np.float32)], 'float array'),
                ([np.zeros((120, 300, 3), np.uint8)], 'colour array'),
                ([np.zeros((120, 300), np.int32)], 'int32 array'),
                ([np.zeros((120, 300)).tolist()], 'plain nested lists'),
            ]
            for bad, label in bad_references:
                with self.subTest(reference=label):
                    with self.assertRaises(ValueError):
                        StickerMatcher(bad)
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
