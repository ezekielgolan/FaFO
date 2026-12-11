"""Bounded readers for formats that need more than a text excerpt."""
import math
import re
import struct
import subprocess
from xml.etree import ElementTree as ET

import pymupdf

READ_LIMIT = 8 * 1024 * 1024
POINT_LIMIT = 6000


def mesh_sample(path, read_model):
    suffix = path.suffix.lower()
    if suffix == '.stl':
        size = path.stat().st_size
        with path.open('rb') as stream:
            header = stream.read(84)
            count = struct.unpack_from('<I', header, 80)[0] if len(header) == 84 else 0
            if len(header) == 84 and 84 + 50 * count == size:
                points = []
                for index in range(0, count, max(1, math.ceil(count / (POINT_LIMIT // 3)))):
                    stream.seek(84 + index * 50 + 12)
                    points.extend(struct.iter_unpack('<fff', stream.read(36)))
                return mesh_preview(points, f'Binary STL mesh, {count} triangles.') if points else ('', ())
            stream.seek(0)
            lines = stream.read(READ_LIMIT).splitlines()
        pattern = rb'\s*vertex\s+(\S+)\s+(\S+)\s+(\S+)\s*'
    elif suffix == '.obj':
        with path.open('rb') as stream:
            lines = stream.read(READ_LIMIT).splitlines()
        pattern = rb'\s*v\s+(\S+)\s+(\S+)\s+(\S+)(?:\s+.*)?'
    else:
        root = read_model(path)
        if root.tag.rsplit('}', 1)[-1] != 'model':
            raise ValueError('Not a 3MF model')
        namespace = root.tag.rpartition('}')[0] + '}' if '}' in root.tag else ''
        vertices = list(root.iter(namespace + 'vertex'))
        stride = max(1, math.ceil(len(vertices) / POINT_LIMIT))
        points = [tuple(float(node.attrib[axis]) for axis in 'xyz') for node in vertices[::stride]]
        return mesh_preview(points, '3MF mesh (model-local vertex preview).') if points else ('', ())

    vertex = re.compile(pattern)
    matches = [m for line in lines if (m := vertex.fullmatch(line))]
    stride = max(1, math.ceil(len(matches) / POINT_LIMIT))
    points = [tuple(map(float, match.groups())) for match in matches[::stride]]
    if not points:
        if suffix == '.stl' and not header.lstrip().startswith(b'solid'):
            raise ValueError('Not an STL mesh')
        return '', ()
    return mesh_preview(points, f'{suffix[1:].upper()} mesh (preview of sampled vertices).')


def mesh_preview(points, description):
    points = [p for p in points if all(math.isfinite(v) and abs(v) < 1e20 for v in p)]
    if not points:
        raise ValueError('No finite mesh vertices')
    lows = tuple(map(min, zip(*points)))
    spans = tuple(max(axis) - lo for axis, lo in zip(zip(*points), lows))
    scale = 194 / (max(spans) or 1)
    with pymupdf.open() as document:
        page = document.new_page(width=660, height=238)
        shape = page.new_shape()
        for i, (x, y, label) in enumerate(((0, 1, 'XY'), (0, 2, 'XZ'), (1, 2, 'YZ'))):
            page.insert_text((i * 220 + 12, 17), label, fontsize=10)
            for point in points:
                left = i * 220 + 12 + (point[x] - lows[x]) * scale
                top = 225 - (point[y] - lows[y]) * scale
                shape.draw_rect(pymupdf.Rect(left, top, left + 1.5, top + 1.5))
        shape.finish(color=None, fill=(0.12, 0.28, 0.45))
        shape.commit()
        image = page.get_pixmap(colorspace=pymupdf.csRGB).tobytes('jpeg')
    return description, (image,)


def legacy_word(path):
    if path.stat().st_size > READ_LIMIT:
        raise ValueError('Legacy document exceeds sampling limit')
    return subprocess.run(['antiword', '-m', 'UTF-8.txt', str(path.resolve())], stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=15,
                          check=True).stdout.decode('utf-8', 'replace')


def legacy_excel(path, sample_indices):
    import xlrd

    if path.stat().st_size > READ_LIMIT:
        raise ValueError('Legacy workbook exceeds sampling limit')
    try:
        book = xlrd.open_workbook(str(path), on_demand=True)
        try:
            for i in sample_indices(book.nsheets, 4):
                sheet = book.sheet_by_index(i)
                for j in sample_indices(sheet.nrows, 12):
                    yield ' | '.join(str(value) for value in sheet.row_values(j, end_colx=24) if value != '')
        finally:
            book.release_resources()
    except (xlrd.XLRDError, struct.error, AssertionError) as error:
        raise ValueError('Invalid legacy workbook') from error


def gif_frames(path, sample_indices):
    from io import BytesIO
    from PIL import Image

    with path.open('rb') as stream:
        data = stream.read(READ_LIMIT + 1)
    if len(data) > READ_LIMIT:
        raise ValueError('GIF exceeds sampling limit')
    with Image.open(BytesIO(data), formats=['GIF']) as gif:
        pixels = gif.width * gif.height
        if pixels > 12_000_000:
            raise ValueError('GIF dimensions exceed sampling limit')
        # Bound total decoding work as well as the size of any single frame.
        count = 1
        for index in range(1, min(90, 36_000_000 // pixels)):
            try:
                gif.seek(index)
            except EOFError:
                break
            count += 1
        for index in sample_indices(count, 3):
            gif.seek(index)
            frame = gif.convert('RGB')
            frame.thumbnail((1024, 1024))
            output = BytesIO()
            frame.save(output, format='JPEG')
            yield output.getvalue()


def svg_sample(path):
    """Read labels and render self-contained vector artwork, without loading resources."""
    with path.open('rb') as stream:
        raw = stream.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024:
        raise ValueError('SVG exceeds sampling limit')
    text = raw.decode('utf-8-sig')
    if '<!DOCTYPE' in text or '<!ENTITY' in text:
        raise ValueError('SVG declarations are not supported')
    root = ET.fromstring(text)
    ns = '{http://www.w3.org/2000/svg}'
    if root.tag not in ('svg', ns + 'svg'):
        raise ValueError('Not an SVG document')
    nodes = list(root.iter())
    if len(nodes) > 5000:
        raise ValueError('SVG exceeds element limit')
    labels = '\n'.join(''.join(node.itertext()).strip() for node in nodes
                       if node.tag.removeprefix(ns) in {'title', 'desc', 'text'})
    # Copy drawing primitives only. No external references, CSS, scripts, embedded images, or entities.
    drawable = {'svg', 'g', 'path', 'rect', 'circle', 'ellipse', 'line', 'polyline', 'polygon', 'text', 'tspan'}
    attributes = {'x', 'y', 'x1', 'y1', 'x2', 'y2', 'width', 'height', 'viewBox', 'cx', 'cy', 'r', 'rx', 'ry',
                  'd', 'points', 'transform', 'fill', 'fill-rule', 'stroke', 'stroke-width', 'opacity', 'font-size'}
    clean = ET.Element('svg', xmlns=ns[1:-1])
    stack = [(root, clean, 0)]
    has_artwork = False
    while stack:
        original, copy, depth = stack.pop()
        if depth > 32:
            raise ValueError('SVG nesting exceeds sampling limit')
        for name, value in original.attrib.items():
            if name in attributes and 'url' not in value.lower():
                copy.set(name, value)
        if copy.tag in {'text', 'tspan'}:
            copy.text = original.text
        if copy.tag not in {'svg', 'g'}:
            has_artwork = True
        for child in original:
            tag = child.tag.removeprefix(ns)
            if tag in drawable and tag != 'svg':
                stack.append((child, ET.SubElement(copy, tag), depth + 1))
    if not has_artwork:
        return labels, ()
    if 'viewBox' not in clean.attrib:
        width, height = (float(match[0]) if (match := re.match(r'[0-9.]+', clean.get(axis, ''))) else default
                         for axis, default in [('width', 300), ('height', 150)])
        clean.set('viewBox', f'0 0 {max(width, 1)} {max(height, 1)}')
    clean.set('width', '768')
    clean.set('height', '768')
    with pymupdf.open(stream=ET.tostring(clean), filetype='svg') as document:
        return labels, (document[0].get_pixmap(colorspace=pymupdf.csRGB).tobytes('jpeg'),)
