"""The Screening tab's "Recall check": a blind human check of what the abstract screener excluded.

``Scripts/screening_recall_audit.py`` builds ``Results/screening_recall_list.json`` (records the
screener excluded: the top-ranked ones, a random sample, and every one excluded on a single
criterion alone).  Here a person answers include / unsure / exclude for each, and the owner sees
the miss rate.

* **Blind:** a screener gets the records in their own random order, with no rank, score,
  stratum or screener verdict.  Those leave this module only through :func:`api_recall_results`,
  which is for the project owner.
* **Stored apart:** answers go to ``Screening/recall - <Tag>.json`` (one file per person,
  ``{record id: {verdict, reason, coder, saved_at}}``).  The name follows the full-text files
  (``fulltext - <Tag>.json``): the protocol knows it as the person's own abstract-stage file,
  while the compiler, the agreement tab and the overview skip it, so it can never end up in
  the master or in a screening count, and the AI verdict is never touched.
* **Online:** the list is a ``Results/screening_recall_*`` file, hidden while abstract
  screening is blinded.  Until the owner ends the blinding, only the owner has the check;
  afterwards every screener gets it.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
from datetime import datetime

from flask import Blueprint, jsonify, request

import screening_recall_audit as RA
from studio_lib import atomic_replace, safe_token
from studio_state import S

bp = Blueprint("recall", __name__)

VERDICTS = ("include", "unsure", "exclude")
REASON_MAX = 1000
_LOCK = threading.RLock()
_LIST = {"stamp": None, "data": None}


def _results(name):
    return S.ensure_local(os.path.join(S.ROOT, "Results", name))


def _is_owner():
    """A local project belongs to its user; online only the owner is one."""
    if not S.online:
        return True
    try:
        from routes_online import current_store

        store = current_store()
        return store is not None and (store.me() or {}).get("role") == "owner"
    except Exception:  # noqa: BLE001
        return False


def _check_list():
    """The built list (``None`` when the owner has not built it, or it is hidden)."""
    path = _results(RA.LIST)
    try:
        st = os.stat(path)
    except OSError:
        return None
    stamp = (path, st.st_size, st.st_mtime_ns)
    with _LOCK:
        if _LIST["stamp"] != stamp:
            try:
                with open(path, encoding="utf-8") as fh:
                    data = json.load(fh)
            except (OSError, ValueError):
                return None
            data["by_id"] = {r["record_id"]: r for r in data.get("records") or []}
            _LIST.update(stamp=stamp, data=data)
        return _LIST["data"]


def _file(coder):
    return os.path.join(S.SCREENING, f"{RA.RECALL_PREFIX}{safe_token(coder)}.json")


def _answers(coder, strict=False):
    """The person's answers.  *strict*: ``None`` when the file exists but cannot be read
    (a writer must never replace a file it could not read)."""
    try:
        with open(_file(coder), encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        return None if strict else {}
    return data if isinstance(data, dict) else ({} if not strict else None)


def _coder():
    return (request.args.get("coder") or "").strip()


def _order(coder, records):
    """The records in this person's own random order (stable for them)."""
    salt = safe_token(coder).lower()
    return sorted(records, key=lambda r: hashlib.sha1(
        f"{salt}|{r['record_id']}".encode("utf-8")).hexdigest())


def _unavailable():
    owner = _is_owner()
    why = ("The Recall check has not been built for this project yet. "
           "Run python Scripts/screening_recall_audit.py")
    if S.online and not owner:
        why = ("The Recall check is not available to you yet: the owner has not built it, "
               "or abstract screening is still blinded. It opens when the owner ends the blinding.")
    return {"available": False, "owner": owner, "why": why}


def _screener(data):
    return str(data.get("screener") or "OG")


def _may_check(coder, data):
    if not coder:
        return "Enter your coder name first."
    if coder.strip().lower() == _screener(data).lower():
        return f"{_screener(data)} is the screener being checked; pick your own name."
    return ""


@bp.get("/api/recall/status")
def api_recall_status():
    data = _check_list()
    if data is None:
        return jsonify(_unavailable())
    coder = _coder()
    mine = _answers(coder) if coder else {}
    ids = data["by_id"]
    return jsonify({
        "available": True, "owner": _is_owner(), "total": len(ids),
        "checked": sum(1 for uid in mine if uid in ids), "coder": coder,
        "problem": _may_check(coder, data) if coder else "",
        "raters": sorted(RA.recall_files(S.ROOT)) if _is_owner() else []})


@bp.get("/api/recall/list")
def api_recall_list():
    data = _check_list()
    if data is None:
        return jsonify({**_unavailable(), "rows": []})
    coder = _coder()
    mine = _answers(coder) if coder else {}
    rows = [{"i": r["record_id"], "t": r["title"], "y": r["year"], "a": r["authors"],
             "d": (mine.get(r["record_id"]) or {}).get("verdict", "")}
            for r in _order(coder, data["records"])]
    return jsonify({"available": True, "rows": rows, "total": len(rows),
                    "checked": sum(1 for r in rows if r["d"])})


@bp.get("/api/recall/record/<path:uid>")
def api_recall_record(uid):
    data = _check_list()
    rec = (data or {}).get("by_id", {}).get(uid)
    if rec is None:
        return jsonify({"ok": False, "error": "that record is not in the Recall check"}), 404
    mine = _answers(_coder()).get(uid) or {}
    # the stratum, rank, score and the screener's reasons stay behind
    return jsonify({"ok": True, "record": {k: rec[k] for k in
                                           ("record_id", "title", "authors", "year", "doi", "abstract")},
                    "decision": {"verdict": mine.get("verdict", ""), "reason": mine.get("reason", ""),
                                 "saved_at": mine.get("saved_at", "")}})


@bp.post("/api/recall/decision")
def api_recall_decision():
    body = request.get_json(silent=True) or {}
    coder = str(body.get("coder") or "").strip()
    uid = str(body.get("id") or "")
    raw = str(body.get("verdict") or "").strip().lower()
    verdict = raw if raw in VERDICTS else ""
    data = _check_list()
    if data is None:
        return jsonify({"ok": False, "error": _unavailable()["why"]}), 404
    problem = _may_check(coder, data)
    if problem:
        return jsonify({"ok": False, "error": problem}), 400
    if uid not in data["by_id"]:
        return jsonify({"ok": False, "error": "unknown record"}), 400
    if raw and not verdict:
        return jsonify({"ok": False, "error": "the answer is include, unsure or exclude"}), 400
    path = _file(coder)
    with _LOCK:
        mine = _answers(coder, strict=True)
        if mine is None:
            return jsonify({"ok": False,
                            "error": f"{os.path.basename(path)} cannot be read; fix or move it first"}), 409
        if verdict in VERDICTS:
            mine[uid] = {"verdict": verdict, "reason": str(body.get("reason") or "").strip()[:REASON_MAX],
                         "coder": coder, "saved_at": datetime.now().isoformat(timespec="seconds")}
        else:
            mine.pop(uid, None)           # "no answer": takes the answer back
        os.makedirs(S.SCREENING, exist_ok=True)
        os.makedirs(S.TEMP, exist_ok=True)
        tmp = os.path.join(S.TEMP, f"recall-{os.getpid()}-{threading.get_ident()}.json")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(mine, fh, ensure_ascii=False, indent=1, sort_keys=True)
            fh.write("\n")
        atomic_replace(tmp, path)
    ids = data["by_id"]
    return jsonify({"ok": True, "id": uid, "verdict": verdict, "total": len(ids),
                    "checked": sum(1 for u in mine if u in ids)})


@bp.get("/api/recall/results")
def api_recall_results():
    """The estimate per rater and the records a person would let through (owner only)."""
    if not _is_owner():
        return jsonify({"ok": False, "error": "only the project owner sees the results"}), 403
    data = _check_list()
    if data is None:
        return jsonify({**_unavailable(), "ok": True, "raters": []})
    try:
        with open(_results(RA.MODEL), encoding="utf-8") as fh:
            model = json.load(fh)
    except (OSError, ValueError):
        return jsonify({"ok": False, "error": "screening_recall_model.json is missing"}), 404
    key = [{"record_id": r["record_id"], "stratum": r["stratum"],
            "screener_failed": r.get("screener_failed", "")} for r in data["records"]]
    raters = {}
    for tag, path in RA.recall_files(S.ROOT).items():
        said = RA.read_recall(path)
        if said:
            raters[tag] = said
    csv_said = {}
    try:
        csv_said = RA.csv_verdicts(os.path.dirname(_results(RA.LIST)))
    except SystemExit:
        pass
    if csv_said:
        raters["CSV"] = csv_said
    out = []
    for tag, said in sorted(raters.items(), key=lambda kv: -len(kv[1])):
        answers = _answers(tag) if tag != "CSV" else {}
        out.append({
            "rater": tag, "checked": sum(1 for u in said if u in data["by_id"]),
            "estimate": RA.estimate(said, key, model),
            "candidates": [{
                "id": uid, "verdict": v, "reason": (answers.get(uid) or {}).get("reason", ""),
                "stratum": data["by_id"][uid]["stratum"],
                "title": data["by_id"][uid]["title"], "authors": data["by_id"][uid]["authors"],
                "year": data["by_id"][uid]["year"], "doi": data["by_id"][uid]["doi"]}
                for uid, v in said.items() if v in RA.PASSED and uid in data["by_id"]]})
    return jsonify({"ok": True, "available": True, "screener": _screener(data), "total": len(key),
                    "strata": model["strata"], "raters": out,
                    "auc": (model.get("cross_validation") or {}).get("auc")})
