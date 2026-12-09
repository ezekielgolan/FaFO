import shutil
import subprocess
import unittest
import wave
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock
from zipfile import ZipFile

import pymupdf

from dry_run_content import SHEET, WORD, sample_content


class DryRunContentTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.client = Mock()

    def test_pdf_reads_later_pages_and_renders_pages_without_text(self):
        path = self.root / 'anonymous.pdf'
        with pymupdf.open() as pdf:
            pdf.new_page()
            pdf.new_page().insert_text((30, 30), 'Project evidence on the second page')
            pdf.save(path)
        self.assertIn('Project evidence', sample_content(path, self.client).text)
        with pymupdf.open() as pdf:
            pdf.new_page().draw_rect((10, 10, 50, 50), fill=(0, 0, 0))
            pdf.save(path)
        sample = sample_content(path, self.client)
        self.assertEqual((sample.status, sample.source), ('sampled', 'pdf_pages'))
        self.assertTrue(sample.images[0].startswith(b'\xff\xd8'))

    def test_word_paragraphs_and_excel_shared_and_inline_cells(self):
        word = self.root / 'untitled.docx'
        with ZipFile(word, 'w') as archive:
            archive.writestr('word/document.xml', f'<w:document xmlns:w="{WORD[1:-1]}"><w:body>'
                             '<w:p><w:r><w:t>Anchor bolts</w:t></w:r></w:p></w:body></w:document>')
        self.assertEqual(sample_content(word, self.client).text, 'Anchor bolts')
        workbook = self.root / 'untitled.xlsx'
        with ZipFile(workbook, 'w') as archive:
            archive.writestr('xl/sharedStrings.xml', f'<sst xmlns="{SHEET[1:-1]}"><si><t>Foundation</t></si></sst>')
            archive.writestr('xl/worksheets/sheet1.xml', f'<worksheet xmlns="{SHEET[1:-1]}"><sheetData><row>'
                             '<c t="s"><v>0</v></c><c t="inlineStr"><is><t>Materials</t></is></c>'
                             '</row></sheetData></worksheet>')
        self.assertEqual(sample_content(workbook, self.client).text, 'Foundation | Materials')

    def test_image_and_failure_statuses(self):
        image = self.root / 'untitled.png'
        with pymupdf.open() as pdf:
            pdf.new_page().get_pixmap().save(image)
        self.assertTrue(sample_content(image, self.client).images[0].startswith(b'\xff\xd8'))
        broken = self.root / 'broken.docx'
        broken.write_text('not an office document')
        self.assertEqual(sample_content(broken, self.client).status, 'unreadable')
        self.assertEqual(sample_content(self.root / 'example.zip', self.client).status, 'unsupported')

    @unittest.skipUnless(shutil.which('ffmpeg'), 'FFmpeg not installed')
    def test_short_video_produces_a_frame_and_audio_uses_transcript(self):
        video = self.root / 'clip.mp4'
        subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'color=blue:s=64x48:d=1',
                        '-c:v', 'mpeg4', str(video)], check=True)
        sample = sample_content(video, self.client)
        self.assertEqual((sample.source, sample.status), ('video_frames', 'sampled'))
        self.assertTrue(sample.images[0].startswith(b'\xff\xd8'))
        audio = self.root / 'voice.wav'
        with wave.open(str(audio), 'wb') as stream:
            stream.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
            stream.writeframes(b'\0\0' * 16000)
        transcribe = self.client.audio.transcriptions.create
        transcribe.return_value.text = 'Discuss the foundation materials'
        self.assertEqual(sample_content(audio, self.client).text, 'Discuss the foundation materials')
        self.assertTrue(transcribe.call_args.kwargs['file'][1].startswith(b'RIFF'))
