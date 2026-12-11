"""Tests for the local, offline `test-office-art` worker command."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import fafo_local_worker
from fafo_local_worker import main, run_offline_test

REPO_ROOT = Path(__file__).resolve().parent
CASE_NAMES = ('positive', 'signature_only', 'negative')


class OfflineTestCommandTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name)
        self.catalog = self.base / 'projects.json'
        self.catalog.write_text(json.dumps([{'name': 'Anna Angelis - Office Art'}]))
        self.cases = {}
        for name in CASE_NAMES:
            path = self.base / f'{name}.png'
            path.write_bytes(f'test photo for {name}'.encode())
            self.cases[name] = path

    def argv(self):
        values = ['--catalog', str(self.catalog)]
        for name in CASE_NAMES:
            values += ['--' + name.replace('_', '-'), str(self.cases[name])]
        return values + ['--independent-references']

    @staticmethod
    def result(passed=True):
        return {'cases': {name: {'matched': passed} for name in CASE_NAMES}, 'passed': passed}

    def run_command(self, argv):
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = run_offline_test(argv)
        return code, stdout.getvalue(), stderr.getvalue()

    def run_rejected(self, argv):
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr), self.assertRaises(SystemExit) as raised:
            run_offline_test(argv)
        self.assertEqual(raised.exception.code, 2)
        self.assertEqual(stdout.getvalue(), '')
        return stderr.getvalue()

    def test_passing_cases_print_json_and_exit_zero(self):
        expected = self.result()
        with patch('office_art_validation.validate_offline', return_value=expected, create=True) as validate:
            code, stdout, stderr = self.run_command(self.argv())

        self.assertEqual(code, 0)
        self.assertEqual(stderr, '')
        self.assertEqual(json.loads(stdout), expected)
        validate.assert_called_once()
        catalog, cases = validate.call_args.args
        self.assertIsInstance(catalog, Path)
        self.assertEqual(catalog, self.catalog.resolve())
        self.assertEqual(set(cases), set(CASE_NAMES))
        for name in CASE_NAMES:
            self.assertIsInstance(cases[name], Path)
            self.assertEqual(cases[name], self.cases[name].resolve())

    def test_inspection_and_known_crops_are_local_test_options(self):
        crop = self.base / 'known.png'
        crop.touch()
        out = self.base / 'inspection'
        flags = ['--signature-crop', 'signature-only', str(crop), '--inspect-dir', str(out)]
        with patch('office_art_validation.validate_offline', return_value=self.result()) as validate:
            self.assertEqual(self.run_command(self.argv() + flags)[0], 0)
        self.assertEqual(validate.call_args.kwargs, dict(signature_crops={'signature_only': crop}, inspect_dir=out))
        self.assertIn('at most once', self.run_rejected(self.argv() + flags + flags[:3]))
        self.assertIn('needs one of', self.run_rejected(self.argv() + ['--signature-crop', 'other', str(crop)]))

    def test_failing_cases_print_json_and_exit_one(self):
        expected = self.result(passed=False)
        with patch('office_art_validation.validate_offline', return_value=expected, create=True):
            code, stdout, stderr = self.run_command(self.argv())

        self.assertEqual(code, 1)
        self.assertEqual(stderr, '')
        self.assertEqual(json.loads(stdout), expected)

    def test_independent_references_attestation_is_required(self):
        argv = self.argv()
        argv.remove('--independent-references')
        with patch('office_art_validation.validate_offline', create=True) as validate:
            stderr = self.run_rejected(argv)
        self.assertIn('--independent-references', stderr)
        validate.assert_not_called()

    def test_identical_cases_are_rejected_by_content(self):
        self.cases['negative'].write_bytes(self.cases['positive'].read_bytes())
        with patch('office_art_validation.validate_offline', create=True) as validate:
            stderr = self.run_rejected(self.argv())
        self.assertIn('same image', stderr)
        self.assertIn('--positive', stderr)
        self.assertIn('--negative', stderr)
        validate.assert_not_called()

    def test_hardlinked_cases_are_rejected_by_content(self):
        self.cases['negative'].unlink()
        try:
            self.cases['negative'].hardlink_to(self.cases['signature_only'])
        except (OSError, AttributeError):
            self.cases['negative'].write_bytes(self.cases['signature_only'].read_bytes())
        with patch('office_art_validation.validate_offline', create=True) as validate:
            stderr = self.run_rejected(self.argv())
        self.assertIn('same image', stderr)
        validate.assert_not_called()

    def test_guarded_inputs_are_rejected_before_the_check_runs(self):
        missing = self.base / 'missing.png'
        folder = self.base / 'folder.png'
        folder.mkdir()
        text = self.base / 'notes.txt'
        text.write_text('not a photo')
        empty = self.base / 'empty.png'
        empty.touch()
        cases = {
            '--positive missing file': ('positive', missing, 'must name an existing test photo'),
            '--signature-only folder': ('signature_only', folder, 'not a folder'),
            '--negative text file': ('negative', text, 'supported image file'),
            '--positive empty file': ('positive', empty, 'nonempty file'),
        }
        for label, (name, path, message) in cases.items():
            with self.subTest(label), patch('office_art_validation.validate_offline', create=True) as validate:
                argv = ['--catalog', str(self.catalog)]
                for case in CASE_NAMES:
                    argv += ['--' + case.replace('_', '-'), str(path if case == name else self.cases[case])]
                stderr = self.run_rejected(argv + ['--independent-references'])
                self.assertIn('--' + name.replace('_', '-'), stderr)
                self.assertIn(message, stderr)
                validate.assert_not_called()

    def test_missing_catalog_is_rejected(self):
        argv = self.argv()
        argv[1] = str(self.base / 'missing.json')
        with patch('office_art_validation.validate_offline', create=True) as validate:
            stderr = self.run_rejected(argv)
        self.assertIn('--catalog', stderr)
        validate.assert_not_called()

    def test_unexpected_check_result_is_rejected(self):
        for value in ({'cases': {}, 'passed': 'yes'}, {'cases': {}}, [], None):
            with self.subTest(value=value), patch('office_art_validation.validate_offline',
                                                  return_value=value, create=True):
                stderr = self.run_rejected(self.argv())
            self.assertIn('unexpected result', stderr)

    def test_dispatch_runs_offline_without_queue_or_token(self):
        expected = self.result()
        argv = ['fafo_local_worker.py', 'test-office-art', *self.argv()]
        stdout = io.StringIO()
        with patch.object(sys, 'argv', argv), \
                patch('office_art_validation.validate_offline', return_value=expected, create=True) as validate, \
                patch.object(fafo_local_worker, 'getpass') as getpass, \
                patch.object(fafo_local_worker, 'build_opener') as opener, \
                redirect_stdout(stdout), self.assertRaises(SystemExit) as raised:
            main()
        self.assertEqual(raised.exception.code, 0)
        self.assertEqual(json.loads(stdout.getvalue()), expected)
        validate.assert_called_once()
        getpass.assert_not_called()
        opener.assert_not_called()

    def test_checkout_without_the_offline_check_is_rejected(self):
        import types

        with patch.dict(sys.modules, {'office_art_references': types.ModuleType('office_art_references')}):
            stderr = self.run_rejected(self.argv())
        self.assertIn('no offline Office Art check', stderr)

    def test_entry_point_help_does_not_need_worker_arguments(self):
        completed = subprocess.run([sys.executable, 'fafo_local_worker.py', 'test-office-art', '--help'],
                                   cwd=REPO_ROOT, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                   timeout=120)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn('--independent-references', completed.stdout)
        self.assertIn('--signature-only', completed.stdout)
        self.assertNotIn('--workspace', completed.stdout)


if __name__ == '__main__':
    unittest.main()
