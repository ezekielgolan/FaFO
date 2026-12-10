"""Workspace-side queue for fixed Mac assessment and PDF jobs."""

import argparse
from contextlib import closing
import hmac
import json
import os
from pathlib import Path
import re
import sqlite3
import time
from uuid import uuid4

from flask import Blueprint, abort, jsonify, request

from assessment_downloads import UPLOAD_TTL, init_downloads, issue_link, purge_downloads
from assessment_pdf import MAX_PDF_BYTES
from assessment_summary import MAX_SUMMARY_BYTES, encode_summary

TASKS = ('assessment', 'assessment-pdf')
LEASE_SECONDS = 3600
QUEUE_SECONDS = 86400
worker_api = Blueprint('mac_worker', __name__, url_prefix='/api/mac-worker')


def connect():
    store = Path(os.environ.get('FAFO_JOB_STORE', '/data/local-jobs'))
    store.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(store / 'jobs.sqlite3')
    db.row_factory = sqlite3.Row
    db.execute('''CREATE TABLE IF NOT EXISTS jobs (
        id TEXT PRIMARY KEY, task TEXT NOT NULL, status TEXT NOT NULL,
        deadline INTEGER NOT NULL
    )''')
    db.execute('''CREATE TABLE IF NOT EXISTS assessment_summaries (
        job_id TEXT PRIMARY KEY, summary TEXT NOT NULL
    )''')
    db.execute('''CREATE TABLE IF NOT EXISTS assessment_pdf_jobs (
        job_id TEXT PRIMARY KEY, assessment_id TEXT NOT NULL
    )''')
    init_downloads(db)
    return db


def expire(db, now):
    db.execute("UPDATE jobs SET status='expired' WHERE status IN ('queued', 'running') AND deadline <= ?", (now,))
    purge_downloads(db, now)


def enqueue(task, assessment_id=None):
    if task not in TASKS:
        raise ValueError('Unknown task')
    if (task == 'assessment-pdf') != (assessment_id is not None):
        raise ValueError('Only PDF jobs require a completed assessment ID.')
    now = int(time.time())
    with closing(connect()) as db, db:
        expire(db, now)
        if assessment_id is not None and not db.execute(
            "SELECT 1 FROM jobs WHERE id=? AND task='assessment' AND status='succeeded'", (assessment_id,)
        ).fetchone():
            raise ValueError('No completed assessment with that ID.')
        existing = db.execute('''SELECT id FROM jobs LEFT JOIN assessment_pdf_jobs ON id=job_id
                                 WHERE task=? AND assessment_id IS ? AND status IN ('queued', 'running')''',
                              (task, assessment_id)).fetchone()
        if existing:
            return existing['id']
        job_id = uuid4().hex
        db.execute("INSERT INTO jobs VALUES (?, ?, 'queued', ?)", (job_id, task, now + QUEUE_SECONDS))
        if assessment_id is not None:
            db.execute('INSERT INTO assessment_pdf_jobs VALUES (?, ?)', (job_id, assessment_id))
        return job_id


@worker_api.before_request
def authorize():
    token = os.getenv('FAFO_MAC_WORKER_TOKEN', '')
    header = request.headers.get('Authorization', '').encode()
    if not re.fullmatch('[0-9a-f]{64}', token) or not hmac.compare_digest(header, ('Bearer ' + token).encode()):
        abort(401)


@worker_api.post('/claim')
def claim():
    data = request.get_json(silent=True)
    approved = data.get('tasks') if isinstance(data, dict) else None
    if type(approved) is not list or not approved or any(task not in TASKS for task in approved):
        abort(400)
    now = int(time.time())
    with closing(connect()) as db, db:
        expire(db, now)  # Takes a write lock before reading dispatchable work.
        if db.execute("SELECT 1 FROM jobs WHERE status='running'").fetchone():
            return jsonify(job=None)
        for row in db.execute('''SELECT id, task, assessment_id FROM jobs LEFT JOIN assessment_pdf_jobs ON id=job_id
                                 WHERE status='queued' ORDER BY jobs.rowid'''):
            if row['task'] in approved:
                db.execute("UPDATE jobs SET status='running', deadline=? WHERE id=?", (now + LEASE_SECONDS, row['id']))
                return jsonify(job={key: value for key, value in dict(row).items() if value is not None})
        return jsonify(job=None)


@worker_api.post('/complete')
def complete():
    if request.mimetype == 'application/pdf':
        return complete_pdf()
    if (request.content_length or 0) > MAX_SUMMARY_BYTES + 16 * 1024:
        abort(413)
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not {'id', 'status'} <= data.keys() <= {'id', 'status', 'summary', 'auto_pdf'}:
        abort(400)
    job_id, status = data['id'], data['status']
    if not isinstance(job_id, str) or not re.fullmatch('[0-9a-f]{32}', job_id) or status not in ('succeeded', 'failed'):
        abort(400)
    auto_pdf = 'auto_pdf' in data
    if auto_pdf and (data['auto_pdf'] is not True or status != 'succeeded'):
        abort(400)
    encoded = None
    if 'summary' in data:
        if status != 'succeeded':
            abort(400)
        try:
            encoded = encode_summary(data['summary'])
        except ValueError:
            abort(400)
    now = int(time.time())
    with closing(connect()) as db, db:
        expire(db, now)
        job = db.execute("SELECT task FROM jobs WHERE id=? AND status='running'", (job_id,)).fetchone()
        if job is not None and job['task'] != 'assessment' and status == 'succeeded':
            abort(400)
        if not db.execute("UPDATE jobs SET status=? WHERE id=? AND status='running'", (status, job_id)).rowcount:
            return jsonify(error='Job is not running'), 409
        if encoded is not None:
            db.execute('INSERT INTO assessment_summaries VALUES (?, ?)', (job_id, encoded))
        if auto_pdf:
            pdf_id = uuid4().hex
            db.execute("INSERT INTO jobs VALUES (?, 'assessment-pdf', 'queued', ?)", (pdf_id, now + QUEUE_SECONDS))
            db.execute('INSERT INTO assessment_pdf_jobs VALUES (?, ?)', (pdf_id, job_id))
    return jsonify(status=status)


def complete_pdf():
    job_id = request.headers.get('X-FaFO-Job', '')
    auto_link = request.headers.get('X-FaFO-Issue-Link') == '1'
    if not re.fullmatch('[0-9a-f]{32}', job_id):
        abort(400)
    if (request.content_length or 0) > MAX_PDF_BYTES:
        abort(413)
    pdf = request.stream.read(MAX_PDF_BYTES + 1)
    if len(pdf) > MAX_PDF_BYTES:
        abort(413)
    if not pdf.startswith(b'%PDF-') or not pdf.rstrip().endswith(b'%%EOF'):
        abort(400)
    now = int(time.time())
    with closing(connect()) as db, db:
        expire(db, now)
        if not db.execute("""UPDATE jobs SET status='succeeded'
                             WHERE id=? AND task='assessment-pdf' AND status='running'""", (job_id,)).rowcount:
            return jsonify(error='PDF job is not running'), 409
        db.execute('INSERT INTO assessment_downloads (job_id, pdf, expires) VALUES (?, ?, ?)',
                   (job_id, pdf, now + UPLOAD_TTL))
        if auto_link:
            response = jsonify(status='succeeded', download_path=issue_link(db, job_id, now))
            response.headers['Cache-Control'] = 'no-store'
            return response
    return jsonify(status='succeeded')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    add = commands.add_parser('enqueue')
    add.add_argument('task', choices=TASKS)
    add.add_argument('assessment_id', nargs='?', help='Completed assessment ID for a PDF job')
    link = commands.add_parser('download-link', help='Issue a single-use URL path for a completed PDF job')
    link.add_argument('job_id')
    commands.add_parser('status')
    summary = commands.add_parser('summary', help='Read aggregate results for a completed job')
    summary.add_argument('job_id')
    args = parser.parse_args()
    if args.command == 'enqueue':
        try:
            print(enqueue(args.task, args.assessment_id))
        except ValueError as error:
            parser.exit(1, f'{error}\n')
    elif args.command == 'download-link':
        try:
            with closing(connect()) as db, db:
                path = issue_link(db, args.job_id, int(time.time()))
            print(path)
        except ValueError as error:
            parser.exit(1, f'{error}\n')
    elif args.command == 'summary':
        with closing(connect()) as db:
            row = db.execute('SELECT summary FROM assessment_summaries WHERE job_id=?', (args.job_id,)).fetchone()
        if row is None:
            parser.exit(1, 'No summary was shared for this job.\n')
        print(json.dumps(json.loads(row['summary']), ensure_ascii=False, indent=2))
    else:
        with closing(connect()) as db, db:
            expire(db, int(time.time()))
            for row in db.execute('SELECT id, task, status FROM jobs ORDER BY rowid DESC LIMIT 20'):
                print(row['id'], row['task'], row['status'])


if __name__ == '__main__':
    main()
