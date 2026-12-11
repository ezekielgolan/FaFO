"""Offline sticker check: OCR localization plus letter-shape comparison.

This module helps decide whether a candidate image contains the acceptance
sticker used by the Office Art project: a Brother P-touch label printed in the
"Sofia 22.5" typeface that reads exactly "Anna Angelis".  The genuine sticker
reference crops are supplied by the caller as grayscale uint8 arrays; no
genuine images are bundled here and nothing is ever downloaded.

How it works, entirely offline:

1. Localization uses the local ``tesseract`` binary (a plain subprocess, no
   Python wrapper package) in TSV mode.  OCR word bounding boxes are searched
   for the *exact*, *adjacent* words "Anna" and "Angelis" on one text line.
   Detection is bounded: only OCR word boxes are considered, and only at a
   small bounded set of rotations (0, 90, 180, 270 degrees), so a sticker
   photographed sideways is still found while the search stays cheap.
2. The lettering pixels inside each matched word box are reduced to a
   normalized, polarity-corrected binary ink mask (Otsu threshold on the word
   crop only, ink forced to white, tight-cropped to the ink).  This keeps the
   comparison shape-only: background colour, tape texture and exposure are
   discarded rather than compared.
3. The candidate masks are compared against the masks extracted from the
   genuine reference crops with foreground Dice overlap.  The verdict is
   deliberately conservative: anything short of a clear lettering match plus a
   clear shape match is reported as ``'uncertain'``, never as ``'passed'``.

Limitations:

- Requires the ``tesseract`` binary on PATH.  Without it no reference can be
  validated and every candidate is ``'uncertain'``.
- Only multiples of 90 degrees plus whatever small skew tesseract itself copes
  with are handled; arbitrary in-plane angles are not detected.
- The words must be recognized exactly, case-sensitively, and adjacent on one
  line; decorative lettering or heavy distortion falls back to ``'uncertain'``.
- Shape-only comparison cannot prove the typeface; it can only say how closely
  the extracted letterforms resemble the genuine reference letterforms.
"""

import subprocess

EXPECTED_WORDS = ('Anna', 'Angelis')
ROTATIONS = (0, 90, 180, 270)
SHAPE_THRESHOLD = 0.80  # minimum foreground Dice for both words on one reference
CANVAS_HEIGHT = 64
CANVAS_WIDTH = 320
MIN_WORD_CONFIDENCE = 70.0
MIN_WORD_WIDTH = 4
MIN_WORD_HEIGHT = 6
MIN_INK_FRACTION = 0.02
MAX_INK_FRACTION = 0.75
MAX_IMAGE_SIDE = 6000
MAX_REFERENCES = 8
OCR_TIMEOUT_SECONDS = 15

PASS_REASON = ('The candidate shows the exact adjacent "Anna Angelis" sticker '
               'lettering and its letter shapes match the reference sticker.')
SHAPE_REASON = ('The candidate shows the exact adjacent "Anna Angelis" sticker '
                'lettering, but its letter shapes do not match the reference sticker closely enough.')
UNCLEAR_REASON = ('The candidate lettering was found, but its letter shapes are '
                  'not clear enough to compare with the reference sticker.')
MISSING_REASON = ('The exact adjacent "Anna Angelis" sticker lettering was not '
                  'recognized in the candidate image.')


def parse_tsv(text):
    """Parse `tesseract ... tsv` output into a list of word records."""
    lines = [line for line in text.splitlines() if line.strip()]
    if not lines:
        return []
    header = lines[0].split('\t')
    words = []
    for line in lines[1:]:
        cells = line.split('\t')
        if len(cells) != len(header):
            continue
        row = dict(zip(header, cells))
        if row.get('level') != '5' or not (row.get('text') or '').strip():
            continue
        try:
            words.append({
                'text': row['text'].strip(),
                'left': int(row['left']), 'top': int(row['top']),
                'width': int(row['width']), 'height': int(row['height']),
                'conf': float(row['conf']),
                'block': int(row['block_num']), 'paragraph': int(row['par_num']),
                'line': int(row['line_num']), 'word_num': int(row['word_num']),
            })
        except (KeyError, ValueError):
            continue
    return words


def tesseract_tsv_words(image):
    """OCR one grayscale uint8 image with the local tesseract binary."""
    import cv2

    ok, png = cv2.imencode('.png', image)
    if not ok:
        raise ValueError('Cannot encode the local OCR input.')
    run = subprocess.run(['tesseract', 'stdin', 'stdout', '-l', 'eng', '--psm', '11', 'tsv'],
                         input=png.tobytes(), capture_output=True, timeout=OCR_TIMEOUT_SECONDS)
    if run.returncode:
        raise RuntimeError('Local Tesseract or its English language data is unavailable.')
    return parse_tsv(run.stdout.decode('utf-8', errors='replace'))


def adjacent_pairs(words):
    """Return the ('Anna', 'Angelis') pair when the exact words sit adjacent
    on one OCR text line, otherwise None."""
    ordered = sorted(words, key=lambda word: (word['block'], word['paragraph'],
                                              word['line'], word['word_num']))
    for first, second in zip(ordered, ordered[1:]):
        if (first['text'], second['text']) != EXPECTED_WORDS:
            continue
        if (first['block'], first['paragraph'], first['line']) != \
                (second['block'], second['paragraph'], second['line']):
            continue
        if second['word_num'] != first['word_num'] + 1:
            continue
        height = max(first['height'], second['height'])
        gap = second['left'] - (first['left'] + first['width'])
        if not -0.35 * height <= gap <= 0.75 * height:
            continue
        overlap = min(first['top'] + first['height'], second['top'] + second['height']) \
            - max(first['top'], second['top'])
        if overlap < 0.5 * min(first['height'], second['height']):
            continue
        yield first, second


def adjacent_pair(words):
    return next(adjacent_pairs(words), None)


class StickerMatcher:
    """Compare candidate lettering against genuine sticker reference crops.

    ``StickerMatcher(reference_images)`` takes a non-empty list of grayscale
    uint8 numpy arrays, each a crop of a genuine Brother P-touch Sofia 22.5
    acceptance sticker.  Every reference is validated first: local OCR must
    recognize the exact adjacent words "Anna" and "Angelis" in it and its
    letter shapes must be clear enough to compare.  ``.check(candidate)``
    returns ``(diagnostic, boxes)`` where ``diagnostic`` is a dict with at
    least ``status`` (``'passed'`` or ``'uncertain'``) and ``reason``, and
    ``boxes`` is a list of axis-aligned ``(left, top, right, bottom)`` tuples
    for the located candidate lettering (empty when nothing was located).
    """

    def __init__(self, reference_images):
        import cv2
        import numpy as np

        self.cv, self.np = cv2, np
        if not isinstance(reference_images, (list, tuple)) \
                or not 1 <= len(reference_images) <= MAX_REFERENCES:
            raise ValueError(f'Provide one to {MAX_REFERENCES} sticker reference images.')
        self.references = []
        for index, image in enumerate(reference_images):
            self._validate(image, f'Reference {index + 1}')
            located = next(self._locations(image), None)
            if located is None:
                raise ValueError('Reference OCR validation failed: a reference does not '
                                  'show the exact adjacent sticker lettering "Anna Angelis".')
            degrees, boxes = located
            upright = self._rotated(image, degrees)
            shapes = [self._canonical(self._letter_mask(upright, box)) for box in boxes]
            if any(shape is None for shape in shapes):
                raise ValueError('Reference OCR validation failed: the letter shapes in a '
                                  'reference are not clear enough to compare.')
            self.references.append(shapes)

    def check(self, candidate):
        """Check one candidate image for the genuine sticker lettering."""
        self._validate(candidate, 'The candidate image')
        best = None
        try:
            for degrees, boxes in self._locations(candidate):
                result = self._check_shapes(candidate, degrees, boxes)
                if result[0]['status'] == 'passed':
                    return result
                if best is None or result[0].get('shape_score', 0) > best[0].get('shape_score', 0):
                    best = result
        except (OSError, RuntimeError, subprocess.SubprocessError):
            return {'status': 'uncertain', 'ocr': 'unavailable', 'lettering': 'not_checked',
                    'reason': 'Sticker OCR could not run locally.'}, []
        return best or ({'status': 'uncertain', 'ocr': 'uncertain', 'lettering': 'not_checked',
                         'reason': MISSING_REASON}, [])

    def _check_shapes(self, candidate, degrees, boxes):
        candidate_boxes = [self._original_box(box, candidate.shape, degrees) for box in boxes]
        upright = self._rotated(candidate, degrees)
        shapes = [self._canonical(self._letter_mask(upright, box)) for box in boxes]
        diagnostic = {'ocr': 'passed', 'lettering': 'uncertain', 'rotation': degrees, 'word_boxes': candidate_boxes}
        if any(shape is None for shape in shapes):
            diagnostic.update(status='uncertain', reason=UNCLEAR_REASON)
            return diagnostic, candidate_boxes
        score = max(min(self._shape_score(a, b) for a, b in zip(shapes, ref)) for ref in self.references)
        diagnostic['lettering'] = 'passed' if score >= SHAPE_THRESHOLD else 'uncertain'
        diagnostic.update(
            status='passed' if score >= SHAPE_THRESHOLD else 'uncertain',
            reason=PASS_REASON if score >= SHAPE_THRESHOLD else SHAPE_REASON,
            shape_score=round(score, 3),
        )
        return diagnostic, candidate_boxes

    def _validate(self, image, label):
        if not isinstance(image, self.np.ndarray) or image.ndim != 2 \
                or image.dtype != self.np.uint8:
            raise ValueError(f'{label} must be a two-dimensional grayscale uint8 array.')
        height, width = image.shape
        if not 16 <= height <= MAX_IMAGE_SIDE or not 16 <= width <= MAX_IMAGE_SIDE:
            raise ValueError(f'{label} must be between 16 and {MAX_IMAGE_SIDE} pixels per side.')

    def _rotated(self, image, degrees):
        if degrees == 0:
            return image
        codes = {90: self.cv.ROTATE_90_CLOCKWISE, 180: self.cv.ROTATE_180,
                 270: self.cv.ROTATE_90_COUNTERCLOCKWISE}
        return self.cv.rotate(image, codes[degrees])

    def _locations(self, image):
        """OCR the image at each bounded rotation until the exact adjacent
        lettering is found.  Returns (degrees, (anna_box, angelis_box)) with
        boxes as (left, top, width, height) in the rotated frame, or None."""
        for degrees in ROTATIONS:
            words = tesseract_tsv_words(self._rotated(image, degrees))
            words = [word for word in words
                     if word['conf'] >= MIN_WORD_CONFIDENCE
                     and word['width'] >= MIN_WORD_WIDTH
                     and word['height'] >= MIN_WORD_HEIGHT]
            for pair in adjacent_pairs(words):
                yield degrees, tuple(
                    (word['left'], word['top'], word['width'], word['height'])
                    for word in pair)
        return None

    def _original_box(self, box, shape, degrees):
        """Map an axis-aligned (left, top, width, height) box from the rotated
        frame back to an axis-aligned (left, top, right, bottom) box in the
        original candidate frame."""
        height, width = shape
        left, top, box_width, box_height = box
        corners = ((left, top), (left + box_width, top),
                   (left + box_width, top + box_height), (left, top + box_height))
        points = []
        for x, y in corners:
            if degrees == 0:
                points.append((x, y))
            elif degrees == 90:
                points.append((y, height - x))
            elif degrees == 180:
                points.append((width - x, height - y))
            else:
                points.append((width - y, x))
        xs, ys = zip(*points)
        return (min(xs), min(ys), max(xs), max(ys))

    def _letter_mask(self, image, box):
        """Reduce the word crop at ``box`` to a tight, polarity-corrected binary
        ink mask (ink white on black).  Returns None when the crop is unusable."""
        cv, np = self.cv, self.np
        left, top, width, height = box
        crop = image[max(top, 0):top + height, max(left, 0):left + width]
        if crop.ndim != 2 or crop.shape[0] < MIN_WORD_HEIGHT or crop.shape[1] < MIN_WORD_WIDTH:
            return None
        blurred = cv.GaussianBlur(crop, (3, 3), 0)
        _, binary = cv.threshold(blurred, 0, 255, cv.THRESH_BINARY | cv.THRESH_OTSU)
        border = np.concatenate((binary[0, :], binary[-1, :], binary[:, 0], binary[:, -1]))
        if np.median(border) >= 128:
            binary = cv.bitwise_not(binary)  # force ink to white on black
        ink = cv.findNonZero(binary)
        if ink is None:
            return None
        x, y, w, h = cv.boundingRect(ink)
        if w < MIN_WORD_WIDTH or h < MIN_WORD_HEIGHT:
            return None
        tight = binary[y:y + h, x:x + w]
        ink_fraction = cv.countNonZero(tight) / tight.size
        if not MIN_INK_FRACTION <= ink_fraction <= MAX_INK_FRACTION:
            return None
        return tight

    def _canonical(self, mask):
        """Scale a mask to a fixed-height, centered canvas for comparison."""
        cv, np = self.cv, self.np
        if mask is None:
            return None
        height, width = mask.shape
        target_width = int(round(width * CANVAS_HEIGHT / height))
        if not MIN_WORD_WIDTH <= target_width <= CANVAS_WIDTH:
            return None
        scaled = cv.resize(mask, (target_width, CANVAS_HEIGHT), interpolation=cv.INTER_AREA)
        canvas = np.zeros((CANVAS_HEIGHT, CANVAS_WIDTH), np.uint8)
        offset = (CANVAS_WIDTH - target_width) // 2
        canvas[:, offset:offset + target_width] = scaled
        return canvas

    def _shape_score(self, candidate, reference):
        """Shape-only similarity of two canonical masks (1.0 for identical)."""
        first, second = candidate > 127, reference > 127
        return 2.0 * int((first & second).sum()) / (int(first.sum()) + int(second.sum()) or 1)
