"""Bounded cache/compression for public source assets only, never API/private data."""
from functools import lru_cache
import gzip
import hashlib
from pathlib import Path


def accepts_gzip(header):
    explicit=None;wildcard=None
    for value in (header or '').split(','):
        parts=[p.strip() for p in value.split(';')]
        if parts[0] not in ('gzip','*'):continue
        quality=1.0
        for parameter in parts[1:]:
            if parameter.startswith('q='):
                try:quality=float(parameter[2:])
                except ValueError:quality=0.0
        if parts[0]=='gzip':explicit=quality>0
        else:wildcard=quality>0
    return explicit if explicit is not None else bool(wildcard)


@lru_cache(maxsize=32)
def _load(path,mtime,size):
    value=Path(path).read_bytes()
    if len(value)>1048576:raise ValueError('Public asset exceeds deployment budget')
    compressed=gzip.compress(value,compresslevel=6,mtime=0) if path.endswith(('.js','.css','.txt')) else None
    return value,compressed,'W/"'+hashlib.sha256(value).hexdigest()+'"'


def load(path):
    path=Path(path);stat=path.stat()
    return _load(str(path),stat.st_mtime_ns,stat.st_size)

# Deployment uploads split large JS bundles into numbered part files
# (app.js/app2.js/app3.js, ui.js/ui2.js) because of upload size limits.
# The parts are byte slices of ONE script and are NOT valid standalone
# scripts; serving them separately breaks the whole frontend (login eye,
# MFA enrolment). Reassemble them server-side into the single bundle.
_PARTS={'app.js':('app.js','app2.js','app3.js'),'ui.js':('ui.js','ui2.js')}
def load_bundle(path):
    path=Path(path);names=_PARTS.get(path.name)
    if not names:return load(path)
    parts=[path.parent/n for n in names if (path.parent/n).is_file()]
    if len(parts)<=1:return load(path)
    value=b''.join(p.read_bytes() for p in parts)
    if len(value)>1048576:raise ValueError('Public asset exceeds deployment budget')
    compressed=gzip.compress(value,compresslevel=6,mtime=0)
    return value,compressed,'W/"'+hashlib.sha256(value).hexdigest()+'"'

# --- Item 7: CDN / cache policy -------------------------------------------
# Deployment reality (vercel.json, not changed here): every path rewrites
# to the api/index.py function and static/** is bundled via includeFiles,
# so assets are NOT served as Vercel static files; the edge can only cache
# what the function's Cache-Control allows.  Current server.py headers:
#   JS/CSS (unfingerprinted names, manual ?v= tags)  no-cache + strong ETag
#   fonts (woff2, content-stable names)              public, 1y, immutable
#   og image PNG                                     public, max-age=86400
#   icons / manifest / sw.js                         no-cache
#   index.html, API JSON, logo, downloads/attachments no-store
# Encrypted/private attachments and employee photos must never get a public
# or shared-cache header: they stay no-store behind authentication, never
# on a public CDN.  cache_control() below is the single policy the parent
# can wire into server.py (outside this track's file list): fingerprinted
# asset names become immutable for a year -- safe because the name changes
# with the content -- while everything else keeps today's behaviour.
import re as _re

PRIVATE_CACHE_CONTROL = 'no-store'
IMMUTABLE_CACHE_CONTROL = 'public, max-age=31536000, immutable'
_FINGERPRINT = _re.compile(r'[.-][0-9a-f]{8,64}\.[a-z0-9]+$', _re.I)


def is_fingerprinted(path):
    """True for content-hashed names like app.9f2ac41bd3.js / app-9f2ac41b.css."""
    name = str(path).split('?', 1)[0].rsplit('/', 1)[-1]
    return bool(_FINGERPRINT.search(name))


def cache_control(path):
    """Cache-Control for a public static path; no-store for anything else."""
    clean = str(path).split('?', 1)[0]
    if not clean.startswith('/static/') and clean not in (
            '/manifest.webmanifest', '/sw.js'):
        return PRIVATE_CACHE_CONTROL  # API, logo, downloads, attachments
    if clean in ('/manifest.webmanifest', '/sw.js'):
        return 'no-cache'  # service worker/manifest must revalidate
    if is_fingerprinted(clean) or clean.endswith('.woff2'):
        return IMMUTABLE_CACHE_CONTROL
    if clean == '/static/og-lana-hr.png':
        return 'public, max-age=86400'
    return 'no-cache'  # unfingerprinted JS/CSS/icons: ETag revalidation
