"""Workspace-side queue for fixed, read-only Mac jobs."""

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
    return db


def expire(db, now):
    db.execute("UPDATE jobs SET status='expired' WHERE status IN ('queued', 'running') AND deadline <= ?", (now,))


def enqueue(task):
    if task not in TASKS:
        raise ValueError('Unknown task')
    now = int(time.time())
    with closing(connect()) as db, db:
        expire(db, now)
        existing = db.execute("SELECT id FROM jobs WHERE task=? AND status IN ('queued', 'running')", (task,)).fetchone()
        if existing:
            return existing['id']
        job_id = uuid4().hex
        db.execute("INSERT INTO jobs VALUES (?, ?, 'queued', ?)", (job_id, task, now + QUEUE_SECONDS))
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
        for row in db.execute("SELECT id, task FROM jobs WHERE status='queued' ORDER BY rowid"):
            if row['task'] in approved:
                db.execute("UPDATE jobs SET status='running', deadline=? WHERE id=?", (now + LEASE_SECONDS, row['id']))
                return jsonify(job=dict(row))
        return jsonify(job=None)


@worker_api.post('/complete')
def complete():
    if (request.content_length or 0) > MAX_SUMMARY_BYTES + 16 * 1024:
        abort(413)
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or set(data) not in ({'id', 'status'}, {'id', 'status', 'summary'}):
        abort(400)
    job_id, status = data['id'], data['status']
    if not isinstance(job_id, str) or not re.fullmatch('[0-9a-f]{32}', job_id) or status not in ('succeeded', 'failed'):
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
        if not db.execute("UPDATE jobs SET status=? WHERE id=? AND status='running'", (status, job_id)).rowcount:
            return jsonify(error='Job is not running'), 409
        if encoded is not None:
            db.execute('INSERT INTO assessment_summaries VALUES (?, ?)', (job_id, encoded))
    return jsonify(status=status)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    add = commands.add_parser('enqueue')
    add.add_argument('task', choices=TASKS)
    commands.add_parser('status')
    summary = commands.add_parser('summary', help='Read aggregate results for a completed job')
    summary.add_argument('job_id')
    args = parser.parse_args()
    if args.command == 'enqueue':
        print(enqueue(args.task))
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
