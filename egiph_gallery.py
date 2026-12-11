"""Discover the public Anna Angelis reference images from the published EGIPH carousel.

This module is read-only.  It fetches the published gallery page from the known
EGIPH host, scans the one script bundle that declares the carousel named
``ANNA ANGELIS - ORIGINAL AND DERIVATIVE WORKS``, and reads the *current* direct
image URLs out of that bundle.  Nothing is ever read from a URL supplied by a
file being assessed, no redirect is followed, every URL must sit under the known
public media prefix, and every failure returns ``{}`` so Office Art stays
unassigned instead of guessing.
"""
import http.client
import json
import re
import time
from urllib.error import URLError
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

GALLERY_URL = 'https://egiph.com/about/gallery'
HOST = 'egiph.com'
PROJECT = 'Anna Angelis - Office Art'
MEDIA = 'https://media.base44.com/images/public/69cdfb6103a7c5762e21fcc0/'
MEDIA_HOST = 'media.base44.com'
TITLE = 'ANNA ANGELIS - ORIGINAL AND DERIVATIVE WORKS'

HTML_LIMIT = 1024 * 1024
BUNDLE_LIMIT = 8 * 1024 * 1024
MAX_SCRIPTS = 5
MAX_IMAGES = 40
TIMEOUT = 8
DEADLINE = 30
USER_AGENT = 'FaFO-OfficeArt/1.0 (public carousel discovery)'

IDENT = r'[A-Za-z_$][\w$]*'
# A same-origin build asset.  The class excludes '/', '\\', '%' and ':', so an
# encoded or plain traversal cannot be expressed as a script path.
ASSET = re.compile(r'/assets/[A-Za-z0-9_][A-Za-z0-9_.-]*\.js')
SCRIPT_SRC = re.compile(r'<script\b[^>]*\bsrc\s*=\s*["\']([^"\']+)["\']', re.I)
# A direct media file name.  '%' is deliberately excluded: percent-encoded
# traversal (e.g. %2e%2e%2f) can never be written with this class.
MEDIA_NAME = re.compile(r'[A-Za-z0-9_-][A-Za-z0-9_.-]*\.(?:jpe?g|png|webp)', re.I)
QUOTED = re.compile(r'"([^"\\]{1,512})"')


class NoRedirect(HTTPRedirectHandler):
    """Refuse every redirect: only the exact published URLs may be read."""
    def redirect_request(self, *args, **kwargs):
        return None


def _safe_media(url):
    """Return ``url`` only when it is a plain direct image under the public prefix."""
    if not isinstance(url, str) or not url or url != url.strip():
        return None
    if any(char in url for char in '\\<>"\'?#%'):
        return None
    parts = urlparse(url)
    if parts.scheme != 'https' or parts.netloc != MEDIA_HOST:
        return None
    if parts.params or parts.query or parts.fragment:
        return None
    if not url.startswith(MEDIA):
        return None
    name = url[len(MEDIA):]
    if not name or '..' in name or '/' in name:
        return None
    if not MEDIA_NAME.fullmatch(name):
        return None
    return url


def _read(opener, url, limit, deadline):
    """Fetch one published asset with a byte ceiling and an overall deadline."""
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise ValueError('Published asset fetch timed out')
    request = Request(url, headers={'User-Agent': USER_AGENT,
                                    'Accept': 'text/html,application/javascript,text/javascript'})
    with opener.open(request, timeout=min(TIMEOUT, remaining)) as response:
        if response.status != 200 or response.geturl() != url:
            raise ValueError('Published asset was not served directly')
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError('Published asset over size limit')
    return data.decode('utf-8')


def script_paths(html):
    """Return the same-origin build scripts declared by the gallery page."""
    paths = []
    for source in SCRIPT_SRC.findall(html):
        source = source.strip()
        if source.startswith('https://' + HOST + '/'):
            source = source[len('https://' + HOST):]
        elif '://' in source or source.startswith('//') or not source.startswith('/'):
            continue
        if not ASSET.fullmatch(source) or '..' in source or '%' in source:
            continue
        if source not in paths:
            paths.append(source)
    return paths[:MAX_SCRIPTS]


def parse_carousel_images(bundle):
    """Extract the current carousel image URLs from the published bundle.

    Raises ``ValueError`` unless exactly one carousel with the expected title is
    found and every entry resolves to a unique direct public media URL.
    """
    if not isinstance(bundle, str) or not bundle:
        raise ValueError('Published bundle must be nonempty text')
    calls = re.findall(r'\bimages\s*:\s*(' + IDENT + r')\s*,[^{}]{0,350}?'
                       r'\bspinningTitle\s*:\s*"' + re.escape(TITLE) + '"', bundle)
    if len(calls) != 1:
        raise ValueError('Published carousel not uniquely identified')
    arrays = re.findall(r'(?<![\w$])' + re.escape(calls[0]) + r'\s*=\s*\[([^\[\]]{1,20000})\]', bundle)
    if len(arrays) != 1:
        raise ValueError('Published carousel image list not uniquely identified')
    images = []
    items = arrays[0].strip().removesuffix(',').split(',')
    if len(items) > MAX_IMAGES:
        raise ValueError('Unexpected carousel image count')
    for item in items:
        token = item.strip()
        if not token:
            raise ValueError('Unexpected carousel image expression')
        direct = QUOTED.fullmatch(token)
        if direct:
            url = _safe_media(direct[1])
            if url is None:
                raise ValueError('Carousel image is not a direct public media URL')
            images.append(url)
            continue
        if not re.fullmatch(IDENT, token):
            raise ValueError('Unexpected carousel image expression')
        # A build-time alias, e.g. ``last="https://media.../last.png"``.
        aliases = re.findall(r'(?<![\w$])' + re.escape(token) + r'\s*=\s*"([^"\\]{1,512})"', bundle)
        if len(aliases) != 1:
            raise ValueError('Carousel image URL not uniquely identified')
        url = _safe_media(aliases[0])
        if url is None:
            raise ValueError('Carousel image is not a direct public media URL')
        images.append(url)
    if not 1 <= len(images) <= MAX_IMAGES:
        raise ValueError('Unexpected carousel image count')
    if len(set(images)) != len(images):
        raise ValueError('Duplicate carousel image URLs')
    return dict((f'EGIPH-GALLERY-{index}', url) for index, url in enumerate(images, 1))


def gallery_images():
    """Return ``{'EGIPH-GALLERY-n': direct public image URL}``; ``{}`` means fail closed."""
    opener = build_opener(NoRedirect())
    deadline = time.monotonic() + DEADLINE
    try:
        html = _read(opener, GALLERY_URL, HTML_LIMIT, deadline)
        for path in script_paths(html):
            bundle = _read(opener, 'https://' + HOST + path, BUNDLE_LIMIT, deadline)
            if TITLE in bundle:
                return parse_carousel_images(bundle)
    except (OSError, URLError, ValueError, http.client.HTTPException):
        pass
    return {}


if __name__ == '__main__':
    print(json.dumps(gallery_images(), indent=2))
