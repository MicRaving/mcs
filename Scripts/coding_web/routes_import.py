"""Import records into the abstract list ("Import records" on Screening).

``POST /api/records/preview``       a file (multipart ``file``) or an earlier
                                    upload (``token``) with a column mapping:
                                    what would be imported.  Writes nothing.
``POST /api/records/import``        append it, in the background.
``GET  /api/records/import/status``

The reading and writing is :mod:`record_import`.  In an online project only the
owner imports: the record list is the owner's file.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid

from flask import Blueprint, jsonify, request

import master_job
import record_import as RI
import screening_lib as SL
from studio_state import S, log

bp = Blueprint("records", __name__)

MAX_BYTES = 300 * 1024 * 1024
SAMPLE = 8

_LOCK = threading.Lock()
_STATUS = {"running": False, "ok": None, "error": "", "added": 0, "skipped": 0,
           "archive": "", "name": ""}

_TARGET_TEXT = {
    "base": "They are added to Project/master_base.xlsx and the master workbook is rebuilt. "
            "The previous files are kept in archive/record_imports/.",
    "master": "They are added to master_dataset.xlsx. "
              "The previous file is kept in archive/record_imports/.",
    "new": "This starts the record list of the project (Project/master_base.xlsx).",
    "locked": "The record list of this project is managed by its owner.",
}


def _fail(message, status=400):
    return jsonify({"ok": False, "error": message}), status


def _blocked():
    """Why this session may not import ("" = it may)."""
    if not S.ROOT:
        return "Open a project first."
    if S.online and not master_job._may_compile():
        return "Only the project owner can import records."
    return ""


def _fetch_list():
    """Online: the record files must be local before they are read or replaced."""
    if not S.online:
        return ""
    for rel in (("Project", "master_base.xlsx"), ("master_dataset.xlsx",),
                ("Project", "master_records.csv.gz")):
        path = os.path.join(S.ROOT, *rel)
        S.ensure_local(path)
        if not os.path.isfile(path) and S.exists(path) and rel[-1] != "master_records.csv.gz":
            return (f"{'/'.join(rel)} of this online project is not downloaded yet. "
                    "Try again when the sync has finished.")
    return ""


def _folder():
    path = os.path.join(S.TEMP, "record_imports")
    os.makedirs(path, exist_ok=True)
    return path


def _store(upload):
    """Keep an upload for the preview -> import round trip; old ones are removed."""
    folder = _folder()
    for name in os.listdir(folder):
        path = os.path.join(folder, name)
        try:
            if time.time() - os.path.getmtime(path) > 86400:
                os.remove(path)
        except OSError:
            pass
    token = uuid.uuid4().hex
    name = os.path.basename(str(upload.filename or "records").replace("\\", "/"))
    upload.save(os.path.join(folder, token + ".bin"))
    with open(os.path.join(folder, token + ".json"), "w", encoding="utf-8") as fh:
        json.dump({"name": name}, fh)
    return token


def _load(token):
    if not re.fullmatch(r"[0-9a-f]{32}", str(token or "")):
        raise RI.ImportError_("Choose the file again.")
    folder = _folder()
    try:
        with open(os.path.join(folder, token + ".bin"), "rb") as fh:
            data = fh.read()
        with open(os.path.join(folder, token + ".json"), encoding="utf-8") as fh:
            name = json.load(fh)["name"]
    except (OSError, ValueError, KeyError) as exc:
        raise RI.ImportError_("Choose the file again.") from exc
    return data, name


def _mapping(value):
    if isinstance(value, str) and value.strip():
        try:
            value = json.loads(value)
        except ValueError:
            return None
    return value if isinstance(value, dict) else None


def _read(token, mapping):
    """``(parsed, name, flags, existing)`` of one stored upload."""
    data, name = _load(token)
    parsed = RI.parse(data, name, mapping)
    index = SL.screening_index()
    existing = index["rows"] if index["available"] else []
    if not index["available"] and RI.target(S.ROOT)[0] not in ("new", "locked"):
        raise RI.ImportError_("The current record list cannot be read, so nothing can be "
                              f"added to it: {index['error']}")
    flags = RI.mark_duplicates(parsed["records"], existing)
    return parsed, name, flags, len(existing)


@bp.post("/api/records/preview")
def api_records_preview():
    why = _blocked() or _fetch_list()
    if why:
        return _fail(why, 403)
    if (request.content_length or 0) > MAX_BYTES:
        return _fail("The file is larger than 300 MB. Export it in parts.", 413)
    upload = request.files.get("file")
    body = request.form if upload is not None else (request.get_json(silent=True) or {})
    try:
        token = _store(upload) if upload is not None else body.get("token")
        parsed, name, flags, existing = _read(token, _mapping(body.get("mapping")))
    except RI.ImportError_ as exc:
        return _fail(str(exc))
    kind = RI.target(S.ROOT)[0]
    return jsonify({
        "ok": True, "token": token, "name": name,
        "format": parsed["format"], "label": parsed["label"],
        "fields": list(RI.FIELDS), "columns": parsed["columns"], "mapping": parsed["mapping"],
        "total": len(parsed["records"]),
        "duplicates": {"project": flags.count("project"), "file": flags.count("file")},
        "sample": [dict(rec, abstract=rec["abstract"][:240], duplicate=flag)
                   for rec, flag in list(zip(parsed["records"], flags))[:SAMPLE]],
        "warnings": parsed["warnings"], "existing": existing,
        "target": kind, "target_text": _TARGET_TEXT[kind],
    })


def _worker(root, records, name, keys, skipped):
    try:
        out = RI.append_records(root, records, name, keys)
        _STATUS.update(ok=True, added=out["added"], archive=out["archive"], skipped=skipped)
        log(f"records imported: {out['added']} from {name} ({skipped} duplicates skipped)")
    except PermissionError as exc:
        _STATUS.update(ok=False, error=f"A file is open in another program (Excel?): {exc}")
    except Exception as exc:  # noqa: BLE001 - report it, never leave "running" on
        _STATUS.update(ok=False, error=str(exc))
        log(f"record import failed: {exc!r}")
    finally:
        _STATUS["running"] = False


@bp.post("/api/records/import")
def api_records_import():
    why = _blocked() or _fetch_list()
    if why:
        return _fail(why, 403)
    body = request.get_json(silent=True) or {}
    duplicates = body.get("duplicates") or "skip"
    if duplicates not in ("skip", "keep"):
        return _fail("duplicates must be 'skip' or 'keep'")
    if RI.target(S.ROOT)[0] == "locked":
        return _fail(_TARGET_TEXT["locked"], 403)
    with _LOCK:
        if _STATUS["running"]:
            return _fail("An import is already running.", 409)
        try:
            parsed, name, flags, _existing = _read(body.get("token"),
                                                   _mapping(body.get("mapping")))
        except RI.ImportError_ as exc:
            return _fail(str(exc))
        records = [r for r, flag in zip(parsed["records"], flags)
                   if duplicates == "keep" or not flag]
        if not records:
            return _fail("There is nothing new to import.")
        _STATUS.update(running=True, ok=None, error="", added=0, skipped=0, archive="",
                       name=name)
    keys = [c["key"] for c in SL.screening_criteria()]
    threading.Thread(target=_worker, daemon=True, name="record-import",
                     args=(S.ROOT, records, name, keys,
                           len(parsed["records"]) - len(records))).start()
    return jsonify({"ok": True, "running": True, "records": len(records)})


@bp.get("/api/records/import/status")
def api_records_import_status():
    return jsonify(_STATUS)
