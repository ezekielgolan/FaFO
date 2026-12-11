import unittest
from random import Random
from unittest.mock import patch

import numpy as np

from office_art_sticker import StickerMatcher, adjacent_pair, parse_tsv

try:
    import cv2
except ImportError:
    cv2 = None

ANNA_BOX = (20, 40, 90, 36)          # (left, top, width, height)
ANGELIS_BOX = (118, 40, 110, 36)    # gap of 8 px between the two words


def word(text, box, number, conf=96.0):
    left, top, width, height = box
    return dict(text=text, left=left, top=top, width=width, height=height,
                conf=conf, block=1, paragraph=1, line=1, word_num=number)


def sticker_words(offset=(0, 0), conf=96.0):
    dx, dy = offset
    return [
        word('Anna', (ANNA_BOX[0] + dx, ANNA_BOX[1] + dy, ANNA_BOX[2], ANNA_BOX[3]), 1, conf),
        word('Angelis', (ANGELIS_BOX[0] + dx, ANGELIS_BOX[1] + dy,
                         ANGELIS_BOX[2], ANGELIS_BOX[3]), 2, conf),
    ]


def fake_tesseract(responses):
    """Hand out scripted OCR word lists in call order and record the images."""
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


class TsvParsingTests(unittest.TestCase):
    def test_parses_word_rows_and_skips_noise(self):
        header = 'level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext'
        rows = (
            '1\t1\t0\t0\t0\t0\t0\t0\t300\t120\t-1\t',
            '5\t1\t1\t1\t1\t1\t20\t40\t90\t36\t96\tAnna',
            '5\t1\t1\t1\t1\t2\t118\t40\t110\t36\t94\tAngelis',
            '5\t1\t1\t1\t1\t3\t10\t90\t40\t20\t-1\t',       # empty text
            '5\t1\t2\t1\t2\t1\tnot\tnumbers\t40\t20\t50\tbad',  # unparseable numbers
            '5\t1\t2\t1\t2\t2\t5\t5\t7\t7\t91\tstray',          # not adjacent to Anna
        )
        words = parse_tsv('\n'.join((header,) + rows) + '\n')
        self.assertEqual([entry['text'] for entry in words], ['Anna', 'Angelis', 'stray'])
        self.assertEqual(words[0]['left'], 20)
        self.assertEqual(words[1]['conf'], 94.0)
        self.assertEqual(words[2]['word_num'], 2)

    def test_empty_and_garbled_output_yield_no_words(self):
        self.assertEqual(parse_tsv(''), [])
        self.assertEqual(parse_tsv('\n\n'), [])
        self.assertEqual(parse_tsv('no\theader\tmatch'), [])


class AdjacencyTests(unittest.TestCase):
    def test_exact_adjacent_pair_is_found(self):
        first, second = adjacent_pair(sticker_words())
        self.assertEqual((first['text'], second['text']), ('Anna', 'Angelis'))

    def test_reversed_order_or_wrong_lettering_is_rejected(self):
        words = [word('Angelis', ANGELIS_BOX, 1), word('Anna', ANNA_BOX, 2)]
        self.assertIsNone(adjacent_pair(words))
        self.assertIsNone(adjacent_pair([word('Anna', ANNA_BOX, 1),
                                         word('Angelia', ANGELIS_BOX, 2)]))
        self.assertIsNone(adjacent_pair([word('AnnA', ANNA_BOX, 1),
                                         word('Angelis', ANGELIS_BOX, 2)]))

    def test_name_only_is_rejected(self):
        self.assertIsNone(adjacent_pair([word('Anna', ANNA_BOX, 1)]))

    def test_words_on_different_lines_or_far_apart_are_rejected(self):
        different_line = [word('Anna', ANNA_BOX, 1, 96.0), word('Angelis', ANGELIS_BOX, 2, 96.0)]
        different_line[1] = dict(different_line[1], line=2)
        self.assertIsNone(adjacent_pair(different_line))
        far = [word('Anna', ANNA_BOX, 1), word('Angelis', (300, 40, 110, 36), 2)]
        self.assertIsNone(adjacent_pair(far))
        non_consecutive = [word('Anna', ANNA_BOX, 1),
                           dict(word('Angelis', ANGELIS_BOX, 3), word_num=3)]
        self.assertIsNone(adjacent_pair(non_consecutive))


@unittest.skipIf(cv2 is None, 'Requires optional OpenCV')
class StickerMatcherTests(unittest.TestCase):
    def test_reference_ocr_validation_rejects_wrong_lettering(self):
        reference = sticker_image(3, 5, 230)
        responses = [[word('Anna', ANNA_BOX, 1), word('Smith', ANGELIS_BOX, 2)]]
        run, calls = fake_tesseract(responses)
        with patch('office_art_sticker.tesseract_tsv_words', run):
            with self.assertRaises(ValueError) as raised:
                StickerMatcher([reference])
        self.assertIn('Reference OCR validation failed', str(raised.exception))
        # The bounded rotation search scans all four rotations before giving up.
        self.assertEqual(len(calls), 4)

    def test_reference_ocr_validation_rejects_unclear_letter_shapes(self):
        blank = np.full((120, 300), 128, np.uint8)  # uniform gray, no ink anywhere
        responses = [sticker_words()]
        run, _ = fake_tesseract(responses)
        with patch('office_art_sticker.tesseract_tsv_words', run):
            with self.assertRaises(ValueError) as raised:
                StickerMatcher([blank])
        self.assertIn('not clear enough', str(raised.exception))

    def test_matching_lettering_passes_and_returns_candidate_boxes(self):
        reference = sticker_image(3, 5, 230)
        # Same letterforms, same layout, but a different background: only the
        # shapes may be compared, never the surrounding background.
        candidate = sticker_image(3, 5, 60, size=(400, 500), offset=(60, 150))
        responses = [sticker_words(), sticker_words(offset=(60, 150))]
        run, calls = fake_tesseract(responses)
        with patch('office_art_sticker.tesseract_tsv_words', run):
            matcher = StickerMatcher([reference])
            diagnostic, boxes = matcher.check(candidate)
        self.assertEqual(len(calls), 2)  # one reference validation, one candidate scan
        self.assertEqual(diagnostic['status'], 'passed')
        self.assertIn('letter shapes match', diagnostic['reason'])
        self.assertGreaterEqual(diagnostic['shape_score'], 0.6)
        self.assertEqual(diagnostic['rotation'], 0)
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
        run, calls = fake_tesseract(responses)
        with patch('office_art_sticker.tesseract_tsv_words', run):
            matcher = StickerMatcher([reference])
            diagnostic, boxes = matcher.check(candidate)
        self.assertEqual(len(calls), 3)
        self.assertEqual(diagnostic['status'], 'passed')
        self.assertEqual(diagnostic['rotation'], 90)
        # Axis-aligned bounds of the two words back in the original frame,
        # computed by hand for a 90 degree clockwise un-rotation.
        self.assertEqual(boxes, [(40, 190, 76, 280), (40, 72, 76, 182)])

    def test_wrong_lettering_fails_without_boxes(self):
        reference = sticker_image(3, 5, 230)
        candidate = sticker_image(3, 5, 60)
        responses = [sticker_words(),
                     [word('Anna', ANNA_BOX, 1), word('Marcus', ANGELIS_BOX, 2)]]
        run, _ = fake_tesseract(responses)
        with patch('office_art_sticker.tesseract_tsv_words', run):
            matcher = StickerMatcher([reference])
            diagnostic, boxes = matcher.check(candidate)
        self.assertEqual(diagnostic['status'], 'uncertain')
        self.assertIn('was not recognized', diagnostic['reason'])
        self.assertEqual(boxes, [])

    def test_name_only_candidate_fails(self):
        reference = sticker_image(3, 5, 230)
        candidate = sticker_image(3, 5, 60)
        responses = [sticker_words(), [word('Anna', ANNA_BOX, 1)]]
        run, _ = fake_tesseract(responses)
        with patch('office_art_sticker.tesseract_tsv_words', run):
            matcher = StickerMatcher([reference])
            diagnostic, boxes = matcher.check(candidate)
        self.assertEqual(diagnostic['status'], 'uncertain')
        self.assertIn('was not recognized', diagnostic['reason'])
        self.assertEqual(boxes, [])

    def test_matching_words_with_wrong_letter_shapes_fail(self):
        reference = sticker_image(3, 5, 230)
        candidate = sticker_image(23, 27, 60)  # different scratch letterforms
        responses = [sticker_words(), sticker_words()]
        run, _ = fake_tesseract(responses)
        with patch('office_art_sticker.tesseract_tsv_words', run):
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
        run, _ = fake_tesseract(responses)
        with patch('office_art_sticker.tesseract_tsv_words', run):
            matcher = StickerMatcher([reference])
            diagnostic, boxes = matcher.check(candidate)
        self.assertEqual(diagnostic['status'], 'uncertain')
        self.assertIn('not clear enough to compare', diagnostic['reason'])
        self.assertEqual(boxes, [(20, 40, 110, 76), (118, 40, 228, 76)])

    def test_low_confidence_ocr_is_ignored(self):
        reference = sticker_image(3, 5, 230)
        candidate = sticker_image(3, 5, 60)
        responses = [sticker_words(), sticker_words(conf=5.0)]
        run, _ = fake_tesseract(responses)
        with patch('office_art_sticker.tesseract_tsv_words', run):
            matcher = StickerMatcher([reference])
            diagnostic, boxes = matcher.check(candidate)
        self.assertEqual(diagnostic['status'], 'uncertain')
        self.assertEqual(boxes, [])

    def test_missing_tesseract_is_reported_not_raised(self):
        reference = sticker_image(3, 5, 230)
        candidate = sticker_image(3, 5, 60)
        responses = [sticker_words(), OSError('tesseract is not installed locally')]
        run, _ = fake_tesseract(responses)
        with patch('office_art_sticker.tesseract_tsv_words', run):
            matcher = StickerMatcher([reference])
            diagnostic, boxes = matcher.check(candidate)
        self.assertEqual(diagnostic['status'], 'uncertain')
        self.assertIn('OCR could not run locally', diagnostic['reason'])
        self.assertEqual(boxes, [])

    def test_reference_validation_needs_tesseract(self):
        reference = sticker_image(3, 5, 230)
        with patch('office_art_sticker.tesseract_tsv_words',
                   side_effect=OSError('tesseract is not installed locally')):
            with self.assertRaises(OSError):
                StickerMatcher([reference])

    def test_invalid_inputs_are_rejected(self):
        reference = sticker_image(3, 5, 230)
        run, _ = fake_tesseract([sticker_words()])
        with patch('office_art_sticker.tesseract_tsv_words', run):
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
