#!/usr/bin/env python
"""Apply the owner-approved changes of the correction lane to the CANONICAL route.

Input: the lane's proposal files (``<key>.json`` with ``changes``).  Output: the changed
``Extraction/<Key>.json`` files and a log.  Nothing else is ever written: not ``Codings/``
(the other coders), not the SB / MM routes, not a key a running master batch holds.

Approved (decision of 2026-12-09)
---------------------------------
* kind ``rule`` - all of them;
* kind ``policy`` with P-control, P-timing, P-data, P-standardiser, P-scope (with the two owner
  corrections of ``SCOPE_OVERRIDES``) and P-onesided (``veracity_basis``; ``--exclude-veracity-basis``
  leaves it out);
* P-double, **translated**: a part is never set to ``eligible_primary 0``; the row gets
  ``aggregate_role = part`` and ``part_of`` (the pipeline pools the total by default and the
  parts with ``PREFER_PARTS=1``; ``Scripts/validate_aggregates.py``).  Only where the total
  can be found; a P-double row with no identifiable total (a counterfactual policy, an
  alternative definition, a subgroup whose full sample is another outcome) is ALSO marked a part,
  with an empty ``part_of`` (owner decision 2026-12-09), so the default pools equal the approved
  "keep the total" result; with ``PREFER_PARTS=1`` such a part drops no total.
  ``--double-without-total hold`` holds those rows instead;
* new and removed rows only as part of an approved change - they are listed in the report.

* the full-text exclusions of ``OWNER_EXCLUSIONS`` - the five studies the owner approved
  (2026-12-09), written on EVERY record of the canonical file as a one-item list, whether or not
  the proposal files carry the change.

Not applied (counted and listed as ``held``): every ``judgement``, every other change to
``Fulltext_Exclusion_Criterion`` (the owner list above is the only way to set one), any other
policy.

Owner corrections to P-scope (``SCOPE_OVERRIDES``, a table in this file, not an edit of the
proposal files): Jones et al. (2026) "COVID-19 vaccine knowledge" rows are CORE (``outcome_scope
core``, ``eligible_primary`` stays 1); Kobayashi et al. (2026) "HPV vaccine literacy (7 factual
items)" is transfer, as proposed.

Safety
------
* ``--dry-run`` is the default; ``--apply`` writes.
* A change is applied only where the file's current value equals the proposal's ``old``; a value
  that already equals ``new`` counts as ``already``; anything else is ``stale`` and listed.
* Every file is archived to ``archive/_lane_apply_<date>/Extraction/`` before it is written.
* Each changed record gets one line in ``Rationale_Notes`` (the record's own note field) naming
  the proposal file and what was applied; the per-change log is ``lane_apply_log.csv``.
* Idempotent: a second run applies 0.

Usage::

    python Scripts/apply_lane_proposals.py --proposals DIR [--root DIR]            # dry run
    python Scripts/apply_lane_proposals.py --proposals DIR --root COPY --apply --out DIR
"""
import argparse
import copy
import csv
import glob
import json
import os
import re
import shutil
import sys
from collections import Counter, defaultdict
from datetime import date

SCRIPTS = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(SCRIPTS)

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

APPROVED_POLICIES = ("P-control", "P-timing", "P-data", "P-standardiser", "P-double", "P-scope",
                     "P-onesided")

#: Owner decision 2026-12-09 on P-scope: per study key, the rows (matched on a substring of the
#: row's ``dv_name``; ``""`` matches every row, the first entry that matches wins) whose scope
#: fields are NOT what the proposal says.  ``fields`` replaces the ``new`` value of the proposal's
#: change of that field; a field the table does not name stays as proposed.  ``extra``: a row the
#: proposal does not change at all (blank ``outcome_scope``) gets the entry's ``outcome_scope``.
#: Jones: the COVID-19 knowledge rows are core, so ``eligible_primary`` is not dropped.
#: Kobayashi: confirmed as proposed (listed so the decision is on the record).
SCOPE_OVERRIDES = {
    "Jones et al. (2026)": [
        {"match": "COVID-19 vaccine knowledge",
         "fields": {"outcome_scope": "core", "eligible_primary": 1},
         "note": "owner 2026-12-09: core, not transfer"}],
    "Kobayashi et al. (2026)": [
        {"match": "HPV vaccine literacy (7 factual items",
         "fields": {"outcome_scope": "transfer", "eligible_primary": 0},
         "note": "owner 2026-12-09: transfer, as proposed"}],
    # kept, transfer only (no exclusion): every row the proposal moves out of the core pool
    "Zhang et al. (2024)": [
        {"match": "", "fields": {"outcome_scope": "transfer", "eligible_primary": 0},
         "note": "owner 2026-12-09: kept, transfer only"}],
    "Ahmad et al. (2024)": [
        {"match": "", "fields": {"outcome_scope": "transfer", "eligible_primary": 0},
         "note": "owner 2026-12-09: kept, transfer only"}],
    # guideline adherence is the proximal outcome (transfer); anxiety, resilience and every
    # other row are unrelated.  ``extra``: rows the proposal does not touch get the scope too.
    "Gidron et al. (2023)": [
        {"match": "adherence", "fields": {"outcome_scope": "transfer"}, "extra": True,
         "note": "owner 2026-12-09: guideline adherence is transfer"},
        {"match": "", "fields": {"outcome_scope": "unrelated"}, "extra": True,
         "note": "owner 2026-12-09: everything else is unrelated"}],
    # every rating of manipulativeness (manipulation / emotion discernment, technique
    # recognition) is a core outcome.  Confidence in such a rating stays transfer.
    "Pennycook et al. (2024)": [
        {"match": "Manipulation discernment", "fields": {"outcome_scope": "core", "eligible_primary": 1},
         "note": "owner 2026-12-09: manipulativeness ratings are core"},
        {"match": "Emotion discernment", "fields": {"outcome_scope": "core", "eligible_primary": 1},
         "note": "owner 2026-12-09: manipulativeness ratings are core"}],
    "Roozenbeek et al. (2022 a)": [
        {"match": "Technique recognition", "fields": {"outcome_scope": "core", "eligible_primary": 1},
         "note": "owner 2026-12-09: technique recognition is core"}],
    "Fendt et al. (2026 d)": [
        {"match": "technique recognition", "fields": {"outcome_scope": "core", "eligible_primary": 1},
         "note": "owner 2026-12-09: technique recognition is core"}],
}

#: Owner decision 2026-12-09: full-text exclusions, written on every record of the canonical
#: file.  Only these five; every other ``Fulltext_Exclusion_Criterion`` proposal stays held.
OWNER_EXCLUSIONS = {
    "Comer et al. (2008)": "domain_mismatch",
    "Tjaden & Gninafon (2022)": "domain_mismatch",
    "Schreurs & Vandenbosch (2026)": "domain_mismatch",
    "SEMENOG et al. (2020)": "domain_mismatch",
    "Okop et al. (2025)": "C1",
    "Minihold et al. (2024)": "domain_mismatch",
    "Vanderhoven et al. (2014)": "domain_mismatch",
}
CRITERION_FIELD = "Fulltext_Exclusion_Criterion"
NOTE_TAG = "Lane corrections"
LOG_COLS = ["key", "record", "row", "field", "kind", "policy", "outcome", "reason", "old", "new",
            "current", "why"]
SPECIAL = ("<new row>", "<remove row>")


# ------------------------------------------------------------------ what is approved
def classify(change, include_veracity_basis=True, skip_policies=()):
    """``(approved, reason)`` for one proposed change, before the file is looked at."""
    field, kind, policy = change.get("field"), change.get("kind"), change.get("policy") or ""
    if (policy or kind) in skip_policies:
        return False, f"held: {policy or kind} skipped on request"
    if field == CRITERION_FIELD:
        return False, "held: full-text exclusion (only the owner's list sets one)"
    if field == "veracity_basis":
        return (include_veracity_basis and kind in ("rule", "policy"),
                "held: veracity_basis (--exclude-veracity-basis)" if not include_veracity_basis
                else "held: veracity_basis proposed as a judgement")
    if kind == "rule":
        return True, ""
    if kind == "policy":
        if policy in APPROVED_POLICIES:
            return True, ""
        return False, f"held: {policy or 'policy'} not approved"
    return False, f"held: {kind}"


# ------------------------------------------------------------------ the file
def blank(v):
    return v is None or v == "" or v == [] or v == {}


def same(a, b):
    if blank(a) and blank(b):
        return True
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool) \
            and not isinstance(b, bool):
        return abs(a - b) <= 1e-12 * max(1.0, abs(a), abs(b))
    return a == b


def detect_format(text, data):
    """How the file was written, so that an unchanged file round-trips byte for byte."""
    body = text.lstrip("﻿")
    for indent in (2, 1, 4):
        for ascii_only in (False, True):
            for newline in ("\r\n", "\n"):
                out = json.dumps(data, indent=indent, ensure_ascii=ascii_only).replace("\n", newline)
                for tail in (newline, ""):
                    if out + tail == body:
                        return {"indent": indent, "ensure_ascii": ascii_only, "newline": newline,
                                "tail": tail, "exact": True}
    return {"indent": 2, "ensure_ascii": False, "newline": "\r\n" if "\r\n" in text else "\n",
            "tail": "", "exact": False}


def dumps(data, fmt):
    return json.dumps(data, indent=fmt["indent"], ensure_ascii=fmt["ensure_ascii"]
                      ).replace("\n", fmt["newline"]) + fmt["tail"]


def busy_keys(root):
    """The study keys held by a master-agent batch that is still running."""
    state = os.path.join(root, "temp", "mm_route", "master_state.json")
    if not os.path.isfile(state):
        return set()
    try:
        with open(state, encoding="utf-8") as fh:
            st = json.load(fh)
    except Exception:
        return set()
    running = [b for b, v in (st.get("batches") or {}).items() if v.get("status") == "running"]
    out = set()
    for batch in running:
        path = os.path.join(root, "temp", "mm_route", "master_batches", batch + ".txt")
        try:
            with open(path, encoding="utf-8") as fh:
                out |= {line[len("Study key: "):].strip() for line in fh if line.startswith("Study key: ")}
        except OSError:
            continue
    return out


# ------------------------------------------------------------------ P-double: the total of a part
def _name(value):
    return re.sub(r"[^a-z0-9]+", " ", str(value or "").lower()).strip()


def _cell(rec, dv):
    return (str(dv.get("Intervention_ID") or ""), _name(dv.get("group1_label")),
            _name(dv.get("group2_label")), _name(dv.get("timepoint_1")))


_ROWS = re.compile(r"\brows?\s+((?:\d+(?:\.\d+)?(?:\s*[-–]\s*\d+(?:\.\d+)?)?)"
                   r"(?:\s*(?:,|\+|and|&)\s*\d+(?:\.\d+)?(?:\s*[-–]\s*\d+(?:\.\d+)?)?)*)", re.I)


def referenced_rows(why, record):
    """``{(record, row)}`` named in ``why`` ("rows 0-1", "row 3", "rows 3.0-3.7")."""
    found = set()
    for text in _ROWS.findall(why or ""):
        for piece in re.split(r"\s*(?:,|\+|and|&)\s*", text):
            m = re.fullmatch(r"(\d+)(?:\.(\d+))?(?:\s*[-–]\s*(\d+)(?:\.(\d+))?)?", piece.strip())
            if not m:
                continue
            a_rec, a_row, b_rec, b_row = m.groups()
            if a_row is not None:                         # record.row
                rec_a, lo = int(a_rec), int(a_row)
                hi = int(b_row) if b_row is not None else lo
                rec_b = int(b_rec) if b_rec is not None else rec_a
                if rec_a == rec_b:
                    found |= {(rec_a, r) for r in range(lo, min(hi, lo + 80) + 1)}
            else:                                          # row of the part's own record
                lo = int(a_rec)
                hi = int(b_rec) if b_rec is not None else lo
                found |= {(record, r) for r in range(lo, min(hi, lo + 80) + 1)}
    return found


def find_total(recs, record, row, why, parts, original=None):
    """The ``dv_name`` of the total a part belongs to, or ``""``.

    Rows the explanation names come first (an eligible row that is no part), then a row of the
    same outcome name in the part's own comparison (a subgroup of the full sample).  A part
    whose total cannot be found says so by an empty ``part_of``.  "Eligible" is read from the file
    as it was BEFORE this run (``original``): a total the scope policy takes out of the pool is
    still the total of its parts.
    """
    original = original or recs
    dvs = recs[record]["DV_Metrics"]
    me = dvs[row]

    def eligible(i, j):
        return (i, j) not in parts and (i, j) != (record, row) and 0 <= i < len(recs) \
            and 0 <= j < len(recs[i]["DV_Metrics"]) and i < len(original) \
            and j < len(original[i]["DV_Metrics"]) and original[i]["DV_Metrics"][j].get("eligible_primary") == 1

    named = [recs[i]["DV_Metrics"][j] for i, j in sorted(referenced_rows(why, record)) if eligible(i, j)]
    if named:
        mine = [d for d in named if _cell(recs[record], d) == _cell(recs[record], me)]
        names = {d.get("dv_name") for d in (mine or named) if d.get("dv_name")}
        if len(names) == 1:
            return names.pop()
    twins = [d for j, d in enumerate(dvs) if eligible(record, j) and _name(d.get("dv_name")) ==
             _name(me.get("dv_name")) and _cell(recs[record], d) == _cell(recs[record], me)]
    return me.get("dv_name") if twins else ""


# ------------------------------------------------------------------ one study
class Study:
    def __init__(self, key, recs):
        self.key, self.recs = key, recs
        self.original = copy.deepcopy(recs)
        self.log = []
        self.touched = defaultdict(Counter)            # record -> {label: n}
        self.parts = set()

    def note(self, change, outcome, reason="", current=None, new=None):
        self.log.append({
            "key": self.key, "record": change.get("record"), "row": change.get("row"),
            "field": change.get("field"), "kind": change.get("kind"), "policy": change.get("policy") or "",
            "outcome": outcome, "reason": reason, "old": _short(change.get("old")),
            "new": _short(change.get("new") if new is None else new), "current": _short(current),
            "why": (change.get("why") or "")[:160]})

    # -- locating the target ------------------------------------------------
    def target(self, change):
        i, j = change.get("record"), change.get("row")
        if not isinstance(i, int) or not 0 <= i < len(self.recs):
            return None, None, "record missing"
        if j is None:
            return self.recs[i], i, ""
        dvs = self.recs[i].get("DV_Metrics") or []
        if not isinstance(j, int) or not 0 <= j < len(dvs):
            return None, None, "row missing"
        return dvs[j], i, ""

    def set_field(self, change, label):
        obj, i, why = self.target(change)
        if obj is None:
            self.note(change, "stale", why)
            return
        field, old, new = change["field"], change.get("old"), change.get("new")
        current = obj.get(field)
        if same(current, new):
            self.note(change, "already", "", current)
        elif not same(current, old):
            self.note(change, "stale", "the file no longer holds the proposal's old value", current)
        else:
            if blank(new) and field not in obj:
                self.note(change, "already", "", current)
            else:
                obj[field] = new
                self.touched[i][label] += 1
                self.note(change, "applied", "", current)

    def new_row(self, change, label):
        i = change.get("record")
        if not isinstance(i, int) or not 0 <= i < len(self.recs):
            self.note(change, "stale", "record missing")
            return
        dvs = self.recs[i].setdefault("DV_Metrics", [])
        row = change.get("new")
        ident = lambda d: (_name(d.get("dv_name")), _name(d.get("comparison_label")),  # noqa: E731
                           _name(d.get("group1_label")), _name(d.get("group2_label")),
                           _name(d.get("timepoint_1")), str(d.get("Intervention_ID") or ""))
        if not isinstance(row, dict):
            self.note(change, "stale", "no row in the proposal")
        elif any(ident(d) == ident(row) for d in dvs if isinstance(d, dict)):
            self.note(change, "already", "a row with this name, arms and time exists")
        else:
            dvs.append(copy.deepcopy(row))
            self.touched[i][label] += 1
            self.note(change, "applied", "new row appended", None, row.get("dv_name"))

    def remove_row(self, change, label, removals):
        obj, i, why = self.target(change)
        if obj is None:
            self.note(change, "already" if why == "row missing" else "stale", why)
        elif _name(obj.get("dv_name")) != _name(change.get("old")):
            self.note(change, "stale", "the row at this index is another outcome", obj.get("dv_name"))
        else:
            removals.append((i, change["row"]))
            self.touched[i][label] += 1
            self.note(change, "applied", "row removed", obj.get("dv_name"))

    def owner_exclusion(self, criterion):
        """The owner's full-text exclusion on EVERY record of the file."""
        for i, rec in enumerate(self.recs):
            change = {"record": i, "row": None, "field": CRITERION_FIELD, "old": None,
                      "new": [criterion], "kind": "owner", "policy": "owner-exclusion",
                      "why": "owner decision 2026-12-09"}
            current = rec.get(CRITERION_FIELD)
            have = current if isinstance(current, list) else ([current] if not blank(current) else [])
            if criterion in have:
                self.note(change, "already", "", current)
            elif have:
                self.note(change, "stale", "the record already carries other criteria", current)
            else:
                rec[CRITERION_FIELD] = [criterion]
                self.touched[i]["owner-exclusion"] += 1
                self.note(change, "applied", "", current)

    def translate_double(self, change, without_total="part"):
        """P-double: ``aggregate_role = part`` (+ ``part_of``), never ``eligible_primary 0``."""
        obj, i, why = self.target(change)
        if obj is None or change.get("row") is None:
            self.note(change, "stale", why or "not a result row")
            return
        if change.get("new") != 0:
            self.note(change, "held", "held: P-double change that does not drop a row")
            return
        if obj.get("aggregate_role") == "part":
            self.note(change, "already", "", obj.get("aggregate_role"))
            return
        if obj.get("eligible_primary") != 1 and not same(obj.get("eligible_primary"), change.get("old")):
            self.note(change, "stale", "the row is no longer a primary result", obj.get("eligible_primary"))
            return
        total = find_total(self.recs, i, change["row"], change.get("why"), self.parts, self.original)
        if not total and without_total != "part":
            self.note(change, "held", "held: P-double without an identifiable total "
                                      "(--double-without-total part marks it a part anyway)",
                      obj.get("eligible_primary"))
            return
        obj["aggregate_role"] = "part"
        if total:
            obj["part_of"] = total
        self.touched[i]["P-double (aggregate_role part)"] += 1
        self.note(change, "applied", "part of: " + (total or "(total not identified)"), obj.get("eligible_primary"),
                  "aggregate_role=part; part_of=" + (total or ""))


def _short(value):
    text = json.dumps(value, ensure_ascii=False) if not isinstance(value, str) else value
    return text if len(text) <= 120 else text[:117] + "..."


def scope_entry(key, name, extra_only=False):
    """The first override entry of ``key`` that matches a row's ``dv_name``."""
    name = str(name or "").lower()
    for entry in SCOPE_OVERRIDES.get(key, ()):
        if entry["match"].lower() in name and (entry.get("extra") or not extra_only):
            return entry
    return None


def scope_override(key, recs, change):
    """The owner's correction of a P-scope change, or ``None``: ``(note, fields)``."""
    if change.get("policy") != "P-scope" or change.get("row") is None:
        return None
    try:
        name = recs[change["record"]]["DV_Metrics"][change["row"]].get("dv_name")
    except (IndexError, KeyError, TypeError):
        return None
    entry = scope_entry(key, name)
    if entry and change.get("field") in entry["fields"]:
        return entry["note"], entry["fields"]
    return None


def scope_extras(key, recs, scoped):
    """Synthetic P-scope changes for the rows an ``extra`` entry covers and no proposal touches."""
    out = []
    for i, rec in enumerate(recs):
        for j, dv in enumerate(rec.get("DV_Metrics") or []):
            if not isinstance(dv, dict) or (i, j) in scoped or not blank(dv.get("outcome_scope")):
                continue
            entry = scope_entry(key, dv.get("dv_name"), extra_only=True)
            if entry:
                out.append({"record": i, "row": j, "field": "outcome_scope", "old": None,
                            "new": entry["fields"]["outcome_scope"], "kind": "policy",
                            "policy": "P-scope", "why": f"OWNER DECISION ({entry['note']}); the proposal "
                                                         "does not touch this row"})
    return out


def apply_study(key, recs, proposal, include_veracity_basis=True, without_total="part",
                skip_policies=(), owner_exclusions=True):
    """Apply one proposal to ``recs`` in place; returns the :class:`Study` with its log."""
    study = Study(key, recs)
    plain, doubles, news, removes = [], [], [], []
    for change in proposal.get("changes") or []:
        ok, reason = classify(change, include_veracity_basis, skip_policies)
        if not ok:
            if change.get("field") == CRITERION_FIELD and key in OWNER_EXCLUSIONS and owner_exclusions:
                reason = "held here: the owner exclusion list sets it on every record"
            study.note(change, "held", reason)
            continue
        override = scope_override(key, recs, change)
        if override:
            note, fields = override
            change = dict(change, new=fields[change["field"]], why=f"OWNER OVERRIDE ({note}). "
                                                                       + (change.get("why") or ""))
        field, policy = change.get("field"), change.get("policy") or ""
        label = policy if policy else "rule"
        if policy == "P-double" and field == "eligible_primary":
            doubles.append((change, label))
            study.parts.add((change.get("record"), change.get("row")))
        elif field == "<new row>":
            news.append((change, label))
        elif field == "<remove row>":
            removes.append((change, label))
        else:
            plain.append((change, label))
    scoped = {(c.get("record"), c.get("row")) for c, _ in plain if c.get("field") == "outcome_scope"}
    plain += [(c, "P-scope") for c in scope_extras(key, recs, scoped)]
    # the same cell proposed twice: the first one wins, the rest are listed
    seen = set()
    for change, label in plain:
        cell = (change.get("record"), change.get("row"), change.get("field"))
        if cell in seen:
            study.note(change, "stale", "the same field is changed twice in this proposal")
            continue
        seen.add(cell)
        study.set_field(change, label)
    for change, label in doubles:
        study.translate_double(change, without_total)
    for change, label in news:
        study.new_row(change, label)
    removals = []
    for change, label in removes:
        study.remove_row(change, label, removals)
    for i, j in sorted(set(removals), reverse=True):
        del study.recs[i]["DV_Metrics"][j]
    if owner_exclusions and key in OWNER_EXCLUSIONS and "owner-exclusion" not in skip_policies:
        study.owner_exclusion(OWNER_EXCLUSIONS[key])
    return study


def provenance(study, proposal_name):
    """One ``Rationale_Notes`` line per changed record."""
    stamp = date.today().isoformat()
    for i, counts in study.touched.items():
        if not counts:
            continue
        what = "; ".join(f"{label} {n}" for label, n in sorted(counts.items()))
        line = (f"{NOTE_TAG} {stamp} (round {study.round}, {proposal_name}): {what}.")
        old = study.recs[i].get("Rationale_Notes")
        study.recs[i]["Rationale_Notes"] = (str(old).rstrip() + "\n" + line) if old else line


# ------------------------------------------------------------------ the run
def run(proposals, root, apply=False, keys=None, include_veracity_basis=True, include_running=False,
        out=None, stamp=None, without_total="part", skip_policies=(), owner_exclusions=True):
    stamp = stamp or date.today().isoformat()
    extraction = os.path.join(root, "Extraction")
    busy = set() if include_running else busy_keys(root)
    log, per_key, written, notes = [], {}, [], []
    files = sorted(glob.glob(os.path.join(proposals, "*.json")))
    items, have = [], set()
    for path in files:
        try:
            with open(path, encoding="utf-8") as fh:
                proposal = json.load(fh)
        except Exception as exc:
            notes.append((os.path.basename(path), f"unreadable: {exc}"))
            continue
        if not isinstance(proposal, dict) or "changes" not in proposal or "key" not in proposal:
            notes.append((os.path.basename(path), "not a proposal"))
            continue
        items.append((path, proposal))
        have.add(proposal["key"])
    if owner_exclusions:                       # an excluded study needs no proposal file
        for key in OWNER_EXCLUSIONS:
            if key not in have:
                items.append((os.path.join(proposals, key + ".json"), {"key": key, "changes": []}))
    for path, proposal in items:
        key = proposal["key"]
        if keys and key not in keys:
            continue
        target = os.path.join(extraction, key + ".json")
        if key in busy:
            per_key[key] = {"status": "skipped: a master batch is running on this key"}
            continue
        if not os.path.isfile(target):
            per_key[key] = {"status": "skipped: no Extraction file"}
            continue
        with open(target, encoding="utf-8", newline="") as fh:
            text = fh.read()
        mtime = os.path.getmtime(target)
        data = json.loads(text.lstrip("﻿"))
        fmt = detect_format(text, data)
        recs = data if isinstance(data, list) else [data]
        study = apply_study(key, recs, proposal, include_veracity_basis, without_total, skip_policies,
                            owner_exclusions)
        study.round = proposal.get("round")
        counts = Counter(r["outcome"] for r in study.log)
        status = "unchanged"
        if counts["applied"]:
            provenance(study, os.path.basename(path))
            status = "changed"
            if apply:
                if os.path.getmtime(target) != mtime:
                    status = "skipped: the file changed while it was read"
                else:
                    archive = os.path.join(root, "archive", f"_lane_apply_{stamp}", "Extraction")
                    os.makedirs(archive, exist_ok=True)
                    dest = os.path.join(archive, key + ".json")
                    n = 2
                    while os.path.exists(dest):
                        dest = os.path.join(archive, f"{key} ({n}).json")
                        n += 1
                    shutil.copy2(target, dest)
                    tmp = os.path.join(root, "temp", f"lane_apply_{os.getpid()}.json")
                    os.makedirs(os.path.dirname(tmp), exist_ok=True)
                    with open(tmp, "w", encoding="utf-8", newline="") as fh:
                        fh.write(dumps(data if isinstance(data, list) else recs[0], fmt))
                    os.replace(tmp, target)
                    written.append(key)
        per_key[key] = {"status": status, "counts": counts, "exact_format": fmt["exact"]}
        log += study.log
    if out:
        os.makedirs(out, exist_ok=True)
        with open(os.path.join(out, "lane_apply_log.csv"), "w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=LOG_COLS)
            writer.writeheader()
            writer.writerows(log)
    return {"log": log, "per_key": per_key, "written": written, "notes": notes, "busy": sorted(busy)}


def report(result, apply):
    log = result["log"]
    by = defaultdict(Counter)
    for r in log:
        by[r["policy"] or r["kind"]][r["outcome"]] += 1
    print(("APPLIED" if apply else "DRY RUN (nothing written)") + f": {len(result['per_key'])} proposal file(s)")
    print(f"{'policy / kind':26s}{'applied':>8s}{'already':>8s}{'stale':>7s}{'held':>7s}")
    for name in sorted(by, key=lambda n: -by[n]["applied"]):
        c = by[name]
        print(f"{name:26s}{c['applied']:8d}{c['already']:8d}{c['stale']:7d}{c['held']:7d}")
    total = Counter(r["outcome"] for r in log)
    print(f"{'total':26s}{total['applied']:8d}{total['already']:8d}{total['stale']:7d}{total['held']:7d}")
    changed = [k for k, v in result["per_key"].items() if v.get("status") == "changed"]
    print(f"studies with an applicable change: {len(changed)}; written: {len(result['written'])}")
    skipped = {k: v["status"] for k, v in result["per_key"].items() if v["status"].startswith("skipped")}
    if skipped:
        print("skipped studies:", skipped)
    if result["busy"]:
        print("held by a running master batch:", result["busy"])
    new_rows = [r for r in log if r["field"] == "<new row>" and r["outcome"] == "applied"]
    removed = [r for r in log if r["field"] == "<remove row>" and r["outcome"] == "applied"]
    print(f"new rows {len(new_rows)} / removed rows {len(removed)} (approved rule / policy changes):")
    for r in new_rows[:200]:
        print(f"   + {r['key']} [{r['record']}] {r['new']}  ({r['policy'] or r['kind']})")
    for r in removed:
        print(f"   - {r['key']} [{r['record']}.{r['row']}] {r['current']}  ({r['policy'] or r['kind']})")
    doubles = [r for r in log if r["policy"] == "P-double" and r["outcome"] == "applied"]
    found = sum(1 for r in doubles if "(total not identified)" not in r["reason"])
    held = sum(1 for r in log if r["policy"] == "P-double" and r["outcome"] == "held"
               and "identifiable total" in r["reason"])
    print(f"P-double -> part: {len(doubles)} row(s) ({found} with their total named); "
          f"held for want of a total: {held}")
    stale = Counter((r["policy"] or r["kind"], r["reason"]) for r in log if r["outcome"] == "stale")
    for (policy, reason), n in stale.most_common(8):
        print(f"   stale {n:4d} {policy}: {reason}")
    for name, reason in result["notes"]:
        print("   note:", name, reason)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--proposals", required=True, help="folder with the lane's <key>.json proposals")
    ap.add_argument("--root", default=ROOT, help="project folder (default: this project)")
    ap.add_argument("--apply", action="store_true", help="write (default: dry run)")
    ap.add_argument("--out", default=None, help="folder for lane_apply_log.csv (default: none)")
    ap.add_argument("--key", action="append", help="only this study key (repeatable)")
    ap.add_argument("--exclude-veracity-basis", action="store_true",
                    help="leave the changes that set veracity_basis (P-onesided) out")
    ap.add_argument("--no-owner-exclusions", action="store_true",
                    help="do not write the owner's full-text exclusions (OWNER_EXCLUSIONS)")
    ap.add_argument("--double-without-total", choices=("hold", "part"), default="part",
                    help="a P-double row with no identifiable total: mark it a part with an empty "
                         "part_of (default) or hold it")
    ap.add_argument("--skip-policy", action="append", default=[],
                    help="leave this policy (or kind, e.g. rule) out; repeatable")
    ap.add_argument("--include-running", action="store_true",
                    help="also write keys a running master batch holds (races)")
    args = ap.parse_args(argv)
    result = run(os.path.abspath(args.proposals), os.path.abspath(args.root), apply=args.apply,
                 keys=set(args.key) if args.key else None,
                 include_veracity_basis=not args.exclude_veracity_basis,
                 owner_exclusions=not args.no_owner_exclusions,
                 include_running=args.include_running, without_total=args.double_without_total,
                 skip_policies=tuple(args.skip_policy),
                 out=os.path.abspath(args.out) if args.out else None)
    report(result, args.apply)
    return 0


if __name__ == "__main__":
    sys.exit(main())
