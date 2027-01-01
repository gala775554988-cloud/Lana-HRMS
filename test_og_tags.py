import os
import http.client, json, struct, tempfile, threading, unittest
from html.parser import HTMLParser
from pathlib import Path
import core, og_image, server
os.environ.setdefault('MADAR_MFA_ENFORCEMENT','off')  # legacy HTTP fixture, as in test_static_security.py

ROOT = Path(server.__file__).resolve().parent
BASE = ''  # رابط لانا الجديد لم يُحسم بعد؛ الصورة نسبية
IMAGE_PATH = '/static/og-lana-hr.png'
TITLE = 'لانا HR — نظام الموارد البشرية'
DESCRIPTION = ('نظام موارد بشرية متكامل: ملفات الموظفين والحضور والإجازات '
               'والرواتب والطلبات في مكان واحد آمن، بصلاحيات دقيقة لكل دور.')


class MetaParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.meta = {}
        self.title = None
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == 'meta':
            key = a.get('property') or a.get('name')
            if key:
                self.meta[key] = a.get('content', '')
        elif tag == 'title':
            self._in_title = True

    def handle_data(self, data):
        if self._in_title:
            self.title = (self.title or '') + data

    def handle_endtag(self, tag):
        if tag == 'title':
            self._in_title = False


def parse_head(html):
    p = MetaParser()
    p.feed(html.split('</head>')[0])
    return p


class OgTagsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.old = server.DB
        server.DB = str(Path(self.tmp.name) / 'db')
        core.bootstrap(server.DB, 'operator', 'synthetic-password')
        self.http = server.ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def tearDown(self):
        self.http.shutdown(); self.http.server_close(); server.DB = self.old; self.tmp.cleanup()

    def request(self, path):
        c = http.client.HTTPConnection('127.0.0.1', self.http.server_port, timeout=5)
        try:
            c.request('GET', path); r = c.getresponse()
            return r.status, dict(r.getheaders()), r.read()
        finally:
            c.close()

    def test_index_head_carries_share_tags(self):
        html = (ROOT / 'index.html').read_text(encoding='utf-8')
        head = parse_head(html)
        self.assertEqual(head.title, 'لانا HR')
        self.assertIn('لانا HR', head.meta['description'])
        self.assertIn('نظام موارد بشرية', head.meta['description'])
        expected = {
            'og:type': 'website',
            'og:site_name': 'لانا HR',
            'og:title': TITLE,
            'og:description': DESCRIPTION,
            'og:url': BASE + '/',
            'og:image': BASE + IMAGE_PATH,
            'og:image:type': 'image/png',
            'og:image:width': '1200',
            'og:image:height': '630',
            'og:image:alt': TITLE,
            'twitter:card': 'summary_large_image',
            'twitter:title': TITLE,
            'twitter:description': DESCRIPTION,
            'twitter:image': BASE + IMAGE_PATH,
            'twitter:image:alt': TITLE,
        }
        for key, value in expected.items():
            self.assertEqual(head.meta.get(key), value, key)

    def test_share_image_embedded_at_1200x630_and_ships_in_vercel_bundle(self):
        # Embedded base64 in og_image.py (text-only snapshot push cannot
        # carry a binary PNG); no static/ file is the source of truth.
        data = og_image.OG_IMAGE_PNG
        self.assertEqual(og_image.og_image_bytes(), data)
        self.assertEqual(data[:8], b'\x89PNG\r\n\x1a\n')
        width, height = struct.unpack('>II', data[16:24])  # IHDR
        self.assertEqual((width, height), (1200, 630))
        self.assertLess(len(data), 40_000)
        self.assertFalse((ROOT / 'static' / 'og-lana-hr.png').exists())
        vercel = json.loads((ROOT / 'vercel.json').read_text(encoding='utf-8'))
        include = vercel['functions']['api/index.py']['includeFiles']
        self.assertIn('*.py', include)  # og_image.py rides the bundle

    def test_server_serves_root_and_share_image(self):
        status, headers, body = self.request('/')
        self.assertEqual(status, 200)
        self.assertIn('og:image', body.decode('utf-8'))
        status, headers, body = self.request(IMAGE_PATH)
        self.assertEqual(status, 200)
        self.assertEqual(headers['Content-Type'], 'image/png')
        self.assertEqual(headers['X-Content-Type-Options'], 'nosniff')
        self.assertEqual(headers['Cache-Control'], 'public, max-age=86400')
        self.assertEqual(int(headers['Content-Length']), len(body))
        self.assertEqual(body, og_image.OG_IMAGE_PNG)
        self.assertEqual(body[:8], b'\x89PNG\r\n\x1a\n')
        width, height = struct.unpack('>II', body[16:24])  # IHDR
        self.assertEqual((width, height), (1200, 630))
        # Allowlist stays narrow: neighbouring png names are not exposed.
        self.assertEqual(self.request('/static/og-other.png')[0], 404)


if __name__ == '__main__':
    unittest.main()
