"""Offline tests for the ink-shape signature matcher.

Every mark here is a synthetic, seeded scribble: no authentic handwriting is
used anywhere, and no test touches the network.  They cover matching under
scale, rotation and lighting changes, rejection of different strokes,
mirrors, faint ink, dark scans and fragmented ink, plus the shape of the
returned boxes and diagnostics.
"""

import random
import unittest

import numpy as np

try:
    import cv2
except ImportError:  # pragma: no cover - OpenCV is optional in this repo.
    cv2 = None

from office_art_signature import SignatureMatcher


def scribble(seed, width=240, height=100, thickness=3):
    """A deterministic synthetic 'signature' as a grayscale uint8 array."""
    rng = random.Random(seed)
    canvas = np.full((height, width), 255, np.uint8)
    for _ in range(3):
        points = [[rng.randrange(10, 30), rng.randrange(20, height - 20)]]
        x, y = float(points[0][0]), float(points[0][1])
        for _ in range(rng.randrange(4, 7)):
            x += rng.uniform(18, 42)
            y = float(np.clip(y + rng.uniform(-26, 26), 8, height - 8))
            points.append([int(round(x)), int(round(y))])
        cv2.polylines(canvas, [np.array(points, np.int32)], False,
                      rng.randrange(25, 60), thickness, cv2.LINE_AA)
    # A dot above the strokes keeps the mark from being a plain curve.
    cv2.circle(canvas, (rng.randrange(width // 2, width - 20), 12), 3, 35, -1, cv2.LINE_AA)
    return canvas


def render(mark, shape, center, scale=1.0, angle=0.0, ink=38,
           gradient=45, noise=5, seed=0):
    """Place a mark on a noisy, unevenly lit page; return the candidate."""
    rng = np.random.default_rng(seed)
    ink_mask = (mark < 128).astype(np.uint8)
    height, width = shape
    mark_height, mark_width = ink_mask.shape
    matrix = cv2.getRotationMatrix2D((mark_width / 2, mark_height / 2), angle, scale)
    matrix[0, 2] += center[0] - mark_width / 2
    matrix[1, 2] += center[1] - mark_height / 2
    warped = cv2.warpAffine(ink_mask * 255, matrix, (width, height),
                            flags=cv2.INTER_LINEAR, borderValue=0) > 127
    page = np.repeat(np.linspace(215, 215 + gradient, width,
                                 dtype=np.float32)[np.newaxis, :], height, axis=0)
    page += rng.normal(0, noise, page.shape)
    page = np.clip(page, 0, 255).astype(np.uint8)
    page[warped] = np.minimum(page[warped], ink)
    return page


class ConstructionTests(unittest.TestCase):
    @unittest.skipIf(cv2 is None, 'Requires optional OpenCV')
    def test_rejects_empty_and_malformed_reference_lists(self):
        for references in ([], (), ['not an array'],
                           [np.zeros((60, 60), np.float32)],
                           [np.zeros((40, 40, 3), np.uint8)]):
            with self.subTest(references=references), self.assertRaises(ValueError):
                SignatureMatcher(references)

    @unittest.skipIf(cv2 is None, 'Requires optional OpenCV')
    def test_rejects_references_without_usable_ink(self):
        blank = np.full((120, 200), 230, np.uint8)
        # A flat page where the mark is only ten gray levels below the paper:
        # real ink, but too faint to trust.
        faint = np.full((120, 200), 210, np.uint8)
        mark = cv2.resize(scribble(3), (160, 60))
        faint[30:90, 20:180][mark < 128] = 200
        # A tiny speck holds ink but far too little to describe a mark.
        speck = np.full((60, 80), 235, np.uint8)
        speck = cv2.circle(speck, (40, 30), 3, 40, -1)
        for reference in (blank, faint, speck):
            with self.subTest(), self.assertRaises(ValueError):
                SignatureMatcher([reference])

    @unittest.skipIf(cv2 is None, 'Requires optional OpenCV')
    def test_rejects_non_stroke_or_ambiguous_references(self):
        # A solid blob and a square patch are ink, but not stroke marks.
        blob = np.full((160, 160), 255, np.uint8)
        blob = cv2.circle(blob, (80, 80), 30, 30, -1)
        patch = np.full((160, 160), 255, np.uint8)
        patch[40:120, 30:130] = 30
        # A single straight line is not distinctive enough to be a signature.
        line = np.full((100, 300), 255, np.uint8)
        line = cv2.line(line, (20, 50), (280, 50), 30, 4)
        # Two well-separated marks in one crop are ambiguous.
        two = np.full((160, 440), 255, np.uint8)
        two[50:110, 20:180] = cv2.resize(scribble(3), (160, 60))
        two[50:110, 260:420] = cv2.resize(scribble(4), (160, 60))
        for reference in (blob, patch, line, two):
            with self.subTest(), self.assertRaises(ValueError):
                SignatureMatcher([reference])

    @unittest.skipIf(cv2 is None, 'Requires optional OpenCV')
    def test_accepts_multiple_distinct_references(self):
        matcher = SignatureMatcher([scribble(11), scribble(12)])
        self.assertEqual(len(matcher._references), 2)


class CheckTests(unittest.TestCase):
    def setUp(self):
        if cv2 is None:
            self.skipTest('Requires optional OpenCV')
        self.reference = scribble(7)
        self.matcher = SignatureMatcher([self.reference])

    def check_box_covers_ink(self, box, candidate):
        ys, xs = np.nonzero(candidate < 128)
        left, top, right, bottom = box
        self.assertLessEqual(left, xs.min() + 4, 'box misses the mark\'s left edge')
        self.assertGreaterEqual(right, xs.max() - 4, 'box misses the mark\'s right edge')
        self.assertLessEqual(top, ys.min() + 4, 'box misses the mark\'s top edge')
        self.assertGreaterEqual(bottom, ys.max() - 4, 'box misses the mark\'s bottom edge')

    def test_matches_same_signature_under_scale_angle_and_lighting(self):
        cases = [
            dict(center=(160, 110), scale=1.0, angle=0.0, gradient=0, noise=0, seed=1),
            dict(center=(120, 90), scale=0.7, angle=-12.0, gradient=50, noise=6, seed=2),
            dict(center=(240, 160), scale=1.35, angle=17.0, gradient=-35, noise=4, seed=3),
            dict(center=(90, 60), scale=0.9, angle=0.0, gradient=30, noise=7, seed=4),
            dict(center=(210, 220), scale=0.55, angle=-25.0, gradient=40, noise=8, seed=5),
            dict(center=(150, 150), scale=1.0, angle=90.0, gradient=25, noise=4, seed=6),
            dict(center=(150, 150), scale=1.0, angle=180.0, gradient=25, noise=4, seed=7),
        ]
        for case in cases:
            with self.subTest(case=case):
                candidate = render(self.reference, (300, 420), **case)
                diagnostic, boxes = self.matcher.check(candidate)
                self.assertEqual(diagnostic['status'], 'passed', diagnostic)
                self.assertIn('reference mark', diagnostic['reason'])
                self.assertTrue(boxes)
                self.assertIn(diagnostic['matched_box'], boxes)
                self.check_box_covers_ink(diagnostic['matched_box'], candidate)

    def test_boxes_are_axis_aligned_ints_inside_the_image(self):
        candidate = render(self.reference, (300, 420), (150, 150), 1.1, 8.0)
        diagnostic, boxes = self.matcher.check(candidate)
        self.assertEqual(diagnostic['status'], 'passed')
        self.assertTrue(boxes)
        for box in boxes:
            self.assertEqual(len(box), 4)
            left, top, right, bottom = box
            for value in box:
                self.assertIsInstance(value, int)
            self.assertTrue(0 <= left < right <= 419)
            self.assertTrue(0 <= top < bottom <= 299)

    def test_rejects_different_strokes(self):
        for seed in (8, 9, 10, 12):
            with self.subTest(seed=seed):
                candidate = render(scribble(seed), (300, 420), (160, 120),
                                   1.0, 0.0, gradient=30, noise=5, seed=seed)
                diagnostic, boxes = self.matcher.check(candidate)
                self.assertEqual(diagnostic['status'], 'uncertain', diagnostic)
                self.assertIn('No localised ink region matches', diagnostic['reason'])
                # Localisation still happened; only the shape verdict failed.
                self.assertTrue(boxes)

    def test_rejects_a_mirrored_signature(self):
        mirrored = np.ascontiguousarray(self.reference[:, ::-1])
        candidate = render(mirrored, (300, 420), (160, 120), 1.0, 0.0,
                           gradient=20, noise=4, seed=99)
        diagnostic, _ = self.matcher.check(candidate)
        self.assertEqual(diagnostic['status'], 'uncertain', diagnostic)

    def test_rejects_pages_without_enough_ink(self):
        blank = np.full((300, 420), 232, np.uint8)
        diagnostic, boxes = self.matcher.check(blank)
        self.assertEqual(diagnostic['status'], 'uncertain')
        self.assertIn('No ink', diagnostic['reason'])
        self.assertEqual(boxes, [])

        # A mark only faintly darker than a flat page stays below the
        # contrast floor and must not be guessed at.
        faint = render(self.reference, (300, 420), (150, 150), 1.0, 0.0,
                       ink=205, gradient=0, noise=0)
        diagnostic, boxes = self.matcher.check(faint)
        self.assertEqual(diagnostic['status'], 'uncertain')
        self.assertIn('No ink', diagnostic['reason'])
        self.assertEqual(boxes, [])

        # A single tiny dot is real ink, but too sparse to compare.
        speck = np.full((300, 420), 232, np.uint8)
        speck = cv2.circle(speck, (210, 150), 2, 30, -1)
        diagnostic, boxes = self.matcher.check(speck)
        self.assertEqual(diagnostic['status'], 'uncertain')
        self.assertTrue(diagnostic['reason'])
        self.assertEqual(boxes, [])

    def test_rejects_mostly_dark_and_fragmented_pages(self):
        rng = np.random.default_rng(5)
        dark = rng.integers(30, 90, (300, 420)).astype(np.uint8)
        diagnostic, boxes = self.matcher.check(dark)
        self.assertEqual(diagnostic['status'], 'uncertain')
        self.assertTrue(diagnostic['reason'])

        scatter = random.Random(6)
        page = np.full((320, 460), 235, np.uint8)
        for _ in range(10):
            x, y = scatter.randrange(20, 400), scatter.randrange(20, 280)
            cv2.line(page, (x, y), (x + 24, y), 40, 4)
        diagnostic, boxes = self.matcher.check(page)
        self.assertEqual(diagnostic['status'], 'uncertain')
        self.assertIn('fragmented', diagnostic['reason'])

    def test_localises_each_cluster_and_matches_any_reference(self):
        multi = SignatureMatcher([scribble(21), scribble(22)])
        candidate = render(scribble(22), (300, 460), (110, 120), 1.0, 0.0,
                           gradient=20, noise=4, seed=8)
        # A different, smaller mark far from the signature stays a
        # separate cluster and must not become part of the match.
        cv2.line(candidate, (380, 240), (404, 240), 45, 4)
        cv2.line(candidate, (392, 228), (392, 252), 45, 4)
        diagnostic, boxes = multi.check(candidate)
        self.assertEqual(diagnostic['status'], 'passed', diagnostic)
        self.assertEqual(diagnostic['matched_reference'], 2)
        self.assertEqual(len(boxes), 2)
        # The match must be the signature near (110, 120), not the small cross.
        self.assertIn(diagnostic['matched_box'], boxes)
        left, top, right, bottom = diagnostic['matched_box']
        self.assertLess(left, 160)
        self.assertGreater(right, 60)
        self.assertLess(top, 160)
        self.assertGreater(bottom, 80)
        self.assertFalse(left <= 380 <= right and top <= 240 <= bottom)

    def test_unusable_candidates_report_reasons(self):
        for candidate in ('path.png', None, 12,
                          np.zeros((10, 10), np.uint8),
                          np.zeros((40, 40, 3), np.uint8),
                          np.zeros((40, 40), np.float32)):
            with self.subTest(candidate=candidate):
                diagnostic, boxes = self.matcher.check(candidate)
                self.assertEqual(diagnostic['status'], 'uncertain')
                self.assertIn('unusable', diagnostic['reason'])
                self.assertEqual(boxes, [])

    def test_status_is_always_passed_or_uncertain_with_a_reason(self):
        candidates = (render(self.reference, (240, 320), (120, 100)),
                      np.full((240, 320), 240, np.uint8),
                      np.full((240, 320), 30, np.uint8))
        for candidate in candidates:
            with self.subTest():
                diagnostic, _ = self.matcher.check(candidate)
                self.assertIn(diagnostic['status'], ('passed', 'uncertain'))
                self.assertTrue(diagnostic['reason'])
                self.assertIsInstance(diagnostic['reason'], str)


if __name__ == '__main__':
    unittest.main()