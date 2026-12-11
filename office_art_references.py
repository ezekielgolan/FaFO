"""Compare two distinct artwork marks: trusted signature crops plus a font model."""
from pathlib import Path
from subprocess import SubprocessError

MARKS = ('signature', 'sticker')
RASTER = {'.jpg', '.jpeg', '.png', '.webp', '.bmp', '.tif', '.tiff'}
IMAGE_FORMATS = RASTER | {'.gif', '.svg', '.heic', '.heif', '.avif'}


def reference_paths(value, catalog_dir):
    """Validate the catalog reference lists.

    The handwritten signature still needs trusted crops.  Sticker photographs
    are legacy: they may stay in an existing catalog but never feed an
    acceptance decision, so the list is optional and ignored.
    """
    if not isinstance(value, dict) or 'signature' not in value or not set(value) <= set(MARKS):
        raise ValueError('office_art_references needs a signature list; sticker photo lists are legacy and ignored.')
    result = {}
    for mark in MARKS:
        if mark not in value:
            result[mark] = []
            continue
        entries = value[mark]
        if not isinstance(entries, list) or not 1 <= len(entries) <= 5:
            raise ValueError(f'Provide one to five {mark} reference crops.')
        paths = []
        for entry in entries:
            if not isinstance(entry, str) or not entry.strip():
                raise ValueError('Reference image paths must be nonempty strings.')
            path = Path(entry)
            if '://' in entry or path.is_absolute() or '..' in path.parts or path.suffix.lower() not in RASTER:
                raise ValueError('Use raster image paths relative to the catalog, without parent traversal.')
            resolved = (catalog_dir / path).resolve()
            if not resolved.is_relative_to(catalog_dir):
                raise ValueError('Reference images must be inside the catalog directory.')
            paths.append(resolved)
        result[mark] = paths
    if set(result['signature']) & set(result['sticker']):
        raise ValueError('Signature and sticker reference crops must be separate files.')
    return result


def read_gray(path, *, sampling=True):
    import numpy as np
    from PIL import Image, ImageOps, UnidentifiedImageError

    if path.suffix.lower() not in RASTER or not path.is_file() or path.stat().st_size > 32 * 1024 * 1024:
        raise ValueError('Missing, oversized or unsupported image.')
    try:
        with Image.open(path) as source:
            if (min(source.size) < 16 or source.width * source.height > 30_000_000
                    or getattr(source, 'n_frames', 1) != 1):
                raise ValueError('Image exceeds the local size limit or contains multiple frames.')
            image = ImageOps.exif_transpose(source).convert('L')
            if sampling:
                image.thumbnail((2400, 2400))
            return np.asarray(image)
    except (UnidentifiedImageError, Image.DecompressionBombError) as exc:
        raise ValueError('Image cannot be decoded safely.') from exc


def uncertain(reason):
    return {'status': 'uncertain', 'reason': reason}


def disjoint(a, b):
    return a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1]


class ReferenceMatcher:
    """Run independent local checks even when only one reference set is usable."""
    def __init__(self, paths):
        self.matchers, self.errors = {}, {}
        try:
            import cv2
            errors = (OSError, RuntimeError, SubprocessError, ValueError, cv2.error)
        except ImportError:
            errors = (OSError, RuntimeError, SubprocessError, ValueError)
        if not paths or not paths.get('signature'):
            self.errors['signature'] = 'No verified reference crops configured.'
        else:
            try:
                from office_art_signature import SignatureMatcher as Matcher
                self.matchers['signature'] = Matcher([read_gray(path) for path in paths['signature']])
            except ImportError:
                self.errors['signature'] = 'Local comparison dependencies are missing.'
            except errors as error:
                self.errors['signature'] = ('Cannot prepare verified reference crops: ' + str(error)
                                            if isinstance(error, ValueError) else
                                            'Local reference reader or OCR engine unavailable; check files and installation.')
        # The printed label is verified against a locally configured font model.
        # Legacy sticker photographs in the catalog are deliberately not read.
        try:
            from office_art_sticker import StickerMatcher
            self.matchers['sticker'] = StickerMatcher()
        except ImportError:
            self.errors['sticker'] = 'Local comparison dependencies are missing.'
        except errors as error:
            self.errors['sticker'] = ('Cannot prepare the local typeface check: ' + str(error)
                                      if isinstance(error, ValueError) else
                                      'Local OCR engine unavailable; check files and installation.')

    def compare(self, path, *, inspect_signature=False):
        diagnostics, regions = {}, {}
        status = 'sampled'
        try:
            image = read_gray(path)
        except (ImportError, OSError, ValueError):
            image = None
            status = 'unsupported' if path.suffix.lower() not in RASTER else 'unreadable'
        for mark in MARKS:
            if image is None or mark in self.errors:
                diagnostics[mark] = uncertain(self.errors.get(mark, 'Candidate image could not be read.'))
                regions[mark] = []
            else:
                import cv2
                try:
                    diagnostics[mark], regions[mark] = self.matchers[mark].check(image)
                except (OSError, ValueError, cv2.error):
                    diagnostics[mark], regions[mark] = {**uncertain('Local comparison did not complete.'), 'check_error': True}, []
        if inspect_signature:
            signature = diagnostics['signature']
            signature['candidate_boxes'] = regions['signature']
            signature['image_size'] = list(image.shape[::-1]) if image is not None else None
            ran = image is not None and 'signature' not in self.errors and not signature.get('check_error')
            signature['localization'] = ('candidates_found' if regions['signature'] else
                                         'no_candidates' if ran else 'not_checked')
            signature['stroke_match'] = signature['status'] if 'deviation' in signature else 'not_checked'
        sticker = diagnostics['sticker']
        sticker.setdefault('ocr', 'not_checked')
        sticker.setdefault('lettering', 'not_checked')
        sticker.setdefault('font', 'not_checked')
        passed = False
        both_passed = all(diagnostics[mark]['status'] == 'passed' for mark in MARKS)
        if both_passed:
            # Compare only the winning ink cluster against the *entire* label.
            # A different ink cluster, or a gap between words, cannot prove separation.
            words = regions['sticker']
            x1, y1, x2, y2 = diagnostics['signature']['matched_box']
            label = (min(w[0] for w in words), min(w[1] for w in words),
                     max(w[2] for w in words), max(w[3] for w in words))
            passed = disjoint((x1, y1, x2 + 1, y2 + 1), label)
        diagnostics['separate_regions'] = ({'status': 'passed', 'reason': 'Both marks localized in distinct regions.'}
                                           if passed else uncertain('The passing signature and label regions overlap.'
                                           if both_passed else 'Separation requires two independently passing marks.'))
        if status == 'sampled' and (self.errors or sticker['ocr'] in {'not_checked', 'unavailable'}
                                    or sticker['font'] == 'not_configured'
                                    or diagnostics['signature'].get('check_error')):
            status = 'incomplete'
        return passed, diagnostics, status


def classify_images(root, rows, project, paths):
    if paths and any(path.is_relative_to(root.resolve()) for group in paths.values() for path in group):
        raise ValueError('Keep reference crops outside the folder being assessed.')
    matcher = ReferenceMatcher(paths)
    for row in rows:
        passed, checks, status = matcher.compare(root / row['file'])
        reason = ('Separate matching signature strokes and printed sticker lettering; visual suggestion only.' if passed
                  else 'Unassigned: ' + '; '.join(f'{name}: {check["reason"]}' for name, check in checks.items()
                                                  if check['status'] != 'passed'))
        row.update(project=project if passed else '', content_source='image', content_status=status,
                   office_art_checks=checks, reason=reason)
