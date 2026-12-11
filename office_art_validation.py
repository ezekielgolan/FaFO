"""Independent, read-only local validation. No queue, API client or filing actions."""
from office_art_references import MARKS, ReferenceMatcher, read_gray


def contains_exact_crop(photo, crop):
    """Reject a lossless reference copied from a held-out photo (not a provenance proof)."""
    import numpy as np

    h, w = crop.shape
    height, width = photo.shape
    if h > height or w > width:
        return False
    # An entire distinctive scanline is cheap to locate before comparing the rectangle.
    line = int(np.argmax(np.ptp(crop, axis=1)))
    haystack, needle = photo.tobytes(), crop[line].tobytes()
    offset = line * width
    for _ in range(4096):
        offset = haystack.find(needle, offset)
        if offset < 0:
            return False
        y, x = divmod(offset, width)
        y -= line
        if x + w <= width and y + h <= height and np.array_equal(photo[y:y+h, x:x+w], crop):
            return True
        offset += 1
    raise ValueError('Cannot establish independence for this repetitive crop; use a distinct reference.')


def write_overlay(photo, target, signature):
    """Number automatic candidates on the same sampled pixel grid as the matcher."""
    from PIL import Image, ImageDraw

    image = Image.fromarray(read_gray(photo)).convert('RGB')
    draw = ImageDraw.Draw(image)
    for index, box in enumerate(signature['candidate_boxes'], 1):
        color = ('lime' if tuple(box) == tuple(signature.get('matched_box', ())) else
                 'magenta' if tuple(box) == tuple(signature.get('closest_box', ())) else 'orange')
        draw.rectangle(box, outline=color, width=2)
        draw.text((box[0], box[1]), str(index), fill='white', stroke_width=1, stroke_fill='black')
    with target.open('xb') as out:
        image.save(out, format='PNG')


def validate_offline(catalog, cases, *, signature_crops=None, inspect_dir=None):
    from project_sort import load_descriptions

    projects = load_descriptions(catalog)
    sources = [(name, spec['office_art_references']) for name, spec in projects.items() if 'office_art_references' in spec]
    if len(sources) != 1:
        raise ValueError('Configure one Office Art reference set in the local catalog first.')
    name, paths = sources[0]
    # Do not derive the signature templates from test images. Detect exact reuse
    # even when the reference is a separately saved lossless crop. Edited crops
    # require provenance. Legacy sticker photos never feed an acceptance, so they
    # are not read here.
    for path in paths.get('signature', []):
        ref = read_gray(path, sampling=False)
        for photo in cases.values():
            if contains_exact_crop(read_gray(photo, sampling=False), ref):
                raise ValueError('A reference duplicates content from a held-out photo. Use independent accepted pieces.')
    matcher = ReferenceMatcher(paths)
    expectations = {'positive': (True, True, True), 'signature_only': (True, False, False),
                    'negative': (False, False, False)}
    crops = {label: read_gray(path) for label, path in (signature_crops or {}).items()}
    if inspect_dir is not None:
        inspect_dir = inspect_dir.expanduser()
        inspect_dir.mkdir(mode=0o700, exist_ok=False)
    results = {}
    for label, photo in cases.items():
        assigned, checks, status = matcher.compare(photo, inspect_signature=True)
        outcome = tuple(checks[mark]['status'] == 'passed' for mark in MARKS) + (assigned,)
        sig, sticker = checks['signature'], checks['sticker']
        row = results[label] = {
            'passed': status == 'sampled' and outcome == expectations[label]
                      and (sticker['ocr'] == 'passed') == (label == 'positive'),
            'suggested_project': name if assigned else None, 'checks': checks,
            'stages': {'ocr': sticker['ocr'], 'lettering': sticker['lettering'],
                       'font': sticker.get('font', 'not_checked'),
                       'signature_localization': sig.get('localization', 'not_checked'),
                       'stroke_match': sig.get('stroke_match', 'not_checked'),
                       'region_separation': checks['separate_regions']['status']},
        }
        if label in crops:
            # Isolated from automatic results, region separation, and the case exit status.
            row['supplied_crop_only'] = (matcher.matchers['signature'].compare_known_crop(crops[label])
                                         if 'signature' in matcher.matchers else
                                         {'status': 'not_checked', 'reason': matcher.errors['signature']})
        if inspect_dir is not None and sig['image_size'] is not None:
            write_overlay(photo, inspect_dir / (label + '.png'), sig)
    return {'passed': all(row['passed'] for row in results.values()), 'cases': results}
