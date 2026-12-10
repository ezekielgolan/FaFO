"""Short-lived, single-use delivery for Mac assessment PDFs."""

from contextlib import closing
from hashlib import sha256
import re
from secrets import token_urlsafe
import time

from flask import Blueprint, Response, abort, render_template, request

UPLOAD_TTL = 3600
LINK_TTL = 900


def init_downloads(db):
    db.execute('PRAGMA secure_delete = ON')
    db.execute('''CREATE TABLE IF NOT EXISTS assessment_downloads (
        job_id TEXT PRIMARY KEY, pdf BLOB NOT NULL, expires INTEGER NOT NULL,
        token_hash TEXT UNIQUE
    )''')


def purge_downloads(db, now):
    db.execute('DELETE FROM assessment_downloads WHERE expires <= ?', (now,))


def issue_link(db, job_id, now):
    token = token_urlsafe(32)
    digest = sha256(token.encode()).hexdigest()
    result = db.execute('''UPDATE assessment_downloads SET token_hash=?, expires=min(expires, ?)
                           WHERE job_id=? AND expires>? AND token_hash IS NULL''',
                        (digest, now + LINK_TTL, job_id, now))
    if not result.rowcount:
        raise ValueError('No unissued PDF download is available for that job.')
    return f'/assessment-download#{token}'


def download_blueprint(connect):
    downloads = Blueprint('assessment_downloads', __name__)

    @downloads.after_request
    def private_headers(response):
        response.headers['Cache-Control'] = 'no-store'
        response.headers['Referrer-Policy'] = 'no-referrer'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        return response

    @downloads.route('/assessment-download', methods=['GET', 'POST'])
    def download():
        if request.method != 'POST':
            return render_template('assessment_download.html')
        token = request.stream.read(44)
        if not re.fullmatch(rb'[A-Za-z0-9_-]{43}', token):
            abort(410)
        now = int(time.time())
        with closing(connect()) as db, db:
            # A write lock covers both the lookup and deletion, including concurrent requests.
            purge_downloads(db, now)
            digest = sha256(token).hexdigest()
            result = db.execute('SELECT pdf FROM assessment_downloads WHERE token_hash=?', (digest,)).fetchone()
            if result is not None:
                db.execute('DELETE FROM assessment_downloads WHERE token_hash=?', (digest,))
        if result is None:
            abort(410)
        return Response(result['pdf'], mimetype='application/pdf', headers={
            'Content-Disposition': 'attachment; filename="FaFO-assessment.pdf"',
        })

    return downloads
