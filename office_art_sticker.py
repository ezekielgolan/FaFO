"""Offline sticker check: OCR localization, then a separate typeface verdict.

This module decides whether a candidate image contains the acceptance sticker
used by the Office Art project: a Brother P-touch label printed in Brother
Sofia that reads exactly "Anna Angelis".  The two questions are kept apart on
purpose:

1. **Text detection.** Localization uses the native Apple Vision framework on
   the local Mac, through the bundled Swift helper ``vision_ocr_words.swift``
   (a plain subprocess, no third-party Python wrapper and no network access).
   Vision runs on-device and reports every recognized word with a bounding box;
   there is deliberately *no* tesseract fallback.  The helper's word boxes are
   normalized Vision coordinates (origin at the bottom-left, y growing
   upwards); they are mapped here to pixel boxes with a top-left origin and
   to reading order (line, then position along the line).  The mapped words
   are searched for the *exact*, *adjacent* words "Anna" and "Angelis" on one
   text line.  Detection is bounded: only OCR word boxes are considered, and
   only at a small bounded set of rotations (0, 90, 180, 270 degrees), so a
   sticker photographed sideways is still found while the search stays cheap.
2. **Typeface verification.** Each Vision word quadrilateral is warped into
   reading orientation, and the two grayscale crops are composed into one
   rectified text line. ``office_art_font`` confirms the exact text on that
   line before comparing glyph shapes against locally configured,
   verified Brother Sofia glyph renders and competing fonts.  OCR text,
   confidence and Vision's ability to read the font are never treated as
   evidence of the typeface, and no photograph of a sticker is compared against
   another photograph.  Without a valid local model the check reports
   "Brother Sofia model not configured" and fails closed.

Limitations:

- Requires macOS with the Apple Vision framework (macOS 13 or newer for
  word bounding boxes) and the local ``swift`` runtime, or a prebuilt helper
  binary exported as ``OFFICE_ART_VISION_OCR``.  There is no tesseract
  fallback: without Apple Vision no candidate is validated.
- Only multiples of 90 degrees plus whatever small in-plane tilt the word-box
  geometry reveals (bounded by ``MAX_LINE_TILT_DEGREES``) are handled;
  arbitrary in-plane angles are not detected.
- The words must be recognized exactly, case-sensitively, and adjacent on one
  line; decorative lettering or heavy distortion falls back to ``'uncertain'``.
- The typeface verdict needs good input quality and a clear margin over the
  competing fonts; ambiguous lettering is reported as ``'unknown'``.
"""

import math
import subprocess

from office_art_font import NOT_CONFIGURED_REASON

EXPECTED_WORDS = ('Anna', 'Angelis')
ROTATIONS = (0, 90, 180, 270)
MIN_WORD_CONFIDENCE = 70.0
MIN_WORD_WIDTH = 4
MIN_WORD_HEIGHT = 6
MIN_INK_FRACTION = 0.02
MAX_INK_FRACTION = 0.75
MAX_IMAGE_SIDE = 6000
OCR_TIMEOUT_SECONDS = 15
VISION_HELPER = 'vision_ocr_words.swift'
MIN_SKEW_DEGREES = 0.5    # tilts below this are ignored (no straightening)
MAX_LINE_TILT_DEGREES = 15.0  # tilts beyond this are not straightened

PASS_REASON = ('The candidate shows the exact adjacent "Anna Angelis" lettering '
               'and the offline typeface check identified Brother Sofia.')
UNCLEAR_REASON = ('The candidate lettering was found, but its shapes are not '
                  'clear enough for a typeface check.')
MISSING_REASON = ('The exact adjacent "Anna Angelis" sticker lettering was not '
                  'recognized in the candidate image.')


def vision_command():
    """Return the argv that runs the offline Apple Vision OCR helper.

    Prefers a prebuilt binary exported as ``OFFICE_ART_VISION_OCR``; otherwise
    runs the bundled Swift helper with the local ``swift`` runtime.  Raises
    ``RuntimeError`` when neither is available (there is no tesseract fallback).
    """
    import os
    import shutil
    from pathlib import Path

    helper = os.environ.get('OFFICE_ART_VISION_OCR')
    if helper:
        return [helper]
    script = Path(__file__).with_name(VISION_HELPER)
    if not script.is_file():
        raise RuntimeError(f'The Apple Vision OCR helper {VISION_HELPER} is missing.')
    swift = shutil.which('swift')
    if not swift:
        raise RuntimeError('Apple Vision sticker OCR needs macOS with the local swift runtime.')
    return [swift, os.fspath(script)]


def parse_vision_words(payload, shape):
    """Map Apple Vision word records onto pixel word boxes in reading order.

    Vision reports every word with a normalized box whose origin sits at the
    *bottom-left* with y growing upwards.  This maps each box onto the image's
    pixel grid with a top-left origin (the frame the matcher works in),
    converts the 0..1 confidence to percent, and orders the words by text line
    and then by their position along the line.  Malformed records are skipped.
    """
    height, width = shape
    if not isinstance(payload, dict) or not isinstance(payload.get('words'), list):
        return []
    words = []
    for record in payload['words']:
        if not isinstance(record, dict):
            continue
        try:
            text = str(record['text']).strip()
            left = float(record['left'])
            top = float(record['top'])
            box_width = float(record['width'])
            box_height = float(record['height'])
            conf = float(record['conf'])
            line = int(record['line'])
            word_num = int(record.get('word', record.get('word_num', 0)))
        except (KeyError, TypeError, ValueError):
            continue
        if not text or box_width < 0 or box_height < 0:
            continue
        corners = None
        if 'corners' in record:
            try:
                corners = [(float(x) * width, (1 - float(y)) * height) for x, y in record['corners']]
            except (TypeError, ValueError):
                continue
            if len(corners) != 4 or not all(math.isfinite(v) for pt in corners for v in pt):
                continue
        words.append({
            'corners': corners,
            'text': text,
            'left': int(round(left * width)),
            'top': int(round((1.0 - top - box_height) * height)),
            'width': int(round(box_width * width)),
            'height': int(round(box_height * height)),
            'conf': conf * 100.0,
            'line': line,
            'word_num': word_num,
        })
    words.sort(key=lambda word: (word['line'], word['left'], word['word_num']))
    return words


def _vision_payload(image):
    """Run the offline Apple Vision helper on one grayscale uint8 image."""
    import cv2
    import json

    ok, png = cv2.imencode('.png', image)
    if not ok:
        raise ValueError('Cannot encode the local OCR input.')
    run = subprocess.run(vision_command(), input=png.tobytes(), capture_output=True,
                          timeout=OCR_TIMEOUT_SECONDS)
    if run.returncode:
        raise RuntimeError('The local Apple Vision OCR helper did not run.')
    try:
        return json.loads(run.stdout.decode('utf-8', errors='replace'))
    except ValueError:
        raise RuntimeError('The local Apple Vision OCR helper returned unusable output.')


def vision_words(image):
    """Return localized words from the offline Apple Vision helper."""
    return parse_vision_words(_vision_payload(image), image.shape)


def vision_lines(image):
    """Return full Vision line strings and confidences, or no usable reading."""
    payload = _vision_payload(image)
    lines = payload.get('lines') if isinstance(payload, dict) else None
    if not isinstance(lines, list):
        return []
    result = []
    for line in lines:
        if not isinstance(line, dict) or not isinstance(line.get('text'), str):
            return []
        confidence = line.get('conf')
        if type(confidence) not in (int, float):
            return []
        result.append((line['text'], confidence))
    return result


def adjacent_pairs(words):
    """Return the ('Anna', 'Angelis') pair when the exact words sit adjacent
    on one OCR text line (in geometric reading order), otherwise None."""
    lines = {}
    for word in words:
        lines.setdefault(word['line'], []).append(word)
    for line_words in lines.values():
        ordered = sorted(line_words, key=lambda word: word['left'])
        for first, second in zip(ordered, ordered[1:]):
            if ((first['text'], second['text']) != EXPECTED_WORDS
                    or second['word_num'] != first['word_num'] + 1):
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


def line_angle(first, second):
    """Estimate the in-plane tilt (degrees) of the sticker text line from the
    geometry of the two adjacent word boxes.

    The slope runs through the box centres, with y growing downwards, so a
    positive angle means the second word sits lower.  Returns 0.0 when the tilt
    is negligible or beyond the bounded range worth straightening.
    """
    x1, y1 = first[0] + first[2] / 2.0, first[1] + first[3] / 2.0
    x2, y2 = second[0] + second[2] / 2.0, second[1] + second[3] / 2.0
    if x2 <= x1:
        return 0.0
    angle = math.degrees(math.atan2(y2 - y1, x2 - x1))
    if abs(angle) > MAX_LINE_TILT_DEGREES:
        return 0.0
    return angle if abs(angle) >= MIN_SKEW_DEGREES else 0.0


class StickerMatcher:
    """Locate the exact sticker words, then verify the typeface separately.

    ``StickerMatcher()`` loads the offline glyph model configured through
    ``OFFICE_ART_FONT_MODEL``.  Sticker photographs are deliberately not
    accepted as references: one photo cannot establish which font was printed.
    ``.check(candidate)`` returns ``(diagnostic, boxes)`` where ``diagnostic``
    has ``status`` (``'passed'`` or ``'uncertain'``), ``ocr``, ``lettering``
    and ``font`` (``'brother_sofia'``, ``'other_font'``, ``'unknown'`` or
    ``'not_configured'``), and ``boxes`` lists the located candidate lettering
    as axis-aligned ``(left, top, right, bottom)`` tuples.
    """

    def __init__(self, model=None):
        import cv2
        import numpy as np

        self.cv, self.np = cv2, np
        self.model = model
        self.model_error = None
        if self.model is None:
            try:
                from office_art_font import load_model
                self.model = load_model()
            except (ImportError, OSError, RuntimeError, ValueError) as error:
                self.model_error = str(error) or NOT_CONFIGURED_REASON

    def check(self, candidate):
        """Check one candidate image for the sticker lettering and typeface."""
        self._validate(candidate, 'The candidate image')
        best = None
        try:
            for degrees, boxes, corners in self._locations(candidate):
                result = self._check_font(candidate, degrees, boxes, corners)
                if result[0]['status'] == 'passed':
                    return result
                if best is None or self._rank(result[0]) > self._rank(best[0]):
                    best = result
        except (OSError, RuntimeError, subprocess.SubprocessError):
            return {'status': 'uncertain', 'ocr': 'unavailable', 'lettering': 'not_checked',
                    'font': 'not_checked', 'reason': 'Sticker OCR could not run locally.'}, []
        return best or ({'status': 'uncertain', 'ocr': 'uncertain', 'lettering': 'not_checked',
                         'font': 'not_checked', 'reason': MISSING_REASON}, [])

    @staticmethod
    def _rank(diagnostic):
        score = diagnostic.get('font_score')
        return diagnostic.get('ocr') == 'passed', score if score is not None else -1.0

    def _check_font(self, candidate, degrees, boxes, corners):
        candidate_boxes = [self._original_box(box, candidate.shape, degrees) for box in boxes]
        upright = self._rotated(candidate, degrees)
        angle = line_angle(*boxes)
        words = [self._rectified_word(upright, box, quad, angle)
                 for box, quad in zip(boxes, corners)]
        diagnostic = {'ocr': 'passed', 'lettering': 'uncertain', 'font': 'unknown',
                      'rotation': degrees, 'skew_degrees': round(angle, 1),
                      'word_boxes': candidate_boxes}
        if any(shape is None for shape in words):
            diagnostic.update(status='uncertain', reason=UNCLEAR_REASON)
            return diagnostic, candidate_boxes
        if self.model_error:
            diagnostic.update(status='uncertain', lettering='not_configured',
                              font='not_configured', reason=self.model_error)
            return diagnostic, candidate_boxes
        result = self.model.classify(self._line_region(words))
        diagnostic.update(font=result['verdict'], font_reason=result['reason'],
                          font_score=result.get('target_score'))
        for key in ('best_other', 'best_other_score', 'margin', 'glyph_count'):
            if key in result:
                diagnostic['font_' + key] = result[key]
        passed = result['verdict'] == 'brother_sofia'
        diagnostic.update(status='passed' if passed else 'uncertain',
                          lettering='passed' if passed else 'uncertain',
                          reason=PASS_REASON if passed else result['reason'])
        return diagnostic, candidate_boxes

    def _line_region(self, words):
        """Compose the rectified grayscale words into one upright text line.

        Each word is scaled uniformly to a common height, which keeps every
        glyph's width proportions; a fixed word gap separates them.  The font
        verifier segments this line into glyphs, so no whole-word photograph
        comparison happens anywhere.
        """
        cv, np = self.cv, self.np
        height = max(word.shape[0] for word in words)
        scaled = []
        for word in words:
            word_height, word_width = word.shape
            width = max(1, int(round(word_width * height / word_height)))
            scaled.append(cv.resize(word, (width, height), interpolation=cv.INTER_AREA))
        gap = max(4, int(round(height * 0.5)))
        total = sum(word.shape[1] for word in scaled) + gap * (len(scaled) - 1)
        canvas = np.full((height + 2 * gap, total + 2 * gap), 255, np.uint8)
        left = gap
        for word in scaled:
            canvas[gap:gap + height, left:left + word.shape[1]] = word
            left += word.shape[1] + gap
        return canvas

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
        lettering is found.  Yields (degrees, (anna_box, angelis_box), corners)
        with boxes as (left, top, width, height) in the rotated frame."""
        for degrees in ROTATIONS:
            words = vision_words(self._rotated(image, degrees))
            words = [word for word in words
                     if word['conf'] >= MIN_WORD_CONFIDENCE
                     and word['width'] >= MIN_WORD_WIDTH
                     and word['height'] >= MIN_WORD_HEIGHT]
            for pair in adjacent_pairs(words):
                yield degrees, tuple(
                    (word['left'], word['top'], word['width'], word['height'])
                    for word in pair), tuple(word.get('corners') for word in pair)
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

    def _rectified_word(self, image, box, corners, angle):
        """Rectify the actual Vision word quadrilateral before selecting its grayscale crop."""
        if corners is None:
            return self._grayscale_word(image, box, angle)
        cv, np = self.cv, self.np
        src = np.float32(corners)
        if not cv.isContourConvex(src):
            return None
        edges = np.linalg.norm(src - np.roll(src, -1, axis=0), axis=1)
        w, h = (int(round(float(length))) for length in (max(edges[::2]), max(edges[1::2])))
        if not (MIN_WORD_WIDTH <= w <= MAX_IMAGE_SIDE and MIN_WORD_HEIGHT <= h <= MAX_IMAGE_SIDE):
            return None
        dst = np.float32([(0, 0), (w-1, 0), (w-1, h-1), (0, h-1)])
        upright = cv.warpPerspective(image, cv.getPerspectiveTransform(src, dst), (w, h),
                                     borderMode=cv.BORDER_REPLICATE)
        return self._grayscale_word(upright, (0, 0, w, h))

    def _straighten(self, crop, angle):
        """Undo the estimated line tilt of a word crop by rotating it around
        its own centre, so the letterforms stand upright for extraction."""
        cv = self.cv
        height, width = crop.shape
        matrix = cv.getRotationMatrix2D((width / 2.0, height / 2.0), angle, 1.0)
        return cv.warpAffine(crop, matrix, (width, height), flags=cv.INTER_LINEAR,
                             borderMode=cv.BORDER_REPLICATE)

    def _grayscale_word(self, image, box, angle=0.0):
        """Tighten and normalize the grayscale word crop after straightening.

        Use the ink mask only to locate ink and check crop quality; retain
        grayscale pixels for the verifier's OCR and subsequent segmentation.
        """
        cv, np = self.cv, self.np
        left, top, width, height = box
        if abs(angle) >= MIN_SKEW_DEGREES:
            # Straighten from a crop grown by a geometry-derived margin, so the
            # rotated word never loses its corners to the crop's own frame.
            margin = int(math.ceil(height * abs(math.sin(math.radians(angle))))) + 1
            crop = image[max(top - margin, 0):top + height + margin,
                         max(left - margin, 0):left + width + margin]
            if crop.shape[0] < MIN_WORD_HEIGHT or crop.shape[1] < MIN_WORD_WIDTH:
                return None
            crop = self._straighten(crop, angle)
        else:
            crop = image[max(top, 0):top + height, max(left, 0):left + width]
        if crop.ndim != 2 or crop.shape[0] < MIN_WORD_HEIGHT or crop.shape[1] < MIN_WORD_WIDTH:
            return None
        blurred = cv.GaussianBlur(crop, (3, 3), 0)
        _, binary = cv.threshold(blurred, 0, 255, cv.THRESH_BINARY | cv.THRESH_OTSU)
        border = np.concatenate((binary[0, :], binary[-1, :], binary[:, 0], binary[:, -1]))
        dark_ink = np.median(border) >= 128
        if dark_ink:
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
        if not dark_ink:
            crop = cv.bitwise_not(crop)
        # Match the white line padding without binarizing the letters.
        background = np.concatenate((crop[0, :], crop[-1, :], crop[:, 0], crop[:, -1]))
        return cv.add(crop[y:y + h, x:x + w], 255 - int(np.median(background)))
