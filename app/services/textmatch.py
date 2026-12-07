"""Fragment matching used by the stale-output sentinel.

Real criterion: the fragment text actually appears in the produced text. Matching runs on a
normalised view of both sides so that accidental formatting differences do not hide a hit:

1. NFKC normalisation - full-width ASCII letters/digits/symbols become half-width,
2. case folding - ASCII and Latin letters compare case-insensitively,
3. every run of whitespace (space, tab, newline, ideographic space) becomes one ASCII space.

Offsets returned by ``find_fragment`` always refer to the ORIGINAL text: every original
character maps to at least one normalised character, so the caller can slice context safely.
"""
from __future__ import annotations

import unicodedata


def _fold(ch: str) -> str:
    return unicodedata.normalize("NFKC", ch).casefold()


def normalize(text: str) -> tuple[str, list[int]]:
    """Return (normalised text, index map normalised position -> original position)."""
    out: list[str] = []
    index: list[int] = []
    pending_space = False
    for pos, ch in enumerate(text):
        if ch.isspace():
            pending_space = True
            continue
        if pending_space and out:
            out.append(" ")
            index.append(max(pos - 1, 0))
        pending_space = False
        for c in _fold(ch):
            out.append(c)
            index.append(pos)
    index.append(len(text))
    return "".join(out), index


def find_fragment(fragment: str, text: str) -> tuple[int, int] | None:
    """Return (start, end) offsets in ``text`` of the first normalised match, or None."""
    if not text:
        return None
    frag_norm, _ = normalize(fragment)
    frag_norm = frag_norm.strip()
    if not frag_norm:
        return None
    text_norm, index = normalize(text)
    at = text_norm.find(frag_norm)
    if at < 0:
        return None
    start = index[at]
    end = index[min(at + len(frag_norm), len(index) - 1)]
    if end <= start:
        return None
    return start, end


def context_of(text: str, start: int, end: int, width: int) -> tuple[str, str]:
    """Text before and after a match, used when a flag is created without context."""
    return text[max(0, start - width):start], text[end:end + width]