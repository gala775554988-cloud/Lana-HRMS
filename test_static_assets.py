"""Public-only representation caching and content negotiation regressions."""
import gzip
from pathlib import Path
import tempfile
import unittest
import static_assets

class PublicAssetTest(unittest.TestCase):
    def test_quality_and_explicit_exclusion(self):
        for header in ('gzip','br, gzip;q=0.8','*;q=1'):
            self.assertTrue(static_assets.accepts_gzip(header))
        for header in ('','br','gzip;q=0, *;q=1','gzip;q=bad','*;q=0'):
            self.assertFalse(static_assets.accepts_gzip(header))

    def test_roundtrip_etag_and_file_change(self):
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/'public.js';path.write_bytes(b'const publicAsset=true;')
            raw,encoded,etag=static_assets.load(path)
            self.assertEqual(gzip.decompress(encoded),raw)
            self.assertEqual(static_assets.load(path)[2],etag)
            path.write_bytes(b'const publicAsset=false;')
            self.assertNotEqual(static_assets.load(path)[2],etag)
            font=Path(root)/'font.woff2';font.write_bytes(b'font')
            self.assertIsNone(static_assets.load(font)[1])

    def test_bounded_asset(self):
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/'large.js';path.write_bytes(b'x'*1048577)
            with self.assertRaises(ValueError):static_assets.load(path)
