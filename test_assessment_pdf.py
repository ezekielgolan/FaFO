import io
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from contextlib import redirect_stdout

import pymupdf

from assessment_pdf import write_assessment_pdf
from project_sort import main


class AssessmentPDFTests(unittest.TestCase):
    def test_convert_existing_report_in_project_order_without_overwriting(self):
        rows = [dict(file='unsorted.txt', project=None, reason='Not enough evidence.')]
        rows.extend(dict(file=f'z-{i:02}.txt', project='Zebra') for i in reversed(range(12)))
        rows.append(dict(file='אבג (1).pdf', project='Alpha', content_source='pdf',
                         content_status='sampled', reason='Clue: a < b & c > d.'))
        with TemporaryDirectory() as temp:
            source, destination = Path(temp) / 'report.json', Path(temp) / 'report.pdf'
            report = dict(suggestions=rows, notice='')
            source.write_text(json.dumps(report))
            subprocess.run([sys.executable, str(Path(__file__).with_name('assessment_pdf.py')),
                            str(source), str(destination)], check=True)
            with pymupdf.open(destination) as pdf:
                self.assertEqual(len(pdf), 2)
                first, second = [page.get_text() for page in pdf]
            self.assertIn('13 assigned, 1 unassigned', first)
            self.assertIn('Clue: a < b & c > d.', first)
            self.assertIn('pdf / sampled', first)
            self.assertTrue(all(letter in first for letter in 'אבג'))
            self.assertLess(first.index('Alpha'), first.index('Zebra'))
            self.assertLess(first.index('z-00.txt'), first.index('z-01.txt'))
            self.assertLess(second.index('z-11.txt'), second.index('unsorted.txt'))
            self.assertIn('Suggested project', second)
            original = destination.read_bytes()
            with self.assertRaises(FileExistsError):
                write_assessment_pdf(report, destination)
            self.assertEqual(destination.read_bytes(), original)

    @patch.dict('os.environ', OPENAI_API_KEY='')
    def test_dry_run_writes_pdf_without_changing_json_stdout(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            descriptions, pdf = root / 'projects.json', root / 'assessment.pdf'
            descriptions.write_text('[{"name":"Music","note":"Audio editing"}]')
            (root / 'take.txt').write_text('Remix')
            stdout = io.StringIO()
            args = ['project_sort.py', '--root', str(root), '--descriptions', str(descriptions), '--pdf', str(pdf)]
            with patch.object(sys, 'argv', args), redirect_stdout(stdout):
                self.assertEqual(main(), 1)  # Missing AI key still reports a warning.
            report = json.loads(stdout.getvalue())
            self.assertEqual([row['file'] for row in report['suggestions']], ['take.txt'])
            with pymupdf.open(pdf) as doc:
                self.assertIn(report['notice'], doc[0].get_text())
                self.assertIn('take.txt', doc[0].get_text())
            self.assertEqual((root / 'take.txt').read_text(), 'Remix')
