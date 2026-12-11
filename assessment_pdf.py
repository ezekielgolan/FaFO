"""Render a FaFO assessment as a project-sorted PDF without rerunning classification."""
import argparse
from html import escape
import json
from pathlib import Path
import unicodedata

import pymupdf


MAX_PDF_BYTES = 8 * 1024 * 1024
HEADERS = ('#', 'Suggested project', 'Filename', 'Source / status', 'Reason')
COLUMNS = (30, 150, 315, 105, 436)
CSS = 'body { margin: 0; color: #17263b; font: 10pt sans-serif; } p { margin: 0; }'


def cell(text):
    direction = next((b for c in text if (b := unicodedata.bidirectional(c)) in {'L', 'R', 'AL'}), 'L')
    return f'<p dir="{"ltr" if direction == "L" else "rtl"}">{escape(text)}</p>'


def write_assessment_pdf(report, destination):
    rows = sorted(report['suggestions'], key=lambda row: (
        not row['project'], (row['project'] or '').casefold(), row['file'].casefold(),
    ))
    assigned = sum(bool(row['project']) for row in rows)
    data = [(str(i), row['project'] or 'Unassigned', row['file'],
             ' / '.join(filter(None, (row.get('content_source'), row.get('content_status')))) or '—',
             row.get('reason') or '—') for i, row in enumerate(rows, 1)]
    subtitle = (f'{len(rows)} files  |  {assigned} assigned, {len(rows) - assigned} unassigned'
                '  |  Sorted by project, then filename')
    notice = report.get('notice') or 'Reasons describe sampled evidence or why a file was skipped. Suggestions do not move files.'
    with pymupdf.open() as pdf:
        pdf.set_metadata({'title': 'FaFO assessment: reasons by project'})
        for start in range(0, max(1, len(data)), 12):
            page = pdf.new_page(width=1100, height=730)
            page.insert_text((32, 39), 'FaFO assessment: reasons by project', fontsize=22, fontname='hebo')
            page.insert_text((32, 61), subtitle, fontsize=11)
            page.insert_htmlbox((32, 71, 1068, 91), cell(notice), css=CSS)
            page.draw_rect((32, 97, 1068, 120), color=None, fill=(0.10, 0.17, 0.27))
            x = 32
            for label, width in zip(HEADERS, COLUMNS):
                page.insert_text((x + 5, 112), label, fontsize=10, fontname='hebo', color=(1, 1, 1))
                x += width
            for offset, values in enumerate(data[start:start + 12]):
                y = 120 + offset * 47
                if offset % 2 == 0:
                    page.draw_rect((32, y, 1068, y + 47), color=None, fill=(0.94, 0.96, 0.98))
                x = 32
                for value, width in zip(values, COLUMNS):
                    page.insert_htmlbox((x + 5, y + 5, x + width - 5, y + 42), cell(value), css=CSS)
                    x += width
            if not data:
                page.insert_text((37, 145), 'No files to report.', fontsize=11)
            page.insert_text((32, 710), f'Page {start // 12 + 1} of {max(1, (len(rows) + 11) // 12)}', fontsize=9)
        # HTML cells can embed full fallback fonts; retain only the glyphs the report uses.
        pdf.subset_fonts()
        content = pdf.tobytes(garbage=3, deflate=True)
    with Path(destination).expanduser().open('xb') as output:
        output.write(content)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('report', type=Path, help='Existing FaFO assessment JSON')
    parser.add_argument('pdf', type=Path, help='New PDF path (must not already exist)')
    args = parser.parse_args()
    try:
        write_assessment_pdf(json.loads(args.report.read_text(encoding='utf-8-sig')), args.pdf)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    main()
