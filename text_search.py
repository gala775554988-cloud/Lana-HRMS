"""Tolerant Arabic/Latin text normalization for search matching only.

Stored values are never rewritten; both the query and the candidate text
are folded the same way at match time: أإآ→ا, ة→ه, ى→ي, diacritics
(harakat) and tatweel removed, Arabic-Indic digits folded to ASCII, and
Latin case folded. SQL LIKE cannot do this folding, so callers scope and
filter in SQL first, then match normalized text in Python over the light
candidate columns — no schema change, fine at directory scale.
"""
import re

_FOLD = str.maketrans({
    'أ': 'ا', 'إ': 'ا', 'آ': 'ا', 'ة': 'ه', 'ى': 'ي',
    **{chr(0x660 + i): str(i) for i in range(10)},   # ٠١٢٣٤٥٦٧٨٩
    **{chr(0x6F0 + i): str(i) for i in range(10)},   # ۰۱۲۳۴۵۶۷۸۹
})
# Tatweel, harakat/tanwin/shadda and related marks, superscript alef.
_MARKS = re.compile('[\u0640\u064B-\u065F\u0670]')


def normalize(value):
    """Fold a query or candidate value for tolerant comparison."""
    return _MARKS.sub('', str(value or '')).translate(_FOLD).casefold()


def matches(query, *values):
    """True when the already-normalized query appears in any value."""
    return any(query in normalize(value) for value in values)
