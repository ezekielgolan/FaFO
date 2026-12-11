"""Offline ink-shape signature matching for FaFO office-art checks.

``SignatureMatcher`` compares the *foreground stroke shape* of a candidate
grayscale image against one or more reference marks.  Everything is computed
locally with OpenCV and NumPy: there is no network access, no machine-learning
model, no authentic handwriting, and no per-sample calibration.  Every
threshold in this module is a fixed, documented constant; they were validated
only against synthetic strokes (see ``test_office_art_signature.py``).

How it works
------------
1. **Ink extraction.**  The local paper/background level is estimated with a
   large morphological closing, so lighting gradients and uneven backgrounds
   are divided out before binarisation.  Only pixels *darker than their local
   background* count as ink; Otsu picks the split and tiny speckles are
   dropped.  No grayscale patch or background correlation is ever used as
   evidence — comparisons happen exclusively on cleaned binary stroke masks.
2. **Conservative localisation.**  Remaining ink components are grouped into
   clusters when the gap between them is smaller than a fixed fraction of the
   smaller component's reach (capped by a share of the image diagonal), so the
   same physical grouping survives different canvas sizes.  Images that are
   mostly dark, hold no usable ink, or shatter into many separate clusters are
   reported as ``uncertain`` instead of being guessed at.
3. **Shape comparison.**  Each cluster is canonicalised: centroid-centred,
   rotated onto its principal axis (scale and angle drop out), rescaled onto a
   fixed canvas, and described by Hu moments, axis ratio and stroke density.
   A cluster matches a reference only when *all* of the following hold:
   the mean stroke deviation between the canonical masks (a symmetric chamfer
   distance, taken over the best of the two 180-degree orientations) is at
   most ``PASS_CHAMFER`` canvas pixels, the stroke axis ratios agree within
   ``ASPECT_TOLERANCE``, the stroke density ratio stays inside
   ``DENSITY_RANGE``, and the log-Hu moment distance stays under
   ``HU_TOLERANCE``.  The chamfer score is thickness-insensitive, so the same
   mark drawn with a somewhat thicker or thinner pen still matches, while a
   different scribble does not.

Limitations
-----------
* Rotation invariance covers in-plane rotation only.  A mirrored (reflected)
  mark is deliberately *not* accepted; perspective or strong 3-D tilt is not
  modelled.
* Moderate pen-thickness differences are absorbed by the symmetric chamfer
  score, but a much thicker or thinner pen than the reference (outside
  ``DENSITY_RANGE``) is judged ``uncertain``; heavily degraded small-scale
  scans whose strokes break up during binarisation also fall back to
  ``uncertain`` rather than being guessed at.
* The local-background closing assumes strokes are thinner than roughly a
  fifth of the image side; a mark that is mostly solid ink is rejected as a
  reference and is unlikely to localise cleanly as a candidate.
* Very low-contrast or very faint ink (below ``MIN_INK_CONTRAST``) is reported
  as unusable rather than guessed at, and extremely thin, straight-line marks
  are treated as insufficiently distinctive.
* The matcher is intentionally conservative: it would rather return
  ``uncertain`` than stretch ambiguous ink into a pass.
"""

import math

import numpy as np

try:
    import cv2
except ImportError:  # pragma: no cover - OpenCV is optional in this repo.
    cv2 = None

# --- fixed comparison constants (documented in the module docstring) --------
CANVAS = 120            # side, in pixels, of the canonical comparison canvas
MARGIN = 2 * 4          # blank border so shift search never wraps ink around
ALIGN_SLACK = 4         # pixels of alignment slack when overlapping shapes
DILATE_RADIUS = 2       # stroke thickening that absorbs resampling jitter
PASS_CHAMFER = 1.5      # mean stroke deviation, in canvas pixels, for a pass
ASPECT_TOLERANCE = math.log(1.6)   # stroke-axis ratio may differ by <= 1.6x
DENSITY_RANGE = (0.35, 3.0)        # stroke-density ratio sanity bounds
HU_TOLERANCE = 1.5       # mean log10 Hu-moment distance (moments 1..4)
MIN_INK_CONTRAST = 14    # ink must be this much darker than local background
MIN_CLUSTER_INK = 40      # pixels of ink before a cluster can be a candidate
MIN_REFERENCE_INK = 60    # pixels of ink required in a reference mark
REFERENCE_ASPECT_RANGE = (1.15, 30.0)  # distinctive but not a bare line
MAX_REFERENCE_DENSITY = 0.92  # solid blobs are not stroke-like marks
MAX_CLUSTERS = 6         # more separated clusters than this is ambiguous
MAX_INK_FRACTION = 0.5   # more dark area than this cannot be localised
MERGE_FRACTION = 0.75     # components merge when gaps are smaller than this
                         # fraction of the smaller component's larger side
MERGE_CAP = 0.12          # merge slack never exceeds this fraction of the
                         # image diagonal, so distant marks stay separate


def _odd(value):
    value = max(3, int(value))
    return value if value % 2 else value + 1


def _gray_array(name, image):
    if cv2 is None:
        raise ImportError('Signature matching requires OpenCV and NumPy.')
    if not isinstance(image, np.ndarray):
        raise ValueError(f'The {name} must be a NumPy array.')
    if image.ndim != 2 or image.dtype != np.uint8:
        raise ValueError(f'The {name} must be a 2-D uint8 (grayscale) array.')
    if min(image.shape) < 16:
        raise ValueError(f'The {name} is too small to compare.')
    return image


def _ink_mask(gray):
    """Binary foreground-stroke mask, or ``None`` when no usable ink exists.

    The background is estimated per-pixel with a large closing so lighting
    gradients cancel out; only pixels darker than that local background by a
    meaningful margin can become ink.
    """
    height, width = gray.shape
    side = min(_odd(max(height, width) // 5), 151)
    element = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (side, side))
    background = cv2.morphologyEx(gray, cv2.MORPH_CLOSE, element)
    difference = cv2.subtract(background, gray)
    # Median filtering first keeps isolated sensor/scan speckles out of the
    # mask without thinning genuine strokes.
    difference = cv2.medianBlur(difference, 3)
    if int(difference.max()) < MIN_INK_CONTRAST:
        return None
    threshold, _ = cv2.threshold(difference, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    if threshold < 1:
        # A two-valued (degenerate) histogram: split the two ink modes halfway.
        threshold = float(difference.max()) / 2.0
    raw = (difference > threshold).astype(np.uint8)
    area = height * width
    min_area = max(3, area // 20000)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(raw, connectivity=8)
    keep = (stats[:, cv2.CC_STAT_AREA] >= min_area).astype(np.uint8)
    keep[0] = 0
    mask = keep[labels]
    if not mask.any():
        return None
    return mask


def _cluster(mask, shape):
    """Group ink components into localisation boxes.

    Two components join the same cluster when the gap between them is smaller
    than a fixed fraction of the smaller component's larger box side (capped
    by a share of the image diagonal), so the same physical stroke grouping
    survives differences in canvas size and resolution.  Returns
    ``(left, top, right, bottom, ink)`` tuples, ink ordered, largest first,
    clipped to the image.
    """
    height, width = shape
    cap = MERGE_CAP * math.hypot(height, width)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    components = [index for index in range(1, count)
                  if stats[index, cv2.CC_STAT_AREA] >= MIN_CLUSTER_INK]
    if len(components) > 256:
        raise ValueError('Ink is too fragmented to localize reliably.')
    boxes = [(int(stats[i, cv2.CC_STAT_LEFT]), int(stats[i, cv2.CC_STAT_TOP]),
              int(stats[i, cv2.CC_STAT_LEFT]) + int(stats[i, cv2.CC_STAT_WIDTH]) - 1,
              int(stats[i, cv2.CC_STAT_TOP]) + int(stats[i, cv2.CC_STAT_HEIGHT]) - 1)
             for i in components]

    parent = list(range(len(components)))

    def find(node):
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    for a in range(len(components)):
        left_a, top_a, right_a, bottom_a = boxes[a]
        for b in range(a + 1, len(components)):
            left_b, top_b, right_b, bottom_b = boxes[b]
            gap_x = max(left_a - right_b, left_b - right_a, 0)
            gap_y = max(top_a - bottom_b, top_b - bottom_a, 0)
            reach_a = max(right_a - left_a, bottom_a - top_a)
            reach_b = max(right_b - left_b, bottom_b - top_b)
            slack = min(MERGE_FRACTION * min(reach_a, reach_b) + 2, cap)
            if gap_x <= slack and gap_y <= slack:
                root_a, root_b = find(a), find(b)
                if root_a != root_b:
                    parent[root_b] = root_a

    groups = {}
    for index in range(len(components)):
        groups.setdefault(find(index), []).append(index)
    clusters = []
    for members in groups.values():
        left = min(boxes[m][0] for m in members)
        top = min(boxes[m][1] for m in members)
        right = max(boxes[m][2] for m in members)
        bottom = max(boxes[m][3] for m in members)
        ink = int(sum(stats[components[m], cv2.CC_STAT_AREA] for m in members))
        clusters.append((max(0, left), max(0, top),
                         min(width - 1, right), min(height - 1, bottom), ink))
    clusters.sort(key=lambda entry: entry[4], reverse=True)
    return clusters


def _canonical(mask):
    """Rotation- and scale-normalised description of a binary stroke mask.

    Returns ``None`` for degenerate masks.  Both reference marks and candidate
    clusters run through this identical function, so any systematic bias in
    the orientation convention cancels out at comparison time.
    """
    moments = cv2.moments(mask, binaryImage=True)
    area = moments['m00']
    if area < 1:
        return None
    cx, cy = moments['m10'] / area, moments['m01'] / area
    mu20, mu11, mu02 = moments['mu20'] / area, moments['mu11'] / area, moments['mu02'] / area
    mean = (mu20 + mu02) / 2.0
    root = math.hypot((mu20 - mu02) / 2.0, mu11)
    major, minor = mean + root, max(mean - root, 1e-9)
    aspect = math.sqrt(major / minor)
    theta = 0.5 * math.atan2(2 * mu11, mu20 - mu02)
    height, width = mask.shape
    # Rotate into a frame sized for the crop diagonal so tilted or elongated
    # shapes are never clipped by the warp's own output bounds.
    span = int(math.ceil(math.hypot(height, width))) + 2
    rotation = cv2.getRotationMatrix2D((cx, cy), math.degrees(theta), 1.0)
    rotation[0, 2] += span / 2.0 - cx
    rotation[1, 2] += span / 2.0 - cy
    rotated = cv2.warpAffine(mask.astype(np.uint8), rotation, (span, span),
                             flags=cv2.INTER_LINEAR, borderValue=0)
    ys, xs = np.nonzero(rotated > 0.5)
    if ys.size < 2:
        return None
    crop = (rotated[ys.min():ys.max() + 1, xs.min():xs.max() + 1] > 0.5).astype(np.uint8)
    crop_height, crop_width = crop.shape
    density = min(1.0, float(crop.sum()) / float(crop_height * crop_width))
    scale = min(CANVAS / crop_width, CANVAS / crop_height)
    sized = cv2.resize(crop * 255,
                      (max(1, round(crop_width * scale)), max(1, round(crop_height * scale))),
                      interpolation=cv2.INTER_AREA)
    sized = (sized > 127).astype(np.uint8)
    canvas = np.zeros((CANVAS + 2 * MARGIN, CANVAS + 2 * MARGIN), np.uint8)
    y0 = (canvas.shape[0] - sized.shape[0]) // 2
    x0 = (canvas.shape[1] - sized.shape[1]) // 2
    canvas[y0:y0 + sized.shape[0], x0:x0 + sized.shape[1]] = sized
    log_hu = np.sign(cv2.HuMoments(moments).ravel()) * np.log10(
        np.abs(cv2.HuMoments(moments).ravel()) + 1e-12)
    return {'mask': canvas, 'aspect': aspect, 'density': density, 'log_hu': log_hu[:4]}


def _thicken(mask):
    """Dilate a canonical mask so resampling jitter on thin strokes is tolerated."""
    if cv2 is None:  # pragma: no cover - OpenCV is optional in this repo.
        raise ImportError('Signature matching requires OpenCV and NumPy.')
    return cv2.dilate(mask, cv2.getStructuringElement(
        cv2.MORPH_ELLIPSE, (2 * DILATE_RADIUS + 1, 2 * DILATE_RADIUS + 1)))


def _overlap(a, b):
    """Best mask IoU over small alignment shifts and the 180-degree ambiguity."""
    best = 0.0
    for flipped in (b, b[::-1, ::-1]):
        for dy in range(-ALIGN_SLACK, ALIGN_SLACK + 1):
            for dx in range(-ALIGN_SLACK, ALIGN_SLACK + 1):
                rolled = np.roll(flipped, (dy, dx), axis=(0, 1))
                inter = np.logical_and(a, rolled).sum()
                if not inter:
                    continue
                union = np.logical_or(a, rolled).sum()
                best = max(best, float(inter) / float(union))
    return best


def _deviation(a, b):
    """Best symmetric mean stroke deviation, in canvas pixels, between masks.

    The score is the mean distance from each mask's strokes to the other's,
    averaged over both directions, so thickness differences and partial marks
    cannot fake a match: the return direction charges for missing ink.  A few
    pixels of shift are searched because a degraded scan can re-centre the
    surviving strokes slightly; the 180-degree orientation ambiguity of the
    moment-based canonicalisation is also tried.
    """
    to_a = cv2.distanceTransform((~a).astype(np.uint8), cv2.DIST_L2, 3)
    to_b = cv2.distanceTransform((~b).astype(np.uint8), cv2.DIST_L2, 3)
    best = math.inf
    for flipped in (b, b[::-1, ::-1]):
        other = to_b if flipped is b else to_b[::-1, ::-1]
        for dy in range(-ALIGN_SLACK, ALIGN_SLACK + 1):
            for dx in range(-ALIGN_SLACK, ALIGN_SLACK + 1):
                forward = np.roll(other, (dy, dx), axis=(0, 1))[a].mean()
                backward = np.roll(to_a, (-dy, -dx), axis=(0, 1))[flipped].mean()
                best = min(best, float((forward + backward) / 2.0))
    return best


def _compare(reference, candidate):
    """All shape metrics between one reference and one candidate cluster."""
    aspect_delta = abs(math.log(candidate['aspect']) - math.log(reference['aspect']))
    low, high = DENSITY_RANGE
    density_ratio = (candidate['density'] / reference['density']
                     if candidate['density'] >= reference['density']
                     else reference['density'] / max(candidate['density'], 1e-9))
    hu_distance = float(np.abs(candidate['log_hu'] - reference['log_hu']).mean())
    reference_mask = reference['mask'].astype(bool)
    candidate_mask = candidate['mask'].astype(bool)
    deviation = _deviation(reference_mask, candidate_mask)
    overlap = _overlap(_thicken(reference['mask']).astype(bool),
                       _thicken(candidate['mask']).astype(bool))
    matched = (deviation <= PASS_CHAMFER
               and aspect_delta <= ASPECT_TOLERANCE
               and low <= density_ratio <= high
               and hu_distance <= HU_TOLERANCE)
    return {'overlap': overlap, 'deviation': deviation, 'aspect_delta': aspect_delta,
            'density_ratio': density_ratio, 'hu_distance': hu_distance, 'matched': matched}


class SignatureMatcher:
    """Offline stroke-shape matcher for one or more reference signature marks.

    ``SignatureMatcher(reference_images)`` takes a nonempty list of grayscale
    ``uint8`` NumPy arrays; unusable references raise ``ValueError``.
    ``check(candidate)`` takes one grayscale ``uint8`` array and returns
    ``(diagnostic, boxes)`` where ``diagnostic['status']`` is ``'passed'`` or
    ``'uncertain'`` with a human-readable ``reason`` and ``boxes`` is a list of
    axis-aligned ``(left, top, right, bottom)`` pixel bounds of localised ink
    clusters in the candidate.
    """

    def __init__(self, reference_images):
        if not isinstance(reference_images, (list, tuple)) or not reference_images:
            raise ValueError('SignatureMatcher needs a nonempty list of reference images.')
        references = []
        for index, image in enumerate(reference_images):
            gray = _gray_array(f'reference mark {index + 1}', image)
            mask = _ink_mask(gray)
            if mask is None:
                raise ValueError(f'Reference mark {index + 1} contains no detectable ink.')
            clusters = _cluster(mask, gray.shape)
            if not clusters:
                raise ValueError(f'Reference mark {index + 1} holds too little ink to describe.')
            left, top, right, bottom, ink = clusters[0]
            if ink < MIN_REFERENCE_INK:
                raise ValueError(f'Reference mark {index + 1} holds too little ink to describe.')
            if len(clusters) > 1 and clusters[1][4] >= 0.5 * ink:
                raise ValueError(f'Reference mark {index + 1} contains more than one mark.')
            canonical = _canonical(mask[top:bottom + 1, left:right + 1])
            if canonical is None:
                raise ValueError(f'Reference mark {index + 1} could not be described as a shape.')
            low, high = REFERENCE_ASPECT_RANGE
            if not low <= canonical['aspect'] <= high:
                raise ValueError(
                    f'Reference mark {index + 1} lacks a distinctive elongated stroke shape.')
            if canonical['density'] > MAX_REFERENCE_DENSITY:
                raise ValueError(f'Reference mark {index + 1} is mostly solid ink, not strokes.')
            references.append(canonical)
        self._references = references

    def check(self, candidate):
        """Localise ink in ``candidate`` and compare it with the references."""
        try:
            gray = _gray_array('candidate image', candidate)
        except (ImportError, ValueError) as error:
            return {'status': 'uncertain', 'reason': f'The candidate image is unusable: {error}'}, []
        mask = _ink_mask(gray)
        if mask is None:
            return {'status': 'uncertain',
                    'reason': 'No ink darker than the local background was found.'}, []
        if float(mask.mean()) > MAX_INK_FRACTION:
            return {'status': 'uncertain',
                    'reason': 'Too much of the image is dark to localise a mark.'}, []
        clusters = _cluster(mask, gray.shape)
        if not clusters:
            return {'status': 'uncertain',
                    'reason': 'The ink present is too sparse to localise a mark.'}, []
        boxes = [(left, top, right, bottom)
                 for left, top, right, bottom, _ in clusters]
        if len(clusters) > MAX_CLUSTERS:
            return {'status': 'uncertain',
                    'reason': 'Ink is fragmented into too many separate regions to compare.'}, boxes
        best = None
        winner = None
        for left, top, right, bottom, _ in clusters:
            canonical = _canonical(mask[top:bottom + 1, left:right + 1])
            if canonical is None:
                continue
            for index, reference in enumerate(self._references):
                metrics = _compare(reference, canonical)
                if best is None or metrics['deviation'] < best['deviation']:
                    best = metrics
                if metrics['matched'] and (winner is None
                                           or metrics['deviation'] < winner[0]['deviation']):
                    winner = (metrics, index, (left, top, right, bottom))
        if winner is not None:
            metrics, index, box = winner
            diagnostic = {
                'status': 'passed',
                'reason': (f'Foreground strokes match reference mark {index + 1} '
                           f'(mean stroke deviation {metrics["deviation"]:.2f} px).'),
                'deviation': round(metrics['deviation'], 3),
                'overlap': round(metrics['overlap'], 3),
                'matched_reference': index + 1,
                'matched_box': box,
            }
            return diagnostic, boxes
        if best is None:
            return {'status': 'uncertain',
                    'reason': 'No localised ink region could be described as a shape.'}, boxes
        return {'status': 'uncertain',
                'reason': (f'No localised ink region matches the reference stroke shapes '
                           f'(closest stroke deviation {best["deviation"]:.2f} px, '
                           f'at most {PASS_CHAMFER:.1f} px allowed).'),
                'deviation': round(best['deviation'], 3)}, boxes