#!/usr/bin/env python
"""Swap (or rename) the ``Study_ID`` of a study key in the canonical file AND in the other routes.

``Study_ID`` is the join key of the inter-coder merge, so a corrected id in
``Extraction/<Key>.json`` is only half a fix: the files of the other coders
(``Codings/<Key> - <Coder>.json``) either carry the old labelling of the same experiments (they
must follow) or already carry the right one (they must NOT change).  This script decides per
route record, by CONTENT, and changes nothing unless ``--apply`` is given.

What it does
------------
1. The new ids come from the lane's proposal file (``--proposals DIR``: the key's ``Study_ID``
   changes) or from ``--map OLD=NEW`` (repeatable).  The canonical file is rewritten atomically:
   every id, and the ``<old id>_I<n>`` ``Intervention_ID`` strings of the record (its
   ``Interventions`` list and its DV rows) follow, unless ``--keep-intervention-ids``.
2. Every route file ``Codings/<Key> - *.json`` is matched to the canonical records by content
   (``N_Analyzed``, ``n_arms``): the assignment with the least total N difference wins; a tie
   or a close second is AMBIGUOUS and that file is left alone (listed).  A route record that
   carries one of the swapped ids gets the id of the canonical record it matches; one that
   already has it, or that uses another naming scheme (``Fendt2026b_Exp1`` in the MM route), is
   left as it is.
3. Everything else that names an old id (the ``.md`` notes, ``Datasets/<Key>/``,
   ``Reproduction/<Key>.md``) is only LISTED with the number of mentions - never edited.

Safety: dry run unless ``--apply``; every file is archived to ``archive/_study_id_swap_<date>/``
before it is written; all new files are written to ``temp/`` first and moved into place only when
every write succeeded; ids stay unique within a file and unused by another key; a key a running
master batch holds is refused; idempotent (a second run finds nothing to change); each file keeps
its JSON format; only the id strings change - no DV value, span or other field.

Usage::

    python Scripts/swap_study_ids_routes.py --key "Fendt et al. (2026 b)" --proposals DIR --root COPY
    python Scripts/swap_study_ids_routes.py --key "Fendt et al. (2026 b)" --proposals DIR --root COPY --apply
"""
import argparse
import csv
import glob
import itertools
import json
import os
import re
import shutil
import sys
from datetime import date

SCRIPTS = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(SCRIPTS)
sys.path.insert(0, SCRIPTS)
import apply_lane_proposals as AP  # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

TEXT_EXT = (".csv", ".json", ".md", ".txt", ".py", ".yaml", ".yml")
MAX_MATCH_RECORDS = 8
AMBIGUOUS_RATIO = 2.0          # the best assignment must cost less than 1/2 of the next one


# ------------------------------------------------------------------ the mapping
def mapping_from_proposal(proposals, key):
    """``{record index: (old, new)}`` from the key's ``Study_ID`` changes in a proposal folder."""
    path = os.path.join(proposals, key + ".json")
    with open(path, encoding="utf-8") as fh:
        prop = json.load(fh)
    return {c["record"]: (c.get("old"), c["new"]) for c in prop.get("changes") or []
            if c.get("field") == "Study_ID" and c.get("row") is None and isinstance(c.get("record"), int)}


def mapping_from_pairs(recs, pairs):
    """``{record index: (old, new)}`` for the records whose id is a key of ``pairs``."""
    return {i: (r.get("Study_ID"), pairs[r.get("Study_ID")]) for i, r in enumerate(recs)
            if isinstance(r, dict) and r.get("Study_ID") in pairs}


# ------------------------------------------------------------------ content matching
def _n(rec):
    try:
        return float(rec.get("N_Analyzed"))
    except (TypeError, ValueError):
        return None


def pair_cost(route_rec, canon_rec):
    a, b = _n(route_rec), _n(canon_rec)
    cost = 1e6 if a is None or b is None else abs(a - b)
    if route_rec.get("n_arms") != canon_rec.get("n_arms"):
        cost += 1e3
    return cost


def match_records(route, canon):
    """``(assignment, cost, second_cost, ambiguous)``: route index -> canonical index."""
    if not route or len(route) > MAX_MATCH_RECORDS or len(route) > len(canon):
        return None, None, None, True
    best = second = None
    best_perm = None
    for perm in itertools.permutations(range(len(canon)), len(route)):
        cost = sum(pair_cost(route[i], canon[j]) for i, j in enumerate(perm))
        if best is None or cost < best:
            best, second, best_perm = cost, best, perm
        elif second is None or cost < second:
            second = cost
    ambiguous = (second is not None and second > 0 and best * AMBIGUOUS_RATIO > second) \
        or (second is not None and second == best) or best >= 1e3
    return {i: j for i, j in enumerate(best_perm)}, best, second, ambiguous


# ------------------------------------------------------------------ rewriting one file
def rename_intervention_ids(rec, old, new):
    """Rename ``<old>_...`` Intervention_ID strings of one record; returns the number renamed."""
    n = 0
    prefix = f"{old}_"

    def fix(obj):
        nonlocal n
        v = obj.get("Intervention_ID")
        if isinstance(v, str) and v.startswith(prefix):
            obj["Intervention_ID"] = f"{new}_" + v[len(prefix):]
            n += 1

    for iv in rec.get("Interventions") or []:
        if isinstance(iv, dict):
            fix(iv)
    for dv in rec.get("DV_Metrics") or []:
        if isinstance(dv, dict):
            fix(dv)
    return n


def apply_ids(recs, targets, rename_interventions=True):
    """Set ``targets`` ``{index: new id}`` on ``recs`` in place (all at once); returns what changed."""
    changed = []
    olds = {i: recs[i].get("Study_ID") for i in targets}
    for i, new in targets.items():
        old = olds[i]
        if old == new:
            continue
        n = 0
        if rename_interventions and isinstance(old, str):
            n = rename_intervention_ids(recs[i], old, new)
        recs[i]["Study_ID"] = new
        changed.append({"record": i, "old": old, "new": new, "intervention_ids": n})
    return changed


def read_json_file(path):
    with open(path, encoding="utf-8", newline="") as fh:
        text = fh.read()
    data = json.loads(text.lstrip("﻿"))
    fmt = AP.detect_format(text, data)
    return data, fmt, os.path.getmtime(path)


# ------------------------------------------------------------------ other mentions
def mentions(root, key, ids):
    """``{relative path: {id: count}}`` of the text files that still name an id (never edited)."""
    out = {}
    skip = {os.path.join("Extraction", key + ".json")}
    candidates = [os.path.join(root, "Extraction", key + ".md"), os.path.join(root, "Reproduction", key + ".md")]
    candidates += glob.glob(os.path.join(root, "Codings", glob.escape(key) + " - *.md"))
    for base in (os.path.join(root, "Datasets", key),):
        for dirpath, _dirs, files in os.walk(base):
            candidates += [os.path.join(dirpath, f) for f in files]
    for path in candidates:
        if not os.path.isfile(path) or not path.lower().endswith(TEXT_EXT):
            continue
        rel = os.path.relpath(path, root)
        if rel in skip or os.path.getsize(path) > 25_000_000:
            continue
        try:
            with open(path, encoding="utf-8", errors="ignore") as fh:
                text = fh.read()
        except OSError:
            continue
        hit = {i: len(re.findall(re.escape(i) + r"(?![A-Za-z0-9])", text)) for i in ids if i}
        hit = {i: n for i, n in hit.items() if n}
        if hit:
            out[rel] = hit
    return out


# ------------------------------------------------------------------ the plan
def plan(root, key, mapping, rename_interventions=True):
    canon_path = os.path.join(root, "Extraction", key + ".json")
    canon, cfmt, cmtime = read_json_file(canon_path)
    canon_recs = canon if isinstance(canon, list) else [canon]
    problems = []
    targets = {}
    for i, (old, new) in mapping.items():
        if not 0 <= i < len(canon_recs):
            problems.append(f"the proposal names record {i}, the file has {len(canon_recs)}")
            continue
        cur = canon_recs[i].get("Study_ID")
        if cur not in (old, new) and old is not None:
            problems.append(f"record {i} holds {cur!r}, expected {old!r} or {new!r}")
            continue
        targets[i] = new
    after = [targets.get(i, r.get("Study_ID")) for i, r in enumerate(canon_recs)]
    if len(set(after)) != len(after):
        problems.append("the new ids would not be unique within the file")
    ctx = AP.Context(root)
    clash = set(targets.values()) & ctx.ids_elsewhere(key)
    if clash:
        problems.append(f"the id(s) {sorted(clash)} belong to another key")
    swapped = {old for old, _ in mapping.values() if old} | set(targets.values())
    new_of_canon = {i: targets.get(i, r.get("Study_ID")) for i, r in enumerate(canon_recs)}

    files = []
    folder = os.path.join(root, "Codings")
    for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
        if not (name.startswith(key + " - ") and name.endswith(".json")):
            continue
        path = os.path.join(folder, name)
        try:
            data, fmt, mtime = read_json_file(path)
        except Exception as exc:
            files.append({"name": name, "path": path, "status": f"unreadable: {exc}", "records": []})
            continue
        recs = data if isinstance(data, list) else data.get("experiments", []) if isinstance(data, dict) else []
        entry = {"name": name, "path": path, "data": data, "fmt": fmt, "mtime": mtime, "recs": recs,
                 "records": [], "status": "ok", "targets": {}}
        assignment, cost, second, ambiguous = match_records([r for r in recs if isinstance(r, dict)], canon_recs)
        entry["match"] = {"cost": cost, "second": second}
        if ambiguous:
            entry["status"] = "ambiguous (content matching is not clear: left alone)"
        for i, r in enumerate(recs):
            if not isinstance(r, dict):
                continue
            cur = r.get("Study_ID")
            j = assignment.get(i) if assignment else None
            want = new_of_canon.get(j) if j is not None else None
            row = {"record": i, "id": cur, "matched_canonical": j, "n": r.get("N_Analyzed"),
                   "canonical_n": canon_recs[j].get("N_Analyzed") if j is not None else None}
            if cur not in swapped:
                row["action"] = "left (another naming scheme)"
            elif want is None:
                row["action"] = "left (no match)"
            elif cur == want:
                row["action"] = "keep (already right)"
            elif entry["status"] == "ok":
                row["action"] = f"change to {want}"
                entry["targets"][i] = want
            else:
                row["action"] = f"would change to {want} (ambiguous)"
            entry["records"].append(row)
        files.append(entry)
    return {"key": key, "canon_path": canon_path, "canon": canon, "canon_recs": canon_recs, "cfmt": cfmt,
            "cmtime": cmtime, "targets": targets, "problems": problems, "files": files,
            "mentions": mentions(root, key, sorted(swapped)), "rename_interventions": rename_interventions}


def canonical_changes(pl):
    recs = [dict(r) for r in pl["canon_recs"]]       # a shallow look, not written
    return [{"record": i, "old": pl["canon_recs"][i].get("Study_ID"), "new": new}
            for i, new in pl["targets"].items() if pl["canon_recs"][i].get("Study_ID") != new]


def report(pl, apply_mode, result=None):
    key = pl["key"]
    print(("APPLIED" if apply_mode else "DRY RUN (nothing written)") + f": Study_ID swap for {key}")
    for p in pl["problems"]:
        print("   PROBLEM:", p)
    ch = canonical_changes(pl)
    print(f"canonical Extraction/{key}.json: {len(ch)} record id(s) to change"
          + ("" if ch else " (already done)"))
    for c in ch:
        print(f"   [{c['record']}] {c['old']} -> {c['new']}")
    n_files = 0
    for f in pl["files"]:
        if not f.get("records"):
            print(f"route {f['name']}: {f['status']}")
            continue
        changes = [r for r in f["records"] if r["action"].startswith("change")]
        n_files += bool(changes) and f["status"] == "ok"
        m = f.get("match") or {}
        print(f"route {f['name']}: {f['status']}; match cost {m.get('cost')} (next {m.get('second')})")
        for r in f["records"]:
            print(f"   [{r['record']}] {r['id']} (N {r['n']}) <-> canonical [{r['matched_canonical']}] "
                  f"(N {r['canonical_n']}): {r['action']}")
    print(f"files that change: canonical {1 if ch else 0} + routes {n_files}")
    if pl["mentions"]:
        print("other mentions of the ids (never edited):")
        for rel, hit in pl["mentions"].items():
            print(f"   {rel}: {hit}")
    if result:
        print("written:", result["written"], "| archive:", result["archive"])


# ------------------------------------------------------------------ apply
def apply_plan(root, pl, stamp=None, allow_ambiguous=False):
    stamp = stamp or date.today().isoformat()
    key = pl["key"]
    if pl["problems"]:
        raise SystemExit("refused: " + "; ".join(pl["problems"]))
    if key in AP.busy_keys(root):
        raise SystemExit(f"refused: a master batch is running on {key}")
    archive = os.path.join(root, "archive", f"_study_id_swap_{stamp}")
    temp = os.path.join(root, "temp", f"study_id_swap_{os.getpid()}")
    jobs = []                                              # (path, text, fmt, source mtime)
    canon_recs = pl["canon_recs"]
    ch = apply_ids(canon_recs, pl["targets"], pl["rename_interventions"])
    if ch:
        for c in ch:
            old = canon_recs[c["record"]].get("Rationale_Notes")
            line = (f"Study_ID swap {stamp}: {c['old']} -> {c['new']}"
                    + (f" ({c['intervention_ids']} Intervention_ID strings follow)" if c["intervention_ids"] else "")
                    + "; the other routes' files were matched by content.")
            canon_recs[c["record"]]["Rationale_Notes"] = (str(old).rstrip() + "\n" + line) if old else line
        jobs.append((pl["canon_path"], AP.dumps(pl["canon"], pl["cfmt"]), pl["cmtime"], "Extraction"))
    for f in pl["files"]:
        if not f.get("targets"):
            continue
        if f["status"] != "ok" and not allow_ambiguous:
            continue
        apply_ids(f["recs"], f["targets"], pl["rename_interventions"])
        jobs.append((f["path"], AP.dumps(f["data"], f["fmt"]), f["mtime"], "Codings"))
    written = []
    if jobs:
        os.makedirs(temp, exist_ok=True)
        staged = []
        try:
            for path, text, mtime, sub in jobs:
                if os.path.getmtime(path) != mtime:
                    raise SystemExit(f"refused: {path} changed while it was read")
                tmp = os.path.join(temp, f"{len(staged)}.json")
                with open(tmp, "w", encoding="utf-8", newline="") as fh:
                    fh.write(text)
                staged.append((path, tmp, sub))
            for path, _tmp, sub in staged:                 # archive first, all of them
                dest = os.path.join(archive, sub)
                os.makedirs(dest, exist_ok=True)
                shutil.copy2(path, os.path.join(dest, os.path.basename(path)))
            for path, tmp, _sub in staged:
                os.replace(tmp, path)
                written.append(os.path.relpath(path, root))
        finally:
            shutil.rmtree(temp, ignore_errors=True)
    return {"written": written, "archive": archive if written else None}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--key", required=True, help="the study key, e.g. 'Fendt et al. (2026 b)'")
    ap.add_argument("--root", default=ROOT, help="project folder (default: this project)")
    ap.add_argument("--proposals", default=None, help="folder with the lane's <key>.json (its Study_ID changes)")
    ap.add_argument("--map", action="append", default=[], help="OLD=NEW (repeatable); instead of --proposals")
    ap.add_argument("--apply", action="store_true", help="write (default: dry run)")
    ap.add_argument("--keep-intervention-ids", action="store_true",
                    help="leave the <id>_I<n> Intervention_ID strings as they are")
    ap.add_argument("--allow-ambiguous", action="store_true",
                    help="also change a route file whose content match is ambiguous")
    ap.add_argument("--out", default=None, help="folder for the plan as CSV (study_id_swap_plan.csv)")
    ap.add_argument("--include-running", action="store_true", help="ignore a running master batch (races)")
    args = ap.parse_args(argv)
    root = os.path.abspath(args.root)
    canon_path = os.path.join(root, "Extraction", args.key + ".json")
    if not os.path.isfile(canon_path):
        ap.error(f"no {canon_path}")
    if args.map:
        pairs = dict(m.split("=", 1) for m in args.map)
        recs, _fmt, _m = read_json_file(canon_path)
        mapping = mapping_from_pairs(recs if isinstance(recs, list) else [recs], pairs)
    elif args.proposals:
        mapping = mapping_from_proposal(os.path.abspath(args.proposals), args.key)
    else:
        ap.error("--proposals or --map is needed")
    if not mapping:
        ap.error("no Study_ID change found")
    pl = plan(root, args.key, mapping, not args.keep_intervention_ids)
    result = None
    if args.apply:
        if args.include_running:
            AP.busy_keys = lambda _root: set()
        result = apply_plan(root, pl, allow_ambiguous=args.allow_ambiguous)
    report(pl, args.apply, result)
    if args.out:
        os.makedirs(args.out, exist_ok=True)
        with open(os.path.join(args.out, "study_id_swap_plan.csv"), "w", encoding="utf-8-sig", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["file", "record", "id", "n", "matched_canonical", "canonical_n", "action", "status"])
            for c in canonical_changes(pl):
                w.writerow(["canonical", c["record"], c["old"], "", "", "", f"change to {c['new']}", "ok"])
            for f in pl["files"]:
                for r in f.get("records", []):
                    w.writerow([f["name"], r["record"], r["id"], r["n"], r["matched_canonical"],
                                r["canonical_n"], r["action"], f["status"]])
    return 1 if pl["problems"] else 0


if __name__ == "__main__":
    sys.exit(main())
