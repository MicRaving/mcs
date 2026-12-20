"""Re-check round for reproductions and harmonizers (owner request 2026-12-19).

Many reproduction reports are incomplete and some harmonizers may be wrong, so every
dataset-backed study gets another round: one agent per study re-checks the harmonizer
against the paper, the codebook and the data, re-runs the reproduction and completes the
report.  The agents NEVER touch the real study folders:

* ``--stage KEY`` builds a throw-away project ``temp/repro_round/<Key>/proj`` (the
  ``inbox_harmonize`` check project: the code, the scheme, ``Datasets/<Key>/``, the
  coding and the report) and records a baseline of every file in it;
* the agent edits only inside that project and writes ``temp/repro_round/<Key>/findings.json``
  (every paper number with its location, every reproduced number, every change and why);
* ``--check KEY`` re-runs everything on a COPY of the staged project (the harmonizer twice,
  the contract and polarity audits, the reproduction engine, the report parser), runs the
  study's reproduction script and keeps its output, and verifies the findings: each paper
  value must occur in ``Text/<Key>.txt``, each reproduced value in the run output, every
  changed ``dv_polarity`` / domain / veracity / role must be listed and explained, raw data
  and the coding must be unchanged.  It writes ``review.json`` and prints a short verdict;
* ``--apply KEY`` (after the supervisor's review) archives the real files to
  ``archive/_repro_round_<date>/<Key>/`` and copies the changed staged files back - only
  ``Datasets/<Key>/`` code and products and ``Reproduction/<Key>.md``.

State: ``temp/repro_round/<Key>/status.json`` (one file per study).  ``--worklist`` ranks the studies.
"""

from __future__ import annotations

import argparse
import csv
import datetime
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.environ.get("CODING_STUDIO_ROOT") or os.path.dirname(HERE)
sys.path.insert(0, HERE)
import inbox_harmonize as H  # noqa: E402


def _work_dir():
    """``temp/repro_round`` - or the folder named in ``temp/repro_round.where`` (a project inside a
    synced folder, e.g. Nextcloud, keeps the bulky staged copies outside it)."""
    ptr = os.path.join(ROOT, "temp", "repro_round.where")
    if os.path.isfile(ptr):
        where = open(ptr, encoding="utf-8-sig").read().strip()
        if where:
            return where
    return os.path.join(ROOT, "temp", "repro_round")


WORK = _work_dir()
STATE = os.path.join(WORK, "state.json")
ROUTE_SUFFIX = re.compile(r" - (SB|MM|DS)(\.md)?$")
#: products and code the round may change inside Datasets/<Key>/
WRITABLE = re.compile(
    r"(^harmonizer\.py$| - (harmonized(_variables)?|prepared[^/]*|variables|dv_direction|exclusions|"
    r"conditions|repro_results|repro_facts|reproduction|prepare[^/]*)\b|^SOURCE\.md$|^README[^/]*\.md$)",
    re.I)
SIDE_FIELDS = ("role", "dv_domain", "veracity", "timepoint", "dv_polarity")


def now():
    return datetime.datetime.now().isoformat(timespec="seconds")


def _sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _rel_files(folder):
    out = {}
    for p in H._walk(folder):
        if os.path.isfile(p):
            out[os.path.relpath(p, folder).replace("\\", "/")] = p
    return out


def load_state():
    try:
        with open(STATE, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {"keys": {}}


def save_state(st):
    os.makedirs(WORK, exist_ok=True)
    tmp = STATE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(st, fh, indent=1, ensure_ascii=False)
    os.replace(tmp, STATE)


def set_status(key, status, **extra):
    """Per-study status file (agents run in parallel: no shared read-modify-write)."""
    d = os.path.join(WORK, key)
    os.makedirs(d, exist_ok=True)
    tmp = os.path.join(d, "status.json.tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump({"status": status, "at": now(), **extra}, fh, indent=1, ensure_ascii=False)
    os.replace(tmp, os.path.join(d, "status.json"))


def statuses():
    out = {}
    if os.path.isdir(WORK):
        for n in os.listdir(WORK):
            p = os.path.join(WORK, n, "status.json")
            if os.path.isfile(p):
                try:
                    out[n] = json.load(open(p, encoding="utf-8"))
                except ValueError:
                    pass
    return out


# ------------------------------------------------------------------ worklist
def worklist():
    sys.path.insert(0, HERE)
    import parse_reproduction_reports as PR
    rows = []
    keys = set()
    for n in os.listdir(os.path.join(ROOT, "Datasets")):
        if os.path.isfile(os.path.join(ROOT, "Datasets", n, "harmonizer.py")):
            keys.add(n)
    for n in os.listdir(os.path.join(ROOT, "Reproduction")):
        if n.endswith(".md") and not ROUTE_SUFFIX.search(n):
            keys.add(n[:-3])
    haud = {}
    p = os.path.join(ROOT, "Results", "harmonizer_audit.csv")
    if os.path.isfile(p):
        for r in csv.DictReader(open(p, encoding="utf-8-sig")):
            if r["ok"] not in ("True", "true", "1"):
                haud.setdefault(r["key"], []).append(r["clause"])
    pol = {}
    p = os.path.join(ROOT, "Results", "polarity_audit.csv")
    if os.path.isfile(p):
        for r in csv.DictReader(open(p, encoding="utf-8-sig")):
            if str(r.get("current_polarity") or "") not in ("higher_is_better", "higher_is_worse"):
                pol[r["key"]] = pol.get(r["key"], 0) + 1
    for key in sorted(keys):
        rep = os.path.join(ROOT, "Reproduction", key + ".md")
        rec = PR.parse_report(rep) if os.path.isfile(rep) else None
        size = sum(os.path.getsize(f) for f in H._walk(os.path.join(ROOT, "Datasets", key))
                   if os.path.isfile(f)) if os.path.isdir(os.path.join(ROOT, "Datasets", key)) else 0
        miss = [] if rec is None else [lab for lab, col in (
            ("a", "has_a_original"), ("b", "has_b_reproduced"), ("c", "has_c_without_exclusions"),
            ("d", "has_d_preparations"), ("e", "has_e_failures")) if not rec[col]]
        status = rec["status"] if rec else "missing"
        prio = ({"missing": 0, "unknown": 1, "no": 2, "partial": 3, "yes": 6}.get(status, 4)
                - (1 if miss else 0) - (1 if haud.get(key) else 0) - (1 if pol.get(key) else 0)
                - (1 if rec and rec["dangling_refs"] else 0))
        rows.append({"key": key, "priority": prio, "status": status, "missing_sections": "".join(miss),
                     "dangling": bool(rec and rec["dangling_refs"]),
                     "harmonizer": os.path.isfile(os.path.join(ROOT, "Datasets", key, "harmonizer.py")),
                     "audit_fail": ";".join(haud.get(key, [])), "invalid_polarity": pol.get(key, 0),
                     "dataset_mb": round(size / 1e6, 1), "too_large": size > H.SIZE_CAP})
    rows.sort(key=lambda r: (r["priority"], r["key"]))
    os.makedirs(WORK, exist_ok=True)
    out = os.path.join(WORK, "worklist.csv")
    with open(out, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    return rows, out


# ------------------------------------------------------------------ staging
def key_dir(key):
    return os.path.join(WORK, key)


def proj(key):
    return os.path.join(key_dir(key), "proj")


def stage(key, restage=False):
    d = key_dir(key)
    if os.path.isdir(proj(key)) and not restage:
        return proj(key)
    if os.path.isdir(d) and restage:
        keep = os.path.join(WORK, "_old", "%s-%s" % (key, datetime.datetime.now().strftime("%Y%m%d%H%M%S")))
        os.makedirs(os.path.dirname(keep), exist_ok=True)
        shutil.move(d, keep)
    os.makedirs(d, exist_ok=True)
    H.build_check_project(ROOT, ROOT, key, proj(key))
    base = {rel: _sha(p) for rel, p in _rel_files(proj(key)).items()
            if rel.startswith(("Datasets/", "Reproduction/", "Extraction/"))}
    with open(os.path.join(d, "baseline.json"), "w", encoding="utf-8") as fh:
        json.dump({"staged": now(), "files": base}, fh, indent=1, ensure_ascii=False)
    set_status(key, "staged")
    return proj(key)


FINDINGS_SCHEMA = """{
  "key": "<Key>",
  "verdict_before": "yes|partial|no|unknown",
  "verdict": "yes|partial|no",
  "summary": "<two sentences: what you checked, what you changed>",
  "harmonizer_issues": [{"issue": "...", "evidence": "paper p./table, codebook line, data check",
                         "fixed": true}],
  "changed_files": ["Datasets/<Key>/harmonizer.py", "Reproduction/<Key>.md", "..."],
  "sidecar_changes": [{"uniform_variable": "...", "field": "dv_polarity|dv_domain|veracity|timepoint|role",
                       "from": "...", "to": "...", "evidence": ["source 1", "source 2"]}],
  "cells": [{"label": "Exp1, false headlines, control mean accuracy", "paper_value": "3.21",
             "paper_location": "Table 2, p. 7", "reproduced_value": "3.214", "match": true,
             "note": ""}],
  "retrieval": {"needed": true, "searched": ["paper data statement", "OSF search ..."],
                "found": false, "url": "", "files": [], "licence": "", "on_request": false},
  "coding_concerns": ["anything in Extraction/<Key>.json that looks wrong (never edit it)"],
  "owner_questions": ["a judgement the paper does not settle"]
}"""


def prompt(key):
    p = proj(key)
    rel = p.replace("\\", "/")
    kd = key_dir(key).replace("\\", "/")
    real_files = H.data_files(ROOT, key)
    inv = "\n".join("    " + f for f in real_files[:30]) + (
        "\n    ... (%d more)" % (len(real_files) - 30) if len(real_files) > 30 else "")
    cmd = 'python Scripts/repro_round.py --check "%s"' % key
    return "\n".join([
        "TASK: double-check and complete the harmonization and the reproduction of ONE study: %s." % key,
        "This is a re-check round: a harmonizer and a reproduction report exist but may be wrong or",
        "incomplete. Verify them against the paper, the codebook and the data; fix what is wrong;",
        "complete what is missing. Never invent a number.",
        "",
        "WORKING COPY (the only place you may write). The REAL project root is the current directory:",
        "  %s/   a throw-away project holding Datasets/%s/, Extraction/%s.json|md," % (rel, key, key),
        "                     Reproduction/%s.md, the Scripts/ code and the scheme." % key,
        "  %s/findings.json   your structured findings (schema below)" % kd,
        "  %s/notes/          scratch" % kd,
        "Read-only sources in the REAL project (never write there): Papers/%s.pdf, Text/%s.txt," % (key, key),
        "Supplements/%s Supplement *.*, AGENTS.md, Scripts/HARMONIZER_INSTRUCTIONS.md," % key,
        "Scripts/harmonizer_template.py, Scripts/dv_polarity.py. Do NOT read Codings/ (other coders).",
        "Raw data files in the working copy (immutable - never edit or delete them):",
        inv or "    (none listed - check the folder)",
        "",
        "STEPS",
        "1. Read the paper's method and results: experiments, arms, DVs (true/false items?), scales,",
        "   exclusions, the analysis the authors ran. Read the coding Extraction/%s.json (READ ONLY)." % key,
        "2. Harmonizer audit, in the working copy: run `python harmonizer.py` inside",
        "   %s/Datasets/%s/ and inspect the products. Check against the paper and codebook:" % (rel, key),
        "   - every DV the paper analyses is present as dv_<domain>[_<veracity>][_<time>] and computed",
        "     the paper's way (items, reverse-scored items, averaging vs summing, the right timepoint);",
        "   - dv_polarity: higher = more desirable after orientation; >= 2 sources per polarity",
        "     (paper wording, the coding's dv_polarity, Scripts/dv_polarity.expected_polarity);",
        "   - veracity only where the DV truly separates true from false stimuli; timepoint right;",
        "   - the condition column and conditions.csv (code, role: intervention|control|",
        "     active_control|other) match the paper's arms. An arm that itself delivers a",
        "     misinformation intervention is `active_control`, never `control` (even when the paper or",
        "     the coding calls it 'control group'). role `control` ONLY for a no-intervention arm that",
        "     the coding uses as the control side of its eligible_primary contrasts (group2_label in",
        "     Extraction/%s.json); any other non-intervention arm (a stimulus-only arm, a second" % key,
        "     comparison) is `other` - the reanalysis pools every `control` arm together. Do not change",
        "     an existing role without both reasons. If the harmonizer writes conditions.csv itself",
        "     (a CONDITIONS list), fix it there;",
        "   - exclusions.csv reflects the authors' exclusion rules (flag_* verbatim);",
        "   - one row per participant/session; N matches the paper after/before exclusions as stated.",
        "   Fix real errors in harmonizer.py (and the products it writes) inside the working copy.",
        "   Keep the contract (AGENTS.md pipeline step 3). Run it twice: products identical.",
        "2b. MISSING DATA. If the working copy holds no participant-level data (a 0-row table, only",
        "   aggregates or a retrieval CSV), look for a PUBLIC deposit before you conclude 'no data':",
        "   the paper's data-availability statement, its supplements, and OSF, Dataverse, Zenodo,",
        "   figshare, GitHub, ICPSR, the journal page (use web search/fetch). If you find openly",
        "   downloadable participant data (no login, no request form), download it into",
        "   %s/Datasets/%s/raw_retrieved/ (never over an existing file), add a section" % (rel, key),
        "   '## Retrieved <date>' to Datasets/%s/SOURCE.md with the URL, the licence, and every" % key,
        "   downloaded file name, then harmonize it (step 2) and reproduce it (step 3). Data offered",
        "   only on request, behind a login or under restricted access: do NOT try to get it - set",
        "   retrieval.on_request = true in the findings (it goes to the data-request list). Record",
        "   every place you searched in retrieval.searched.",
        "2c. COVERAGE. Run `python -B Scripts/harmonization_coverage.py` in the working copy root",
        "   (%s) and read its Results/harmonization_coverage.csv for this key: fill every slot" % rel,
        "   whose status is missing/partial that the deposit and the paper support (e.g. the",
        "   condition roles, exclusions, veracity, timepoints, covariates); say in the findings why",
        "   the others stay empty.",
        "3. Reproduction: run `python \"%s - reproduction.py\"` in the working copy's" % key,
        "   Datasets/%s/ (create or fix it if missing/broken; generate_repro_wrappers.py --key may help)." % key,
        "   Compare >= 5 printed cells of the paper (means/SDs/Ns/test statistics/effects, from the",
        "   tables or text) with your reproduced values. Save the run output to",
        "   %s/notes/repro_stdout.txt." % kd,
        "4. Rewrite %s/Reproduction/%s.md completely, with EXACTLY these headings:" % (rel, key),
        H.REPORT_SKELETON.format(key=key),
        "   (a) cites the paper cells with table/page; (b) your reproduced values side by side;",
        "   (c) the results without the authors' exclusions (or why not possible); (d) how the dataset",
        "   is derived; (e) every failure/discrepancy with its likely cause. No dangling references to",
        "   files that do not exist (e.g. no 'sandbox/...' paths). Verdict yes = the paper's key results",
        "   reproduce within rounding FROM THE PARTICIPANT DATA; partial = some; no = none (say exactly",
        "   why). Without participant-level data (0-row table) the verdict is ALWAYS no: re-deriving the",
        "   paper's printed arithmetic is a consistency check, not a reproduction.",
        "5. Write %s/findings.json:" % kd,
        FINDINGS_SCHEMA.replace("<Key>", key),
        "   - paper_value exactly as printed in the paper (the checker searches Text/%s.txt for it);" % key,
        "   - reproduced_value exactly as your script printed it (the checker searches the run output);",
        "   - list EVERY sidecar change (the checker diffs the sidecar and rejects unlisted changes).",
        "6. Run the checker and fix what it reports until it passes or only explained warnings remain:",
        "     " + cmd,
        "",
        "HARD RULES: never write outside %s/ (your working copy and notes); never edit Extraction/," % kd,
        "Papers/, Text/, raw data, or another study; never run Scripts/analysis/run_harmonizers.py or",
        "run_reproducers.py yourself; no absolute paths in code; if the data cannot reproduce the paper,",
        "say so - a truthful 'no' is a good result. If the dataset is fine, change nothing and say so.",
        "",
        "REPLY with ONE line only: `%s | verdict <before>-><after> | harmonizer changed yes/no | " % key,
        "sidecar changes N | cells matched M/N | check PASS/FAIL`.",
    ])


# ------------------------------------------------------------------ check / review
_NUM = re.compile(r"[-−]?\d*\.?\d+(?:[eE][-+]?\d+)?")


def _norm_text(t):
    return (t.replace("−", "-").replace("–", "-").replace(" ", " ")
            .replace(" ", " "))


# A study whose report of record is not its paper text (owner decision): the documents are
# read from the REAL project folder Datasets/<Key>/ at check time, so an agent cannot add one.
REPORT_OF_RECORD = {
    # Q-OWN-1220-F26 (2026-12-20): the deposit is the study's data; the deposited results
    # workbook is the report, the slide deck an earlier interim analysis.
    "Fendt (2026)": ["Fendt (2026) - combined_results_processed.xlsx"],
}


def report_of_record_text(key):
    """Text of the owner-named report documents of `key` (xlsx cells: as stored and rounded
    to 2 and 3 decimals), appended to the paper text the paper values are searched in."""
    out = []
    for name in REPORT_OF_RECORD.get(key, []):
        p = os.path.join(ROOT, "Datasets", key, name)
        if not os.path.isfile(p):
            continue
        if p.lower().endswith((".xlsx", ".xlsm")):
            import openpyxl
            wb = openpyxl.load_workbook(p, read_only=True, data_only=True)
            for ws in wb.worksheets:
                ws.reset_dimensions()  # a stored dimension of A1 would hide every other cell
                for row in ws.iter_rows(values_only=True):
                    for v in row:
                        if isinstance(v, bool) or v is None:
                            continue
                        if isinstance(v, (int, float)):
                            out += [str(v), "%.2f" % v, "%.3f" % v]
                        else:
                            out.append(str(v))
        else:
            out.append(open(p, encoding="utf-8", errors="replace").read())
    return "\n".join(out)


def paper_value_found(value, text):
    v = _norm_text(str(value)).strip()
    if not v:
        return False
    cands = {v, v.lstrip("0") if v.startswith("0.") else v, v.replace("-0.", "-.")}
    if v.startswith(".") or v.startswith("-."):
        cands.add(v.replace(".", "0.", 1))
    for c in cands:
        if re.search(r"(?<![\d.])" + re.escape(c) + r"(?![\d])", text):
            return True
    return False


def reproduced_found(value, out_text):
    s = _norm_text(str(value)).strip()
    try:
        v = float(s)
    except ValueError:
        return s in out_text if s else False
    dec = len(s.split(".")[1]) if "." in s else 0
    tol = 0.5 * 10 ** (-dec) + 1e-12
    for m in _NUM.finditer(_norm_text(out_text)):
        try:
            x = float(m.group().replace("−", "-"))
        except ValueError:
            continue
        if math.isfinite(x) and abs(x - v) <= tol:
            return True
    return False


def _read_sidecar(path):
    if not os.path.isfile(path):
        return {}
    with open(path, encoding="utf-8-sig", newline="") as fh:
        return {r.get("uniform_variable"): r for r in csv.DictReader(fh)}


def _shape(path):
    try:
        import pandas as pd
        df = pd.read_csv(path, low_memory=False)
        return {"rows": int(df.shape[0]), "cols": int(df.shape[1]), "columns": list(df.columns)}
    except Exception as exc:                                    # noqa: BLE001
        return {"error": repr(exc)[:200]}


def diff(key):
    """What the staged project changes against the REAL project."""
    real_ds = os.path.join(ROOT, "Datasets", key)
    st_ds = os.path.join(proj(key), "Datasets", key)
    real = _rel_files(real_ds)
    staged = _rel_files(st_ds)
    changed, added, removed = [], [], []
    for rel, p in staged.items():
        if "__pycache__" in rel or "__pyc__" in rel:
            continue
        if rel not in real:
            added.append(rel)
        elif _sha(p) != _sha(real[rel]):
            changed.append(rel)
    for rel in real:
        if rel not in staged:
            removed.append(rel)
    src_md = staged.get("SOURCE.md")
    src_txt = open(src_md, encoding="utf-8", errors="replace").read() if src_md else ""
    retrieved = [r for r in added if not WRITABLE.search(os.path.basename(r))
                 and os.path.basename(r) in src_txt and re.search(r"https?://", src_txt)]
    bad = [r for r in changed + added + removed if not WRITABLE.search(os.path.basename(r))
           and r not in retrieved]
    out = {"changed": sorted(changed), "added": sorted(added), "removed": sorted(removed),
           "not_allowed": sorted(bad), "retrieved": sorted(retrieved)}
    # the sidecar, field by field
    rs = _read_sidecar(os.path.join(real_ds, key + " - harmonized_variables.csv"))
    ss = _read_sidecar(os.path.join(st_ds, key + " - harmonized_variables.csv"))
    side = []
    for u in sorted(set(rs) | set(ss), key=str):
        a, b = rs.get(u), ss.get(u)
        if a is None or b is None:
            side.append({"uniform_variable": u, "field": "row", "from": "present" if a else "absent",
                         "to": "present" if b else "absent"})
            continue
        for f in SIDE_FIELDS:
            if (a.get(f) or "").strip() != (b.get(f) or "").strip():
                side.append({"uniform_variable": u, "field": f, "from": a.get(f), "to": b.get(f)})
    out["sidecar_changes"] = side
    for name in (key + " - harmonized.csv", key + " - harmonized.csv.gz"):
        if name in changed:
            out["harmonized_shape"] = {"real": {k: v for k, v in _shape(real[name]).items() if k != "columns"},
                                       "staged": {k: v for k, v in _shape(staged[name]).items() if k != "columns"}}
            rc, sc = _shape(real[name]).get("columns") or [], _shape(staged[name]).get("columns") or []
            out["columns_added"] = [c for c in sc if c not in rc][:40]
            out["columns_removed"] = [c for c in rc if c not in sc][:40]
    # the arm roles
    def _roles(path):
        if not os.path.isfile(path):
            return {}
        with open(path, encoding="utf-8-sig", newline="") as fh:
            return {str(r.get("code")): str(r.get("role") or "") for r in csv.DictReader(fh)}
    ra = _roles(os.path.join(real_ds, key + " - conditions.csv"))
    sa = _roles(os.path.join(st_ds, key + " - conditions.csv"))
    out["role_changes"] = [{"code": c, "from": ra.get(c), "to": sa.get(c)}
                           for c in sorted(set(ra) | set(sa)) if ra.get(c) != sa.get(c)]
    out["n_control_arms"] = sum(1 for r in sa.values() if r == "control")
    # the report
    sys.path.insert(0, HERE)
    import parse_reproduction_reports as PR
    rr = os.path.join(ROOT, "Reproduction", key + ".md")
    sr = os.path.join(proj(key), "Reproduction", key + ".md")
    before = PR.parse_report(rr) if os.path.isfile(rr) else None
    after = PR.parse_report(sr) if os.path.isfile(sr) else None
    out["report"] = {"before": before and before["status"], "after": after and after["status"],
                     "changed": bool(after) and (not before or _sha(rr) != _sha(sr))}
    # the coding must be untouched
    ex = os.path.join(proj(key), "Extraction", key + ".json")
    exr = os.path.join(ROOT, "Extraction", key + ".json")
    out["extraction_changed"] = os.path.isfile(ex) and os.path.isfile(exr) and _sha(ex) != _sha(exr)
    return out


def check(key, keep=False):
    """Re-run everything on a copy of the staged project and verify the findings."""
    d = key_dir(key)
    problems, warnings, info = [], [], {}
    if not os.path.isdir(proj(key)):
        return {"ok": False, "problems": ["not staged"], "warnings": [], "info": {}}
    # 1. findings
    fpath = os.path.join(d, "findings.json")
    findings = None
    try:
        with open(fpath, encoding="utf-8") as fh:
            findings = json.load(fh)
    except (OSError, ValueError) as exc:
        problems.append("findings.json missing or invalid: %r" % exc)
    # 2. the diff against the real project
    df = diff(key)
    info["diff"] = df
    if df["not_allowed"]:
        problems.append("files outside the allowed products/code changed: %s" % df["not_allowed"][:8])
        if any(not WRITABLE.search(os.path.basename(x)) for x in df["added"]):
            problems.append("new raw data files must be named in Datasets/%s/SOURCE.md together with "
                            "their URL (retrieval step 2b)" % key)
    if df["removed"]:
        problems.append("files removed from Datasets/%s/: %s" % (key, df["removed"][:8]))
    if df["extraction_changed"]:
        problems.append("Extraction/%s.json was changed in the working copy" % key)
    # 3. the mini check on a COPY (it deletes and re-runs products)
    chk = os.path.join(d, "check")
    if os.path.isdir(chk):
        shutil.rmtree(chk, ignore_errors=True)
    shutil.copytree(proj(key), chk, ignore=shutil.ignore_patterns("__pycache__", "__pyc__"))
    env = dict(os.environ, PYTHONIOENCODING="utf-8", CODING_STUDIO_ROOT=chk, INBOX_ROOT=chk)
    env.pop("PYTHONPATH", None)
    try:
        r = subprocess.run([sys.executable, os.path.join(chk, "Scripts", "inbox_harmonize.py"),
                            "--mini-check", key], cwd=chk, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=3600, env=env)
        res = json.load(open(os.path.join(chk, "check_result.json"), encoding="utf-8"))
    except Exception as exc:                                    # noqa: BLE001
        res = {"ok": False, "problems": ["mini check did not finish: %r" % exc], "warnings": [], "info": {}}
    problems += ["mini: " + p for p in res.get("problems", [])]
    warnings += ["mini: " + w for w in res.get("warnings", [])]
    info["mini"] = res.get("info", {})
    # 4. the study's own reproduction script, output kept
    script = os.path.join(chk, "Datasets", key, key + " - reproduction.py")
    out_text = ""
    if os.path.isfile(script):
        rc, out, err = H._run([sys.executable, os.path.basename(script)], os.path.dirname(script), 1800)
        out_text = out + "\n" + err
        with open(os.path.join(d, "check_repro_stdout.txt"), "w", encoding="utf-8") as fh:
            fh.write(out_text)
        info["repro_script_rc"] = rc
        if rc != 0:
            problems.append("reproduction script exited %s: %s" % (rc, err[-300:]))
    else:
        warnings.append("no reproduction script")
    agent_log = os.path.join(d, "notes", "repro_stdout.txt")
    if os.path.isfile(agent_log):
        out_text += "\n" + open(agent_log, encoding="utf-8", errors="replace").read()
    # 5. the findings against the paper text and the run output
    if findings is not None:
        text_p = os.path.join(ROOT, "Text", key + ".txt")
        text = _norm_text(open(text_p, encoding="utf-8", errors="replace").read()) if os.path.isfile(text_p) else ""
        text += "\n" + _norm_text(report_of_record_text(key))
        cells = findings.get("cells") or []
        pv = [c for c in cells if paper_value_found(c.get("paper_value"), text)]
        rv = [c for c in cells if c.get("reproduced_value") not in (None, "")
              and reproduced_found(c.get("reproduced_value"), out_text)]
        claimed = [c for c in cells if c.get("reproduced_value") not in (None, "")]
        info["cells"] = {"n": len(cells), "paper_found": len(pv), "reproduced_found": len(rv),
                         "with_reproduced": len(claimed),
                         "matched_claimed": sum(1 for c in cells if c.get("match") is True)}
        if not cells:
            problems.append("findings list no paper cells")
        if cells and len(pv) < len(cells):
            miss = [c.get("paper_value") for c in cells if c not in pv]
            (problems if len(pv) < 0.7 * len(cells) else warnings).append(
                "paper values not found in Text/%s.txt: %s" % (key, miss[:8]))
        if claimed and len(rv) < len(claimed):
            miss = [c.get("reproduced_value") for c in claimed if c not in rv]
            (problems if len(rv) < 0.7 * len(claimed) else warnings).append(
                "reproduced values not in the run output: %s" % miss[:8])
        listed = {(s.get("uniform_variable"), s.get("field")) for s in findings.get("sidecar_changes") or []}
        unlisted = [s for s in df["sidecar_changes"] if (s["uniform_variable"], s["field"]) not in listed
                    and s["field"] != "row"]
        if unlisted:
            problems.append("sidecar changes not listed in findings: %s" % [
                "%s.%s %s->%s" % (s["uniform_variable"], s["field"], s["from"], s["to"]) for s in unlisted[:6]])
        weak = [s for s in findings.get("sidecar_changes") or []
                if s.get("field") == "dv_polarity" and len(s.get("evidence") or []) < 2]
        if weak:
            problems.append("polarity changes with fewer than 2 evidence sources: %s" % [
                s.get("uniform_variable") for s in weak][:6])
        if (df["changed"] or df["added"]) and not (findings.get("harmonizer_issues") or
                                                    findings.get("changed_files")):
            warnings.append("files changed but no issue/changed_files listed in findings")
        info["verdict"] = {"before": findings.get("verdict_before"), "after": findings.get("verdict")}
        if df["report"]["after"] and findings.get("verdict") and df["report"]["after"] != findings.get("verdict"):
            problems.append("findings verdict %r differs from the report's %r" % (
                findings.get("verdict"), df["report"]["after"]))
    if not keep:
        shutil.rmtree(chk, ignore_errors=True)
    rows = (info.get("mini") or {}).get("rows")
    if rows == 0 and df.get("report", {}).get("after") in ("yes", "partial"):
        problems.append("the harmonized table has 0 participant rows but the report says %r: without "
                        "participant data nothing is reproduced - the verdict must be 'no' (printed-cell "
                        "arithmetic is an internal-consistency check, not a reproduction)"
                        % df["report"]["after"])
    info["risk"] = risk_flags(df, findings)
    info["routine"] = is_routine(rows, df, findings, problems)
    review = {"key": key, "checked": now(), "ok": not problems, "problems": problems,
              "warnings": warnings, "info": info}
    with open(os.path.join(d, "review.json"), "w", encoding="utf-8") as fh:
        json.dump(review, fh, indent=1, ensure_ascii=False, default=str)
    set_status(key, "checked_ok" if not problems else "checked_fail")
    return review


_RANK = {"yes": 3, "partial": 2, "no": 1}


def risk_flags(df, findings):
    """What the supervisor must look at before applying (empty = routine)."""
    r = []
    side = df.get("sidecar_changes", [])
    if any(s["field"] == "dv_polarity" for s in side):
        r.append("polarity")
    if any(s["field"] in ("dv_domain", "veracity", "timepoint", "role") for s in side):
        r.append("sidecar_meaning")
    if any(s["field"] == "row" for s in side):
        r.append("dv_added_or_removed")
    if df.get("retrieved"):
        r.append("retrieved_data")
    if df.get("role_changes"):
        r.append("arm_roles")
    if df.get("n_control_arms", 0) > 1:
        r.append("several_control_arms")
    sh = df.get("harmonized_shape") or {}
    if sh and (sh.get("real", {}).get("rows") != sh.get("staged", {}).get("rows")):
        r.append("rows_changed")
    if df.get("columns_removed"):
        r.append("columns_removed")
    rb, ra = df.get("report", {}).get("before"), df.get("report", {}).get("after")
    if rb in _RANK and ra in _RANK and _RANK[ra] < _RANK[rb]:
        r.append("verdict_down")
    if findings and findings.get("owner_questions"):
        r.append("owner_questions")
    return r


def is_routine(rows, df, findings, problems):
    """Safe to apply in bulk after the supervisor's spot check (everything else is reviewed one
    by one): a passing study whose change cannot move a pooled number - no participant data and
    verdict 'no' - or with data, no flagged change and no unmatched 'yes'."""
    if problems:
        return False
    after = df.get("report", {}).get("after")
    risk = [r for r in risk_flags(df, findings) if r != "owner_questions"]
    if rows == 0:
        return after == "no"
    if risk:
        return False
    if after == "yes" and findings and any(c.get("match") is False for c in findings.get("cells") or []):
        return False
    return after in ("yes", "partial", "no")


def fix_nodata_verdict(key):
    """Set the verdict of a 0-row study to 'no' in the staged report and the findings."""
    r = os.path.join(proj(key), "Reproduction", key + ".md")
    t = open(r, encoding="utf-8", newline="").read()
    m = re.search(r"^\*\*reproduced:\*\*\s*(yes|partial)\s*$", t, re.M)
    if not m:
        return False
    t = t[:m.start()] + "**reproduced:** no" + t[m.end():]
    t = re.sub(r"^\*\*reason:\*\*", "**reason:** (verdict set to no by the supervisor %s: without "
               "participant data nothing is reproduced; printed-cell arithmetic is only an "
               "internal-consistency check)" % datetime.date.today().isoformat(), t, count=1, flags=re.M)
    open(r, "w", encoding="utf-8", newline="").write(t)
    f = os.path.join(key_dir(key), "findings.json")
    if os.path.isfile(f):
        d = json.load(open(f, encoding="utf-8"))
        d["verdict"] = "no"
        json.dump(d, open(f, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    return True


def triage():
    """One row per checked study: verdicts, changes, risk flags (``triage.csv``)."""
    rows = []
    for key in sorted(statuses()):
        p = os.path.join(key_dir(key), "review.json")
        if not os.path.isfile(p):
            continue
        rev = json.load(open(p, encoding="utf-8"))
        i = rev.get("info", {})
        df = i.get("diff", {})
        c = i.get("cells", {})
        rows.append({"key": key, "ok": rev.get("ok"), "status": statuses()[key].get("status"),
                     "before": df.get("report", {}).get("before"), "after": df.get("report", {}).get("after"),
                     "changed": len(df.get("changed", [])) + len(df.get("added", [])),
                     "risk": ";".join(i.get("risk") or risk_flags(df, None)),
                     "routine": i.get("routine"), "rows": (i.get("mini") or {}).get("rows"),
                     "cells": "%s/%s" % (c.get("paper_found"), c.get("n")),
                     "problems": len(rev.get("problems", [])), "first_problem": (rev.get("problems") or [""])[0][:160]})
    out = os.path.join(WORK, "triage.csv")
    if rows:
        with open(out, "w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    return rows, out


def summary_line(rev):
    i = rev.get("info", {})
    df = i.get("diff", {})
    c = i.get("cells", {})
    v = i.get("verdict", {})
    pol = [s for s in df.get("sidecar_changes", []) if s["field"] == "dv_polarity"]
    return ("%s | %s | verdict %s->%s | changed %d added %d | sidecar %d (polarity %d) | cells paper %s/%s "
            "repro %s/%s | %d problems %d warnings" % (
                rev["key"], "PASS" if rev["ok"] else "FAIL", v.get("before"), v.get("after"),
                len(df.get("changed", [])), len(df.get("added", [])), len(df.get("sidecar_changes", [])),
                len(pol), c.get("paper_found"), c.get("n"), c.get("reproduced_found"),
                c.get("with_reproduced"), len(rev["problems"]), len(rev["warnings"]))
            + (" | risk: %s" % ",".join(i.get("risk") or []) if i.get("risk") else ""))


# ------------------------------------------------------------------ apply
def apply(key, yes=False):
    rev_p = os.path.join(key_dir(key), "review.json")
    rev = json.load(open(rev_p, encoding="utf-8")) if os.path.isfile(rev_p) else None
    if not rev or not rev.get("ok"):
        raise SystemExit("%s: no passing review - run --check first" % key)
    df = diff(key)
    if df["not_allowed"] or df["removed"] or df["extraction_changed"]:
        raise SystemExit("%s: the diff touches files the round may not change" % key)
    rels = df["changed"] + df["added"]
    # the project keeps a harmonized table compressed (Datasets hygiene): a plain twin the
    # harmonizer wrote is not copied when its .gz has the same content and the real folder
    # holds only the .gz (two copies would be read twice)
    import gzip
    for r in list(rels):
        if r.endswith(".csv") and (r + ".gz") in rels:
            real_plain = os.path.join(ROOT, "Datasets", key, *r.split("/"))
            s_plain = os.path.join(proj(key), "Datasets", key, *r.split("/"))
            try:
                same = open(s_plain, "rb").read() == gzip.open(s_plain + ".gz").read()
            except OSError:
                same = False
            if same and not os.path.exists(real_plain):
                rels.remove(r)
    # a plain table whose real counterpart is only the .gz: written compressed over the .gz
    gz_from_plain = [r for r in rels if r.endswith(".csv") and (r + ".gz") not in rels
                     and not os.path.exists(os.path.join(ROOT, "Datasets", key, *r.split("/")))
                     and os.path.isfile(os.path.join(ROOT, "Datasets", key, *(r + ".gz").split("/")))]
    for r in gz_from_plain:
        rels.remove(r)
    files = [("Datasets/%s/%s" % (key, r)) for r in rels]
    if df["report"]["changed"]:
        files.append("Reproduction/%s.md" % key)
    gz_files = [("Datasets/%s/%s" % (key, r)) for r in gz_from_plain]
    if not yes:
        print("would apply:", *(files + ["%s -> compressed over %s.gz" % (g, g) for g in gz_files]),
              sep="\n  ")
        return files + [g + ".gz" for g in gz_files]
    arch = os.path.join(ROOT, "archive", "_repro_round_%s" % datetime.date.today().isoformat(), key)
    for rel in gz_files:
        dst = os.path.join(ROOT, *(rel + ".gz").split("/"))
        src = os.path.join(proj(key), *rel.split("/"))
        a = os.path.join(arch, *(rel + ".gz").split("/"))
        os.makedirs(os.path.dirname(a), exist_ok=True)
        shutil.copy2(dst, a)
        with open(src, "rb") as fi, gzip.open(dst, "wb") as fo:
            shutil.copyfileobj(fi, fo)
    files = files + [g + ".gz" for g in gz_files]
    for rel in [f for f in files if not f.endswith(tuple(g + ".gz" for g in gz_files))]:
        dst = os.path.join(ROOT, *rel.split("/"))
        src = os.path.join(proj(key), *rel.split("/"))
        if os.path.isfile(dst):
            a = os.path.join(arch, *rel.split("/"))
            os.makedirs(os.path.dirname(a), exist_ok=True)
            shutil.copy2(dst, a)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(src, dst)
    set_status(key, "applied", files=files)
    return files


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--worklist", action="store_true")
    ap.add_argument("--stage", metavar="KEY")
    ap.add_argument("--restage", action="store_true")
    ap.add_argument("--prompt", metavar="KEY")
    ap.add_argument("--check", metavar="KEY")
    ap.add_argument("--keep", action="store_true", help="keep the check copy")
    ap.add_argument("--diff", metavar="KEY")
    ap.add_argument("--apply", metavar="KEY")
    ap.add_argument("--yes", action="store_true")
    ap.add_argument("--mark", nargs=2, metavar=("KEY", "STATUS"))
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--triage", action="store_true")
    ap.add_argument("--fix-nodata-verdict", metavar="KEY")
    a = ap.parse_args(argv)
    if a.worklist:
        rows, out = worklist()
        from collections import Counter
        print("%d studies -> %s" % (len(rows), out))
        print(Counter(r["status"] for r in rows))
    if a.stage:
        print(stage(a.stage, a.restage))
    if a.prompt:
        print(prompt(a.prompt))
    if a.check:
        rev = check(a.check, a.keep)
        print(summary_line(rev))
        for p in rev["problems"]:
            print("  PROBLEM:", p[:400])
        for w in rev["warnings"]:
            print("  warning:", w[:300])
        return 0 if rev["ok"] else 1
    if a.diff:
        print(json.dumps(diff(a.diff), indent=1, ensure_ascii=False, default=str))
    if a.apply:
        print("\n".join(apply(a.apply, a.yes)))
    if a.mark:
        set_status(a.mark[0], a.mark[1])
    if a.fix_nodata_verdict:
        print("fixed" if fix_nodata_verdict(a.fix_nodata_verdict) else "nothing to fix")
    if a.triage:
        rows, out = triage()
        print("%d checked studies -> %s" % (len(rows), out))
    if a.status:
        from collections import Counter
        print(Counter(e.get("status") for e in statuses().values()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
