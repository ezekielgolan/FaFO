"""Poll a FaFO workspace and run explicitly approved local jobs."""

import argparse
from getpass import getpass
import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from assessment_summary import encode_summary, summarize


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def workspace_origin(value):
    url = urlsplit(value)
    if url.scheme != 'https' or not url.hostname or url.username is not None or url.path not in ('', '/') or url.query or url.fragment:
        raise ValueError('Use the HTTPS workspace origin, without a path or credentials.')
    return value.rstrip('/')


def is_job_id(value):
    return isinstance(value, str) and re.fullmatch('[0-9a-f]{32}', value) is not None


def poll(post, run_task=None, *, run_pdf=None, link_ready=None):
    tasks = []
    if run_task is not None:
        tasks.append('assessment')
    if run_pdf is not None:
        tasks.append('assessment-pdf')
    response = post('claim', {'tasks': tasks})
    if not isinstance(response, dict) or set(response) != {'job'}:
        raise ValueError('Unexpected queue response')
    job = response['job']
    if job is None:
        return
    if not isinstance(job, dict) or job.get('task') not in tasks or not is_job_id(job.get('id')):
        raise ValueError('Unexpected job; nothing was run')
    make_pdf = job['task'] == 'assessment-pdf'
    expected_keys = {'id', 'task', 'assessment_id'} if make_pdf else {'id', 'task'}
    if set(job) != expected_keys or (make_pdf and not is_job_id(job['assessment_id'])):
        raise ValueError('Unexpected job; nothing was run')
    summary = None
    pdf = None
    try:
        if make_pdf:
            pdf = run_pdf(job['assessment_id'])
        else:
            summary = run_task(job['id'])
        status = 'succeeded'
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f'{job["task"]} failed ({type(error).__name__}); check the local report directory.',
              file=sys.stderr, flush=True)
        status = 'failed'
    completion = {'id': job['id'], 'status': status}
    if summary is not None:
        completion['summary'] = summary
    if pdf is None:
        if link_ready is not None and not make_pdf and status == 'succeeded':
            completion['auto_pdf'] = True
        post('complete', completion)
    elif link_ready is None:
        post('complete', completion, pdf=pdf)
    else:
        response = post('complete', completion, pdf=pdf, issue_link=True)
        path = response.get('download_path') if isinstance(response, dict) else None
        if isinstance(path, str) and re.fullmatch(r'/assessment-download#[A-Za-z0-9_-]{43}', path):
            link_ready(job['assessment_id'], path)
        else:
            print('PDF uploaded, but no automatic link was returned.', file=sys.stderr, flush=True)


def assess(root, catalog, reports, job_id, *, share_summary=False):
    script = Path(__file__).resolve().with_name('project_sort.py')
    folder = reports / job_id
    folder.mkdir(mode=0o700)
    raw_output = folder / 'output.log'
    with raw_output.open('x', encoding='utf-8') as raw, (folder / 'progress.log').open('x', encoding='utf-8') as log:
        subprocess.run([sys.executable, str(script), '--root', str(root), '--descriptions', str(catalog), '--progress'],
                       stdin=subprocess.DEVNULL, stdout=raw, stderr=log, cwd=folder, check=True, timeout=3300)
    # Some PDF library diagnostics can leak to stdout ahead of the JSON.
    output = '\n'.join(line for line in raw_output.read_text(encoding='utf-8').splitlines() if not line.startswith('MuPDF error: '))
    result = json.loads(output)
    if not isinstance(result.get('suggestions'), list) or result.get('notice'):
        raise ValueError('Assessment is incomplete; see output.log')
    with (folder / 'assessment.json').open('x', encoding='utf-8') as report:
        json.dump(result, report, ensure_ascii=False, indent=2)
    raw_output.unlink()
    print(f'Assessment saved to {folder / "assessment.json"}', flush=True)
    if share_summary:
        from project_sort import load_descriptions

        try:
            names = {name: name for name in load_descriptions(catalog)}
            summary = summarize(result['suggestions'], names)
            encode_summary(summary)
        except (KeyError, TypeError, OSError, ValueError):
            print('Summary not shared: could not build a valid aggregate.', file=sys.stderr, flush=True)
        else:
            return summary


def render_pdf(reports, assessment_id):
    if not is_job_id(assessment_id):
        raise ValueError('Invalid assessment ID')
    from assessment_pdf import MAX_PDF_BYTES

    report = reports / assessment_id / 'assessment.json'
    if report.resolve(strict=True) != report or not report.is_file():
        raise ValueError('Expected a local report, not a redirected path')
    script = Path(__file__).resolve().with_name('assessment_pdf.py')
    with TemporaryDirectory() as temp:
        pdf = Path(temp) / 'assessment.pdf'
        subprocess.run([sys.executable, str(script), str(report), str(pdf)], stdin=subprocess.DEVNULL,
                       check=True, timeout=300)
        with pdf.open('rb') as output:
            content = output.read(MAX_PDF_BYTES + 1)
        if len(content) > MAX_PDF_BYTES:
            raise ValueError('PDF exceeds the upload limit')
        return content


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workspace', required=True)
    parser.add_argument('--approve', action='append', required=True, choices=['assessment', 'assessment-pdf'],
                        help='Repeat to approve assessment (samples sent to OpenAI) or assessment-pdf (full PDF uploaded to workspace)')
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--catalog', type=Path, required=True)
    parser.add_argument('--reports', type=Path, required=True)
    parser.add_argument('--share-summary', action='store_true',
                        help='Share counts by file type and catalog project (no filenames or paths)')
    parser.add_argument('--auto-pdf-link', action='store_true',
                        help='Upload full PDFs after successful assessments and print a single-use link')
    args = parser.parse_args()
    if args.auto_pdf_link and not {'assessment', 'assessment-pdf'} <= set(args.approve):
        parser.error('--auto-pdf-link requires --approve assessment and --approve assessment-pdf')
    try:
        origin = workspace_origin(args.workspace)
        root, catalog, reports = [path.expanduser().resolve() for path in (args.root, args.catalog, args.reports)]
        if not root.is_dir() or not catalog.is_file() or reports.is_relative_to(root):
            raise ValueError('Choose an existing input folder and catalog, and a report directory outside the input folder.')
        reports.mkdir(mode=0o700, parents=True, exist_ok=True)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    token = getpass('Workspace worker token: ')
    if not re.fullmatch('[0-9a-f]{64}', token):
        parser.error('Expected a 64-character lowercase hexadecimal worker token.')
    opener = build_opener(NoRedirect())

    def post(action, body, *, pdf=None, issue_link=False):
        headers = {'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'}
        payload = json.dumps(body, separators=(',', ':')).encode()
        if pdf is not None:
            headers.update({'Content-Type': 'application/pdf', 'X-FaFO-Job': body['id']})
            payload = pdf
            if issue_link:
                headers['X-FaFO-Issue-Link'] = '1'
        req = Request(f'{origin}/api/mac-worker/{action}', data=payload, headers=headers)
        with opener.open(req, timeout=10) as response:
            return json.loads(response.read(8192))

    def run_assessment(job_id):
        return assess(root, catalog, reports, job_id, share_summary=args.share_summary)

    def print_link(assessment_id, path):
        print(f'Private PDF for {assessment_id} (single use, expires in 15 minutes): {origin}{path}', flush=True)

    print('Waiting for approved jobs. Press Ctrl+C to stop.', flush=True)
    while True:
        try:
            poll(post, run_assessment if 'assessment' in args.approve else None,
                 run_pdf=(lambda assessment_id: render_pdf(reports, assessment_id))
                 if 'assessment-pdf' in args.approve else None,
                 link_ready=print_link if args.auto_pdf_link else None)
        except HTTPError as error:
            if error.code < 500:
                parser.exit(1, f'Workspace request rejected (HTTP {error.code}); check the workspace URL and token.\n')
            print(f'Workspace unavailable (HTTP {error.code}); will retry.', file=sys.stderr, flush=True)
        except (URLError, TimeoutError):
            print('Workspace unavailable; will retry.', file=sys.stderr, flush=True)
        except ValueError:
            parser.exit(1, 'Unexpected workspace response; stopped without accepting further jobs.\n')
        except KeyboardInterrupt:
            return
        try:
            time.sleep(15)
        except KeyboardInterrupt:
            return


if __name__ == '__main__':
    main()
