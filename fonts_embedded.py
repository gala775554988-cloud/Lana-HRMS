"""IBM Plex Sans Arabic woff2 (OFL) embedded as base64.

Vercel function bundling drops binary files under static/, so the
server serves the fonts from here; copies also live in static/fonts.
Split into modules so each file stays uploadable.
"""
import base64

import fonts_ar400
import fonts_ar600
import fonts_latin

FONTS = {**fonts_ar400.FONTS, **fonts_ar600.FONTS, **fonts_latin.FONTS}


def font_bytes(name):
    data = FONTS.get(name)
    return base64.b64decode(data) if data else None
