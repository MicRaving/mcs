"""The inbox lane: new full texts -> extraction -> triple coding -> a reconciled canonical coding.

A resumable per-paper state machine.  State lives in ``temp/inbox_route/state.json`` (rolling
backup + a mirror outside the folder).  Stages per key::

    intake -> canonical -> (excluded: stop) -> ds / mm / sb -> reconcile -> done

The parent session (or a scheduled task) dispatches the subagents; this script only decides
WHAT is runnable, hands out the exact prompt, validates the artefacts and records the state.
Nothing here spawns an agent.

Usage
  python Scripts/inbox_route.py --intake                 # everything in Papers/inbox
  python Scripts/inbox_route.py --status [--json]
  python Scripts/inbox_route.py --next-stage 4 [--with-prompt] [--parallel-routes]
  python Scripts/inbox_route.py --prompt "<Key>" canonical|ds|mm|sb|reconcile
  python Scripts/inbox_route.py --check  "<Key>" <stage>
  python Scripts/inbox_route.py --mark   "<Key>" <stage> done|failed|todo
  python Scripts/inbox_route.py --sweep                  # validate running jobs, fail stale ones
  python Scripts/inbox_route.py --continue "<Key>"       # route an excluded key on anyway
  python Scripts/inbox_route.py --c3-list [--no-fetch]   # Results/c3_only_candidates.csv

The project root is ``INBOX_ROOT`` / ``CODING_STUDIO_ROOT`` (else the folder holding Scripts/).
See ``Scripts/INBOX_LANE.md``.
"""
from __future__ import annotations

import argparse
import contextlib
import csv
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import inbox_lib as L  # noqa: E402
import inbox_harmonize as H  # noqa: E402
import inbox_reconcile as RC  # noqa: E402

CODE = L.CODE
ROOT = L.resolve_root()
TODAY = datetime.date.today().isoformat()

ROUTE = os.path.join(ROOT, "temp", "inbox_route")
STATE = os.path.join(ROUTE, "state.json")
BAK = os.path.join(ROUTE, "state.bak.json")
LOCK = os.path.join(ROUTE, "state.lock")
MIRROR = os.path.join(ROOT, "temp", "inbox_route_state_mirror.json")
INBOX = os.path.join(ROOT, "Papers", "inbox")

STAGES = ("intake", "canonical", "ds", "mm", "sb", "harmonize", "reconcile")
ROUTES = ("ds", "mm", "sb")
MODELS = {"canonical": "commandcode/deepseek/deepseek-v4.1-flash", "ds": "commandcode/deepseek/deepseek-v4.1-flash",
          "harmonize": "commandcode/deepseek/deepseek-v4.1-flash",
          "mm": "opencode-go/minimax-m3.1-flash", "sb": "opencode-go/minimax-m3.1-flash",
          "reconcile": "claude-agent/sonnet#high"}
SUFFIX = {"ds": "DS", "mm": "MM", "sb": "SB"}
MAX_ATTEMPTS = 3
STALE_RUNNING = 4 * 3600

#: the master agent may not touch these (AGENTS.md): they are the human master's
PROTECTED_RECORD = RC.PROTECTED_RECORD
PROTECTED_DV = RC.PROTECTED_DV


def reconcile_routes(st):
    """The routes the reconcile stage waits for (lane setting, default ds, mm, sb)."""
    try:
        return RC.normalize_routes(st.get("reconcile_routes") or RC.DEFAULT_ROUTES)
    except ValueError:
        return list(RC.DEFAULT_ROUTES)


def cmd_set_reconcile_routes(value):
    try:
        routes = RC.normalize_routes(value)
    except ValueError as exc:
        raise SystemExit(str(exc))
    with transaction() as st:
        st["reconcile_routes"] = routes
    print("reconcile waits for: %s  (routes outside the list are not handed out unless "
          "--allow-unlisted-routes)" % ", ".join(routes))
    return 0


# ------------------------------------------------------------------ state
@contextlib.contextmanager
def state_lock():
    os.makedirs(ROUTE, exist_ok=True)
    fh = open(LOCK, "a+b")
    try:
        if os.name == "nt":
            import msvcrt
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        yield
    finally:
        try:
            if os.name == "nt":
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        finally:
            fh.close()


def load_state():
    for path in (STATE, BAK, MIRROR):
        if not os.path.isfile(path):
            continue
        for _ in range(5):
            try:
                with open(path, encoding="utf-8") as fh:
                    st = json.load(fh)
                if isinstance(st, dict):
                    st.setdefault("keys", {})
                    return st
            except Exception:                                  # noqa: BLE001
                time.sleep(0.05)
    return {"version": 1, "keys": {}}


def save_state(st):
    os.makedirs(ROUTE, exist_ok=True)
    try:
        if os.path.isfile(STATE):
            shutil.copyfile(STATE, BAK)
    except OSError:
        pass
    fd, tmp = tempfile.mkstemp(dir=ROUTE, prefix=".state-", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(st, fh, indent=1, ensure_ascii=False)
        fh.flush()
        os.fsync(fh.fileno())
    try:
        with open(MIRROR, "w", encoding="utf-8") as fh:
            json.dump(st, fh, indent=1, ensure_ascii=False)
    except OSError:
        pass
    last = None
    for attempt in range(8):
        try:
            os.replace(tmp, STATE)
            return
        except PermissionError as exc:
            last = exc
            time.sleep(0.05 * (attempt + 1))
    raise last


@contextlib.contextmanager
def transaction():
    """Load, yield, save - under the lock."""
    with state_lock():
        st = load_state()
        yield st
        save_state(st)


def now():
    return int(time.time())


def new_entry(paper):
    return {"paper": paper, "created": now(), "excluded": None, "flags": [],
            "stages": {s: {"status": "todo", "attempts": 0} for s in STAGES}}


def set_stage(entry, stage, status, **extra):
    slot = entry["stages"].setdefault(stage, {"attempts": 0})
    slot["status"] = status
    slot["updated"] = now()
    slot.update(extra)
    return slot


def stage_status(entry, stage):
    return entry["stages"].get(stage, {}).get("status", "todo")


def key_phase(entry):
    """``excluded`` | ``done`` | ``active`` | ``blocked``.  (``harmonize`` is independent of
    reconcile: it neither gates ``done`` nor waits for it.)  State files written before the
    harmonize stage existed simply have no such slot: it reads as ``todo``."""
    if entry.get("duplicate_of"):
        return "duplicate"
    if entry.get("excluded") and not entry.get("continue"):
        return "excluded"
    if stage_status(entry, "reconcile") == "done":
        return "done"
    for s in STAGES:
        if s == "harmonize":          # its own failure must not block the coding/reconcile stages
            continue
        sl = entry["stages"].get(s, {})
        if sl.get("status") == "failed" and sl.get("attempts", 0) >= MAX_ATTEMPTS:
            return "blocked"
    return "active"


def harmonize_open(entry):
    """Whether the harmonize stage may still run for this key (independent of reconcile)."""
    return not entry.get("duplicate_of") and not (
        entry.get("excluded") and not entry.get("continue"))


def running_keys(st):
    return {k for k, e in st["keys"].items()
            if any(sl.get("status") == "running" for sl in e["stages"].values())}


# ------------------------------------------------------------------ paths
def pdf_path(key):
    return os.path.join(ROOT, "Papers", key + ".pdf")


def text_path(key):
    return os.path.join(ROOT, "Text", key + ".txt")


def extraction_path(key):
    return os.path.join(ROOT, "Extraction", key + ".json")


def extraction_md(key):
    return os.path.join(ROOT, "Extraction", key + ".md")


def coding_path(key, route, ext="json"):
    return os.path.join(ROOT, "Codings", "%s - %s.%s" % (key, SUFFIX[route], ext))


def scratch(key):
    return os.path.join(ROUTE, "work", key)


def scripts_dir():
    """Where the validators run from: the project's own Scripts/ (mark_source resolves
    Papers/ relative to itself), else this checkout's."""
    return os.path.join(ROOT, "Scripts") if os.path.isfile(
        os.path.join(ROOT, "Scripts", "B_validate.py")) else os.path.join(CODE, "Scripts")


def self_cmd():
    """The command an agent runs for the lane check.  When this script is not part of the
    project (a worktree run against the data folder) it names the project explicitly."""
    here = os.path.join(ROOT, "Scripts", "inbox_route.py")
    if os.path.isfile(here):
        return "python Scripts/inbox_route.py"
    return 'python "%s" --root "%s"' % (os.path.join(CODE, "Scripts", "inbox_route.py"), ROOT)


def set_root(root):
    """Re-point every module path at ``root`` (``--root``)."""
    global ROOT, ROUTE, STATE, BAK, LOCK, MIRROR, INBOX, INTAKE_LOG, HUMAN_QUEUE
    ROOT = os.path.abspath(root)
    ROUTE = os.path.join(ROOT, "temp", "inbox_route")
    STATE = os.path.join(ROUTE, "state.json")
    BAK = os.path.join(ROUTE, "state.bak.json")
    LOCK = os.path.join(ROUTE, "state.lock")
    MIRROR = os.path.join(ROOT, "temp", "inbox_route_state_mirror.json")
    INBOX = os.path.join(ROOT, "Papers", "inbox")
    INTAKE_LOG = os.path.join(ROUTE, "intake_log.csv")
    HUMAN_QUEUE = os.path.join(ROUTE, "human_queue.csv")


# ------------------------------------------------------------------ validation
def run_validator(script, args, timeout=600):
    cmd = [sys.executable, os.path.join(scripts_dir(), script)] + args
    try:
        r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=timeout,
                           encoding="utf-8", errors="replace")
    except Exception as exc:                                   # noqa: BLE001
        return False, repr(exc)
    return r.returncode == 0, (r.stdout or r.stderr or "").strip()[-600:]


def load_coding(path):
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception as exc:                                   # noqa: BLE001
        return None, "unreadable JSON (%s)" % exc
    if not isinstance(data, list) or not data or not all(isinstance(r, dict) for r in data):
        return None, "not a non-empty JSON array of objects"
    return data, ""


def exclusion_values(data):
    """Union of the Fulltext_Exclusion_Criterion values on the records."""
    out = []
    for rec in data:
        v = rec.get("Fulltext_Exclusion_Criterion")
        items = v if isinstance(v, list) else ([v] if v else [])
        for it in items:
            it = str(it).strip()
            if it and it.lower() != "none" and it not in out:
                out.append(it)
    return out


def check_coding_file(path, spans=True):
    data, why = load_coding(path)
    if data is None:
        return False, why
    bad = [v for v in exclusion_values(data) if v not in L.EIGHT]
    if bad:
        return False, "Fulltext_Exclusion_Criterion carries %s; allowed: %s" % (bad, ", ".join(L.EIGHT))
    ok, out = run_validator("B_validate.py", [path])
    if not ok:
        return False, "B_validate: " + out
    if spans:
        ok, out = run_validator("mark_source.py", ["--verify", path, "--fields"])
        if not ok:
            return False, "mark_source --verify --fields: " + out
    return True, "ok"


def dataset_note_ok(key):
    d = os.path.join(ROOT, "Datasets", key)
    if os.path.isfile(os.path.join(d, "SOURCE.md")):
        return True
    try:
        with open(extraction_md(key), encoding="utf-8") as fh:
            return bool(re.search(r"^#+\s*Dataset acquisition", fh.read(), re.M | re.I))
    except OSError:
        return False


def harmonize_signature(key):
    parts = []
    for name, p in sorted(H.product_paths(ROOT, key).items()):
        parts.append("%s:%s" % (name, ("%d:%d" % (os.path.getsize(p), int(os.path.getmtime(p) * 1000)))
                                if os.path.isfile(p) else "-"))
    parts.append("data:%d" % len(H.data_files(ROOT, key)))
    return "|".join(parts)


def harmonize_result_path(key):
    return os.path.join(scratch(key), "harmonize_check.json")


def check_harmonize(key, settle=0):
    """The harmonize stage's check (see ``inbox_harmonize``): products present, the harmonizer re-run
    twice on a temp copy, the contract audits, the reproduction engine and the report parser.
    The (slow) result is cached against the products' signature, so a sweep does not repeat it.
    ``settle`` > 0 refuses to start while a product was written in the last ``settle`` seconds."""
    miss = H.missing_products(ROOT, key)
    if miss:
        return False, "missing products: " + ", ".join(miss)
    sig = harmonize_signature(key)
    cached = L.read_json(harmonize_result_path(key))
    if cached and cached.get("sig") == sig:
        return cached["ok"], cached["detail"]
    if settle:
        newest = max(os.path.getmtime(p) for p in H.product_paths(ROOT, key).values())
        if time.time() - newest < settle:
            return False, "products were written moments ago; not checked yet"
    res = H.run_check(CODE, ROOT, key, scratch(key))
    detail = "ok" if res["ok"] else "; ".join(res["problems"])[:1500]
    if res["ok"] and res.get("warnings"):
        detail += " [warnings: %s]" % "; ".join(res["warnings"])[:600]
    L.write_json(harmonize_result_path(key), {"sig": sig, "ok": res["ok"], "detail": detail,
                                              "result": res, "checked": now()})
    shutil.rmtree(os.path.join(scratch(key), "mini_check"), ignore_errors=True)
    return res["ok"], detail


def check(key, stage, st=None, update=True):
    """``(ok, detail)`` for the stage's artefacts.  A passing canonical check also records
    the full-text exclusion in the state (the lane stops there)."""
    st = st or load_state()
    entry = st["keys"].get(key)
    if entry is None:
        return False, "unknown key"
    if stage == "intake":
        if not os.path.isfile(pdf_path(key)):
            return False, "Papers/%s.pdf missing" % key
        if not os.path.isfile(text_path(key)) or os.path.getsize(text_path(key)) < 1000:
            return False, "Text/%s.txt missing or too short" % key
        return True, "ok"
    if stage == "canonical":
        if not os.path.isfile(extraction_md(key)):
            return False, "Extraction/%s.md missing" % key
        ok, why = check_coding_file(extraction_path(key))
        if not ok:
            return False, why
        if not dataset_note_ok(key):
            return False, ("no dataset record: write Datasets/%s/SOURCE.md or a "
                           "'## Dataset acquisition' section (with the reason) in Extraction/%s.md"
                           % (key, key))
        data, _ = load_coding(extraction_path(key))
        excl = exclusion_values(data)
        if update:
            with transaction() as st2:
                st2["keys"][key]["excluded"] = excl or None
        return True, "ok" + ("; FULL-TEXT EXCLUDED %s" % excl if excl else "")
    if stage in ROUTES:
        if not os.path.isfile(coding_path(key, stage, "md")):
            return False, "Codings/%s - %s.md missing" % (key, SUFFIX[stage])
        return check_coding_file(coding_path(key, stage), spans=(stage != "sb"))
    if stage == "harmonize":
        return check_harmonize(key)
    if stage == "reconcile":
        data, why = load_coding(extraction_path(key))
        if data is None:
            return False, why
        ok, why = check_coding_file(extraction_path(key))
        if not ok:
            return False, why
        snap = L.read_json(os.path.join(scratch(key), "protected_snapshot.json"))
        if snap is None:
            return False, "no protected snapshot: run --prompt %s reconcile first" % key
        diffs = protected_diff(snap, protected_view(data))
        if diffs:
            return False, "protected fields changed by the master agent: " + "; ".join(diffs[:8])
        return True, "ok"
    return False, "unknown stage " + stage


# ------------------------------------------------------------------ protected fields
def protected_view(data):
    view = []
    for i, rec in enumerate(data):
        r = {k: rec.get(k) for k in PROTECTED_RECORD if k in rec}
        r["_dvs"] = [{k: dv.get(k) for k in PROTECTED_DV if k in dv}
                     for dv in (rec.get("DV_Metrics") or []) if isinstance(dv, dict)]
        r["_id"] = rec.get("Study_ID") or "#%d" % i
        view.append(r)
    return view


def protected_diff(old, new):
    out = []
    if len(old) != len(new):
        out.append("experiment count %d -> %d" % (len(old), len(new)))
    by_new = {r["_id"]: r for r in new}
    for o in old:
        n = by_new.get(o["_id"])
        if n is None:
            out.append("record %s removed/renamed" % o["_id"])
            continue
        for k in PROTECTED_RECORD:
            if o.get(k) != n.get(k):
                out.append("%s.%s %r -> %r" % (o["_id"], k, o.get(k), n.get(k)))
        if len(o["_dvs"]) != len(n["_dvs"]):
            out.append("%s: DV rows %d -> %d" % (o["_id"], len(o["_dvs"]), len(n["_dvs"])))
            continue
        for j, (a, b) in enumerate(zip(o["_dvs"], n["_dvs"])):
            for k in PROTECTED_DV:
                if a.get(k) != b.get(k):
                    out.append("%s DV#%d.%s %r -> %r" % (o["_id"], j, k, a.get(k), b.get(k)))
    return out


# ------------------------------------------------------------------ intake
def append_csv(path, row, fields):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    new = not os.path.isfile(path)
    with open(path, "a", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        if new:
            w.writeheader()
        w.writerow({k: row.get(k, "") for k in fields})


INTAKE_LOG = os.path.join(ROUTE, "intake_log.csv")
INTAKE_FIELDS = ["date", "file", "outcome", "key", "doi", "title", "year", "authors", "an",
                 "c3_only", "duplicate_of", "issues"]


def archive_inbox_file(path, info):
    dest_dir = os.path.join(ROOT, "archive", "_inbox_processed_%s" % TODAY)
    os.makedirs(dest_dir, exist_ok=True)
    name = os.path.basename(path)
    dest = os.path.join(dest_dir, name)
    n = 1
    while os.path.exists(dest):
        n += 1
        dest = os.path.join(dest_dir, "%s (%d)%s" % (os.path.splitext(name)[0], n,
                                                     os.path.splitext(name)[1]))
    side = os.path.splitext(path)[0] + ".meta.json"
    shutil.move(path, dest)
    if os.path.isfile(side):                                    # the owner's metadata goes along
        shutil.move(side, os.path.splitext(dest)[0] + ".meta.json")
    L.write_json(dest + ".intake.json", info)
    return dest


def intake_one(path, ctx, offline=False):
    """Process one inbox PDF.  Returns a log row."""
    name = os.path.basename(path)
    sha = L.sha256_file(path)
    row = {"date": TODAY, "file": name}
    st = load_state()
    for k, e in st["keys"].items():                            # already taken in an earlier run
        if e["paper"].get("sha256") == sha:
            row.update(outcome="already_in_lane", key=k)
            archive_inbox_file(path, {"outcome": "already_in_lane", "key": k, "sha256": sha})
            return row
    info = L.identify_pdf(path, offline=offline)
    info["sha256"] = sha
    side = os.path.splitext(path)[0] + ".meta.json"       # owner-supplied metadata, wins
    if os.path.isfile(side):
        meta = L.read_json(side, {}) or {}
        for k in ("title", "doi", "year", "authors"):
            if meta.get(k):
                info[k] = meta[k]
        info["source"] = "owner_sidecar"
        info["issues"] = [i for i in info.get("issues", []) if "authors unknown" not in i
                          and "not resolved" not in i]
    recs = L.match_records(info, ctx["records"], ctx["og"])
    dups = L.find_duplicates(info, sha, ROOT, ctx["corpus"], ctx["hashes"])
    row.update(doi=info["doi"], title=info["title"], year=info["year"],
               authors="; ".join(info["authors"][:6]), an=";".join(r["an"] for r in recs),
               c3_only=any(r["c3_only"] for r in recs), issues="; ".join(info["issues"]))
    if dups:
        row.update(outcome="duplicate", duplicate_of="; ".join(
            "%s (%s, %s)" % (d["key"], d["how"], d["score"]) for d in dups))
        info.update(outcome="duplicate", duplicates=dups, records=recs)
        if not ctx.get("dry"):
            archive_inbox_file(path, info)
        return row
    base = L.build_key_base(info["authors"], info["year"])
    if not base:
        row.update(outcome="needs_owner",
                   issues=(row["issues"] + "; cannot build a study key (authors/year unknown)").strip("; "))
        return row                                              # stays in the inbox
    taken = L.existing_keys(ROOT) | set(st["keys"])
    key, collided = L.assign_key(base, taken)
    flags = []
    if collided:
        flags.append("key_collision: %s existed, assigned %s (existing keys are never renamed)"
                     % (base, key))
    if not recs:
        flags.append("no_screening_record: no record of master_records.csv.gz matches the DOI/title")
    if len({r["an"] for r in recs}) > 1:
        flags.append("several_records: " + ",".join(r["an"] for r in recs))
    if ctx.get("dry"):
        row.update(outcome="would_create", key=key,
                   issues="; ".join(filter(None, [row["issues"], *flags])))
        return row
    dest_pdf, dest_txt = pdf_path(key), text_path(key)
    if os.path.exists(dest_pdf) or os.path.exists(dest_txt):
        raise RuntimeError("refusing to overwrite an existing artefact of %s" % key)
    shutil.copyfile(path, dest_pdf)
    L.extract_text_file(dest_pdf, dest_txt)
    paper = {"title": info["title"], "doi": info["doi"], "year": info["year"],
             "authors": info["authors"], "sha256": sha, "source_file": name,
             "records": recs, "c3_only": any(r["c3_only"] for r in recs),
             "resolved_by": info["source"], "pdf_pages": info["pages"]}
    with transaction() as st:
        entry = new_entry(paper)
        entry["flags"] = flags
        set_stage(entry, "intake", "done", attempts=1)
        st["keys"][key] = entry
    ok, why = check(key, "intake", update=False)
    row.update(outcome="new" if ok else "intake_incomplete", key=key,
               issues="; ".join(filter(None, [row["issues"], why if not ok else "", *flags])))
    archive_inbox_file(path, dict(info, outcome="new", key=key, records=recs, flags=flags))
    ctx["hashes"][sha] = key
    ctx["corpus"][key] = (info["title"], L.clean_doi(info["doi"]), str(info["year"]))
    return row


def cmd_intake(args):
    os.makedirs(INBOX, exist_ok=True)
    pdfs = sorted(os.path.join(INBOX, n) for n in os.listdir(INBOX) if n.lower().endswith(".pdf"))
    others = [n for n in os.listdir(INBOX) if not n.lower().endswith(".pdf")]
    if not pdfs:
        print("inbox is empty (%s)" % INBOX)
        return 0
    ctx = {"records": L.load_records(ROOT), "og": L.load_og(ROOT),
           "corpus": L.corpus_titles(ROOT), "hashes": L.pdf_index(ROOT, ROUTE),
           "dry": args.dry_run}
    for p in pdfs:
        try:
            row = intake_one(p, ctx, offline=args.offline)
        except Exception as exc:                                # noqa: BLE001
            row = {"date": TODAY, "file": os.path.basename(p), "outcome": "error",
                   "issues": "%s: %s" % (type(exc).__name__, exc)}
        if not args.dry_run:
            append_csv(INTAKE_LOG, row, INTAKE_FIELDS)
        print("%-12s %-34s -> %s%s" % (row.get("outcome"), row["file"][:34], row.get("key", ""),
                                       ("  DUPLICATE OF " + row["duplicate_of"]) if row.get("duplicate_of") else ""))
        if row.get("c3_only"):
            print("             (OG excluded this record only on C3 - eligible for full text)")
        if row.get("issues"):
            print("             issues:", row["issues"])
    if others:
        print("ignored (not PDFs):", ", ".join(others))
    print("log:", INTAKE_LOG)
    return 0


# ------------------------------------------------------------------ prompts
def screening_block(entry):
    p = entry["paper"]
    lines = []
    for r in p.get("records", []):
        lines.append("  record an=%s (matched by %s): OG abstract decision = %s%s"
                     % (r["an"], r["match"], r.get("og_decision") or "-",
                        " [EXCLUDED ONLY ON C3]" if r.get("c3_only") else ""))
    if not lines:
        lines.append("  (no screening record matched)")
    note = ""
    if p.get("c3_only"):
        note = ("\nNOTE: the abstract screener excluded this record ONLY on C3 (its database "
                "abstract was not English). The paper was therefore fetched on purpose. Judge C3 "
                "on the FULL TEXT: write C3 into Fulltext_Exclusion_Criterion only if the paper "
                "itself is not in English.")
    return "Screening provenance:\n" + "\n".join(lines) + note


def header(role, key, stage, entry, extra=""):
    return "\n".join([
        "MODEL: %s" % MODELS[stage],
        "You are the %s agent of the inbox lane on the misinformation-intervention meta-analysis."
        % role,
        "",
        "Workspace: " + ROOT,
        "Study key: " + key,
        "Paper: %s (%s)  DOI: %s" % (entry["paper"].get("title"), entry["paper"].get("year"),
                                     entry["paper"].get("doi") or "n/a"),
        screening_block(entry),
        extra,
        "",
    ])


INDEPENDENCE = """\
INDEPENDENCE (checked by review, disclose any breach in the .md and in your reply)
  Your sources: Papers/{key}.pdf, Text/{key}.txt, Supplements/{key} Supplement *.*,
  the RAW files of Datasets/{key}/ and its SOURCE.md, Scripts/coding_web/schema.json and the
  shared code (contract.py, stat_core.py, B_validate.py, mark_source.py).
  NEVER read: Extraction/{key}.* and any other Codings/{key} - *.json / .md (another coder's
  answers), Reproduction/{key}.*, Datasets/{key}/{key} - *.csv, repro_facts.json.
  Never grep, glob or list across Extraction/ or Codings/.
"""

LANE_SCOPE_TAIL = """\
Write ONLY the deliverables above plus scratch under temp/inbox_route/work/{key}/ (delete only
that folder when done; never temp/inbox_route itself - it holds the queue state). Do not touch
git, Results/, master_dataset.xlsx, any other study key, or any existing file you did not create.
Never overwrite a non-empty file. No invented numbers: every effect is sourced, else a non-empty
missing_metrics_reason. Never use a multi-df omnibus F/chi2/eta2 or contrast_type 11 as the
eligible_primary == 1 effect.
"""

ETHICS_TAIL = """\
Fulltext_Exclusion_Criterion: leave EMPTY when the study meets all inclusion criteria, else list
the unmet one(s) of EXACTLY these eight codes (a JSON list on EVERY record of the file):
  C1 no misinformation intervention | C2 no control/comparison group | C3 not English (judge the
  full text, not a database abstract) | C4 not a primary experimental study (observational = C4) |
  irretrievable (no obtainable copy) | no_contrast (no eligible contrast reported) |
  duplicate (non-independent report of an included study) | domain_mismatch (outcome or
  intervention outside misinformation susceptibility).
A study that fails a criterion is STILL coded in full.
"""


def prompt_canonical(key, entry):
    return header("CANONICAL EXTRACTION", key, "canonical", entry) + "\n".join([
        "TASK: code this paper into the canonical route AND acquire its primary dataset.",
        "",
        "Part A - coding.  Read Scripts/MM_CODING_INSTRUCTIONS.md (the full coding + PDF-marking",
        "spec, schema v3.1; authoritative fields: Scripts/coding_web/schema.json) and follow it",
        "exactly, with these substitutions: you write the CANONICAL files",
        "  Extraction/%s.json   (JSON array, one object per experiment)" % key,
        "  Extraction/%s.md     (design, eligibility, DV table, marking decisions, caveats)" % key,
        "instead of Codings/%s - MM.*.  The sections 'Independence' (nothing to hide from here:" % key,
        "you ARE the canonical route; still do not read Codings/%s - *.json) and 'Scope and" % key,
        "cleanup' are replaced by the scope below.  Every DV carries source_span / source_quote /",
        "source_location and every non-empty record field a source_spans entry (mark each with",
        '`python Scripts/mark_source.py "%s" "<verbatim quote>"`).' % key,
        "",
        ETHICS_TAIL,
        "Also fill the corresponding-author fields (Corresponding_Author_Name / _Email / _Source)",
        "from the paper's own correspondence note; null + 'paper: no corresponding author named'",
        "when it prints none. Never invent an address.",
        "",
        "Part B - dataset acquisition (after the coding).  Find the primary participant-level data:",
        "the Data Availability / Open Science statement, footnotes, reference list, OSF / Dataverse /",
        "Zenodo / Figshare / Dryad / Mendeley Data / GitHub, the journal's 'Supporting Information'.",
        'Download with `python Scripts/acquire_datasets.py "%s" "<url>"` (raw files keep the' % key,
        "authors' names; open access only, no login, no paywall circumvention; skip single files",
        "> 500 MB and say so).  Data and code -> Datasets/%s/ ; supplements -> Supplements/" % key,
        "'%s Supplement N.<ext>' (never inside Datasets/).  Write Datasets/%s/SOURCE.md: URL/DOI," % (key, key),
        "licence, access date, what each file contains.  Do NOT harmonize, write a harmonizer or a",
        "reproduction report - later stages own that.",
        "In Extraction/%s.md add a section '## Dataset acquisition': the URLs tried, what was" % key,
        "downloaded, or - when nothing public exists - exactly why (no statement / on request /",
        "link dead / restricted). When there is no dataset do NOT create an empty Datasets/%s/." % key,
        "Also fill the schema fields data_url / data_repository / code_available. Leave data_available "
        "empty: it is DERIVED (1 when a harmonized dataset exists in Datasets/<Key>/), never coded.",
        "",
        "Deliverables: Extraction/%s.json + Extraction/%s.md (+ Datasets/%s/, Supplements/ when" % (key, key, key),
        "something was found).  Validate - BOTH must report zero problems:",
        '  python Scripts/B_validate.py "Extraction/%s.json"' % key,
        '  python Scripts/mark_source.py --verify "Extraction/%s.json" --fields' % key,
        "then run the lane check:",
        '  %s --check "%s" canonical' % (self_cmd(), key),
        "",
        LANE_SCOPE_TAIL.format(key=key),
        "Reply with: study key, experiments, DVs marked/total, fields marked/total, the exclusion",
        "criteria (or 'none'), dataset found (URLs) or why not, anything missing, and the paths.",
    ])


ROUTE_TEXT = {
    "ds": ("DS", "Scripts/DS_CODING_INSTRUCTIONS.md",
           ["Read Scripts/DS_CODING_INSTRUCTIONS.md and do sections 0, 2, 3 and 4 ONLY.",
            "LANE OVERRIDES: skip section 1 (the paper, text, supplements and raw deposit are already",
            "in place - do NOT run retrieve_paper.py or acquire_datasets.py); skip sections 5, 6 and",
            "7's reproduction/harmonizer parts (no Reproduction/, no harmonizer, no products).",
            "temp/ds_route/SCHEMA_REFERENCE.md may not exist: use Scripts/coding_web/schema.json.",
            "Fulltext_Exclusion_Criterion takes the EIGHT codes below, not only C1-C4."]),
    "mm": ("MM", "Scripts/MM_CODING_INSTRUCTIONS.md",
           ["Read Scripts/MM_CODING_INSTRUCTIONS.md and follow it exactly.",
            "LANE OVERRIDE: Fulltext_Exclusion_Criterion takes the EIGHT codes below, not only C1-C4."]),
    "sb": ("SB", "Scripts/SB_CODING_INSTRUCTIONS.md",
           ["Read Scripts/SB_CODING_INSTRUCTIONS.md and Scripts/SB_SHARED_CODE_TRAPS.md and follow them.",
            "LANE OVERRIDES: write no harmonizer, no ' - SB' products and no reproducer (the lane has",
            "no such stage); the only validation is B_validate.py. Source spans are welcome",
            "(Scripts/mark_source.py) but not required for this route.",
            "Fulltext_Exclusion_Criterion takes the EIGHT codes below, not only C1-C4."]),
}


def prompt_route(key, entry, route):
    tag, _, lines = ROUTE_TEXT[route]
    coding = "Codings/%s - %s.json" % (key, tag)
    steps = ['  python Scripts/B_validate.py "%s"' % coding]
    if route != "sb":
        steps.append('  python Scripts/mark_source.py --verify "%s" --fields' % coding)
    steps.append('  %s --check "%s" %s' % (self_cmd(), key, route))
    return header("%s CODING" % tag, key, route, entry) + "\n".join([
        "TASK: an INDEPENDENT blind coding of this paper (one of three: DS, MM, SB).",
        *lines,
        "",
        INDEPENDENCE.format(key=key),
        ETHICS_TAIL,
        "Deliverables (write ONLY these):",
        "  %s       - JSON array, one object per experiment" % coding,
        "  Codings/%s - %s.md    - short design / eligibility / DV / marking notes" % (key, tag),
        "Validate - all must report zero problems:",
        *steps,
        "",
        LANE_SCOPE_TAIL.format(key=key),
        "Reply with: study key, experiments, DVs, DVs marked/total, fields marked/total, any DV",
        "without an effect (and why), estimation assumptions, anything you read by accident.",
    ])


# ------------------------------------------------------------------ reconcile (script part)
def build_mini_root(key, tag, slots=None):
    """A throw-away project with ONLY this key's codings, so the corpus-wide triage scripts
    run on it and nothing else (their ROOT is their own folder).  ``slots`` maps the file slot
    the scripts know (``MM`` / ``SB``) to the coding that fills it (default: the MM and SB codings)."""
    if slots is None:
        slots = {"MM": coding_path(key, "mm"), "SB": coding_path(key, "sb")}
    mini = os.path.join(scratch(key), "mini_" + tag)
    if os.path.isdir(mini):
        shutil.rmtree(mini)
    os.makedirs(os.path.join(mini, "Scripts", "coding_web"))
    for n in os.listdir(os.path.join(CODE, "Scripts")):
        if n.endswith(".py"):
            shutil.copyfile(os.path.join(CODE, "Scripts", n), os.path.join(mini, "Scripts", n))
    shutil.copyfile(os.path.join(CODE, "Scripts", "coding_web", "schema.json"),
                    os.path.join(mini, "Scripts", "coding_web", "schema.json"))
    src_schemes = os.path.join(CODE, "Scripts", "coding_web", "Schemes")
    if os.path.isdir(src_schemes):
        shutil.copytree(src_schemes, os.path.join(mini, "Scripts", "coding_web", "Schemes"))
    if os.path.isdir(os.path.join(CODE, "Project")):
        shutil.copytree(os.path.join(CODE, "Project"), os.path.join(mini, "Project"))
    os.makedirs(os.path.join(mini, "Extraction"))
    os.makedirs(os.path.join(mini, "Codings"))
    shutil.copyfile(extraction_path(key), os.path.join(mini, "Extraction", key + ".json"))
    for slot, src in slots.items():
        shutil.copyfile(src, os.path.join(mini, "Codings", "%s - %s.json" % (key, slot)))
    for sub in ("Papers", "Text"):
        os.makedirs(os.path.join(mini, sub), exist_ok=True)
    shutil.copyfile(pdf_path(key), os.path.join(mini, "Papers", key + ".pdf"))
    shutil.copyfile(text_path(key), os.path.join(mini, "Text", key + ".txt"))
    return mini


def run_mini(mini, script, args=()):
    env = dict(os.environ, PYTHONIOENCODING="utf-8", CODING_STUDIO_ROOT=mini, INBOX_ROOT=mini)
    env.pop("PYTHONPATH", None)
    r = subprocess.run([sys.executable, os.path.join(mini, "Scripts", script), *args], cwd=mini,
                       capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=1800, env=env)
    return r.returncode, (r.stdout + r.stderr)[-4000:]


def triage(mini):
    for script, args in (("tier_coder_disagreements.py", ()),
                         ("split_coder_disagreements.py", ())):
        rc, out = run_mini(mini, script, args)
        if rc != 0:
            raise RuntimeError("%s failed: %s" % (script, out[-800:]))


def ds_vs_canonical(key, dest):
    """Record-level and DV-count differences between DS and the canonical coding (evidence
    for the master agent; DS and canonical share a model family, so agreement is NOT a majority)."""
    can, _ = load_coding(extraction_path(key))
    ds, _ = load_coding(coding_path(key, "ds"))
    rows = []
    for i, c in enumerate(can or []):
        d = ds[i] if ds and i < len(ds) else None
        if d is None:
            rows.append({"record": c.get("Study_ID"), "field": "(record)", "canonical": "present",
                         "DS": "missing"})
            continue
        for f in sorted(set(c) | set(d)):
            if f in ("source_spans", "Rationale_Notes", "Study_ID", "Interventions", "Covariates",
                     "DV_Metrics") or f.startswith("source_"):
                continue
            a, b = c.get(f), d.get(f)
            if a in (None, "", []) and b in (None, "", []):
                continue
            if str(a).strip() != str(b).strip():
                rows.append({"record": c.get("Study_ID"), "field": f, "canonical": str(a)[:200],
                             "DS": str(b)[:200]})
        ndv = lambda r: len(r.get("DV_Metrics") or [])                                   # noqa: E731
        if ndv(c) != ndv(d):
            rows.append({"record": c.get("Study_ID"), "field": "(number of DV rows)",
                         "canonical": ndv(c), "DS": ndv(d)})
    if len(ds or []) > len(can or []):
        rows.append({"record": "", "field": "(experiments)", "canonical": len(can or []), "DS": len(ds)})
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with open(dest, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["record", "field", "canonical", "DS"])
        w.writeheader()
        w.writerows(rows)
    return len(rows)


HUMAN_QUEUE = os.path.join(ROUTE, "human_queue.csv")


def read_queue(mini, name):
    path = os.path.join(mini, "Results", name)
    if not os.path.isfile(path):
        return [], []
    with open(path, encoding="utf-8-sig", newline="") as fh:
        rd = csv.DictReader(fh)
        return list(rd), list(rd.fieldnames or [])


def append_human_queue(rows, fields):
    """Append queue rows to ``human_queue.csv`` (a row already there is not repeated)."""
    if not rows:
        return 0
    have = set()
    if os.path.isfile(HUMAN_QUEUE):
        with open(HUMAN_QUEUE, encoding="utf-8", newline="") as fh:
            have = {json.dumps({k: {a.lstrip("﻿"): b for a, b in r.items()}.get(k, "")
                                for k in fields}, sort_keys=True) for r in csv.DictReader(fh)}
    for r in rows:
        if json.dumps({k: r.get(k, "") for k in fields}, sort_keys=True) not in have:
            append_csv(HUMAN_QUEUE, r, fields)
    return len(rows)


def route_items(key, route, tag="cmp"):
    """The differences between the canonical coding and ONE other route, from the existing triage
    (record fields; DV rows paired by name and by contrast), labelled with the route's own name.
    Returns ``(human_rows, agent_rows, fields, mini)`` - the mini project is left for the caller."""
    slot = RC.slot_of(route)
    mini = build_mini_root(key, tag, {slot: coding_path(key, route)})
    triage(mini)
    human, hf = read_queue(mini, "coder_disagreement_human_queue.csv")
    agent, af = read_queue(mini, "coder_disagreement_agent_queue.csv")
    fields = af or hf or ["study_key", "kind", "field", "dv", "rule", "why", "n_routes",
                          "n_distinct", "votes_for_modal", "routes", "resolved_value"]
    return human, agent, fields, mini


def reconcile_prep(key, routes=None):
    """What the master agent gets, and what only the human master gets.  Idempotent per run.

    With MM and SB: majority rules are applied to the canonical coding (archived first), then the
    master agent's worklist is built.  With ONE other route (DS): no rule class exists, every
    difference is an open question, and the protected-field differences go to the human queue.
    Returns ``(master_prompt_text or "", info dict)``."""
    routes = routes or reconcile_routes(load_state())
    plan = RC.plan(routes)
    info = {"routes": plan["routes"], "voters": plan["voters"], "single_route": plan["single"],
            "majority_applied": 0, "human_items": 0, "master_items": 0}
    wdir = scratch(key)
    os.makedirs(wdir, exist_ok=True)
    slots = {RC.slot_of(r): coding_path(key, r) for r in plan["voters"]}
    # 1. the rule class (only with a majority to find)
    if not plan["single"]:
        mini = build_mini_root(key, "rules", slots)
        triage(mini)
        rc, out = run_mini(mini, "apply_coder_majority_fixes.py", ("--apply",))
        new = os.path.join(mini, "Extraction", key + ".json")
        if L.sha256_file(new) != L.sha256_file(extraction_path(key)):
            arch = os.path.join(ROOT, "archive", "_inbox_reconcile_%s" % TODAY)
            os.makedirs(arch, exist_ok=True)
            dst = os.path.join(arch, key + ".json")
            if not os.path.exists(dst):
                shutil.copyfile(extraction_path(key), dst)
            shutil.copyfile(new, extraction_path(key))
            info["majority_applied"] = 1
    # 2. what is left
    mini = build_mini_root(key, "left", slots)
    triage(mini)
    human, hf = read_queue(mini, "coder_disagreement_human_queue.csv")
    agent, af = read_queue(mini, "coder_disagreement_agent_queue.csv")
    fields = af or hf or ["study_key", "kind", "field", "dv", "rule", "why", "n_routes", "n_distinct",
                          "votes_for_modal", "routes", "resolved_value"]
    if plan["single"]:
        voter = plan["voters"][0]
        human, agent = RC.classify_single(human, agent, RC.LABEL[voter], RC.slot_of(voter))
        # the worklist builder reads this file: it must hold what the master agent may settle
        with open(os.path.join(mini, "Results", "coder_disagreement_agent_queue.csv"), "w",
                  encoding="utf-8-sig", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
            w.writeheader()
            w.writerows(agent)
    info["human_items"] = append_human_queue(human, fields)
    info["master_items"] = sum(1 for r in agent if str(r.get("rule", "")).startswith("paper")
                               or r.get("kind") == "gap")
    rc, out = run_mini(mini, "build_master_agent_worklist.py")
    batches = os.path.join(mini, "temp", "mm_route", "master_batches")
    text = ""
    if os.path.isdir(batches):
        parts = []
        for n in sorted(os.listdir(batches)):
            if n.endswith(".txt"):
                with open(os.path.join(batches, n), encoding="utf-8") as fh:
                    parts.append(fh.read())
        text = "\n\n".join(parts)
    if text and plan["single"]:
        text, n_rewritten = RC.rewrite_head(text, RC.LABEL[plan["voters"][0]])
        info["head_rewritten"] = n_rewritten
    info["master_prompt_chars"] = len(text)
    if "ds" in plan["evidence"] and os.path.isfile(coding_path(key, "ds")):
        info["ds_differences"] = ds_vs_canonical(key, os.path.join(wdir, "ds_vs_canonical.csv"))
    data, _ = load_coding(extraction_path(key))
    L.write_json(os.path.join(wdir, "protected_snapshot.json"), protected_view(data))
    if text:
        text = text.replace(mini, ROOT)
        with open(os.path.join(wdir, "master_worklist.txt"), "w", encoding="utf-8") as fh:
            fh.write(text)
    for tag in ("mini_rules", "mini_left"):
        shutil.rmtree(os.path.join(wdir, tag), ignore_errors=True)
    L.write_json(os.path.join(wdir, "reconcile_prep.json"), info)
    return text, info


RECONCILE_RULES = """\
MASTER-AGENT RULES (AGENTS.md)
  * Settle each item by READING THE PAPER (Papers/{key}.pdf, Text/{key}.txt) and write the agreed
    value into the CANONICAL file Extraction/{key}.json only. Never edit Codings/{key} - *.json.
{read}
  * DO NOT touch: Fulltext_Exclusion_Criterion, eligible_primary, dv_polarity, n_arms,
    control_group_type, Fully_Within or any numeric effect field (yi, vi, d_val, g_val, t_val,
    F_val, n1i, n2i, m1i, m2i, sd1i, sd2i, df_num, df_den). Those go to the human master: if the
    paper settles one of them differently from the canonical value, do NOT change it - list it in
    your reply as 'FOR THE HUMAN MASTER: <record> <field> canonical=<v> paper says <v>'. The lane
    check fails when a protected field changed.
  * Leave a field EMPTY rather than 0 when the paper does not state the thing.
  * Do not open Results/coder_*queue*.csv.
  * Keep every source_span / source_spans entry valid: after editing run
      python Scripts/B_validate.py "Extraction/{key}.json"
      python Scripts/mark_source.py --verify "Extraction/{key}.json" --fields
      {self_cmd} --check "{key}" reconcile
  * Archive nothing yourself; the lane archived the pre-reconcile file already
    (archive/_inbox_reconcile_<date>/). Add one line per change to Extraction/{key}.md under
    '## Reconciliation'.
Reply with: key, items settled, items left for the human master, the files edited.
"""


def prompt_reconcile(key, entry):
    wl = os.path.join(scratch(key), "master_worklist.txt")
    routes = reconcile_routes(load_state())
    plan = RC.plan(routes)
    needed = [extraction_path(key)] + [coding_path(key, r) for r in plan["voters"]]
    missing = [p for p in needed if not os.path.isfile(p)]
    if missing:
        raise SystemExit("reconcile (routes: %s) needs the canonical coding and the %s coding(s); "
                         "missing: %s" % (", ".join(routes), ", ".join(RC.LABEL[r] for r in plan["voters"]),
                                          ", ".join(os.path.basename(p) for p in missing)))
    prep = L.read_json(os.path.join(scratch(key), "reconcile_prep.json"))
    if prep is None:
        text, prep = reconcile_prep(key, routes)
    if not os.path.isfile(wl):
        return ""
    with open(wl, encoding="utf-8") as fh:
        body = fh.read()
    labels = [RC.LABEL[r] for r in plan["voters"]]
    if plan["single"]:
        task = ["TASK: settle the differences between the canonical coding and the %s coding for this ONE" % labels[0],
                "key. There is no majority and the lane applied no rule: every item below is an open",
                "question for the paper.", "",
                RC.single_route_notice(labels[0])]
        read = ["  * You may read Codings/%s - %s.json for THIS key only." % (key, labels[0])]
    else:
        evidence = ", DS as supporting evidence" if plan["evidence"] else ""
        task = ["TASK: settle the disagreements between the canonical coding and the independent routes",
                "(%s%s) for this ONE key. The rule class (two routes carrying" % (", ".join(reversed(labels)), evidence),
                "the same value) was already applied by the lane (%d change set(s))." % prep.get("majority_applied", 0)]
        read = ["  * You may read %s for THIS key only%s" % (
            ", ".join("Codings/%s - %s.json" % (key, RC.LABEL[r]) for r in plan["voters"] + plan["evidence"]),
            ", and" if plan["evidence"] else ".")]
        if plan["evidence"]:
            read.append("    temp/inbox_route/work/%s/ds_vs_canonical.csv (DS vs canonical: DS is the same model "
                        "family" % key)
            read.append("    as the canonical route, so their agreement is NOT a majority).")
    return header("MASTER (RECONCILE)", key, "reconcile", entry) + "\n".join([
        *task,
        "",
        RECONCILE_RULES.format(key=key, self_cmd=self_cmd(), read="\n".join(read)),
        "THE WORKLIST (from the triage; 'Workspace' below is the same project):",
        "-" * 72,
        body,
        "-" * 72,
    ])


def prompt_harmonize(key, entry):
    return header("HARMONIZE + REPRODUCE", key, "harmonize", entry) + H.prompt_body(
        key, H.data_files(ROOT, key), self_cmd())


def build_prompt(key, stage):
    st = load_state()
    entry = st["keys"].get(key)
    if entry is None:
        raise SystemExit("unknown key: %s" % key)
    if stage == "canonical":
        return prompt_canonical(key, entry)
    if stage == "harmonize":
        return prompt_harmonize(key, entry)
    if stage in ROUTES:
        return prompt_route(key, entry, stage)
    if stage == "reconcile":
        return prompt_reconcile(key, entry)
    raise SystemExit("no prompt for stage %s" % stage)


# ------------------------------------------------------------------ queue
def runnable(st, parallel_routes=False, stages=None, allow_unlisted=False):
    """Runnable (key, stage) jobs, ordered by how close to done the key is.

    ``stages`` limits the jobs to those stages (a worker that runs on one model
    asks only for the stages of that model).  A route that is not in the lane's
    ``reconcile_routes`` is never handed out - not even to a worker whose ``--stages``
    names it - unless ``allow_unlisted`` (``--allow-unlisted-routes``) asks for it."""
    jobs = _runnable(st, parallel_routes, stages, allow_unlisted)
    return [j for j in jobs if not stages or j[1] in stages]


def _runnable(st, parallel_routes=False, stages=None, allow_unlisted=False):
    rr = reconcile_routes(st)
    busy = running_keys(st)
    jobs = []
    for key in sorted(st["keys"], key=lambda k: st["keys"][k]["created"]):
        e = st["keys"][key]
        phase = key_phase(e)
        if key in busy and not parallel_routes:
            continue                                       # never two jobs on one key
        sset = lambda s: stage_status(e, s)               # noqa: E731
        att = lambda s: e["stages"].get(s, {}).get("attempts", 0)  # noqa: E731

        def can(s):
            return sset(s) in ("todo", "failed") and att(s) < MAX_ATTEMPTS

        if sset("intake") != "done":
            continue
        cands = []
        if phase == "active":
            if sset("canonical") != "done":
                if can("canonical"):
                    cands.append("canonical")
            elif all(sset(r) == "done" for r in rr):
                if can("reconcile"):
                    cands.append("reconcile")
        # the coder routes: only those reconcile waits for (a route outside the list is not handed
        # out, whatever --stages says, unless --allow-unlisted-routes).  A key that is already
        # reconciled may still receive a route: it is then only COMPARED, never reconciled again.
        if phase in ("active", "done") and sset("canonical") == "done":
            cands.extend(r for r in ROUTES if can(r) and (r in rr or allow_unlisted))
        # harmonize is independent of the coders and of reconcile (a key whose reconcile is
        # already done, or whose routes are blocked, can still be harmonized)
        if (phase in ("active", "done", "blocked") and sset("canonical") == "done"
                and harmonize_open(e) and can("harmonize") and H.has_dataset(ROOT, key)):
            cands.append("harmonize")
        cands = [c for c in cands if not stages or c in stages]
        for c in (cands if parallel_routes else cands[:1]):
            jobs.append((key, c))
    rank = {"reconcile": 0, "sb": 1, "mm": 1, "ds": 1, "harmonize": 1, "canonical": 2}
    return sorted(jobs, key=lambda j: rank[j[1]])


def skip_harmonize_without_data():
    """Close the harmonize stage as ``skipped`` for every key whose canonical stage is done, that is
    not excluded and whose ``Datasets/<Key>/`` holds no acquired raw data (``SOURCE.md`` alone is
    not data).  Writes the state; returns the keys closed."""
    closed = []
    with transaction() as st:
        for key, e in st["keys"].items():
            if (stage_status(e, "canonical") == "done" and harmonize_open(e)
                    and stage_status(e, "harmonize") == "todo" and not H.has_dataset(ROOT, key)):
                reason = ("no dataset acquired: Datasets/%s/ holds no raw data" % key
                          if os.path.isdir(os.path.join(ROOT, "Datasets", key))
                          else "no dataset acquired: no Datasets/%s/ folder (see the canonical "
                               "'## Dataset acquisition' note)" % key)
                set_stage(e, "harmonize", "skipped", reason=reason)
                closed.append(key)
    return closed


def cmd_has_work(args):
    """A scheduler's check: is there a job of these stages, and room for another worker?"""
    stages = [s.strip() for s in (args.stages or "").split(",") if s.strip()] or None
    sweep(quiet=True)
    st = load_state()
    running = sum(1 for e in st["keys"].values() for s in (stages or STAGES)
                  if s in e.get("stages", {}) and stage_status(e, s) == "running")
    jobs = runnable(st, args.parallel_routes, stages, args.allow_unlisted_routes)
    if jobs and running < args.has_work:
        print("inbox lane: %d runnable %s job(s), %d running" % (
            len(jobs), "/".join(stages or ["any"]), running))
        return 0
    return 1


def cmd_next_stage(args):
    sweep(quiet=True)
    picked = []
    with transaction() as st:
        stages = [s.strip() for s in (args.stages or "").split(",") if s.strip()] or None
        for key, stage in runnable(st, args.parallel_routes, stages, args.allow_unlisted_routes):
            if len(picked) >= args.next_stage:
                break
            if not args.parallel_routes and key in {p[0] for p in picked}:
                continue
            picked.append((key, stage))
            set_stage(st["keys"][key], stage, "running", started=now(),
                      attempts=st["keys"][key]["stages"].get(stage, {}).get("attempts", 0) + 1)
    out = []
    for key, stage in picked:
        item = {"key": key, "stage": stage, "model": MODELS[stage],
                "prompt_cmd": '%s --prompt "%s" %s' % (self_cmd(), key, stage),
                "mark_cmd": '%s --check "%s" %s  (then --mark ... done)' % (self_cmd(), key, stage)}
        if stage == "reconcile":
            prompt = build_prompt(key, stage)
            if not prompt:                                  # nothing left for the master agent
                ok, why = check(key, "reconcile")
                with transaction() as st:
                    set_stage(st["keys"][key], "reconcile", "done" if ok else "failed",
                              routes=reconcile_routes(st),
                              note="nothing for the master agent" if ok else why)
                item["auto"] = "reconcile done: nothing for the master agent" if ok else "failed: " + why
                out.append(item)
                continue
            if args.with_prompt:
                item["prompt"] = prompt
        elif args.with_prompt:
            item["prompt"] = build_prompt(key, stage)
        out.append(item)
    print(json.dumps(out, indent=1, ensure_ascii=False))
    return 0


def sweep(quiet=False):
    """Running jobs whose artefacts now pass -> done; stale ones -> failed.  Keys without an
    acquired dataset get their harmonize stage closed as ``skipped``."""
    skipped = skip_harmonize_without_data()
    st = load_state()
    changes = []
    for key, e in st["keys"].items():
        for stage, sl in e["stages"].items():
            if sl.get("status") != "running":
                continue
            if stage == "reconcile":
                ok, why = False, "reconcile is marked by its dispatcher"
            elif stage == "harmonize":
                ok, why = check_harmonize(key, settle=120)
            else:
                ok, why = check(key, stage, update=(stage == "canonical"))
            if ok:
                changes.append((key, stage, "done", ""))
            elif now() - int(sl.get("started") or sl.get("updated") or now()) > STALE_RUNNING:
                changes.append((key, stage, "failed", "stale: " + why))
    if changes:
        with transaction() as st2:
            for key, stage, status, why in changes:
                if stage_status(st2["keys"][key], stage) == "running":
                    set_stage(st2["keys"][key], stage, status, error=why or None)
    if not quiet:
        for k in skipped:
            print("%s harmonize -> skipped (no dataset)" % k)
        for c in changes:
            print("%s %s -> %s %s" % c)
        if not changes and not skipped:
            print("sweep: nothing to change")
    return changes


def cmd_mark(args):
    key, stage, status = args.mark
    if stage not in STAGES or status not in ("done", "failed", "todo"):
        raise SystemExit("usage: --mark <key> <%s> done|failed|todo" % "|".join(STAGES))
    if status == "done" and stage != "intake":
        ok, why = check(key, stage)
        if not ok:
            print("NOT marked done - the check fails: " + why)
            return 1
    with transaction() as st:
        if key not in st["keys"]:
            raise SystemExit("unknown key: %s" % key)
        e = st["keys"][key]
        slot = set_stage(e, stage, status)
        if stage == "reconcile" and status == "done":
            slot["routes"] = reconcile_routes(st)      # what it was reconciled against; routes that
            #                                            arrive later are only compared, never reconciled
        if status == "todo":
            slot["attempts"] = 0
            slot.pop("error", None)
    print("marked %s %s -> %s" % (key, stage, status))
    return 0


def cmd_continue(key):
    with transaction() as st:
        if key not in st["keys"]:
            raise SystemExit("unknown key: %s" % key)
        st["keys"][key]["continue"] = True
    print("%s will be routed on although the canonical coding excludes it" % key)
    return 0


def cmd_check(args):
    key, stage = args.check
    ok, why = check(key, stage)
    print(("OK   " if ok else "FAIL ") + why)
    return 0 if ok else 1


def status_table(st):
    rows = []
    for key in sorted(st["keys"]):
        e = st["keys"][key]
        rows.append({"key": key, "phase": key_phase(e),
                     **{s: stage_status(e, s) + ("*" if e["stages"].get(s, {}).get("attempts", 0) > 1 else "")
                        for s in STAGES},
                     "excluded": e.get("excluded"), "c3_only": e["paper"].get("c3_only"),
                     "an": [r["an"] for r in e["paper"].get("records", [])], "flags": e.get("flags")})
    return rows


def cmd_status(args):
    st = load_state()
    rows = status_table(st)
    inbox = sorted(n for n in os.listdir(INBOX)) if os.path.isdir(INBOX) else []
    summary = {"keys": len(rows), "inbox": inbox, "reconcile_routes": reconcile_routes(st),
               "runnable": [list(j) for j in runnable(st, args.parallel_routes)],
               "human_queue": HUMAN_QUEUE if os.path.isfile(HUMAN_QUEUE) else None}
    if args.json:
        print(json.dumps({"summary": summary, "keys": rows}, indent=1, ensure_ascii=False))
        return 0
    print("inbox: %d file(s)%s" % (len(inbox), (": " + ", ".join(inbox)) if inbox else ""))
    cols = ("intake", "canonical", "ds", "mm", "sb", "harmonize", "reconcile")
    print("%-34s %-9s %s" % ("key", "phase", " ".join("%-9s" % c for c in cols)))
    for r in rows:
        print("%-34s %-9s %s%s" % (r["key"][:34], r["phase"], " ".join("%-9s" % r[c] for c in cols),
                                   ("  EXCLUDED " + ",".join(r["excluded"])) if r["excluded"] else ""))
    print("reconcile waits for:", ", ".join(summary["reconcile_routes"]))
    print("runnable now:", summary["runnable"] or "-")
    return 0


# ------------------------------------------------------------------ compare a route (no reconcile)
def cmd_compare_route(key, route):
    """Write what ``route`` says differently from the canonical coding of ``key``
    (``temp/inbox_route/work/<Key>/<route>_compare.csv``).  For a route that arrived after the key
    was reconciled: it is only compared; the canonical coding is never touched."""
    route = route.lower()
    if route not in ROUTES:
        raise SystemExit("route must be one of: " + ", ".join(ROUTES))
    for p in (extraction_path(key), coding_path(key, route)):
        if not os.path.isfile(p):
            raise SystemExit("missing: " + os.path.relpath(p, ROOT))
    human, agent, fields, mini = route_items(key, route, "cmp_" + route)
    human, agent = RC.classify_single(human, agent, RC.LABEL[route], RC.slot_of(route))
    dest = os.path.join(scratch(key), "%s_compare.csv" % route)
    with open(dest, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["class"] + fields, extrasaction="ignore")
        w.writeheader()
        for cls, rows in (("protected (human master)", human), ("open question", agent)):
            for r in rows:
                w.writerow(dict(r, **{"class": cls}))
    shutil.rmtree(mini, ignore_errors=True)
    print("%s vs canonical: %d protected, %d other difference(s) -> %s" % (
        RC.LABEL[route], len(human), len(agent), os.path.relpath(dest, ROOT)))
    return 0


# ------------------------------------------------------------------ harmonize review list
def review_rows(st, include_reviewed=False):
    rows = []
    for key in sorted(st["keys"]):
        e = st["keys"][key]
        slot = e["stages"].get("harmonize", {})
        if slot.get("status") != "done" or (slot.get("reviewed") and not include_reviewed):
            continue
        P = H.product_paths(ROOT, key)
        folder = os.path.join(ROOT, "Datasets", key)
        res = (L.read_json(harmonize_result_path(key)) or {}).get("result", {})
        extra = [os.path.join("Datasets", key, key + s) for s in (" - repro_results.csv", " - repro_facts.json")
                 if os.path.isfile(os.path.join(folder, key + s))]
        rel = lambda p: os.path.relpath(p, ROOT).replace("\\", "/")      # noqa: E731
        rows.append({
            "key": key, "title": e["paper"].get("title"), "reviewed": slot.get("reviewed"),
            "harmonizer": rel(P["harmonizer"]),
            "products": [rel(P[k]) for k in ("harmonized", "harmonized_variables", "exclusions",
                                              "conditions", "variables")] + extra,
            "reproduction_script": rel(P["reproduction_script"]),
            "reproduction_report": rel(P["reproduction_report"]),
            "canonical_coding": "Extraction/%s.json" % key,
            "audit_summary": rel(harmonize_result_path(key)),
            "audit": {"ok": res.get("ok"), "warnings": res.get("warnings", []),
                      "info": res.get("info", {})}})
    return rows


def prompt_harmonize_review(rows):
    out = ["MODEL: %s" % MODELS["reconcile"],
           "You are the reviewer of the inbox lane's harmonize stage: ONE quick review of every dataset",
           "below, all harmonized and reproduced by a DeepSeek agent and already passed by the lane check",
           "(harmonizer re-run twice on a temp copy, contract audits, reproduction engine, report parser).",
           "",
           "Workspace: " + ROOT, "",
           "For EACH key (read the paper, the canonical coding Extraction/<Key>.json read-only, the products",
           "and the reproduction report; do not edit the coding, Results/ or another key):",
           "  1. CONDITIONS: every arm of conditions.csv has the right role (an arm that itself delivers a",
           "     misinformation intervention is active_control, not control) and matches the paper's design.",
           "  2. DVs and POLARITY: the dv_* columns are the paper's outcomes; veracity/timepoint tags are",
           "     honest (no veracity on a baseline or neutral cell); higher = more desirable per the sidecar.",
           "  3. EXCLUSIONS: exclusions.csv reproduces the authors' own screens and gates the right DVs.",
           "  4. REPRODUCTION: spot-check two printed cells of the paper against the wide table; is the",
           "     verdict (yes/no/partial) honest, and are the discrepancies explained, not hidden?",
           "  5. Anything that would silently distort a pooled estimate (wrong sign, a pretest used as an",
           "     outcome, a confidence/response-time column tagged dv, rows that are not participants).",
           "Reply with ONE table: key | verdict (accept / fix) | the concrete fixes (file, column, what).",
           "Do not fix anything yourself unless it is a one-line change to the key's own harmonizer.py or",
           "sidecar; say which. Run the lane check afterwards for any key you touched:",
           "  %s --check \"<Key>\" harmonize" % self_cmd(), "",
           "KEYS TO REVIEW"]
    for r in rows:
        out.append("- %s" % r["key"])
        out.append("    harmonizer: %s" % r["harmonizer"])
        out.append("    products: %s" % ", ".join(r["products"]))
        out.append("    reproduction: %s ; report %s" % (r["reproduction_script"], r["reproduction_report"]))
        info = r["audit"].get("info", {})
        out.append("    audit: ok=%s rows=%s cols=%s dv=%s cov=%s flag=%s polarity=%s harmonizers=%s repro=%s"
                   % (r["audit"].get("ok"), info.get("rows"), info.get("cols"), info.get("n_dv"),
                      info.get("n_cov"), info.get("n_flag"), info.get("audit_polarity"),
                      info.get("audit_harmonizers"), info.get("repro_status")))
        for w in r["audit"].get("warnings", []):
            out.append("    warning: %s" % w)
    return "\n".join(out)


def cmd_harmonize_review_list(args):
    st = load_state()
    rows = review_rows(st, include_reviewed=args.all)
    if args.review_prompt:
        print(prompt_harmonize_review(rows))
        return 0
    if args.json:
        print(json.dumps(rows, indent=1, ensure_ascii=False))
        return 0
    if not rows:
        print("no harmonized dataset awaits review")
        return 0
    for r in rows:
        info = r["audit"].get("info", {})
        print("%s%s" % (r["key"], "  (reviewed)" if r["reviewed"] else ""))
        print("    harmonizer   %s" % r["harmonizer"])
        for p in r["products"]:
            print("    product      %s" % p)
        print("    reproduction %s | %s" % (r["reproduction_script"], r["reproduction_report"]))
        print("    audit        ok=%s rows=%s dv/cov/flag=%s/%s/%s repro=%s  (%s)" % (
            r["audit"].get("ok"), info.get("rows"), info.get("n_dv"), info.get("n_cov"),
            info.get("n_flag"), info.get("repro_status"), r["audit_summary"]))
    return 0


def cmd_harmonize_reviewed(keys):
    with transaction() as st:
        for k in keys:
            if k not in st["keys"] or stage_status(st["keys"][k], "harmonize") != "done":
                raise SystemExit("not a harmonized key: %s" % k)
            st["keys"][k]["stages"]["harmonize"]["reviewed"] = now()
    print("marked reviewed:", ", ".join(keys))
    return 0


# ------------------------------------------------------------------ C3 list
C3_FIELDS = ["an", "year", "doi", "title", "og_c3_rationale", "pdf_status", "pdf_where",
             "fetch_status", "fetch_attempts", "same_report_as", "needs_owner"]


def cmd_c3_list(args):
    recs, og = L.load_records(ROOT), L.load_og(ROOT)
    ans = L.c3_only_ans(ROOT)
    corpus = L.corpus_titles(ROOT)
    st = load_state()
    lane = {k: (e["paper"].get("title", ""), L.clean_doi(e["paper"].get("doi")))
            for k, e in st["keys"].items()}
    inbox_ids = []
    if os.path.isdir(INBOX):
        cache_path = os.path.join(ROUTE, "inbox_ids.json")
        cache = L.read_json(cache_path, {}) or {}
        for n in sorted(os.listdir(INBOX)):
            if n.lower().endswith(".pdf"):
                p = os.path.join(INBOX, n)
                sig = "%d:%d" % (os.path.getsize(p), int(os.path.getmtime(p)))
                if cache.get(n, {}).get("sig") != sig:
                    info = L.identify_pdf(p, offline=True)
                    cache[n] = {"sig": sig, "doi": info["doi"], "title": info["title"],
                                "dois": info["pdf_dois"]}
                inbox_ids.append((n, cache[n]))
        L.write_json(cache_path, cache)
    rows = []
    for an in ans:
        r = recs.get(an, {})
        title, doi = r.get("title", ""), L.clean_doi(r.get("doi"))
        row = {"an": an, "year": r.get("year", ""), "doi": doi, "title": title,
               "og_c3_rationale": ((og.get(an) or {}).get("criteria", {}).get("C3") or {}).get("rationale", ""),
               "pdf_status": "", "pdf_where": "", "fetch_status": "", "fetch_attempts": ""}
        hit = None
        for key, (t, d, y) in corpus.items():
            if (doi and d == doi) or L.title_similarity(title, t) >= 0.9:
                hit = ("in_papers", key)
                break
        if not hit:
            for key, (t, d) in lane.items():
                if (doi and d == doi) or L.title_similarity(title, t) >= 0.9:
                    hit = ("in_papers", key + " (lane)")
                    break
        if not hit:
            for n, c in inbox_ids:
                if (doi and (doi == c["doi"] or doi in c["dois"])) or L.title_similarity(title, c["title"]) >= 0.9:
                    hit = ("in_inbox", n)
                    break
        twin = next((o for o in rows if (doi and o["doi"] == doi) or
                     L.title_similarity(title, o["title"]) >= 0.9), None)
        if hit:
            row.update(pdf_status=hit[0], pdf_where=hit[1])
        elif twin:                                   # another record of the same report: one fetch
            row.update(pdf_status=twin["pdf_status"], pdf_where=twin["pdf_where"],
                       fetch_status=twin["fetch_status"], same_report_as=twin["an"])
        elif args.no_fetch:
            row.update(pdf_status="missing", fetch_status="not_tried")
        else:
            res = L.fetch_open_access(title, doi, r.get("year"), INBOX, "c3_%s" % re.sub(r"[^A-Za-z0-9._-]", "_", an))
            row.update(fetch_status=res["status"], fetch_attempts=" | ".join(res["attempts"])[:400])
            if res["status"] == "fetched":
                row.update(pdf_status="fetched_into_inbox", pdf_where=res["file"])
            else:
                row.update(pdf_status="missing")
        row["needs_owner"] = "yes" if row["pdf_status"] == "missing" else ""
        rows.append(row)
        print("%-12s %-20s %s" % (an[:12], row["pdf_status"], title[:60]))
    out = os.path.join(ROOT, "Results", "c3_only_candidates.csv")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=C3_FIELDS)
        w.writeheader()
        w.writerows(rows)
    from collections import Counter
    print(dict(Counter(r["pdf_status"] for r in rows)), "->", out)
    return 0


# ------------------------------------------------------------------ main
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--intake", action="store_true")
    ap.add_argument("--offline", action="store_true", help="intake without network lookups")
    ap.add_argument("--dry-run", action="store_true", help="intake: report, change nothing")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--next-stage", type=int, metavar="N", default=0)
    ap.add_argument("--stages", default="",
                    help="--next-stage: only these stages, comma-separated "
                         "(e.g. canonical,ds for a DeepSeek worker)")
    ap.add_argument("--has-work", type=int, metavar="MAX_RUNNING", default=0,
                    help="scheduler check: exit 0 and print a line when a job of --stages is "
                         "runnable and fewer than MAX_RUNNING jobs of those stages run; else exit 1 silently")
    ap.add_argument("--with-prompt", action="store_true")
    ap.add_argument("--parallel-routes", action="store_true",
                    help="allow DS/MM/SB of one key to run at the same time (default: one job per key)")
    ap.add_argument("--prompt", nargs=2, metavar=("KEY", "STAGE"))
    ap.add_argument("--check", nargs=2, metavar=("KEY", "STAGE"))
    ap.add_argument("--mark", nargs=3, metavar=("KEY", "STAGE", "STATUS"))
    ap.add_argument("--sweep", action="store_true")
    ap.add_argument("--continue", dest="cont", metavar="KEY")
    ap.add_argument("--c3-list", action="store_true")
    ap.add_argument("--harmonize-review-list", action="store_true",
                    help="keys whose harmonize stage is done (not yet reviewed) with the paths of the "
                         "harmonizer, products, reproduction report and audit summary; --json, --all "
                         "(also reviewed ones), --review-prompt (the single Sonnet review prompt)")
    ap.add_argument("--set-reconcile-routes", metavar="ROUTES",
                    help="the routes reconcile waits for, e.g. ds (default ds,mm,sb); routes outside "
                         "the list are not handed out")
    ap.add_argument("--allow-unlisted-routes", action="store_true",
                    help="--next-stage/--has-work: also hand out routes outside the reconcile routes")
    ap.add_argument("--compare-route", nargs=2, metavar=("KEY", "ROUTE"),
                    help="write ROUTE's differences from the canonical coding of KEY (compare only)")
    ap.add_argument("--review-prompt", action="store_true")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--harmonize-reviewed", nargs="+", metavar="KEY",
                    help="mark these harmonized keys as reviewed")
    ap.add_argument("--no-fetch", action="store_true")
    ap.add_argument("--root", help="the project folder (default: INBOX_ROOT / CODING_STUDIO_ROOT / "
                                   "this checkout)")
    args = ap.parse_args(argv)
    if args.root:
        set_root(args.root)
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    if args.intake:
        return cmd_intake(args)
    if args.c3_list:
        return cmd_c3_list(args)
    if args.set_reconcile_routes:
        return cmd_set_reconcile_routes(args.set_reconcile_routes)
    if args.compare_route:
        return cmd_compare_route(*args.compare_route)
    if args.harmonize_review_list:
        return cmd_harmonize_review_list(args)
    if args.harmonize_reviewed:
        return cmd_harmonize_reviewed(args.harmonize_reviewed)
    if args.next_stage:
        return cmd_next_stage(args)
    if args.has_work:
        return cmd_has_work(args)
    if args.prompt:
        print(build_prompt(*args.prompt))
        return 0
    if args.check:
        return cmd_check(args)
    if args.mark:
        return cmd_mark(args)
    if args.sweep:
        sweep()
        return 0
    if args.cont:
        return cmd_continue(args.cont)
    return cmd_status(args)


if __name__ == "__main__":
    sys.exit(main())
