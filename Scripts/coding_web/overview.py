"""The numbers of the "Project overview" (Home tab).

:func:`compute` reads the project once (files only, no writes).  It can take
seconds on a large project, and minutes when the abstract list has never been
indexed, so :func:`snapshot` answers at once with what was computed last and
recomputes in a background thread.

Coders are split into people and AI routes (:func:`is_ai`): a count that mixed
them would claim human checks that never happened.
"""

from __future__ import annotations

import csv
import json
import os
import threading
import time
from datetime import datetime

import field_index
import screening_lib as SL
from studio_state import S, log, on_reroot

try:
    from online_shared.protocol import AI_ROUTE_TAGS
except ImportError:  # pragma: no cover - a build without the shared protocol
    AI_ROUTE_TAGS = frozenset({"SB", "MM", "DS"})

#: ``OG`` is the original AI screen; the others are the AI coding routes
_AI_DEFAULT = frozenset(AI_ROUTE_TAGS) | {"OG"}
MAX_AGE = 20.0


# ---------------------------------------------------------------- coders
def ai_tags(root):
    """The AI coder tags: the conventions plus ``ai_tags`` of project.json."""
    tags = {t.upper() for t in _AI_DEFAULT}
    try:
        with open(os.path.join(root, "Project", "project.json"), encoding="utf-8") as fh:
            listed = json.load(fh).get("ai_tags") or []
        tags |= {str(t).strip().upper() for t in listed if str(t).strip()}
    except (OSError, ValueError, AttributeError):
        pass
    return tags


def is_ai(tag, tags):
    return str(tag).strip().upper() in tags


def _coder_tag(name, key_set):
    """The coder of ``<Key> - <Coder>.json`` (None for drafts and unknown files)."""
    stem = name[:-5]
    key, sep, tag = stem.rpartition(" - ")
    if not sep or key not in key_set or not tag.strip():
        return None, None        # "<Key> - harmonizer - X" drafts end here too
    if tag == "Consensus" or tag.startswith("_"):
        return None, None
    return key, tag.strip()


# ---------------------------------------------------------------- helpers
def _names(folder, suffix):
    if S.online and S.store is not None:
        rel = S.relpath(folder)
        if rel is not None:
            return [e["name"] for e in S.listdir(rel)
                    if not e.get("is_dir") and e["name"].endswith(suffix)]
    try:
        with os.scandir(folder) as it:
            return [e.name for e in it if e.name.endswith(suffix) and e.is_file()]
    except OSError:
        return []


def _csv_rows(root, name):
    path = S.ensure_local(os.path.join(root, "Results", name))
    try:
        with open(path, encoding="utf-8-sig", newline="") as fh:
            return list(csv.DictReader(fh))
    except (OSError, csv.Error, UnicodeDecodeError):
        return None


def _mtime(path):
    try:
        return os.path.getmtime(path)
    except OSError:
        return None


def _iso(stamp):
    return datetime.fromtimestamp(stamp).isoformat(timespec="minutes") if stamp else ""


# ---------------------------------------------------------------- stages
def _reports(rows):
    """Record rows grouped into reports: one report per DOI, title or accession
    number (the rule of ``prisma_report.report_ids``, without its hand-made
    ``Duplicate_Of`` notes)."""
    from prisma_report import norm_doi, norm_title

    parent = list(range(len(rows)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    seen = {}
    for i, rec in enumerate(rows):
        for key in (("doi", norm_doi(rec.get("doi"))), ("title", norm_title(rec.get("title"))),
                    ("an", str(rec.get("an") or "").strip())):
            if not key[1]:
                continue
            first = seen.setdefault(key, i)
            if first != i:
                a, b = find(first), find(i)
                if a != b:
                    parent[b] = a
    groups = {}
    for i, rec in enumerate(rows):
        groups.setdefault(find(i), []).append(rec)
    return list(groups.values())


def _decision_files(root, folder, ai, people):
    """``{tag: {record: decision}}`` of one decisions folder, people or AI."""
    out = {}
    for name in _names(os.path.join(root, folder), ".json"):
        tag = name[:-5]
        if tag == "fulltext_agreed" or " - " in tag or is_ai(tag, ai) == people:
            continue
        if folder == "Screening":
            out[tag] = SL.load_screening_decisions(tag)
        else:
            try:
                with open(S.ensure_local(os.path.join(root, folder, name)), encoding="utf-8") as fh:
                    data = json.load(fh)
            except (OSError, ValueError):
                continue
            out[tag] = data if isinstance(data, dict) else {}
    return out


def _curated_stages(master):
    """The PRISMA stage of every report, from the master's ``Effective_Verdict``
    column with the pipeline's own rules; None when the column is not curated
    (a project that has not recorded stages there)."""
    import openpyxl

    wb = openpyxl.load_workbook(master, read_only=True)
    try:
        ws, header_row = SL._pick_sheet(wb)
        head = next(ws.iter_rows(min_row=header_row + 1, max_row=header_row + 1,
                                 values_only=True), ())
    finally:
        wb.close()
    if "Effective_Verdict" not in head:
        return None
    import prisma_report

    df = prisma_report.load_master(master)
    for column in ("an", "title", "doi", "Curation_Note"):
        if column not in df.columns:
            df[column] = ""
    stages = list(prisma_report.report_stages(df).values())
    if "Abstract excluded" not in stages:
        return None
    count = stages.count
    return {"records": len(df), "reports": len(stages), "unscreened": count("Unscreened"),
            "abstract_excluded": count("Abstract excluded"),
            "included": count("Include"), "excluded": count("Exclude")}


#: (master path, size, mtime) -> its curated stages; reading a large master is slow
_STAGES = {}


def _stages_for(root):
    master = os.path.join(root, "master_dataset.xlsx")
    try:
        st = os.stat(master)
    except OSError:
        return None
    key = f"{st.st_size}:{st.st_mtime_ns}"
    path = os.path.join(root, "temp", "overview_stages.json")
    if S.TEMP:
        path = os.path.join(S.TEMP, "overview_stages.json")
    hit = _STAGES.get(master)
    if hit is None:
        try:
            with open(path, encoding="utf-8") as fh:
                saved = json.load(fh)
            hit = (saved["key"], saved["stages"])
        except (OSError, ValueError, KeyError):
            hit = None
    if hit is None or hit[0] != key:
        hit = (key, _curated_stages(master))
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                json.dump({"key": key, "stages": hit[1]}, fh)
        except OSError:
            pass
    _STAGES[master] = hit
    return hit[1]


def _screening(root, ai):
    """Abstract and full-text numbers per report, from the list and the decisions."""
    people = _decision_files(root, "Screening", ai, True)
    by_person = set()
    for decisions in _decision_files(root, "Fulltext", ai, True).values():
        by_person.update(decisions)
    stages = _stages_for(root)
    if stages:
        sought = stages["reports"] - stages["abstract_excluded"] - stages["unscreened"]
        checked = set()
        for decisions in people.values():
            checked.update(decisions)
        return ({"records": stages["records"], "reports": stages["reports"],
                 "screened": stages["reports"] - stages["unscreened"],
                 "excluded": stages["abstract_excluded"], "human": len(checked)},
                {"assessed": stages["included"] + stages["excluded"],
                 "included": stages["included"], "excluded": stages["excluded"],
                 "human": len(by_person), "expected": sought})
    index = SL.screening_index()
    if not index["available"]:
        return {"records": 0}, {"assessed": 0}
    criteria = SL._scheme_criteria()
    humans = people
    agents = list(_decision_files(root, "Screening", ai, False).values())
    screened = excluded = passed = checked = 0
    assessed = ft_in = ft_out = 0
    reports = _reports(index["rows"])
    for members in reports:
        outcomes, verdicts = set(), set()
        by_human = False
        for rec in members:
            outcome = ""
            for decisions in humans.values():
                dec, _stale = SL.live_decision_for(decisions, rec)
                if dec:
                    by_human = True
                    outcome = SL.human_screen_outcome(dec, criteria) or outcome
            outcome = outcome or SL.ai_screen_outcome(rec, criteria)
            if not outcome:
                for decisions in agents:
                    dec, _stale = SL.live_decision_for(decisions, rec)
                    outcome = SL.human_screen_outcome(dec, criteria) or outcome
            outcomes.add(outcome)
            verdicts.add(str(rec.get("fulltext") or "").strip().lower()[:7])
        checked += by_human
        went_on = bool(outcomes & {"Include", "Unsure"})
        screened += bool(outcomes - {""})
        passed += went_on
        excluded += not went_on and "Exclude" in outcomes
        if verdicts & {"include", "exclude"}:
            assessed += 1
            if "include" in verdicts:
                ft_in += 1
            else:
                ft_out += 1
    abstracts = {"records": len(index["rows"]), "reports": len(reports), "screened": screened,
                 "excluded": excluded, "human": checked}
    fulltext = {"assessed": assessed, "included": ft_in, "excluded": ft_out,
                "human": len(by_person), "expected": max(passed, assessed)}
    return abstracts, fulltext


def _coding(root, ai):
    keys = set(S.KEYS or ())
    reference = field_index.index("reference")
    primary = sum(entry.get("primary", 0) for entry in reference.values())
    people = {}                       # tag -> keys
    for name in _names(os.path.join(root, "Codings"), ".json"):
        key, tag = _coder_tag(name, keys)
        if key and not is_ai(tag, ai):
            people.setdefault(tag, set()).add(key)
    per_paper = {}
    for tag, coded in people.items():
        for key in coded:
            per_paper[key] = per_paper.get(key, 0) + 1
    return ({"papers": len(keys), "coded": len(reference), "primary": primary},
            {"papers": len(reference), "double": sum(1 for n in per_paper.values() if n > 1),
             "single": sum(1 for n in per_paper.values() if n == 1),
             "coders": {tag: len(coded) for tag, coded in sorted(people.items())}})


_DATA_FILES = (".sav", ".dta", ".rds", ".rdata", ".tab", ".xlsx", ".xls", ".csv", ".tsv",
               ".csv.gz")


def _has_data(path, key):
    """Whether a study folder holds data at all: many only keep retrieval notes
    or a reproduction stub."""
    for name in _names(path, ""):
        low = name.lower()
        if name == "harmonizer.py" or low.endswith("- variables.csv"):
            return True
        if (low.endswith(_DATA_FILES) and "retriev" not in low and " - sb." not in low
                and not low.endswith(("repro_results.csv", "exclusions.csv",
                                      "conditions.csv", "dv_direction.csv"))):
            return True
    return False


def _datasets(root):
    folder = os.path.join(root, "Datasets")
    if S.online and S.store is not None:
        names = [e["name"] for e in S.listdir("Datasets") if e.get("is_dir")]
    else:
        try:
            with os.scandir(folder) as it:
                names = [e.name for e in it if e.is_dir()]
        except OSError:
            names = []
    names = [n for n in names if n.lower() != "temp" and not n.startswith("_")]
    harmonized = [n for n in names if S.exists(
        os.path.join(folder, n, n + " - harmonized_variables.csv"))]
    done = set(harmonized)
    names = [n for n in names if n in done or _has_data(os.path.join(folder, n), n)]
    reports = {n[:-3] for n in _names(os.path.join(root, "Reproduction"), ".md")}
    open_studies = None
    rows = _csv_rows(root, "harmonization_coverage_summary.csv")
    if rows:
        slots = [c for c in rows[0] if c.endswith("_missing")]
        open_studies = sum(1 for r in rows if r.get("study_key") in done and any(
            str(r.get(c) or "0").split(".")[0] not in ("", "0") for c in slots))
    return ({"datasets": len(names), "mapped": len(harmonized), "open": open_studies},
            {"datasets": len(harmonized),
             "reports": sum(1 for n in harmonized if n in reports)})


def _analysis(root):
    product = os.path.join(root, "Results", "metaanalysis.xlsx")
    ran = _mtime(product)
    newest, changed = 0.0, 0
    try:
        with os.scandir(os.path.join(root, "Extraction")) as it:
            for entry in it:
                if entry.name.endswith(".json"):
                    stamp = entry.stat().st_mtime
                    newest = max(newest, stamp)
                    changed += bool(ran) and stamp > ran
    except OSError:
        pass
    return {"ran": _iso(ran), "changed": changed,
            "outdated": bool(ran) and newest > ran,
            "elsewhere": not ran and S.exists(product)}


def _needs(root):
    """Open work that only a person can do, as far as the products say."""
    out = []
    review = _csv_rows(root, "human_decisions_review.csv")
    if review:
        undecided = sum(1 for r in review if not str(r.get("decision") or "").strip())
        if undecided:
            out.append({"id": "decisions", "n": undecided,
                        "text": "coding decisions wait for your review",
                        "where": "Results/human_review/index.html"})
    try:
        path = S.ensure_local(os.path.join(root, "Results", "gate_results.json"))
        with open(path, encoding="utf-8") as fh:
            gates = json.load(fh)
        failed = [name for name, ok in (gates.get("gates") or {}).items() if not ok]
        if failed:
            out.append({"id": "gates", "n": len(failed),
                        "text": ("check" if len(failed) == 1 else "checks")
                        + " failed in the last analysis run: " + ", ".join(failed),
                        "where": str(gates.get("ts") or "")[:16].replace("T", " ")})
    except (OSError, ValueError, AttributeError):
        pass
    candidates = _csv_rows(root, "possible_duplicate_trials.csv")
    if candidates:
        decided = {}
        for r in _csv_rows(root, "duplicate_trial_decisions.csv") or []:
            pair = frozenset((r.get("key_a"), r.get("key_b")))
            decided[pair] = str(r.get("verdict") or "").strip().upper()
        pairs = {frozenset((r.get("key_a"), r.get("key_b"))) for r in candidates} | set(decided)
        undecided = sum(1 for p in pairs if decided.get(p, "") in ("", "CONTESTED"))
        if undecided:
            out.append({"id": "duplicates", "n": undecided,
                        "text": "possible duplicate studies are not settled",
                        "where": "Results/possible_duplicate_trials.csv"})
    return out


def compute(root, partial=None):
    """Every number of the page.  *partial* gets the quick ones first."""
    started = time.time()
    ai = ai_tags(root)
    coding, second = _coding(root, ai)
    harmonization, reproduction = _datasets(root)
    data = {"coding": coding, "second": second, "harmonization": harmonization,
            "reproduction": reproduction, "analysis": _analysis(root), "needs": _needs(root)}
    if partial is not None:
        partial(dict(data))
    data["abstracts"], data["fulltext"] = _screening(root, ai)
    data["seconds"] = round(time.time() - started, 2)
    return data


# ---------------------------------------------------------------- cached, async
_LOCK = threading.Lock()
_STATE = {"root": None, "data": None, "at": 0.0, "running": None, "error": ""}


@on_reroot
def _reset(_old=None, _new=None):
    with _LOCK:
        _STATE.update(root=None, data=None, at=0.0, running=None, error="")


def _cache_path(root):
    return os.path.join(root, "temp", "overview.json")


def _work(root):
    def partial(quick):
        with _LOCK:
            if _STATE["running"] == root:
                _STATE["data"] = {**(_STATE["data"] or {}), **quick}

    try:
        data = compute(root, partial)
        error = ""
    except Exception as exc:  # noqa: BLE001 - the page must still render
        log(f"overview failed: {exc!r}")
        data, error = None, str(exc)
    with _LOCK:
        if _STATE["running"] != root:
            return              # the project was switched meanwhile
        _STATE.update(running=None, error=error, at=time.time())
        if data is not None:
            _STATE["data"] = data
    if data is not None:
        try:
            os.makedirs(os.path.join(root, "temp"), exist_ok=True)
            with open(_cache_path(root), "w", encoding="utf-8") as fh:
                json.dump(data, fh)
        except OSError:
            pass


def snapshot(root, refresh=False):
    """``{data, computing, error}`` at once; a stale result is recomputed behind it."""
    with _LOCK:
        if _STATE["root"] != root:
            data = None
            try:
                with open(_cache_path(root), encoding="utf-8") as fh:
                    data = json.load(fh)
            except (OSError, ValueError):
                pass
            _STATE.update(root=root, data=data, at=0.0, running=None, error="")
        stale = refresh or time.time() - _STATE["at"] > MAX_AGE
        if stale and _STATE["running"] is None:
            _STATE["running"] = root
            threading.Thread(target=_work, args=(root,), daemon=True,
                             name="overview").start()
        return {"data": _STATE["data"], "computing": _STATE["running"] is not None,
                "error": _STATE["error"]}
