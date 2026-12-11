"""Offline typeface verifier for the Brother Sofia acceptance sticker.

Apple Vision only locates and reads the words "Anna Angelis"; its OCR text,
confidence and ability to read a font say nothing about which font was used.
This module makes the typeface decision on its own, from a rectified text
region, without comparing photographs of stickers:

1. Apple Vision must read exactly "Anna Angelis" on the rectified line itself.
2. The line is reduced to a polarity-corrected ink mask, then split into
   individual glyph slots (never whole-word pixel comparison against a photo).
3. Each glyph is normalized to a fixed canvas with its aspect ratio kept, and
   scored against glyph prototypes rendered from fonts at a consistent scale.
4. The target font wins only with a good absolute score and a clear margin over
   every competing font.  Anything else is ``'unknown'``.

The glyph prototypes are supplied through local configuration: set
``OFFICE_ART_FONT_MODEL`` to a model directory containing ``model.json`` and
the glyph PNG files it names (see ``README.md``).  The manifest must attest that
the target prototypes are verified digital renders of Brother Sofia (a licensed
Brother Sofia font or the Brother P-touch Design&Print 2 Sofia renderer).  No
font file is bundled here and nothing is downloaded.  Without a valid model the
verifier reports ``'Brother Sofia model not configured'`` and fails closed.

Photographs of catalog stickers, previous photo masks, downloaded look-alike
fonts and Google Sofia are not acceptable target prototypes.  Competing fonts,
especially visually similar ones, are required so the target must win on glyph
shape rather than on being the only class.
"""

import json
import math
import os
from pathlib import Path
import subprocess

EXPECTED_TEXT = 'Anna Angelis'
MODEL_ENV = 'OFFICE_ART_FONT_MODEL'
NOT_CONFIGURED_REASON = 'Brother Sofia model not configured.'
ALLOWED_TARGET_SOURCES = ('brother-p-touch-design-and-print-2', 'licensed-brother-sofia-font')
GLYPH_SIZE = 32
DEFAULT_MIN_SCORE = 0.60
DEFAULT_MARGIN = 0.06
MAX_REGION_SIDE = 6000

BROTHER_REASON = 'The lettering was set in Brother Sofia.'
OTHER_REASON = 'The lettering matches another typeface more closely than Brother Sofia.'
AMBIGUOUS_REASON = 'The lettering is not clear enough to identify the typeface.'
UNSEGMENTED_REASON = 'The lettering could not be split into individual glyphs.'


class FontModelNotConfigured(RuntimeError):
    """No validated Brother Sofia glyph model is available locally."""


def expected_letters(text=EXPECTED_TEXT):
    """The characters the classifier must find, ignoring word spaces."""
    return tuple(char for char in text if not char.isspace())


def load_model(path=None):
    """Load the locally configured glyph model.

    ``path`` defaults to the ``OFFICE_ART_FONT_MODEL`` directory.  Raises
    ``FontModelNotConfigured`` (whose message always starts with the explicit
    ``'Brother Sofia model not configured'``) when the directory, manifest,
    provenance attestation, required glyphs or competing fonts are missing.
    """
    configured = path if path is not None else os.environ.get(MODEL_ENV)
    if not configured:
        raise FontModelNotConfigured(NOT_CONFIGURED_REASON)
    directory = Path(configured).expanduser()
    if not directory.is_dir():
        raise FontModelNotConfigured(NOT_CONFIGURED_REASON + ' The configured folder is missing.')
    manifest_path = directory / 'model.json'
    try:
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        raise FontModelNotConfigured(NOT_CONFIGURED_REASON + ' The model manifest is missing or unreadable.') from None
    if not isinstance(manifest, dict):
        raise FontModelNotConfigured(NOT_CONFIGURED_REASON + ' The model manifest is not a JSON object.')

    target = manifest.get('target')
    if not isinstance(target, dict):
        raise FontModelNotConfigured(NOT_CONFIGURED_REASON + ' The manifest has no target font.')
    if target.get('source') not in ALLOWED_TARGET_SOURCES or target.get('verified') is not True:
        raise FontModelNotConfigured(
            NOT_CONFIGURED_REASON + ' The target prototypes are not attested as verified Brother Sofia renders.')

    letters = expected_letters()
    target_glyphs = _load_glyphs(directory, target.get('glyphs'), letters, 'target')
    competitors = manifest.get('competitors')
    if not isinstance(competitors, list) or not competitors:
        raise FontModelNotConfigured(NOT_CONFIGURED_REASON + ' At least one competing font is required.')
    competing = []
    for index, entry in enumerate(competitors, 1):
        if not isinstance(entry, dict) or not isinstance(entry.get('name'), str) or not entry['name'].strip():
            raise FontModelNotConfigured(NOT_CONFIGURED_REASON + f' Competitor {index} needs a name.')
        competing.append((entry['name'].strip(),
                          _load_glyphs(directory, entry.get('glyphs'), letters, f'competitor {index}')))

    return FontModel(target_glyphs, competing,
                     name=str(target.get('name') or 'Brother Sofia').strip(),
                     min_score=_threshold(manifest.get('min_target_score'), DEFAULT_MIN_SCORE),
                     margin=_threshold(manifest.get('margin'), DEFAULT_MARGIN))


def _threshold(value, default):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) and 0.0 <= number <= 1.0 else default


def _load_glyphs(directory, glyphs, letters, label):
    """Read and normalize the named glyph renders, rejecting escapes and gaps."""
    if not isinstance(glyphs, dict):
        raise FontModelNotConfigured(NOT_CONFIGURED_REASON + f' The {label} has no glyph map.')
    import cv2
    import numpy as np

    loaded = {}
    for char in letters:
        relative = glyphs.get(char)
        if not isinstance(relative, str) or not relative.strip():
            raise FontModelNotConfigured(NOT_CONFIGURED_REASON + f' The {label} has no glyph for {char!r}.')
        path = Path(relative)
        if path.is_absolute() or '..' in path.parts:
            raise FontModelNotConfigured(NOT_CONFIGURED_REASON + f' The {label} glyph path must stay inside the model.')
        image = cv2.imread(os.fspath(directory / path), cv2.IMREAD_GRAYSCALE)
        if image is None or min(image.shape) < 4:
            raise FontModelNotConfigured(NOT_CONFIGURED_REASON + f' The {label} glyph for {char!r} is missing.')
        mask = _ink_mask(image, cv2, np)
        if mask is None:
            raise FontModelNotConfigured(NOT_CONFIGURED_REASON + f' The {label} glyph for {char!r} has no ink.')
        loaded.setdefault(char, []).append(_normalize(mask, cv2, np))
    return loaded


def _ink_mask(image, cv2, np):
    """Tight, polarity-corrected binary ink mask (ink white on black)."""
    blurred = cv2.GaussianBlur(image, (3, 3), 0)
    _, binary = cv2.threshold(blurred, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)
    border = np.concatenate((binary[0, :], binary[-1, :], binary[:, 0], binary[:, -1]))
    if np.median(border) >= 128:
        binary = cv2.bitwise_not(binary)
    ink = cv2.findNonZero(binary)
    if ink is None:
        return None
    x, y, width, height = cv2.boundingRect(ink)
    if width < 2 or height < 2:
        return None
    return binary[y:y + height, x:x + width]


def _normalize(mask, cv2, np):
    """Scale one glyph onto a fixed canvas, keeping its width proportions."""
    height, width = mask.shape
    scale = (GLYPH_SIZE - 4) / max(height, width)
    new_height = max(1, int(round(height * scale)))
    new_width = max(1, int(round(width * scale)))
    scaled = cv2.resize(mask, (new_width, new_height), interpolation=cv2.INTER_AREA)
    canvas = np.zeros((GLYPH_SIZE, GLYPH_SIZE), np.uint8)
    left = (GLYPH_SIZE - new_width) // 2
    bottom = GLYPH_SIZE - 2
    canvas[bottom - new_height:bottom, left:left + new_width] = scaled
    return canvas


def _dice(first, second):
    a, b = first > 127, second > 127
    total = int(a.sum()) + int(b.sum())
    return 2.0 * int((a & b).sum()) / total if total else 0.0


def segment_glyphs(mask, np):
    """Split a rectified line's ink mask into left-to-right glyph masks.

    Connected column runs are merged across tiny gaps (a broken stroke) and
    split at their thinnest column when the count is short.  Returns ``[]``
    when the line cannot be resolved into individual glyphs.
    """
    height = mask.shape[0]
    columns = (mask > 0).sum(axis=0)
    runs, start = [], None
    for x, value in enumerate(columns):
        if value and start is None:
            start = x
        elif not value and start is not None:
            runs.append([start, x])
            start = None
    if start is not None:
        runs.append([start, len(columns)])
    if not runs:
        return []
    gap = max(1, int(round(height * 0.06)))
    merged = [runs[0]]
    for run in runs[1:]:
        if run[0] - merged[-1][1] <= gap:
            merged[-1][1] = run[1]
        else:
            merged.append(run)
    runs = merged
    expected = len(expected_letters())

    while len(runs) < expected:
        widths = [b - a for a, b in runs]
        median = sorted(widths)[len(widths) // 2]
        for index in sorted(range(len(runs)), key=lambda i: widths[i], reverse=True):
            a, b = runs[index]
            if b - a < max(3, int(round(median * 0.5))):
                continue
            cut = a + int(np.argmin(columns[a + 1:b - 1])) + 1
            if a < cut < b:
                runs[index:index + 1] = [[a, cut], [cut, b]]
                break
        else:
            return []

    while len(runs) > expected:
        gaps = [runs[index + 1][0] - runs[index][1] for index in range(len(runs) - 1)]
        index = int(np.argmin(gaps))
        runs[index:index + 2] = [[runs[index][0], runs[index + 1][1]]]

    glyphs = []
    for a, b in runs:
        column = mask[:, a:b]
        rows = np.where((column > 0).any(axis=1))[0]
        if not len(rows):
            return []
        glyph = column[rows.min():rows.max() + 1]
        if min(glyph.shape) < 2:
            return []
        glyphs.append(glyph)
    return glyphs


class FontModel:
    """Discriminative glyph-shape scorer against font-generated prototypes."""

    def __init__(self, target_glyphs, competitors, *, name='Brother Sofia',
                 min_score=DEFAULT_MIN_SCORE, margin=DEFAULT_MARGIN):
        letters = expected_letters()
        if any(char not in target_glyphs for char in letters):
            raise ValueError('The target prototypes are missing a required glyph.')
        if not competitors or any(char not in glyphs for _label, glyphs in competitors
                                  for char in letters):
            raise ValueError('At least one complete competing font is required.')
        self.name = name
        self.target_glyphs = target_glyphs
        self.competitors = competitors
        self.min_score = min_score
        self.margin = margin

    def classify(self, region):
        """Return the typeface verdict for one rectified text region.

        ``region`` is a two-dimensional grayscale uint8 array of the upright
        line.  The result is a dict with ``verdict`` (``'brother_sofia'``,
        ``'other_font'`` or ``'unknown'``), ``reason`` and the scores that
        produced it.
        """
        import cv2
        import numpy as np

        if not isinstance(region, np.ndarray) or region.ndim != 2 or region.dtype != np.uint8:
            raise ValueError('The text region must be a two-dimensional grayscale uint8 array.')
        height, width = region.shape
        if not 8 <= height <= MAX_REGION_SIDE or not 8 <= width <= MAX_REGION_SIDE:
            raise ValueError(f'The text region must be between 8 and {MAX_REGION_SIDE} pixels per side.')
        # Use the complete Vision line, not localized words that could omit
        # punctuation, extra text, or a different spelling in the scored crop.
        from office_art_sticker import MIN_WORD_CONFIDENCE, vision_lines

        try:
            lines = vision_lines(region)
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError, cv2.error):
            return self._unknown('Exact lettering could not be checked by local Apple Vision OCR.')
        if len(lines) != 1 or lines[0][0] != EXPECTED_TEXT or not (
                MIN_WORD_CONFIDENCE / 100 <= lines[0][1] <= 1.0):
            return self._unknown('Local Apple Vision did not confidently read exactly "Anna Angelis".')

        mask = _ink_mask(region, cv2, np)
        if mask is None:
            return self._unknown(AMBIGUOUS_REASON)
        glyphs = segment_glyphs(mask, np)
        if len(glyphs) != len(expected_letters()):
            return self._unknown(UNSEGMENTED_REASON, glyph_count=len(glyphs))

        normalized = [_normalize(glyph, cv2, np) for glyph in glyphs]
        target_score = self._score(normalized, self.target_glyphs)
        competing = sorted(((self._score(normalized, glyphs), label)
                            for label, glyphs in self.competitors), reverse=True)
        best_score, best_label = competing[0]
        detail = {
            'glyph_count': len(normalized),
            'target_score': round(target_score, 3),
            'best_other': best_label,
            'best_other_score': round(best_score, 3),
            'margin': round(target_score - best_score, 3),
        }
        if target_score >= self.min_score and target_score - best_score >= self.margin:
            return {**detail, 'verdict': 'brother_sofia', 'reason': BROTHER_REASON}
        if best_score >= self.min_score and best_score - target_score >= self.margin:
            return {**detail, 'verdict': 'other_font',
                    'reason': f'{OTHER_REASON} Closest competing font: {best_label}.'}
        return {**detail, 'verdict': 'unknown', 'reason': AMBIGUOUS_REASON}

    def _score(self, glyphs, prototypes):
        scores = [max(_dice(glyph, prototype) for prototype in prototypes[char])
                  for glyph, char in zip(glyphs, expected_letters())]
        return sum(scores) / len(scores) if scores else 0.0

    @staticmethod
    def _unknown(reason, **detail):
        return {**detail, 'verdict': 'unknown', 'reason': reason}
