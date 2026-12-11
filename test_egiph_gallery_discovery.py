import os
import time
import unittest
from unittest.mock import patch

import egiph_gallery
from egiph_gallery import (GALLERY_URL, MEDIA, PROJECT, TITLE, NoRedirect,
                           _read, _safe_media, gallery_images,
                           parse_carousel_images, script_paths)


def bundle_of(*entries, title=TITLE, name='eg'):
    return f'x=["{MEDIA}unrelated.jpg"],{name}=[{",".join(entries)}];' \
           f'layout({{images:{name},titles:t,spinningTitle:"{title}"}});'


class FakeResponse:
    def __init__(self, data, status=200, url=GALLERY_URL):
        self.data, self.status, self._url = data, status, url

    def read(self, amount=-1):
        return self.data if amount < 0 else self.data[:amount]

    def geturl(self):
        return self._url

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeOpener:
    def __init__(self, response):
        self.response, self.urls = response, []

    def open(self, request, timeout=None):
        self.urls.append(request.full_url)
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


class ParseTests(unittest.TestCase):
    def test_reads_current_carousel_including_build_alias(self):
        images = parse_carousel_images(bundle_of(f'"{MEDIA}one.jpg"', f'"{MEDIA}two.png"', 'last')
                                       .replace('x=[', f'last="{MEDIA}last.webp",x=['))
        self.assertEqual(list(images), ['EGIPH-GALLERY-1', 'EGIPH-GALLERY-2', 'EGIPH-GALLERY-3'])
        self.assertEqual(list(images.values()), [MEDIA + 'one.jpg', MEDIA + 'two.png', MEDIA + 'last.webp'])

    def test_picks_up_changed_slides_on_each_fetch(self):
        html = '<script src="/assets/index.js"></script>'
        with patch.object(egiph_gallery, '_read', side_effect=[
            html, bundle_of(f'"{MEDIA}a.png"'), html, bundle_of(f'"{MEDIA}a.png"', f'"{MEDIA}b.png"')
        ]):
            first = gallery_images()
            second = gallery_images()
        self.assertEqual(len(first), 1)
        self.assertEqual(list(second.values()), [MEDIA + 'a.png', MEDIA + 'b.png'])

    def test_rejects_urls_outside_the_public_media_prefix(self):
        foreign = ['https://another.example/file.png', 'https://media.base44.com/images/private/x.png',
                   MEDIA.replace('https://', 'http://') + 'one.png', MEDIA + 'one.png?x=1',
                   MEDIA + 'one.png#frag', MEDIA + 'sub/one.png', MEDIA + '..%2fsecret.png',
                   MEDIA + '..%2F..%2fsecret.png', MEDIA + '%2e%2e/secret.png', MEDIA + 'a\\b.png',
                   MEDIA + 'one.svg', MEDIA + 'one.png/../two.png', 'file:///etc/passwd',
                   MEDIA + 'one.png\n']
        for url in foreign:
            with self.subTest(url=url), self.assertRaises(ValueError):
                parse_carousel_images(bundle_of(f'"{url}"'))
            with self.subTest(url=url, where='alias'), self.assertRaises(ValueError):
                parse_carousel_images(bundle_of('last').replace('x=[', f'last="{url}",x=['))

    def test_rejects_alias_that_does_not_resolve_uniquely(self):
        resolved = bundle_of('last').replace('x=[', f'last="{MEDIA}a.png",x=[')
        self.assertEqual(list(parse_carousel_images(resolved).values()), [MEDIA + 'a.png'])
        with self.assertRaises(ValueError):
            parse_carousel_images(bundle_of('last'))
        ambiguous = bundle_of('last') + f';last="{MEDIA}a.png";last="{MEDIA}b.png"'
        with self.assertRaises(ValueError):
            parse_carousel_images(ambiguous)

    def test_rejects_unexpected_expressions_and_counts(self):
        with self.assertRaises(ValueError):
            parse_carousel_images(bundle_of('make("x")'))
        with self.assertRaises(ValueError):
            parse_carousel_images(bundle_of(f'"{MEDIA}a.png"', f'"{MEDIA}a.png"'))
        with self.assertRaises(ValueError):
            parse_carousel_images(bundle_of(*[f'"{MEDIA}{i}.png"' for i in range(41)]))
        with self.assertRaises(ValueError):
            parse_carousel_images(bundle_of(f'"{MEDIA}a.png"', title='SOME OTHER CAROUSEL'))

    def test_rejects_missing_or_duplicated_carousel(self):
        with self.assertRaises(ValueError):
            parse_carousel_images(f'eg=["{MEDIA}a.png"];')
        duplicated = bundle_of(f'"{MEDIA}a.png"') + bundle_of(f'"{MEDIA}b.png"')
        with self.assertRaises(ValueError):
            parse_carousel_images(duplicated)
        with self.assertRaises(ValueError):
            parse_carousel_images(bundle_of(f'"{MEDIA}a.png"') + f'eg=["{MEDIA}b.png"];')
        for value in (None, b'bytes', ''):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_carousel_images(value)


class SafeMediaTests(unittest.TestCase):
    def test_accepts_only_direct_public_media(self):
        self.assertEqual(_safe_media(MEDIA + '76bfa7968_AdobeScanJun2720261_Page_01.png'),
                         MEDIA + '76bfa7968_AdobeScanJun2720261_Page_01.png')
        self.assertEqual(_safe_media(MEDIA + '574748ec89c23d926c4eedec9d86a96d_aliendonkey.png'),
                         MEDIA + '574748ec89c23d926c4eedec9d86a96d_aliendonkey.png')
        for url in (None, 7, '', ' ' + MEDIA + 'a.png', MEDIA, MEDIA + 'a.txt',
                    'https://egiph.com/about/gallery', MEDIA + '../a.png'):
            with self.subTest(url=url):
                self.assertIsNone(_safe_media(url))


class ScriptTests(unittest.TestCase):
    def test_only_same_origin_build_scripts(self):
        html = ('<script src="https://www.googletagmanager.com/gtag/js?id=G-1"></script>'
                '<script src="/assets/index-C0S3t9KU.js"></script>'
                '<script src="https://egiph.com/assets/other-abc.js"></script>'
                '<script src="https://evil.example/assets/x.js"></script>'
                '<script src="//evil.example/assets/y.js"></script>'
                '<script src="/assets/../secret.js"></script>'
                '<script src="/assets/..%2fsecret.js"></script>'
                '<script src="/other/x.js"></script>'
                '<script src="/assets/index-C0S3t9KU.js"></script>')
        self.assertEqual(script_paths(html), ['/assets/index-C0S3t9KU.js', '/assets/other-abc.js'])

    def test_script_list_is_bounded(self):
        html = ''.join(f'<script src="/assets/s{i}.js"></script>' for i in range(9))
        self.assertEqual(len(script_paths(html)), egiph_gallery.MAX_SCRIPTS)


class ReadTests(unittest.TestCase):
    def test_bounds_size_status_and_directness(self):
        deadline = time.monotonic() + egiph_gallery.DEADLINE
        self.assertEqual(_read(FakeOpener(FakeResponse(b'ok')), GALLERY_URL, 10, deadline), 'ok')
        for response in (FakeResponse(b'x' * 11), FakeResponse(b'ok', status=302),
                         FakeResponse(b'ok', url='https://evil.example/x')):
            with self.subTest(response=vars(response)):
                with self.assertRaises(ValueError):
                    _read(FakeOpener(response), GALLERY_URL, 10, deadline)
        with self.assertRaises(ValueError):
            _read(FakeOpener(FakeResponse(b'ok')), GALLERY_URL, 10, time.monotonic() - 1)

    def test_redirects_are_refused(self):
        self.assertIsNone(NoRedirect().redirect_request(None, None, 302, 'Found', {}, 'https://evil.example/'))
        opener = egiph_gallery.build_opener(NoRedirect())
        self.assertTrue(any(isinstance(handler, NoRedirect) for handler in opener.handlers))


class GalleryImagesTests(unittest.TestCase):
    def test_fails_closed_when_fetch_fails(self):
        for error in (OSError('down'), ValueError('changed'), egiph_gallery.URLError('dns')):
            with self.subTest(error=error), patch.object(egiph_gallery, '_read', side_effect=error):
                self.assertEqual(gallery_images(), {})

    def test_fails_closed_when_carousel_is_missing_or_changed(self):
        html = '<script src="/assets/index-abc.js"></script>'
        for bundle in ('nothing here', bundle_of(f'"{MEDIA}a.png"', title='RENAMED CAROUSEL'),
                       bundle_of('"https://another.example/file.png"')):
            with self.subTest(bundle=bundle), \
                    patch.object(egiph_gallery, '_read', side_effect=[html, bundle]) as read:
                self.assertEqual(gallery_images(), {})
                read.assert_called()

    def test_reads_only_the_bundle_that_declares_the_carousel(self):
        html = ('<script src="/assets/index-abc.js"></script>'
                '<script src="/assets/index-def.js"></script>')
        bundle = bundle_of(f'"{MEDIA}one.jpg"', 'last').replace('x=[', f'last="{MEDIA}last.png",x=[')
        with patch.object(egiph_gallery, '_read', side_effect=[html, 'no carousel', bundle]) as read:
            self.assertEqual(gallery_images(), {'EGIPH-GALLERY-1': MEDIA + 'one.jpg',
                                                'EGIPH-GALLERY-2': MEDIA + 'last.png'})
        self.assertEqual([call.args[1] for call in read.call_args_list],
                         [GALLERY_URL, 'https://egiph.com/assets/index-abc.js',
                          'https://egiph.com/assets/index-def.js'])
        self.assertEqual([call.args[2] for call in read.call_args_list],
                         [egiph_gallery.HTML_LIMIT, egiph_gallery.BUNDLE_LIMIT, egiph_gallery.BUNDLE_LIMIT])


@unittest.skipUnless(os.environ.get('EGIPH_GALLERY_LIVE') == '1',
                     'set EGIPH_GALLERY_LIVE=1 to check the published carousel')
class LiveTests(unittest.TestCase):
    def test_live_carousel_is_discovered(self):
        images = gallery_images()
        self.assertTrue(images, 'published carousel was not discovered')
        self.assertLessEqual(len(images), egiph_gallery.MAX_IMAGES)
        self.assertEqual(list(images), [f'EGIPH-GALLERY-{i}' for i in range(1, len(images) + 1)])
        self.assertEqual(len(set(images.values())), len(images))
        for url in images.values():
            self.assertEqual(_safe_media(url), url)
        print(f'\nLive carousel: {len(images)} slides')
        for label, url in images.items():
            print(f'  {label}: {url.rsplit("/", 1)[-1]}')


if __name__ == '__main__':
    unittest.main()
