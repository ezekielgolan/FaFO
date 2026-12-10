import shutil
import struct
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

    def test_samples_stl_obj_and_3mf_geometry(self):
        ascii_stl = self.root / 'ascii.stl'
        ascii_stl.write_text('solid sample\nfacet normal 0 0 1\nouter loop\nvertex 0 0 0\n'
                             'vertex 0 5 0\nvertex 5 0 0\nendloop\nendfacet\nendsolid sample\n')
        binary_stl = self.root / 'binary.STL'
        binary_stl.write_bytes(b'solid'.ljust(80) + struct.pack('<I12fH', 1, 0, 0, 1, 0, 0, 0, 0, 5, 0, 5, 0, 0, 0))
        obj = self.root / 'model.obj'
        obj.write_text('mtllib missing.mtl\nv 0 0 0\nv 0 5 0\nv 5 0 0\nf 1 2 3\n')
        model = self.root / 'model.3mf'
        with ZipFile(model, 'w') as archive:
            archive.writestr('3D/3dmodel.model', '<model xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
                             '<resources><object id="1"><mesh><vertices><vertex x="0" y="0" z="0"/>'
                             '<vertex x="0" y="5" z="0"/><vertex x="5" y="0" z="0"/>'
                             '</vertices></mesh></object></resources></model>')
        for path in [ascii_stl, binary_stl, obj, model]:
            with self.subTest(path=path):
                sample = sample_content(path, self.client)
                self.assertEqual((sample.status, sample.source), ('sampled', path.suffix.lower()[1:]))
                self.assertTrue(sample.images[0].startswith(b'\xff\xd8'))
        binary_stl.write_bytes(b'corrupt')
        self.assertEqual(sample_content(binary_stl, self.client).status, 'unreadable')

    def test_samples_gcode_and_powerpoint_text(self):
        gcode = self.root / 'machine.gcode'
        gcode.write_text('; Foundation bracket\nG1 X10 Y10 E1\n')
        self.assertIn('Foundation bracket', sample_content(gcode, self.client).text)
        slides = self.root / 'slides.pptx'
        with ZipFile(slides, 'w') as archive:
            for number in (10, 2):
                archive.writestr(f'ppt/slides/slide{number}.xml', '<p:sld xmlns:p="http://schemas.openxmlformats.org/'
                                 'presentationml/2006/main" xmlns:a="http://schemas.openxmlformats.org/'
                                 f'drawingml/2006/main"><a:t>Slide {number}</a:t></p:sld>')
        self.assertEqual(sample_content(slides, self.client).text, 'Slide 2\nSlide 10')

    def test_samples_gif_frames_and_svg_artwork(self):
        from PIL import Image

        gif = self.root / 'motion.gif'
        frames = [Image.new('RGB', (10, 10), color) for color in ('red', 'green', 'blue')]
        frames[0].save(gif, save_all=True, append_images=frames[1:], duration=50)
        sample = sample_content(gif, self.client)
        self.assertEqual((sample.status, sample.source, len(sample.images)), ('sampled', 'gif', 3))
        self.assertEqual(len(set(sample.images)), 3)
        svg = self.root / 'drawing.svg'
        svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 50">'
                       '<title>Foundation bracket</title><rect width="100" height="50" fill="blue"/>'
                       '<image href="file:///must-not-be-opened.png"/><script>not sampled</script></svg>')
        sample = sample_content(svg, self.client)
        self.assertEqual((sample.status, sample.source, sample.text), ('sampled', 'svg', 'Foundation bracket'))
        self.assertTrue(sample.images[0].startswith(b'\xff\xd8'))
        with pymupdf.open(stream=sample.images[0], filetype='jpeg') as image:
            red, green, blue = image[0].get_pixmap().pixel(384, 384)
            self.assertGreater(blue, max(red, green))
        svg.write_text('<!DOCTYPE svg><svg/>')
        self.assertEqual(sample_content(svg, self.client).status, 'unreadable')

    def test_samples_legacy_excel_cells(self):
        # Minimal BIFF2 workbook: BOF, a LABEL cell, EOF.
        def record(op, data=b''):
            return struct.pack('<HH', op, len(data)) + data

        workbook = self.root / 'old.xls'
        label = b'Foundation bracket'
        workbook.write_bytes(record(0x0009, struct.pack('<HH', 2, 0x10)) +
                             record(0x0004, struct.pack('<HH3xB', 0, 0, len(label)) + label) + record(0x000A))
        self.assertEqual(sample_content(workbook, self.client).text, 'Foundation bracket')
        workbook.write_bytes(b'corrupt')
        self.assertEqual(sample_content(workbook, self.client).status, 'unreadable')

    def test_legacy_word_passes_text_and_reports_missing_reader(self):
        from unittest.mock import patch

        doc = self.root / 'old.doc'
        doc.touch()
        with patch('extended_content.subprocess.run', return_value=Mock(stdout=b'Foundation bracket')) as command:
            self.assertEqual(sample_content(doc, self.client).text, 'Foundation bracket')
            self.assertEqual(command.call_args.args[0][0], 'antiword')
        with patch('extended_content.subprocess.run', side_effect=FileNotFoundError(2, 'Missing', 'antiword')):
            self.assertEqual(sample_content(doc, self.client).status, 'reader_missing')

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
