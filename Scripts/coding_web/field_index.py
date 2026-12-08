"""Which studies have which value in which field: the paper list's field filter.

One compact entry per coding file (the distinct values of every study field and
of every result-row field), cached on the file's (mtime, size), so only the
files that changed are read again.  Reading only: nothing here writes.

The source is the reference coding (``Extraction/<Key>.json``) or, for Blind
mode, **one coder's own files** (``Codings/<Key> - <coder>.json``) and nothing
else.
"""

from __future__ import annotations

import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor

from studio_lib import _values, safe_token
from studio_state import S, log, on_reroot

#: not worth filtering on, and large
_SKIP = frozenset({"DV_Metrics", "Interventions", "source_spans", "source_span",
                   "source_quote", "source_location"})
VALUE_MAX = 160
LEVELS_MAX = 200
_WORKERS = 8

_CACHE = {}                 # path -> ((mtime_ns, size), entry)
_LOCK = threading.Lock()


@on_reroot
def _reset(_old=None, _new=None):
    with _LOCK:
        _CACHE.clear()


def _add(bucket, row):
    for name, value in row.items():
        if name in _SKIP:
            continue
        found = _values(value)
        if isinstance(value, (list, tuple)) and not found:
            found = [""]
        for v in found:
            bucket.setdefault(name, set()).add(v.strip()[:VALUE_MAX])


def entry_of(records):
    """``{"study": {field: values}, "result": {field: values}}`` of one coding."""
    study, result = {}, {}
    primary = 0
    for rec in records if isinstance(records, list) else [records]:
        if not isinstance(rec, dict):
            continue
        _add(study, rec)
        # an intervention arm may override a study field
        for arm in rec.get("Interventions") or []:
            if isinstance(arm, dict) and isinstance(arm.get("overrides"), dict):
                _add(study, arm["overrides"])
        for row in rec.get("DV_Metrics") or []:
            if isinstance(row, dict):
                _add(result, row)
                primary += str(row.get("eligible_primary")) in ("1", "True")
    return {"study": study, "result": result, "primary": primary}


def _files(source, coder):
    """``{study key: (path, stamp)}`` of the coding files of one source."""
    if source == "own":
        token = safe_token(coder) if str(coder or "").strip() else ""
        folder, suffix = S.CODINGS, f" - {token}.json".lower()
        if not token:
            return {}
    else:
        folder, suffix = S.EXTRACTION, ".json"
    keys = set(S.KEYS or ())
    out = {}
    try:
        with os.scandir(folder) as entries:
            for e in entries:
                if not e.name.lower().endswith(suffix):
                    continue
                key = e.name[: -len(suffix)]
                if key not in keys:
                    continue
                st = e.stat()
                out[key] = (e.path, (st.st_mtime_ns, st.st_size))
    except OSError:
        pass
    return out


def _read(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return entry_of(json.load(fh))
    except (OSError, ValueError) as exc:
        log(f"field filter: cannot read {path}: {exc!r}")
        return {"study": {}, "result": {}}


def index(source="reference", coder=""):
    """``{study key: entry}``; reads only the files that changed."""
    files = _files(source, coder)
    with _LOCK:
        stale = [(path, stamp) for path, stamp in files.values()
                 if (_CACHE.get(path) or (None,))[0] != stamp]
        if stale:
            with ThreadPoolExecutor(max_workers=_WORKERS) as pool:
                for (path, stamp), entry in zip(stale, pool.map(_read, [p for p, _ in stale])):
                    _CACHE[path] = (stamp, entry)
        return {key: _CACHE[path][1] for key, (path, _stamp) in files.items()}


def levels(field, kind="study", source="reference", coder=""):
    """The values of one field with the studies that have each of them.

    A study is listed under ``""`` when the field is blank (or absent) in it.
    A result field lists a study under every value one of its result rows has.
    """
    kind = "result" if kind == "result" else "study"
    data = index(source, coder)
    found = {}
    for key, entry in data.items():
        for value in entry[kind].get(field) or {""}:
            found.setdefault(value, []).append(key)
    ordered = sorted(found.items(), key=lambda kv: (kv[0] == "", -len(kv[1]), kv[0].lower()))
    return {"field": field, "kind": kind, "source": source, "studies": len(data),
            "levels": [{"value": v, "keys": sorted(keys)} for v, keys in ordered[:LEVELS_MAX]],
            "more": max(0, len(ordered) - LEVELS_MAX)}
