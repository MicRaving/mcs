"""Names the owner should not have to invent: usernames and coding tags.

An invitation asks for one thing, the person's name.  The **username** (sign-in
on a server, app identity on a share link) and the **coding tag** (the suffix of
that person's files, ``Codings/<Key> - <Tag>.json``) are derived from it here.
Stdlib only; shared by the desktop client and the server.
"""

from __future__ import annotations

import re
import unicodedata

from .protocol import AI_ROUTE_TAGS

_FOLD = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss", "ø": "o", "æ": "ae",
                       "ł": "l", "đ": "d", "Ä": "Ae", "Ö": "Oe", "Ü": "Ue", "Ø": "O",
                       "Æ": "Ae", "Ł": "L", "Đ": "D"})


def ascii_fold(text: str) -> str:
    """``"Jürgen Šafařík"`` -> ``"Juergen Safarik"``."""
    folded = str(text or "").translate(_FOLD)
    folded = unicodedata.normalize("NFKD", folded)
    return "".join(c for c in folded if not unicodedata.combining(c))


def slug_username(display_name: str, taken=(), limit: int = 24) -> str:
    """A username made from a name, never equal to one in *taken*."""
    used = {str(t or "").strip().lower() for t in (taken or ())}
    base = re.sub(r"\s+", ".", ascii_fold(display_name).strip().lower())
    base = re.sub(r"[^a-z0-9_.-]+", "", base).strip(".-_")[:limit] or "coder"
    candidate, n = base, 1
    while candidate in used:
        n += 1
        suffix = str(n)
        candidate = base[: max(1, limit - len(suffix))] + suffix
    return candidate


def pick_tag(display_name: str, used=()) -> str:
    """A short coding tag for a person: initials, unique in the project.

    *used* are the tags of other members **and** of files already in the
    project: a new person must never be handed the tag (and with it the write
    access to the files) of an earlier coder or of an AI route.
    """
    taken = {str(t or "").strip().upper() for t in (used or ())} | set(AI_ROUTE_TAGS)
    words = [w for w in re.split(r"[^A-Za-z0-9]+", ascii_fold(display_name).upper()) if w]
    if not words:
        words = ["CODER"]
    first, last = words[0], words[-1]
    if len(words) == 1:
        cands = [first[:2], first[:3], first[:4]]
    else:
        cands = [first[0] + last[0], first[0] + last[:2], first[:2] + last[:1],
                 first[:2] + last[:2], first[0] + last[:3]]
    cands = [c for c in cands if len(c) >= 2] or [(first + "X")[:2]]
    for cand in cands:
        if cand not in taken:
            return cand
    n = 2
    while f"{cands[0]}{n}" in taken:
        n += 1
    return f"{cands[0]}{n}"


__all__ = ["ascii_fold", "pick_tag", "slug_username"]
