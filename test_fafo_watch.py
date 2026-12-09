import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fafo_watch import ask_macos, save_note, watch


class WatcherTests(unittest.TestCase):
    def test_new_files_wait_until_stable_and_get_one_prompt_each(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = root / 'Project'
            project.mkdir()
            existing = root / 'existing.txt'
            existing.write_text('leave me alone')
            arrival = project / 'arrival.txt'
            prompts = []

            def steps():
                existing.write_text('edited')
                arrival.write_text('copying')
                (root / 'temporary.part').touch()
                (root / '.hidden.txt').touch()
                (root / 'link.txt').symlink_to(existing)
                yield
                arrival.write_text('copy complete')
                yield
                self.assertEqual(prompts, [])
                yield
                self.assertEqual(prompts, [Path('Project/arrival.txt')])
                (root / 'skip.txt').touch()
                yield
                yield
                yield

            ticks = steps()

            def ask(path):
                prompts.append(path)
                return '' if path.name == 'skip.txt' else '  Project notes\n\nSecond paragraph  '

            with self.assertRaises(StopIteration):
                watch(root, ask, save_note, lambda: next(ticks))

            self.assertEqual(prompts, [Path('Project/arrival.txt'), Path('skip.txt')])
            note, = map(json.loads, (root / '.fafo-arrivals.jsonl').read_text().splitlines())
            self.assertEqual(note['file'], 'Project/arrival.txt')
            self.assertEqual(note['reason'], 'Project notes\n\nSecond paragraph')
            self.assertEqual(arrival.read_text(), 'copy complete')
            self.assertTrue((root / 'skip.txt').is_file())

    def test_folder_drop_shares_reason_or_skip_including_nested_files(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = root / 'Models'
            project.mkdir()
            prompts = []
            saved = {}

            def steps():
                (project / 'Parts/nested').mkdir(parents=True)
                (project / 'Parts/a').touch()
                (project / 'Other').mkdir()
                (project / 'Other/b').touch()
                (project / 'Empty').mkdir()
                yield
                (project / 'Parts/nested/c').touch()
                yield
                self.assertNotIn('Models/Parts/ (2 files)', prompts)
                yield
                (project / 'Parts/later').touch()
                yield
                yield

            def ask(label):
                prompts.append(str(label))
                return '' if 'Other/' in str(label) else 'shared note'

            ticks = steps()
            with self.assertRaises(StopIteration):
                watch(root, ask, lambda r, p, note: saved.update({str(p): note}), lambda: next(ticks))
            self.assertEqual(prompts, ['Models/Other/ (1 file)', 'Models/Parts/ (2 files)', 'Models/Parts/later'])
            self.assertEqual(saved, {f'Models/Parts/{p}': 'shared note' for p in ['a', 'nested/c', 'later']})

    @patch('fafo_watch.subprocess.run')
    def test_dialog_treats_filename_as_data(self, run):
        note = 'First line\n\n' + 'A longer paragraph. ' * 250 + '\nSecond paragraph\n'
        run.return_value = subprocess.CompletedProcess([], 0, stdout=note)
        path = Path('Project/a "quoted" filename.txt')
        self.assertEqual(ask_macos(path), note)
        self.assertEqual(run.call_args.args[0], ['/usr/bin/osascript', '-l', 'JavaScript', '-', str(path)])
        self.assertNotIn(str(path), run.call_args.kwargs['input'])

    @patch('fafo_watch.subprocess.run')
    def test_dialog_waits_for_user_to_skip_without_a_deadline(self, run):
        run.return_value = subprocess.CompletedProcess([], 0, stdout='\n')
        self.assertEqual(ask_macos(Path('Project/file.txt')).strip(), '')
        self.assertIsNone(run.call_args.kwargs.get('timeout'))


if __name__ == '__main__':
    unittest.main()
