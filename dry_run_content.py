"""Bounded content sampling for the read-only project classification test."""
import base64
import re
import subprocess
from dataclasses import dataclass
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile

import pymupdf
from openai import OpenAIError

from extended_content import gif_frames, legacy_excel, legacy_word, mesh_sample, svg_sample

TEXT = {'.txt', '.md', '.csv', '.tsv', '.html', '.py', '.eml', '.json', '.rtf',
        '.command', '.sh', '.scad', '.kml', '.xml'}
IMAGES = {'.jpeg', '.jpg', '.png', '.webp', '.bmp', '.tiff', '.tif'}
AUDIO = {'.mp3', '.wav', '.m4a', '.aac', '.flac', '.ogg'}
VIDEO = {'.mov', '.mp4', '.m4v', '.webm', '.mkv', '.avi'}
LIMIT = 2400
XML_LIMIT = 8 * 1024 * 1024
WORD = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
SHEET = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'


@dataclass(frozen=True)
class Sample:
    source: str
    status: str = 'sampled'
    text: str = ''
    images: tuple = ()


def _sample_indices(length, limit):
    if length <= limit:
        return range(length)
    return [i * (length - 1) // (limit - 1) for i in range(limit)]


def _excerpt(parts):
    parts = [text.strip() for text in parts if text.strip()]
    per_part = LIMIT // max(1, len(parts))
    return '\n'.join(part[:per_part].strip() for part in parts)[:LIMIT]


def _xml(archive, name):
    with archive.open(name) as member:
        data = member.read(XML_LIMIT + 1)
    if len(data) > XML_LIMIT:
        raise ValueError('Office XML exceeds the sampling limit')
    if b'<!DOCTYPE' in data or b'<!ENTITY' in data:
        raise ValueError('Office XML declarations are not supported')
    return ET.fromstring(data.decode('utf-8-sig'))


def _office(path, word):
    with ZipFile(path) as archive:
        if word:
            paragraphs = list(_xml(archive, 'word/document.xml').iter(WORD + 'p'))
            return _excerpt(''.join(n.text or '' for n in paragraphs[i].iter(WORD + 't'))
                            for i in _sample_indices(len(paragraphs), 24))
        names = archive.namelist()
        shared = []
        if 'xl/sharedStrings.xml' in names:
            shared = [''.join(n.text or '' for n in item.iter(SHEET + 't'))
                      for item in _xml(archive, 'xl/sharedStrings.xml').iter(SHEET + 'si')]
        sheets = sorted(n for n in names if re.fullmatch(r'xl/worksheets/sheet\d+\.xml', n))
        parts = []
        for i in _sample_indices(len(sheets), 4):
            rows = list(_xml(archive, sheets[i]).iter(SHEET + 'row'))
            for j in _sample_indices(len(rows), 12):
                values = []
                for cell in rows[j].findall(SHEET + 'c')[:24]:
                    value = cell.findtext(SHEET + 'v', '')
                    if cell.get('t') == 's':
                        value = shared[int(value)] if value else ''
                    elif cell.get('t') == 'inlineStr':
                        value = ''.join(n.text or '' for n in cell.iter(SHEET + 't'))
                    values.append(value)
                parts.append(' | '.join(v for v in values if v))
        return _excerpt(parts)


def _slides(path):
    with ZipFile(path) as archive:
        names = [n for n in archive.namelist() if re.fullmatch(r'ppt/slides/slide\d+\.xml', n)]
        names.sort(key=lambda name: int(name[16:-4]))
        drawing = '{http://schemas.openxmlformats.org/drawingml/2006/main}'
        return _excerpt(' '.join(node.text or '' for node in _xml(archive, names[i]).iter(drawing + 't'))
                        for i in _sample_indices(len(names), 8))


def _model_xml(path):
    with ZipFile(path) as archive:
        names = [n for n in archive.namelist() if n.lower().startswith('3d/') and n.lower().endswith('.model')]
        if not names:
            raise ValueError('3MF archive has no model part')
        standard = next((n for n in names if n.lower() == '3d/3dmodel.model'), names[0])
        return _xml(archive, standard)


def _render(page):
    scale = min(1, 1024 / max(page.rect.width, page.rect.height))
    return page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csRGB).tobytes('jpeg')


def _document(path, source):
    with pymupdf.open(path) as document:
        pages = _sample_indices(len(document), 6)
        if source == 'pdf':
            text = _excerpt(document[i].get_text() for i in pages)
            if text:
                return Sample(source, text=text)
        images = tuple(_render(document[i]) for i in _sample_indices(len(document), 3))
        return Sample('pdf_pages' if source == 'pdf' else source, images=images) if images else Sample(source, 'empty')


def _ffmpeg(path, *options):
    return subprocess.run(
        ['ffmpeg', '-nostdin', '-v', 'error', '-protocol_whitelist', 'file,pipe',
         '-format_whitelist', 'mov,matroska,avi,mp3,wav,aac,flac,ogg',
         '-i', str(path.resolve()), *options, 'pipe:1'],
        check=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=25,
    ).stdout


def sample_content(path, client):
    suffix = path.suffix.lower()
    source = 'unsupported'
    try:
        if suffix in {'.stl', '.obj', '.3mf'}:
            source = suffix[1:]
            text, images = mesh_sample(path, _model_xml)
            return Sample(source, text=text, images=images) if images else Sample(source, 'empty')
        if suffix in TEXT or suffix == '.gcode':
            source = 'gcode' if suffix == '.gcode' else 'text'
            with path.open('rb') as stream:
                raw = stream.read(12_000)
            if b'\0' in raw and not raw.startswith((b'\xff\xfe', b'\xfe\xff')):
                return Sample(source, 'unreadable')
            text = raw.decode('utf-16' if raw.startswith((b'\xff\xfe', b'\xfe\xff')) else 'utf-8-sig')[:LIMIT].strip()
        elif suffix in ('.docx', '.xlsx'):
            source = suffix[1:]
            text = _office(path, suffix == '.docx')
        elif suffix in {'.doc', '.xls', '.pptx', '.gif', '.svg'}:
            source = suffix[1:]
            if suffix == '.doc':
                text = legacy_word(path).strip()[:LIMIT]
            elif suffix == '.xls':
                text = _excerpt(legacy_excel(path, _sample_indices))
            elif suffix == '.pptx':
                text = _slides(path)
            elif suffix == '.gif':
                return Sample(source, images=tuple(gif_frames(path, _sample_indices)))
            else:
                text, images = svg_sample(path)
                text = text.strip()[:LIMIT]
                return Sample(source, text=text, images=images) if text or images else Sample(source, 'empty')
        elif suffix == '.pdf' or suffix in IMAGES:
            source = 'pdf' if suffix == '.pdf' else 'image'
            return _document(path, source)
        elif suffix in VIDEO:
            source = 'video_frames'
            frames = _ffmpeg(path, '-an', '-t', '30', '-vf',
                             'select=isnan(prev_selected_t)+gte(t-prev_selected_t\\,10),scale=1024:1024:force_original_aspect_ratio=decrease',
                             '-fps_mode', 'vfr', '-frames:v', '3', '-c:v', 'mjpeg', '-f', 'image2pipe')
            images = tuple(frame + b'\xff\xd9' for frame in frames.split(b'\xff\xd9')[:-1])
            return Sample(source, images=images) if images else Sample(source, 'empty')
        elif suffix in AUDIO:
            source = 'audio_transcript'
            audio = _ffmpeg(path, '-t', '45', '-vn', '-ac', '1', '-ar', '16000', '-f', 'wav')
            if len(audio) <= 78:
                return Sample(source, 'empty')
            try:
                text = client.audio.transcriptions.create(model='gpt-4o-mini-transcribe',
                                                          file=('sample.wav', audio)).text[:LIMIT].strip()
            except OpenAIError:
                return Sample(source, 'transcription_failed')
        else:
            return Sample(source, 'unsupported')
        return Sample(source, text=text) if text else Sample(source, 'empty')
    except ImportError:
        return Sample(source, 'reader_missing')
    except FileNotFoundError as error:
        if source == 'doc' and error.filename == 'antiword':
            return Sample(source, 'reader_missing')
        return Sample(source, 'ffmpeg_missing' if source in {'video_frames', 'audio_transcript'} else 'unreadable')
    except (OSError, ValueError, RuntimeError, IndexError, KeyError, BadZipFile, ET.ParseError, subprocess.SubprocessError):
        return Sample(source, 'unreadable')


def image_part(jpeg):
    return {'type': 'input_image', 'image_url': 'data:image/jpeg;base64,' + base64.b64encode(jpeg).decode('ascii'),
            'detail': 'auto'}
