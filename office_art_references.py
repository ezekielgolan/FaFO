"""Compare two distinct artwork marks against trusted local image crops."""
from pathlib import Path

MARKS = ('signature', 'sticker')
RASTER = {'.jpg', '.jpeg', '.png', '.webp', '.bmp', '.tif', '.tiff'}
IMAGE_FORMATS = RASTER | {'.gif', '.svg', '.heic', '.heif', '.avif'}


def reference_paths(value, catalog_dir):
    if not isinstance(value, dict) or set(value) != set(MARKS):
        raise ValueError('office_art_references needs signature and sticker lists.')
    result = {}
    for mark in MARKS:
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


class ReferenceMatcher:
    def __init__(self, paths):
        import cv2
        import numpy as np
        from PIL import Image, ImageOps

        self.cv, self.np, self.image, self.ops = cv2, np, Image, ImageOps
        self.detector = cv2.SIFT_create(nfeatures=4000)
        self.matcher = cv2.BFMatcher()
        try:
            self.references = {mark: [self.features(path) for path in paths[mark]] for mark in MARKS}
        except (Image.DecompressionBombError, cv2.error) as error:
            raise ValueError('A reference crop could not be decoded.') from error
        if any(ref[2] is None or len(ref[2]) < 12 for group in self.references.values() for ref in group):
            raise ValueError('A reference crop lacks enough clear visual detail.')

    def features(self, path):
        if not path.is_file() or path.stat().st_size > 32 * 1024 * 1024:
            raise ValueError('Missing reference or image exceeds 32 MB.')
        with self.image.open(path) as source:
            if source.width * source.height > 30_000_000 or getattr(source, 'n_frames', 1) != 1:
                raise ValueError('Image exceeds local sampling limits or has multiple frames.')
            image = self.ops.exif_transpose(source).convert('L')
            image.thumbnail((2000, 2000))
            gray = self.np.asarray(image)
        points, descriptors = self.detector.detectAndCompute(gray, None)
        return gray, points, descriptors

    def locate(self, reference, candidate):
        cv, np = self.cv, self.np
        ref, ref_points, ref_descriptors = reference
        image, points, descriptors = candidate
        if descriptors is None or len(descriptors) < 2:
            return None
        matches = self.matcher.knnMatch(ref_descriptors, descriptors, k=2)
        good = [a for a, b in matches if a.distance < 0.7 * b.distance]
        if len(good) < 12:
            return None
        src = np.float32([ref_points[m.queryIdx].pt for m in good])
        dst = np.float32([points[m.trainIdx].pt for m in good])
        transform, mask = cv.estimateAffinePartial2D(src, dst, ransacReprojThreshold=3)
        if transform is None or mask.sum() < max(12, 0.65 * len(good)):
            return None
        height, width = ref.shape
        coverage = np.ptp(src[mask.ravel().astype(bool)], axis=0)
        if (coverage < (0.4 * width, 0.3 * height)).any():
            return None
        corners = cv.transform(np.float32([[[0, 0], [width, 0], [width, height], [0, height]]]), transform)[0]
        left, top = corners.min(axis=0)
        right, bottom = corners.max(axis=0)
        if left < 0 or top < 0 or right >= image.shape[1] or bottom >= image.shape[0]:
            return None
        aligned = cv.warpAffine(image, transform, (width, height), flags=cv.WARP_INVERSE_MAP | cv.INTER_LINEAR)
        score = cv.matchTemplate(aligned, ref, cv.TM_CCOEFF_NORMED)[0, 0]
        return (left, top, right, bottom) if score >= 0.75 else None

    def compare(self, path):
        candidate = self.features(path)
        signatures, stickers = ([box for ref in self.references[mark] if (box := self.locate(ref, candidate))]
                                for mark in MARKS)
        return any(a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1]
                   for a in signatures for b in stickers)


def classify_images(root, rows, project, paths):
    if any(path.is_relative_to(root.resolve()) for group in paths.values() for path in group):
        raise ValueError('Keep reference crops outside the folder being assessed.')
    try:
        matcher = ReferenceMatcher(paths)
    except ImportError:
        matcher, status, reason = None, 'reader_missing', 'Install OpenCV and Pillow for local reference checks.'
    except (OSError, ValueError):
        matcher, status, reason = None, 'unreadable', 'A reference crop is missing, unreadable, or too unclear to compare.'
    for row in rows:
        row['content_source'] = 'image'
        if matcher is None:
            row.update(content_status=status, reason=reason)
        elif Path(row['file']).suffix.lower() not in RASTER:
            row.update(content_status='unsupported', reason='This image format is not supported by the local reference check.')
        else:
            try:
                matched = matcher.compare(root / row['file'])
            except (OSError, ValueError, matcher.image.DecompressionBombError, matcher.cv.error):
                row.update(content_status='unreadable', reason='FaFO could not compare this image locally.')
                continue
            row.update(content_status='sampled', project=project if matched else '',
                       reason='Local comparison matched separate signature and acceptance sticker references.' if matched
                       else 'Two separate reference marks could not be matched in this image.')
