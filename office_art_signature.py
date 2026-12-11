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
   dropped.  Ink of the *opposite* polarity — strokes *lighter* than their
   background, e.g. a light scan of a dark page — is extracted through the
   mirror-image pipeline (an opening replaces the closing) and the plausible
   polarity is kept: on a page of the opposite kind the background estimate
   degenerates and the wrong polarity's mask washes over most of the image,
   so the smaller cleaned mask wins.  The chosen polarity is reported in
   every diagnostic.  No grayscale patch or background correlation is ever
   used as evidence — comparisons happen exclusively on cleaned binary
   stroke masks.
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

Diagnostics (read-only, never filing)
-------------------------------------
* ``SignatureMatcher.localize(image)`` reports *where* the ink sits and *why*
  a page could or could not be localised: ink polarity, the fraction of the
  image covered in ink, the cluster count against ``MAX_CLUSTERS``, and one
  region record per ink cluster (bounds, ink pixels, box size, ink density,
  share of all ink, merged component count).
* ``SignatureMatcher.compare_known_crop(crop)`` is **diagnostic only**: it
  canonicalises the cleaned ink of a whole, already-known crop and scores it
  against every reference *without any localisation*, so a human can tell a
  localisation failure (the crop matches once the right region is handed
  over) from a genuine shape mismatch.  It never reports
  ``status='passed'`` — only ``'matched'``, ``'unmatched'`` or
  ``'unusable'`` — and always carries ``diagnostic_only=True`` and
  ``filing_allowed=False``.  Filing, acceptance or assignment decisions must
  only ever come from ``check``.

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
MIN_INK_CONTRAST = 14    # ink must differ from the local background by this
MIN_CLUSTER_INK = 40      # pixels of ink before a cluster can be a candidate
MIN_REFERENCE_INK = 60    # pixels of ink required in a reference mark
REFERENCE_ASPECT_RANGE = (1.15, 30.0)  # distinctive but not a bare line
MAX_REFERENCE_DENSITY = 0.92  # solid blobs are not stroke-like marks
MAX_CLUSTERS = 6         # more separated clusters than this is ambiguous
MAX_INK_FRACTION = 0.5   # more ink than this cannot be localised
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


def _difference_map(gray, dark):
    """Median-smoothed local-contrast map for one ink polarity.

    Dark ink is measured against a large morphological *closing* of the page
    (the background just above the strokes); light ink against the mirrored
    *opening* (the background just below them).  The median blur keeps
    isolated scan speckles out of the map without thinning strokes.
    """
    side = min(_odd(max(gray.shape) // 5), 151)
    element = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (side, side))
    if dark:
        background = cv2.morphologyEx(gray, cv2.MORPH_CLOSE, element)
        difference = cv2.subtract(background, gray)
    else:
        background = cv2.morphologyEx(gray, cv2.MORPH_OPEN, element)
        difference = cv2.subtract(gray, background)
    return cv2.medianBlur(difference, 3)


def _polarity_mask(gray, difference):
    """Cleaned binary stroke mask for one polarity, or ``None``.

    Otsu picks the split on the local-contrast map and tiny speckles are
    dropped; identical steps run for both polarities so no threshold depends
    on which polarity wins.
    """
    if int(difference.max()) < MIN_INK_CONTRAST:
        return None
    threshold, _ = cv2.threshold(difference, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    if threshold < 1:
        # A two-valued (degenerate) histogram: split the two ink modes halfway.
        threshold = float(difference.max()) / 2.0
    raw = (difference > threshold).astype(np.uint8)
    height, width = gray.shape
    min_area = max(3, height * width // 20000)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(raw, connectivity=8)
    keep = (stats[:, cv2.CC_STAT_AREA] >= min_area).astype(np.uint8)
    keep[0] = 0
    mask = keep[labels]
    if not mask.any():
        return None
    return mask


def _ink_mask(gray):
    """``(binary stroke mask, ink polarity)`` or ``(None, None)``.

    Ink of both polarities is extracted with the identical pipeline and the
    plausible one is kept: on a page of the opposite kind the background
    estimate degenerates, so the wrong polarity's mask washes over most of
    the image and the smaller cleaned mask wins.  The returned ``polarity``
    is ``'dark'`` for strokes below their local background and ``'light'``
    for strokes above it, so diagnostics can say which kind of ink was seen.
    """
    dark_mask = _polarity_mask(gray, _difference_map(gray, True))
    light_mask = _polarity_mask(gray, _difference_map(gray, False))
    if dark_mask is None and light_mask is None:
        return None, None
    if light_mask is None:
        return dark_mask, 'dark'
    if dark_mask is None:
        return light_mask, 'light'
    if float(dark_mask.mean()) <= float(light_mask.mean()):
        return dark_mask, 'dark'
    return light_mask, 'light'


def _cluster(mask, shape):
    """Group ink components into localisation boxes.

    Two components join the same cluster when the gap between them is smaller
    than a fixed fraction of the smaller component's larger box side (capped
    by a share of the image diagonal), so the same physical stroke grouping
    survives differences in canvas size and resolution.  Returns
    ``(left, top, right, bottom, ink, components)`` tuples — bounds, merged
    ink pixels and how many components merged — ink ordered, largest first,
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
                         min(width - 1, right), min(height - 1, bottom), ink,
                         len(members)))
    clusters.sort(key=lambda entry: entry[4], reverse=True)
    return clusters


def _region_details(clusters, total_ink):
    """Human-facing localisation details for each ink cluster, largest first."""
    regions = []
    for left, top, right, bottom, ink, components in clusters:
        width, height = right - left + 1, bottom - top + 1
        regions.append({
            'box': (left, top, right, bottom),
            'ink': int(ink),
            'width': int(width),
            'height': int(height),
            'ink_density': round(ink / float(width * height), 4),
            'ink_share': round(ink / float(total_ink), 4) if total_ink else 0.0,
            'components': int(components),
        })
    return regions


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
    ``uint8`` NumPy arrays (either ink polarity); unusable references raise
    ``ValueError``.  ``check(candidate)`` takes one grayscale ``uint8`` array
    and returns ``(diagnostic, boxes)`` where ``diagnostic['status']`` is
    ``'passed'`` or ``'uncertain'`` with a human-readable ``reason`` — plus
    the localisation facts ``ink_polarity``, ``ink_fraction`` and
    ``cluster_count`` — and ``boxes`` is a list of axis-aligned
    ``(left, top, right, bottom)`` pixel bounds of localised ink clusters in
    the candidate, largest first.

    Two read-only helpers never produce a filing verdict:

    * ``localize(candidate)`` returns the localisation diagnosis itself:
      a report with the ink polarity, ink fraction, cluster count against
      ``cluster_limit`` and whether ``check`` would compare the clusters at
      all, plus one detail record per ink cluster (``box``, ``ink``,
      ``width``/``height``, ``ink_density``, ``ink_share``, ``components``).
    * ``compare_known_crop(crop)`` is **diagnostic only**: it compares the
      cleaned ink of a whole, known crop against every reference without any
      localisation.  It never reports ``status='passed'`` and always carries
      ``diagnostic_only=True`` and ``filing_allowed=False``; use it to tell a
      localisation failure from a genuine shape mismatch, never to file.
    """

    def __init__(self, reference_images):
        if not isinstance(reference_images, (list, tuple)) or not reference_images:
            raise ValueError('SignatureMatcher needs a nonempty list of reference images.')
        references = []
        for index, image in enumerate(reference_images):
            gray = _gray_array(f'reference mark {index + 1}', image)
            mask, _polarity = _ink_mask(gray)
            if mask is None:
                raise ValueError(f'Reference mark {index + 1} contains no detectable ink.')
            clusters = _cluster(mask, gray.shape)
            if not clusters:
                raise ValueError(f'Reference mark {index + 1} holds too little ink to describe.')
            left, top, right, bottom, ink, _ = clusters[0]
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

    @staticmethod
    def _failed(reason, polarity=None, fraction=None, cluster_count=0):
        """An ``uncertain`` diagnostic carrying the localisation facts."""
        return {'status': 'uncertain', 'reason': reason,
                'ink_polarity': polarity,
                'ink_fraction': None if fraction is None else round(fraction, 4),
                'cluster_count': cluster_count}

    def _localize(self, candidate):
        """``(gray, mask, polarity, fraction, clusters or error diagnostic)``.

        Shared localisation front end for ``check`` and ``localize``.  The
        last element is either the ink-cluster list or an ``uncertain``
        diagnostic explaining exactly which localisation stage failed and
        with what numbers.
        """
        gray = _gray_array('candidate image', candidate)
        mask, polarity = _ink_mask(gray)
        if mask is None:
            error = self._failed(
                'No ink darker or lighter than the local background was found.')
            return gray, None, polarity, None, error
        fraction = float(mask.mean())
        if fraction > MAX_INK_FRACTION:
            error = self._failed(
                f'{polarity} ink covers {fraction:.0%} of the image; at most '
                f'{MAX_INK_FRACTION:.0%} can be localised as a mark.',
                polarity, fraction)
            return gray, None, polarity, fraction, error
        try:
            clusters = _cluster(mask, gray.shape)
        except ValueError as error:
            return gray, None, polarity, fraction, self._failed(
                'Ink is fragmented into too many separate components to localise '
                'reliably.', polarity, fraction, cluster_count=None)
        if not clusters:
            return gray, None, polarity, fraction, self._failed(
                'The ink present is too sparse to localise a mark.', polarity, fraction)
        return gray, mask, polarity, fraction, clusters

    def check(self, candidate):
        """Localise ink in ``candidate`` and compare it with the references."""
        try:
            _gray, mask, polarity, fraction, outcome = self._localize(candidate)
        except (ImportError, ValueError) as error:
            return self._failed(f'The candidate image is unusable: {error}'), []
        if not isinstance(outcome, list):
            return outcome, []
        clusters = outcome
        details = {'ink_polarity': polarity, 'ink_fraction': round(fraction, 4)}
        boxes = [(left, top, right, bottom)
                 for left, top, right, bottom, _, _ in clusters]
        details['cluster_count'] = len(clusters)
        if len(clusters) > MAX_CLUSTERS:
            return ({'status': 'uncertain',
                     'reason': (f'Ink is fragmented into {len(clusters)} separate regions '
                                f'to compare (at most {MAX_CLUSTERS} allowed).'),
                     **details}), boxes
        best = None
        winner = None
        for left, top, right, bottom, _, _ in clusters:
            box = (left, top, right, bottom)
            canonical = _canonical(mask[top:bottom + 1, left:right + 1])
            if canonical is None:
                continue
            for index, reference in enumerate(self._references):
                metrics = _compare(reference, canonical)
                if best is None or metrics['deviation'] < best['deviation']:
                    best = metrics
                    details['closest_box'] = box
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
                **details,
            }
            return diagnostic, boxes
        if best is None:
            return ({'status': 'uncertain',
                     'reason': 'No localised ink region could be described as a shape.',
                     **details}), boxes
        return ({'status': 'uncertain',
                 'reason': (f'No localised ink region matches the reference stroke shapes '
                            f'(closest stroke deviation {best["deviation"]:.2f} px, '
                            f'at most {PASS_CHAMFER:.1f} px allowed).'),
                 'deviation': round(best['deviation'], 3),
                 **details}), boxes

    def localize(self, candidate):
        """Diagnostic localisation report for a candidate page. Never files.

        Returns ``(report, regions)``.  ``report['status']`` is
        ``'localized'`` when at least one ink cluster was found and
        ``'uncertain'`` when the page could not be localised, always with a
        human-readable ``reason`` and the facts behind it: ``ink_polarity``
        (``'dark'`` or ``'light'``), ``ink_fraction``, ``cluster_count``,
        ``cluster_limit`` (``MAX_CLUSTERS``) and ``comparable`` (whether
        ``check`` would compare the clusters at all).  ``regions`` lists
        every ink cluster, largest first, as dicts with the axis-aligned
        ``box`` bounds plus ``ink`` pixels, box ``width``/``height``,
        ``ink_density`` inside the box, the cluster's ``ink_share`` of all
        ink, and how many ink ``components`` merged into it.  Read-only: it
        never yields a match verdict and never files anything.
        """
        try:
            _gray, _mask, polarity, fraction, outcome = self._localize(candidate)
        except (ImportError, ValueError) as error:
            return self._failed(f'The candidate image is unusable: {error}'), []
        if not isinstance(outcome, list):
            return outcome, []
        clusters = outcome
        total_ink = sum(entry[4] for entry in clusters)
        regions = _region_details(clusters, total_ink)
        count = len(clusters)
        comparable = count <= MAX_CLUSTERS
        reason = (f'{count} ink cluster(s) localised; the largest holds '
                  f'{regions[0]["ink_share"]:.0%} of all ink.')
        if not comparable:
            reason += (f' More than the {MAX_CLUSTERS} clusters check() would compare '
                       f'reliably, so the page stays uncertain.')
        report = {
            'status': 'localized',
            'reason': reason,
            'ink_polarity': polarity,
            'ink_fraction': round(fraction, 4),
            'cluster_count': count,
            'cluster_limit': MAX_CLUSTERS,
            'comparable': comparable,
        }
        return report, regions

    @staticmethod
    def _crop_report(status, reason, polarity=None, fraction=None,
                     references=None, matched_reference=None):
        """A diagnostic-only crop report that can never be read as a pass."""
        return {'status': status, 'reason': reason, 'diagnostic_only': True,
                'filing_allowed': False, 'ink_polarity': polarity,
                'ink_fraction': None if fraction is None else round(fraction, 4),
                'references': references, 'matched_reference': matched_reference}

    def compare_known_crop(self, crop):
        """DIAGNOSTIC ONLY: score a crop already known to hold the mark.

        Localisation is bypassed completely: the cleaned ink of the *whole*
        crop is canonicalised and scored against every reference with exactly
        the thresholds and the stroke matcher ``check`` applies to a
        localised cluster.  The point is to let a human separate a
        *localisation* failure (the crop matches once the right region is
        handed over) from a genuine *shape* mismatch.  This must never be
        used for filing, acceptance or assignment decisions: the report
        never says ``status='passed'`` — only ``'matched'``, ``'unmatched'``
        or ``'unusable'`` — and always carries ``diagnostic_only=True`` and
        ``filing_allowed=False``.  The crop should contain essentially just
        the mark; any other ink on it is compared too, because nothing is
        localised away.
        """
        try:
            gray = _gray_array('known crop', crop)
        except (ImportError, ValueError) as error:
            return self._crop_report('unusable', f'The crop is unusable: {error}')
        mask, polarity = _ink_mask(gray)
        if mask is None:
            return self._crop_report(
                'unusable', 'The crop holds no ink darker or lighter than its background.',
                polarity, 0.0)
        fraction = float(mask.mean())
        if fraction > MAX_INK_FRACTION:
            return self._crop_report(
                'unusable',
                f'Ink covers {fraction:.0%} of the crop; the mark is not isolated.',
                polarity, fraction)
        canonical = _canonical(mask)
        if canonical is None:
            return self._crop_report(
                'unusable', 'The crop ink could not be described as a shape.',
                polarity, fraction)
        references = []
        best = None
        for index, reference in enumerate(self._references):
            metrics = _compare(reference, canonical)
            entry = {'reference': index + 1,
                     'matched': bool(metrics['matched']),
                     'deviation': round(metrics['deviation'], 3),
                     'overlap': round(metrics['overlap'], 3),
                     'aspect_delta': round(metrics['aspect_delta'], 3),
                     'density_ratio': round(metrics['density_ratio'], 3),
                     'hu_distance': round(metrics['hu_distance'], 3)}
            references.append(entry)
            if best is None or entry['deviation'] < best['deviation']:
                best = entry
        winning = [entry for entry in references if entry['matched']]
        if winning:
            winner = min(winning, key=lambda entry: entry['deviation'])
            return self._crop_report(
                'matched',
                (f'The crop strokes match reference mark {winner["reference"]} '
                 f'(mean stroke deviation {winner["deviation"]:.2f} px).'),
                polarity, fraction, references, winner['reference'])
        return self._crop_report(
            'unmatched',
            (f'No reference stroke shape matches the crop '
             f'(closest mean stroke deviation {best["deviation"]:.2f} px, '
             f'at most {PASS_CHAMFER:.1f} px allowed).'),
            polarity, fraction, references)