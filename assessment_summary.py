"""Allowlisted aggregate data for opt-in Mac assessment results."""
from collections import Counter
import json
from pathlib import PurePath

FILE_TYPES = frozenset('''
    stl obj 3mf gcode pdf doc docx xls xlsx pptx txt md csv tsv html py eml json rtf
    command sh scad kml xml jpeg jpg png webp bmp tiff tif gif svg mp3 wav m4a aac
    flac ogg mov mp4 m4v webm mkv avi zip other
'''.split())
MAX_SUMMARY_BYTES = 128 * 1024


def summarize(suggestions, catalog_names):
    counts = Counter()
    for suggestion in suggestions:
        extension = PurePath(suggestion['file']).suffix.lower().lstrip('.')
        file_type = extension if extension in FILE_TYPES else 'other'
        match = suggestion.get('project')
        # Only use canonical labels from the local catalog, never report free text.
        project = catalog_names.get(match) if isinstance(match, str) else None
        counts[file_type, project] += 1
    return [dict(file_type=kind, project=project, count=count)
            for (kind, project), count in sorted(counts.items(), key=lambda item: (item[0][0], item[0][1] or ''))]


def encode_summary(summary):
    """Validate the wire shape before sending it or persisting it."""
    if not isinstance(summary, list):
        raise ValueError('Invalid summary')
    seen = set()
    for row in summary:
        if not isinstance(row, dict) or set(row) != {'file_type', 'project', 'count'}:
            raise ValueError('Invalid summary row')
        kind, project, count = row['file_type'], row['project'], row['count']
        if not isinstance(kind, str) or kind not in FILE_TYPES:
            raise ValueError('Invalid file type')
        if project is not None and not (isinstance(project, str) and 0 < len(project) <= 200
                                        and project.strip() == project and project.isprintable()
                                        and '/' not in project and '\\' not in project):
            raise ValueError('Invalid project label')
        if type(count) is not int or not 0 < count <= 1_000_000_000 or (kind, project) in seen:
            raise ValueError('Invalid summary count')
        seen.add((kind, project))
    encoded = json.dumps(summary, separators=(',', ':'))
    if len(encoded) > MAX_SUMMARY_BYTES:
        raise ValueError('Summary is too large')
    return encoded
