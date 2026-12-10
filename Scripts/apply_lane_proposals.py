#!/usr/bin/env python
"""Apply the owner-approved changes of the correction lane to the CANONICAL route.

Input: the lane's proposal files (``<key>.json`` with ``changes``).  Output: the changed
``Extraction/<Key>.json`` files and a log.  Nothing else is ever written: not ``Codings/``
(the other coders), not the SB / MM routes, not a key a running master batch holds.

Approved (decision of 2026-12-09)
---------------------------------
* kind ``rule`` - all of them;
* kind ``policy`` with P-control, P-timing, P-data, P-standardiser, P-scope (with the owner
  corrections of ``SCOPE_OVERRIDES``), P-onesided (``veracity_basis``; ``--exclude-veracity-basis``
  leaves it out), P-design (non-randomised designs are kept: the ``randomisation`` field, the design
  notes in ``study_issues``) and P-informative (general accurate information against a control);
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

* kind ``owner`` (owner decision 2026-12-10): a judgement the owner has settled, converted by the
  lane into ``kind: "owner"`` with ``"decision": "<Q-id>"`` (``Q-A1`` ...).  Every field is allowed,
  including ``Fulltext_Exclusion_Criterion``: that one is set on EVERY record of the file (a string
  or list becomes the record's list; empty clears the criterion = the study is included), where the
  record still holds the proposal's ``old`` set.  An owner change wins over a policy change of the
  same cell.  No flag; the report lists them per Q-id.  A ``judgement`` and an ``owner`` change
  without a decision id stay held.

Not applied (counted and listed as ``held``): every ``judgement``, every other change to
``Fulltext_Exclusion_Criterion`` (the owner list above is the only way to set one), any other
policy.

Owner decisions of 2026-12-09 that need NO override because the proposals already say it (the
tests keep the reading): Tommasi et al. (2023) is kept without exclusion (critical thinking
unrelated, self-nudging transfer); Jalbert et al. (2025) keeps its individual experiments and the
pooled "Experiment 4" rows are ineligible; Hirshleifer et al. (2026): exposure to / sharing of
misinformation core, platform usage unrelated.

Owner corrections to P-scope (``SCOPE_OVERRIDES``, a table in this file, not an edit of the
proposal files): Jones et al. (2026) "COVID-19 vaccine knowledge" rows are CORE (``outcome_scope
core``, ``eligible_primary`` stays 1); Kobayashi et al. (2026) "HPV vaccine literacy (7 factual
items)" is transfer, as proposed.

Structure changes (HELD by default, own section of the report)
-------------------------------------------------------------
* ``<move row to experiment>`` (Tommasi et al. (2023): rows into new experiment records;
  Dutta-Powell et al. (2024): rows into an existing one) - ``--move-rows``: a target ``Study_ID``
  that is not in the file gets a NEW record at the end, every record-level field copied from the
  source record except the ``Study_ID`` the proposal sets; one that is in the file receives the
  rows (its ``Interventions`` list gains the source's entries it lacks, by ``Intervention_ID`` -
  all of them when the move empties the source, else those the moved rows refer to).  The moved
  rows (after their other approved changes) leave the source record; a source record the move
  EMPTIES is dropped (never one that still holds rows; the original file is archived first and
  the report lists the drop).  New records carry the source's ``N_Analyzed`` / ``n_arms`` and so
  on - the proposal says they still have to be coded per sample.  A target id used by ANOTHER key
  is ``stale``.  After a move the proposal's row indices are void: a rerun finds the mark
  ``[row indices of this proposal are no longer valid]`` in ``Rationale_Notes`` and counts the
  whole file as ``already``.
* ``<field>@<Study_ID>`` - a record-level change for the record with that id (the lane's builder
  writes them for the new records); applied after the moves; held when the record is not in the
  file (the move that creates it needs ``--move-rows``); on a record created in this run the
  copied value is replaced.
* ``Study_ID`` changes (Fendt et al. (2026 b): the two ids swapped) - ``--swap-study-ids``: all of
  a key's id changes are applied ATOMICALLY (every old value must match, the ids must stay unique
  within the key and unused by another key, else nothing changes).  ``Study_ID`` is the IRR join
  key: the report lists the ``Codings/<Key> - *.json`` files (other coders, SB, MM) that carry the
  old ids.  They are never edited.

Frozen proposals
----------------
The lane keeps adding AND rewriting proposal files.  A dry run with ``--out`` therefore freezes
them: every proposal file is copied to ``<out>/proposals_frozen/`` and listed with its SHA-256 in
``lane_apply_snapshot.json`` (and in the report).  ``--apply --snapshot <file>`` reads the files
from that frozen folder (``--proposals`` is then not needed), still verifies every hash - a frozen
file that no longer matches, or is gone, is skipped and listed - and so applies EXACTLY what the dry
run showed, whatever the lane does to the live folder afterwards.  A snapshot without a frozen
folder (an older one) still works against ``--proposals``: a file that has changed since, or is
new, is listed and left out.  ``--apply`` without a snapshot is refused unless
``--allow-live-proposals`` says that the folder is frozen.  An apply copies the frozen folder
beside the archived originals (``archive/_lane_apply_<date>/proposals_frozen``).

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

    python Scripts/apply_lane_proposals.py --proposals DIR [--root DIR] --out OUT   # dry run
    python Scripts/apply_lane_proposals.py --root COPY --apply \
        --snapshot OUT/lane_apply_snapshot.json --out OUT2 [--move-rows] [--swap-study-ids]
"""
import argparse
import contextlib
import copy
import csv
import glob
import hashlib
import io
import json
import os
import re
import shutil
import sys
from collections import Counter, defaultdict
from datetime import date, datetime

SCRIPTS = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(SCRIPTS)

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

APPROVED_POLICIES = ("P-control", "P-timing", "P-data", "P-standardiser", "P-double", "P-scope",
                     "P-onesided", "P-design", "P-informative")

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
    # kept (no exclusion; its domain_mismatch proposal stays held): ALL outcomes are transfer.
    # eligible_primary stays as proposed (0 where the proposal sets it); the rows the proposal does
    # not touch get outcome_scope transfer too.
    "Nagler et al. (2023)": [
        {"match": "", "fields": {"outcome_scope": "transfer"}, "extra": True,
         "note": "owner 2026-12-09: all outcomes are transfer"}],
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
            "current", "why", "decision", "pass"]
SPECIAL = ("<new row>", "<remove row>")
STRUCT_MOVE = "<move row to experiment>"
#: free-text note fields: several proposals for one note are joined, never one against the other
NOTE_FIELDS = ("study_issues",)
SNAPSHOT_NAME = "lane_apply_snapshot.json"
FROZEN_DIR = "proposals_frozen"


# ------------------------------------------------------------------ what is approved
def classify(change, include_veracity_basis=True, skip_policies=()):
    """``(approved, reason)`` for one proposed change, before the file is looked at."""
    field, kind, policy = change.get("field"), change.get("kind"), change.get("policy") or ""
    if (policy or kind) in skip_policies:
        return False, f"held: {policy or kind} skipped on request"
    if kind == "owner":
        if not str(change.get("decision") or "").strip():
            return False, "held: owner change without a decision id"
        return True, ""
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


def crit_set(value):
    """The criteria a ``Fulltext_Exclusion_Criterion`` value names (string, list or empty)."""
    if blank(value):
        return frozenset()
    if isinstance(value, (list, tuple, set, frozenset)):
        return frozenset(str(x).strip() for x in value if str(x).strip())
    return frozenset([str(value).strip()])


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
        self.structure = []
        self.created, self.emptied, self.moved_into, self.dropped = set(), {}, {}, []
        self._veracity, self._skip = True, ()
        self.parts = set()

    def note(self, change, outcome, reason="", current=None, new=None):
        self.log.append({
            "key": self.key, "record": change.get("record"), "row": change.get("row"),
            "field": change.get("field"), "kind": change.get("kind"), "policy": change.get("policy") or "",
            "outcome": outcome, "reason": reason, "old": _short(change.get("old")),
            "new": _short(change.get("new") if new is None else new), "current": _short(current),
            "why": (change.get("why") or "")[:160], "decision": change.get("decision") or "",
            "pass": change.get("pass") or ""})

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

    def set_field(self, change, label, chain=()):
        """``chain``: the values other changes of this cell in the same proposal set; a winning change
        also applies where the file holds one of them (the earlier change was applied before)."""
        obj, i, why = self.target(change)
        if obj is None:
            self.note(change, "stale", why)
            return
        field, old, new = change["field"], change.get("old"), change.get("new")
        current = obj.get(field)
        if same(current, new):
            self.note(change, "already", "", current)
        elif not same(current, old) and not any(same(current, v) for v in chain if not blank(v)):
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

    # -- structure changes (held unless asked for) ----------------------------
    def structure_moves(self, changes, removals, enabled, ctx):
        """Rows to another experiment record: a NEW record, or an EXISTING one (merge)."""
        groups = {}
        for c in changes:
            groups.setdefault(str(c.get("new")), []).append(c)
        moved_rows = Counter((c.get("record"), c.get("row")) for c in changes)
        left = {}
        for i in {c.get("record") for c in changes if isinstance(c.get("record"), int)}:
            if 0 <= i < len(self.recs):
                left[i] = len(self.recs[i].get("DV_Metrics") or []) - len({r for (rec, r) in moved_rows if rec == i})
        for target, items in groups.items():
            sources = sorted({c.get("record") for c in items}, key=str)
            t_idx = next((k for k, r in enumerate(self.recs) if isinstance(r, dict)
                          and r.get("Study_ID") == target), None)
            info = {"type": "move", "key": self.key, "target": target, "rows": len(items),
                    "source": sources, "enabled": enabled, "status": "held",
                    "into": "existing record" if t_idx is not None else "new record",
                    "source_rows_left": {i: left.get(i) for i in sources}}
            self.structure.append(info)
            for i in sources:                                       # emptied: dropped with the flag
                if isinstance(i, int) and left.get(i) == 0 and t_idx != i:
                    self.emptied.setdefault(i, {"into": target, "info": info})
            if not enabled:
                for c in items:
                    self.note(c, "held", "held: row move to another experiment record (--move-rows)")
                continue
            bad = [c for c in items if c.get("row") is None or self.target(c)[0] is None
                   or moved_rows[(c.get("record"), c.get("row"))] > 1]
            if len(sources) != 1 or bad or t_idx == sources[0]:
                info["status"] = "stale"
                for c in items:
                    self.note(c, "stale", "source record / row missing, or a row is moved twice, or the "
                                          "rows come from several records, or the target is the source")
                self.emptied.pop(sources[0], None) if sources else None
                continue
            if t_idx is None and ctx is not None and target in ctx.ids_elsewhere(self.key):
                info["status"] = "stale"
                for c in items:
                    self.note(c, "stale", f"{target} is the Study_ID of another key")
                self.emptied.pop(sources[0], None)
                continue
            i = sources[0]
            src = self.recs[i]
            rows = sorted({c["row"] for c in items})
            moved = [copy.deepcopy(src["DV_Metrics"][j]) for j in rows]
            if t_idx is None:                                       # a new record at the end
                new = {k: copy.deepcopy(v) for k, v in src.items() if k != "DV_Metrics"}
                new["Study_ID"] = target
                new["DV_Metrics"] = moved
                self.recs.append(new)
                t_idx = len(self.recs) - 1
                self.created.add(t_idx)
                merged = 0
            else:                                                   # an existing record: merge
                dest = self.recs[t_idx]
                dest.setdefault("DV_Metrics", []).extend(moved)
                merged = self.merge_interventions(src, dest, moved, everything=(left.get(i) == 0))
            removals.extend((i, j) for j in rows)
            tail = f"; {merged} intervention entr{'y' if merged == 1 else 'ies'} merged" if merged else ""
            self.touched[t_idx][f"structure: {len(rows)} rows moved in from {src.get('Study_ID')}{tail}"] += 1
            self.touched[i][f"structure: {len(rows)} rows moved to {target}"] += 1
            info["status"] = "applied"
            info["merged_interventions"] = merged
            self.moved_into[i] = t_idx
            for c in items:
                self.note(c, "applied", f"moved to the {'existing' if t_idx not in self.created else 'new'} "
                                        f"record {target}", None, target)

    @staticmethod
    def merge_interventions(src, dest, moved_rows, everything):
        """Intervention entries of ``src`` that ``dest`` lacks (by ``Intervention_ID``): all of them
        when the move empties ``src``, else only those a moved row refers to."""
        entries = src.get("Interventions")
        if not isinstance(entries, list):
            return 0
        have = {str(e.get("Intervention_ID")) for e in (dest.get("Interventions") or []) if isinstance(e, dict)}
        used = {str(d.get("Intervention_ID")) for d in moved_rows if isinstance(d, dict) and d.get("Intervention_ID")}
        add = [e for e in entries if isinstance(e, dict) and str(e.get("Intervention_ID")) not in have
               and (everything or str(e.get("Intervention_ID")) in used)]
        if add:
            dest.setdefault("Interventions", [])
            if not isinstance(dest["Interventions"], list):
                return 0
            dest["Interventions"].extend(copy.deepcopy(e) for e in add)
        return len(add)

    def drop_emptied(self, enabled):
        """Drop the records a move emptied - only with ``--move-rows``, only when really empty."""
        for i in sorted(self.emptied, reverse=True):
            spec = self.emptied[i]
            sid = self.recs[i].get("Study_ID") if i < len(self.recs) else None
            info = {"type": "drop", "key": self.key, "record": i, "Study_ID": sid,
                    "into": spec["into"], "enabled": enabled, "status": "held"}
            self.structure.append(info)
            if not enabled or spec["info"].get("status") != "applied":
                continue
            if self.recs[i].get("DV_Metrics"):                      # never a record that still has rows
                info["status"] = "kept (still holds rows)"
                continue
            del self.recs[i]
            self.touched = defaultdict(Counter, {(k - 1 if k > i else k): v
                                                 for k, v in self.touched.items() if k != i})
            self.created = {(k - 1 if k > i else k) for k in self.created if k != i}
            info["status"] = "dropped"
            self.dropped.append(sid)
            self.log.append({"key": self.key, "record": i, "row": None, "field": "<drop record>",
                             "kind": "policy", "policy": "P-double", "outcome": "applied",
                             "reason": f"record {sid} emptied by the move into {spec['into']}",
                             "old": _short(sid), "new": "", "current": "", "why": ""})

    def record_level_at(self, changes, enabled_moves):
        """Changes ``<field>@<Study_ID>``: a record-level change for the record of that id."""
        for c in changes:
            field, _, sid = str(c["field"]).partition("@")
            base = dict(c, field=field)
            ok, why = classify(base, self._veracity, self._skip)
            if not ok:
                self.note(c, "held", why)
                continue
            if c.get("row") is not None:
                self.note(c, "held", "held: a row-level change addressed by Study_ID is not supported")
                continue
            idx = next((k for k, r in enumerate(self.recs) if isinstance(r, dict) and r.get("Study_ID") == sid), None)
            if idx is None:
                self.note(c, "held", f"held: no record {sid} in the file"
                                     + ("" if enabled_moves else " (the row move that creates it needs --move-rows)"))
                continue
            rec = self.recs[idx]
            current, new = rec.get(field), c.get("new")
            if same(current, new):
                self.note(c, "already", "", current)
            elif idx in self.created or same(current, c.get("old")):
                rec[field] = new
                self.touched[idx][c.get("policy") or "rule"] += 1
                self.note(c, "applied", f"record {sid}" + (" (new record: the copied value is replaced)"
                                                           if idx in self.created and not same(current, c.get("old")) else ""),
                          current)
            else:
                self.note(c, "stale", f"record {sid} no longer holds the proposal's old value", current)

    def structure_swaps(self, changes, enabled, ctx):
        if not changes:
            return
        olds = [c.get("old") for c in changes]
        info = {"type": "swap", "key": self.key, "enabled": enabled, "status": "held",
                "mapping": {f"[{c.get('record')}] {c.get('old')}": c.get("new") for c in changes},
                "routes": ctx.route_ids(self.key, [str(o) for o in olds]) if ctx is not None else {}}
        self.structure.append(info)
        if not enabled:
            for c in changes:
                self.note(c, "held", "held: Study_ID change (--swap-study-ids)")
            return
        problems = []
        valid = [c for c in changes if isinstance(c.get("record"), int) and 0 <= c["record"] < len(self.recs)]
        if len(valid) != len(changes):
            problems.append("a record is missing")
        if valid and all(same(self.recs[c["record"]].get("Study_ID"), c.get("new")) for c in valid):
            info["status"] = "already"
            for c in changes:
                self.note(c, "already", "", self.recs[c["record"]].get("Study_ID") if c in valid else None)
            return
        for c in valid:
            if not same(self.recs[c["record"]].get("Study_ID"), c.get("old")):
                problems.append(f"record {c['record']} holds {self.recs[c['record']].get('Study_ID')!r}, "
                                f"the proposal expects {c.get('old')!r}")
        after = [r.get("Study_ID") for r in self.recs]
        for c in valid:
            after[c["record"]] = c.get("new")
        if len({a for a in after if a}) != len([a for a in after if a]):
            problems.append("the ids would not be unique within the key")
        if ctx is not None:
            clash = {c.get("new") for c in valid} & ctx.ids_elsewhere(self.key)
            if clash:
                problems.append(f"the id(s) {sorted(clash)} belong to another key")
        if problems:
            info["status"] = "stale"
            for c in changes:
                self.note(c, "stale", "atomic Study_ID change refused: " + "; ".join(problems))
            return
        for c in valid:
            self.recs[c["record"]]["Study_ID"] = c["new"]
            self.touched[c["record"]]["Study_ID swapped"] += 1
        info["status"] = "applied"
        for c in changes:
            self.note(c, "applied", "atomic with the other Study_ID changes of this key",
                      c.get("old"))

    def owner_criterion(self, change):
        """An owner-decided ``Fulltext_Exclusion_Criterion`` on EVERY record of the file."""
        target, old = crit_set(change.get("new")), crit_set(change.get("old"))
        value = sorted(target)
        for i, rec in enumerate(self.recs):
            one = dict(change, record=i, row=None)
            current = rec.get(CRITERION_FIELD)
            have = crit_set(current)
            if have == target:
                self.note(one, "already", "", current)
            elif have == old:
                if not target and CRITERION_FIELD not in rec:
                    self.note(one, "already", "", current)
                    continue
                rec[CRITERION_FIELD] = value
                self.touched[i][f"owner {change.get('decision')}"] += 1
                self.note(one, "applied", "", current)
            else:
                self.note(one, "stale", "the record holds another criterion than the proposal's old one", current)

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


# ------------------------------------------------------------------ structure changes
class Context:
    """What the structure changes need to know about the rest of the project (read-only)."""

    def __init__(self, root):
        self.root = root
        self._ids = None

    def ids_elsewhere(self, key):
        """Study_IDs that a canonical file of ANOTHER key carries."""
        if self._ids is None:
            self._ids = {}
            folder = os.path.join(self.root, "Extraction")
            for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
                if not name.endswith(".json"):
                    continue
                try:
                    with open(os.path.join(folder, name), encoding="utf-8") as fh:
                        data = json.load(fh)
                except Exception:
                    continue
                for rec in data if isinstance(data, list) else [data]:
                    if isinstance(rec, dict) and rec.get("Study_ID"):
                        self._ids.setdefault(str(rec["Study_ID"]), set()).add(name[:-5])
        return {i for i, keys in self._ids.items() if keys - {key}}

    def route_ids(self, key, ids):
        """``{Codings/<Key> - *.json: {Study_ID: records}}`` for the ids the files still carry."""
        out = {}
        folder = os.path.join(self.root, "Codings")
        if not os.path.isdir(folder):
            return out
        for name in sorted(os.listdir(folder)):
            if not (name.startswith(key + " - ") and name.endswith(".json")):
                continue
            try:
                with open(os.path.join(folder, name), encoding="utf-8") as fh:
                    data = json.load(fh)
            except Exception:
                continue
            seen = Counter(str(r.get("Study_ID")) for r in (data if isinstance(data, list) else [data])
                           if isinstance(r, dict))
            hit = {i: seen[i] for i in ids if seen.get(i)}
            if hit:
                out[name] = hit
        return out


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


MOVED_MARK = "[row indices of this proposal are no longer valid]"


def structure_done(recs, rnd, name):
    """True when an earlier ``--move-rows`` run of THIS proposal file left its mark: the record
    indices of its changes no longer mean what they did, so the whole file counts as applied."""
    tag = f"(round {rnd}, {name})"
    return bool(name) and any(isinstance(r, dict) and tag in str(r.get("Rationale_Notes") or "")
                              and MOVED_MARK in str(r.get("Rationale_Notes") or "") for r in recs)


def merge_notes(plain, study):
    """Join several changes of one free-text note field of a record into ONE change (all texts kept)."""
    seen, out = {}, []
    for change, label in plain:
        cell = (change.get("record"), change.get("row"), change.get("field"))
        if change.get("field") in NOTE_FIELDS and isinstance(change.get("new"), str):
            if cell in seen:
                first = seen[cell]
                if change["new"] not in first[0]["new"].split("\n"):
                    first[0]["new"] += "\n" + change["new"]
                study.note(change, "already", "merged into the first change of this note (its new value "
                                              "carries every text)")
                continue
            change = dict(change)
            seen[cell] = (change, label)
        out.append((change, label))
    return out


def apply_study(key, recs, proposal, include_veracity_basis=True, without_total="part",
                skip_policies=(), owner_exclusions=True, structure=None, name=""):
    """Apply one proposal to ``recs`` in place; returns the :class:`Study` with its log.

    ``structure``: ``{"moves": bool, "swaps": bool, "ctx": Context}`` - row moves and Study_ID
    changes are held unless their flag is set."""
    structure = structure or {}
    study = Study(key, recs)
    study._veracity, study._skip = include_veracity_basis, skip_policies
    if structure_done(recs, proposal.get("round"), name):
        for change in proposal.get("changes") or []:
            study.note(change, "already", "an earlier --move-rows run of this proposal moved rows: "
                                          "its row indices no longer apply")
        study.round = proposal.get("round")
        return study
    plain, doubles, news, removes, moves, swaps, ats, criteria = [], [], [], [], [], [], [], []
    for change in proposal.get("changes") or []:
        if change.get("field") == CRITERION_FIELD and change.get("row") is None:
            ok, reason = classify(change, include_veracity_basis, skip_policies)
            if ok and change.get("kind") == "owner":
                criteria.append(change)
                continue
        if "@" in str(change.get("field")):
            ats.append(change)
            continue
        if change.get("field") == STRUCT_MOVE:
            moves.append(change)
            continue
        if change.get("field") == "Study_ID" and change.get("row") is None:
            swaps.append(change)
            continue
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
        if change.get("kind") == "owner":
            label = f"owner {change.get('decision')}"
        if policy == "P-double" and field == "eligible_primary":
            doubles.append((change, label))
            study.parts.add((change.get("record"), change.get("row")))
        elif field == "<new row>":
            news.append((change, label))
        elif field == "<remove row>":
            removes.append((change, label))
        else:
            plain.append((change, label))
    plain.sort(key=lambda t: 0 if t[0].get("kind") == "owner" else 1)       # an owner decision wins its cell
    for change in criteria:
        study.owner_criterion(change)
    scoped = {(c.get("record"), c.get("row")) for c, _ in plain if c.get("field") == "outcome_scope"}
    plain += [(c, "P-scope") for c in scope_extras(key, recs, scoped)]
    plain = merge_notes(plain, study)
    # the same cell proposed twice: the first one wins - except that a LATER owner decision supersedes
    # an earlier one (Q-F4 corrects Q-F2); the same value twice is no conflict
    groups = {}
    for n, (change, label) in enumerate(plain):
        groups.setdefault((change.get("record"), change.get("row"), change.get("field")), []).append(n)
    winner = {}
    for cell, members in groups.items():
        owners = [n for n in members if plain[n][0].get("kind") == "owner"]
        if owners:
            winner[cell] = owners[-1]
            continue
        win = members[0]                    # the first change wins, unless a later one CONTINUES it:
        for m in members[1:]:               # a change whose old value is the earlier change's new value
            if same(plain[m][0].get("old"), plain[win][0].get("new")) and not blank(plain[win][0].get("new")):
                win = m
        winner[cell] = win
    for n, (change, label) in enumerate(plain):
        cell = (change.get("record"), change.get("row"), change.get("field"))
        w = winner[cell]
        if n != w:
            keep = plain[w][0]
            if same(change.get("new"), keep.get("new")):
                study.note(change, "already", "the same change is proposed twice in this proposal")
            elif same(change.get("new"), keep.get("old")) and keep.get("kind") != "owner":
                study.note(change, "already", "an earlier step of a chain that the later change of this "
                                              "proposal continues")
            elif keep.get("kind") == "owner":
                study.note(change, "stale", f"superseded by the owner decision {keep.get('decision')} "
                                            "(the same field, a later change)")
            else:
                study.note(change, "stale", "the same field is changed twice in this proposal")
            continue
        study.set_field(change, label, [v for m in groups[cell] if m != n
                                        for v in (plain[m][0].get("new"), plain[m][0].get("old"))])
    for change, label in doubles:
        study.translate_double(change, without_total)
    for change, label in news:
        study.new_row(change, label)
    removals = []
    for change, label in removes:
        study.remove_row(change, label, removals)
    study.structure_moves(moves, removals, bool(structure.get("moves")), structure.get("ctx")) \
        if moves else None
    for i, j in sorted(set(removals), reverse=True):
        del study.recs[i]["DV_Metrics"][j]
    study.record_level_at(ats, bool(structure.get("moves")))
    study.structure_swaps(swaps, bool(structure.get("swaps")), structure.get("ctx"))
    study.drop_emptied(bool(structure.get("moves")))
    if owner_exclusions and key in OWNER_EXCLUSIONS and "owner-exclusion" not in skip_policies:
        study.owner_exclusion(OWNER_EXCLUSIONS[key])
    return study


def provenance(study, proposal_name):
    """One ``Rationale_Notes`` line per changed record."""
    stamp = date.today().isoformat()
    for i, counts in study.touched.items():
        if not counts or i >= len(study.recs):
            continue
        what = "; ".join(f"{label} {n}" for label, n in sorted(counts.items()))
        line = (f"{NOTE_TAG} {stamp} (round {study.round}, {proposal_name}): {what}.")
        if any(label.startswith("structure:") for label in counts):
            line += " " + MOVED_MARK
        old = study.recs[i].get("Rationale_Notes")
        study.recs[i]["Rationale_Notes"] = (str(old).rstrip() + "\n" + line) if old else line


# ------------------------------------------------------------------ the run
def read_snapshot(path):
    with open(path, encoding="utf-8") as fh:
        snap = json.load(fh)
    if not isinstance(snap, dict) or not isinstance(snap.get("files"), list):
        raise ValueError(f"{path} is not a proposal snapshot")
    return snap


def combined_hash(files):
    h = hashlib.sha256()
    for f in sorted(files, key=lambda f: f["name"]):
        h.update(f"{f['name']}\0{f['sha256']}\n".encode("utf-8"))
    return h.hexdigest()


def run(proposals, root, apply=False, keys=None, include_veracity_basis=True, include_running=False,
        out=None, stamp=None, without_total="part", skip_policies=(), owner_exclusions=True,
        snapshot=None, move_rows=False, swap_study_ids=False, from_frozen=False, freeze=True):
    stamp = stamp or date.today().isoformat()
    extraction = os.path.join(root, "Extraction")
    busy = set() if include_running else busy_keys(root)
    ctx = Context(root)
    structure = {"moves": move_rows, "swaps": swap_study_ids, "ctx": ctx}
    log, per_key, written, notes, struct = [], {}, [], [], []
    on_disk = sorted(glob.glob(os.path.join(proposals, "*.json")))
    wanted = None
    if snapshot is not None:
        wanted = {f["name"]: f["sha256"] for f in snapshot["files"]}
    items, have, taken, raws = [], set(), [], {}
    for path in on_disk:
        name = os.path.basename(path)
        try:
            with open(path, "rb") as fh:
                raw = fh.read()
            proposal = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            notes.append((name, f"unreadable: {exc}"))
            continue
        if not isinstance(proposal, dict) or "changes" not in proposal or "key" not in proposal:
            notes.append((name, "not a proposal"))
            continue
        entry = {"name": name, "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw),
                 "key": proposal["key"], "round": proposal.get("round")}
        taken.append(entry)
        raws[name] = raw
        if wanted is not None:
            if name not in wanted:
                notes.append((name, "not in the snapshot (a proposal added after it): left out"))
                continue
            if wanted[name] != entry["sha256"]:
                notes.append((name, ("the frozen copy no longer matches the snapshot hash: left out"
                                     if from_frozen else "changed since the snapshot: left out")))
                continue
        items.append((path, proposal))
        have.add(proposal["key"])
    if wanted is not None:
        for name in sorted(set(wanted) - {t["name"] for t in taken}):
            notes.append((name, "in the snapshot but gone from the " +
                          ("frozen folder" if from_frozen else "folder") + ": left out"))
    used = [t for t in taken if wanted is None or (t["name"] in wanted and wanted[t["name"]] == t["sha256"])]
    snap = {"created": datetime.now().isoformat(timespec="seconds"), "proposals": proposals,
            "n_files": len(used), "combined_sha256": combined_hash(used), "files": used}
    if snapshot is not None and snapshot.get("frozen_dir"):
        snap["frozen_dir"] = snapshot["frozen_dir"]
    elif out and freeze and snapshot is None:
        snap["frozen_dir"] = FROZEN_DIR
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
                            owner_exclusions, structure, os.path.basename(path))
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
        struct += study.structure
    snapshot_path = None
    if out:
        os.makedirs(out, exist_ok=True)
        with open(os.path.join(out, "lane_apply_log.csv"), "w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=LOG_COLS)
            writer.writeheader()
            writer.writerows(log)
        snapshot_path = os.path.join(out, SNAPSHOT_NAME)
        if snapshot is None and freeze:                 # the proposals, exactly as this run read them
            frozen = os.path.join(out, FROZEN_DIR)
            if os.path.isdir(frozen):
                shutil.rmtree(frozen)
            os.makedirs(frozen)
            for entry in used:
                with open(os.path.join(frozen, entry["name"]), "wb") as fh:
                    fh.write(raws[entry["name"]])
        with open(snapshot_path, "w", encoding="utf-8") as fh:
            json.dump(snap, fh, indent=1, ensure_ascii=False)
    if apply and written:                        # what was applied, next to the archived originals
        folder = os.path.join(root, "archive", f"_lane_apply_{stamp}")
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, SNAPSHOT_NAME), "w", encoding="utf-8") as fh:
            json.dump(snap, fh, indent=1, ensure_ascii=False)
        if from_frozen:                                 # the proposals that were applied, beside the originals
            shutil.copytree(proposals, os.path.join(folder, FROZEN_DIR), dirs_exist_ok=True)
    return {"log": log, "per_key": per_key, "written": written, "notes": notes, "busy": sorted(busy),
            "structure": struct, "snapshot": snap, "snapshot_path": snapshot_path,
            "frozen": snapshot is not None, "from_frozen": from_frozen, "proposals_dir": proposals}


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
    snap = result["snapshot"]
    print(f"proposal snapshot: {snap['n_files']} file(s), combined sha256 {snap['combined_sha256'][:16]}..."
          + (f" (read from the frozen copy {result['proposals_dir']}, hashes verified)" if result.get("from_frozen")
             else " (frozen: --snapshot, live folder)" if result["frozen"] else " (live folder)")
          + (f"; written to {result['snapshot_path']}" if result["snapshot_path"] else ""))
    owner_report(log)
    pass_report(log)
    structure_report(result["structure"])


def owner_report(log):
    """The owner-decided changes (kind ``owner``), per Q-id."""
    owner = [r for r in log if r["kind"] == "owner"]
    print("OWNER DECISIONS (kind owner, applied without a flag), per Q-id:")
    if not owner:
        print("   none")
        return
    by = defaultdict(Counter)
    studies = defaultdict(set)
    for r in owner:
        by[r["decision"] or "(no id)"][r["outcome"]] += 1
        if r["outcome"] == "applied":
            studies[r["decision"] or "(no id)"].add(r["key"])
    print(f"   {'Q-id':10s}{'applied':>8s}{'already':>8s}{'stale':>7s}{'held':>7s}  studies changed")
    for q in sorted(by):
        c = by[q]
        print(f"   {q:10s}{c['applied']:8d}{c['already']:8d}{c['stale']:7d}{c['held']:7d}  {len(studies[q])}")
    for r in owner:
        if r["outcome"] in ("stale", "held"):
            print(f"   {r['outcome']:6s} {r['decision'] or '(no id)'} {r['key']} [{r['record']}] {r['field']}: {r['reason']}")


def pass_report(log):
    """The lane's tagged passes (``pass``: r59-randomisation, r59-paired, ...), per kind / policy."""
    tagged = [r for r in log if r.get("pass")]
    print("LANE PASSES (the proposals' own `pass` tag), per kind / policy:")
    if not tagged:
        print("   none")
        return
    by = defaultdict(Counter)
    for r in tagged:
        by[(r["pass"], r["kind"], r["policy"] or "-", r["field"] if not str(r["field"]).startswith("<") else r["field"])][r["outcome"]] += 1
    print(f"   {'pass / kind / policy / field':62s}{'applied':>8s}{'already':>8s}{'stale':>7s}{'held':>7s}")
    for k in sorted(by):
        c = by[k]
        print(f"   {' / '.join(k):62s}{c['applied']:8d}{c['already']:8d}{c['stale']:7d}{c['held']:7d}")


def structure_report(struct):
    """Own section: the changes that need a flag (row moves, Study_ID changes)."""
    print("STRUCTURE CHANGES (held unless --move-rows / --swap-study-ids is given):")
    if not struct:
        print("   none")
    for s in struct:
        state = f"[{s['status']}]"
        if s["type"] == "move":
            left = ", ".join(f"record {i}: {n} row(s) left" for i, n in s["source_rows_left"].items())
            merged = f"; {s['merged_interventions']} intervention entr(y/ies) merged" \
                if s.get("merged_interventions") else ""
            print(f"   move {s['key']}: {s['rows']} row(s) of record {s['source']} -> {s['into']} "
                  f"{s['target']} {state}; source {left}{merged}")
        elif s["type"] == "drop":
            print(f"   drop {s['key']}: record {s['record']} ({s['Study_ID']}), emptied by its move into "
                  f"{s['into']}: {s['status']}" + ("  (archived original: archive/_lane_apply_<date>/Extraction)"
                                                    if s["status"] == "dropped" else ""))
        else:
            print(f"   swap {s['key']}: {s['mapping']} {state}")
            for name, ids in s["routes"].items():
                print(f"        route file {name} carries the old ids {ids} (never edited)")
            if not s["routes"]:
                print("        no Codings/<Key> - *.json carries an old id")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--proposals", default=None,
                    help="folder with the lane's <key>.json proposals (not needed with a --snapshot "
                         "that has a frozen folder)")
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
    ap.add_argument("--snapshot", default=None,
                    help="apply exactly the proposal files (and hashes) of this snapshot "
                         f"({SNAPSHOT_NAME}, written by a dry run with --out)")
    ap.add_argument("--allow-live-proposals", action="store_true",
                    help="--apply without --snapshot (the folder is known to be frozen)")
    ap.add_argument("--move-rows", action="store_true",
                    help="apply <move row to experiment> changes (new experiment records)")
    ap.add_argument("--swap-study-ids", action="store_true",
                    help="apply Study_ID changes of a key atomically (the IRR join key; never edits Codings/)")
    ap.add_argument("--include-running", action="store_true",
                    help="also write keys a running master batch holds (races)")
    args = ap.parse_args(argv)
    if args.apply and not args.snapshot and not args.allow_live_proposals:
        ap.error("--apply needs --snapshot <file> (the proposals keep changing); "
                 "--allow-live-proposals overrides")
    snapshot = read_snapshot(args.snapshot) if args.snapshot else None
    proposals, from_frozen = args.proposals, False
    if snapshot and snapshot.get("frozen_dir"):
        frozen = os.path.join(os.path.dirname(os.path.abspath(args.snapshot)), snapshot["frozen_dir"])
        if os.path.isdir(frozen):
            proposals, from_frozen = frozen, True
        elif not args.proposals:
            ap.error(f"the snapshot's frozen folder {frozen} is missing; pass --proposals to read the "
                     "live folder (hashes are still verified)")
    if not proposals:
        ap.error("--proposals is needed (the snapshot has no frozen folder)")
    result = run(os.path.abspath(proposals), os.path.abspath(args.root), apply=args.apply,
                 from_frozen=from_frozen,
                 keys=set(args.key) if args.key else None,
                 include_veracity_basis=not args.exclude_veracity_basis,
                 owner_exclusions=not args.no_owner_exclusions,
                 include_running=args.include_running, without_total=args.double_without_total,
                 skip_policies=tuple(args.skip_policy), snapshot=snapshot,
                 move_rows=args.move_rows, swap_study_ids=args.swap_study_ids,
                 out=os.path.abspath(args.out) if args.out else None)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        report(result, args.apply)
    text = buf.getvalue()
    if args.out:
        listing = "\n".join(f"  {f['sha256']}  {f['name']}  ({f['key']}, round {f['round']})"
                            for f in result["snapshot"]["files"])
        full = text + "\nPROPOSAL FILES (sha256, name):\n" + listing + "\n"
        with open(os.path.join(os.path.abspath(args.out), "lane_apply_report.txt"), "w",
                  encoding="utf-8") as fh:
            fh.write(full)
    print(text, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
