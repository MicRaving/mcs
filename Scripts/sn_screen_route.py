"""SN (Sonnet) abstract-screening route: a BLIND second coder for inter-rater reliability.

The route codes every abstract of the master record list against the four abstract
criteria C1-C4 (the scheme's own wording) and writes ``SN.json`` in the shape of
``Screening/OG.json``, so the app and the IRR script read SN as one more coder.

Blind
-----
A batch file carries ONLY ``an, title, abstract, year, authors, doi`` - never a
verdict, a decision or a stratum.  OG's decisions are read once, by ``--plan``, to
ORDER the queue (owner priority: OG unsure/incomplete first, then OG Exclude in a
seeded random order, OG Include last); they are not stored in any file a coder is
sent to.  The route only READS the real project; everything it writes goes to the
data folder (default ``C:\\Users\\marvi\\mcs-ux\\scr_data``).

Layout of the data folder::

    state.json          queue state (batch -> status/attempts/times) + the plan's phases
    batches/B0001.json  the blind input of one batch
    results/B0001.json  the coder's output (a JSON list, one object per record)
    results/_rejected/  results that failed the check and were released
    SN.json             the merge (``--merge``), OG's shape

Usage
  python Scripts/sn_screen_route.py --plan [--size 100] [--seed N] [--force]
  python Scripts/sn_screen_route.py --status
  python Scripts/sn_screen_route.py --next 5            # claims what it returns
  python Scripts/sn_screen_route.py --peek 5            # read-only
  python Scripts/sn_screen_route.py --prompt B0001      # the exact prompt for a coder
  python Scripts/sn_screen_route.py --check B0001       # validate a result file
  python Scripts/sn_screen_route.py --mark B0001 --set-status done|failed|todo
  python Scripts/sn_screen_route.py --sweep             # running + valid result -> done
  python Scripts/sn_screen_route.py --merge             # results -> SN.json
"""
from __future__ import annotations

import argparse
import contextlib
import math
import os
import random
import shutil
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sn_screen_lib as L  # noqa: E402

DEFAULT_SIZE = 100
DEFAULT_SEED = 20261213
STALE_RUNNING = 3 * 3600          # a running batch with no result after this is assumed dead
INSTRUCTIONS = os.path.join(L.ROOT, "Scripts", "SN_SCREENING_INSTRUCTIONS.md")
SELF = os.path.join(L.ROOT, "Scripts", "sn_screen_route.py")


# ------------------------------------------------------------------ paths
class Paths:
    def __init__(self, data=None):
        self.data = os.path.abspath(data or L.DEFAULT_DATA)
        self.state = os.path.join(self.data, "state.json")
        self.lock = os.path.join(self.data, "state.lock")
        self.batches = os.path.join(self.data, "batches")
        self.results = os.path.join(self.data, "results")
        self.rejected = os.path.join(self.results, "_rejected")
        self.sn = os.path.join(self.data, "SN.json")

    def batch(self, bid):
        return os.path.join(self.batches, bid + ".json")

    def result(self, bid):
        return os.path.join(self.results, bid + ".json")


@contextlib.contextmanager
def state_lock(paths):
    os.makedirs(paths.data, exist_ok=True)
    fh = open(paths.lock, "a+b")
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


def load_state(paths):
    if not os.path.isfile(paths.state):
        raise SystemExit(f"no plan yet: run --plan first ({paths.state} is missing)")
    return L.read_json(paths.state)


def save_state(paths, state):
    state["updated"] = L.now_iso()
    L.write_json(paths.state, state)


# ------------------------------------------------------------------ plan
def chunk_evenly(items, size):
    """Split into ``ceil(n/size)`` chunks whose lengths differ by at most one."""
    if not items:
        return []
    count = math.ceil(len(items) / size)
    base, extra = divmod(len(items), count)
    out, at = [], 0
    for i in range(count):
        step = base + (1 if i < extra else 0)
        out.append(items[at:at + step])
        at += step
    return out


def stratum_of(entry, criteria=None):
    """OG's stratum of a record: its derived decision (criteria win, like the app)."""
    return L.entry_decision(entry, criteria) or "(incomplete)"


def plan_order(uids, og, seed, criteria=None):
    """The queue order: ``[(phase, [uid ...])]``.

    1. OG Unsure and incomplete (random order, so a partial pass is a sample),
    2. OG Exclude (seeded random order: early batches are a random sample),
    3. OG Include.
    The uid lists are shuffled with ``random.Random(seed)`` from the sorted uids,
    so the plan is reproducible and independent of the file order.
    """
    groups = {s: [] for s in L.STRATA}
    for uid in sorted(uids):
        groups[stratum_of(og.get(uid), criteria)].append(uid)
    rng = random.Random(seed)
    for key in L.STRATA:
        rng.shuffle(groups[key])
    first = groups["Unsure"] + groups["(incomplete)"]
    rng.shuffle(first)
    return [("unsure_incomplete", first), ("exclude", groups["Exclude"]),
            ("include", groups["Include"])]


def make_plan(paths, records, og, size=DEFAULT_SIZE, seed=DEFAULT_SEED, criteria=None,
              force=False):
    """Write the blind batch files and a fresh ``state.json``."""
    if os.path.isfile(paths.state) and not force:
        raise SystemExit(f"{paths.state} exists: --plan would reset the queue; use --force "
                         "(result files are never deleted)")
    by_uid = {r["uid"]: r for r in records}
    os.makedirs(paths.batches, exist_ok=True)
    os.makedirs(paths.results, exist_ok=True)
    batches, phases, n = {}, [], 0
    for phase, uids in plan_order(list(by_uid), og, seed, criteria):
        chunks = chunk_evenly(uids, size)
        if not chunks:
            continue
        first = n + 1
        for chunk in chunks:
            n += 1
            bid = f"B{n:04d}"
            payload = {"batch": bid,
                       "records": [{k: by_uid[u][k] for k in L.BATCH_FIELDS} for u in chunk]}
            L.write_json(paths.batch(bid), payload)
            batches[bid] = {"status": "todo", "attempts": 0, "n": len(chunk),
                            "updated": L.now_iso(), "started": None}
        phases.append({"name": phase, "first": first, "last": n,
                       "records": len(uids)})
    state = {"version": 1, "coder": L.CODER, "seed": seed, "size": size,
             "created": L.now_iso(), "records": len(by_uid), "phases": phases,
             "batches": batches}
    save_state(paths, state)
    return state


# ------------------------------------------------------------------ validation
def batch_ans(paths, bid):
    return [r["an"] for r in L.read_json(paths.batch(bid))["records"]]


def check_batch(paths, bid, criteria=None):
    """``(entries, problems)`` of a batch's result file."""
    if not os.path.isfile(paths.batch(bid)):
        return {}, [f"unknown batch {bid}"]
    path = paths.result(bid)
    if not os.path.isfile(path):
        return {}, [f"no result file {path}"]
    try:
        items = L.read_json(path)
    except Exception as exc:                      # truncated / not JSON
        return {}, [f"result is not valid JSON: {exc}"]
    return L.validate_result(batch_ans(paths, bid), items, criteria)


def release_result(paths, bid):
    """Move a rejected result aside so the batch can be coded afresh."""
    path = paths.result(bid)
    if os.path.isfile(path):
        os.makedirs(paths.rejected, exist_ok=True)
        shutil.move(path, os.path.join(paths.rejected, f"{bid}.{int(time.time())}.json"))


# ------------------------------------------------------------------ commands
def counts(state):
    out = {}
    for b in state["batches"].values():
        out[b["status"]] = out.get(b["status"], 0) + 1
    return out


def cmd_status(paths):
    state = load_state(paths)
    c = counts(state)
    done_records = sum(b["n"] for b in state["batches"].values() if b["status"] == "done")
    print(f"SN screening route: {len(state['batches'])} batches, {state['records']} records "
          f"(size ~{state['size']}, seed {state['seed']})")
    print("  " + ", ".join(f"{k}={v}" for k, v in sorted(c.items())) +
          f"   | records coded: {done_records}")
    for ph in state["phases"]:
        ids = [f"B{i:04d}" for i in range(ph["first"], ph["last"] + 1)]
        by = {}
        for i in ids:
            by[state["batches"][i]["status"]] = by.get(state["batches"][i]["status"], 0) + 1
        print(f"  {ph['name']:<18} B{ph['first']:04d}-B{ph['last']:04d} "
              f"{ph['records']:>6} records  " +
              ", ".join(f"{k}={v}" for k, v in sorted(by.items())))
    return 0


def cmd_next(paths, n, peek=False):
    """Claim (or peek at) up to n todo batches, lowest id first."""
    with state_lock(paths):
        state = load_state(paths)
        todo = sorted(b for b, v in state["batches"].items() if v["status"] == "todo")[:n]
        if not peek:
            for bid in todo:
                rec = state["batches"][bid]
                rec.update(status="running", started=L.now_iso(), updated=L.now_iso(),
                           attempts=rec["attempts"] + 1)
            if todo:
                save_state(paths, state)
    for bid in todo:
        print(bid)
    return 0


def cmd_mark(paths, bid, status, criteria=None):
    with state_lock(paths):
        state = load_state(paths)
        if bid not in state["batches"]:
            print(f"unknown batch {bid}")
            return 2
        rec = state["batches"][bid]
        if status == "done":
            _, problems = check_batch(paths, bid, criteria)
            if problems:
                print(f"{bid}: result rejected -> failed")
                for p in problems[:15]:
                    print("  -", p)
                rec["status"] = "failed"
                rec["note"] = problems[0][:200]
                rec["updated"] = L.now_iso()
                save_state(paths, state)
                return 1
        elif status == "todo":
            release_result(paths, bid)
            rec["started"] = None
        rec["status"] = status
        rec["updated"] = L.now_iso()
        if status in ("done", "todo"):
            rec.pop("note", None)
        save_state(paths, state)
    print(f"{bid}: {status}")
    return 0


def cmd_check(paths, bid, criteria=None):
    entries, problems = check_batch(paths, bid, criteria)
    if problems:
        print(f"{bid}: {len(problems)} problem(s)")
        for p in problems[:25]:
            print("  -", p)
        return 1
    print(f"{bid}: OK n={len(entries)}")
    return 0


def cmd_sweep(paths, criteria=None):
    """running + valid result -> done; running, no result, stale -> todo; bad result -> failed."""
    changed = []
    with state_lock(paths):
        state = load_state(paths)
        for bid, rec in sorted(state["batches"].items()):
            if rec["status"] != "running":
                continue
            if os.path.isfile(paths.result(bid)):
                _, problems = check_batch(paths, bid, criteria)
                if not problems:
                    rec["status"] = "done"
                    changed.append((bid, "done"))
                elif time.time() - os.path.getmtime(paths.result(bid)) > 120:
                    # a settled file that fails the check (not one still being written)
                    rec["status"], rec["note"] = "failed", problems[0][:200]
                    changed.append((bid, "failed"))
                else:
                    continue
            elif rec.get("started") and (time.time() - time.mktime(
                    time.strptime(rec["started"], "%Y-%m-%dT%H:%M:%S"))) > STALE_RUNNING:
                rec["status"] = "todo"
                changed.append((bid, "todo (stale)"))
            else:
                continue
            rec["updated"] = L.now_iso()
        if changed:
            save_state(paths, state)
    for bid, what in changed:
        print(f"{bid}: {what}")
    print(f"{len(changed)} change(s)")
    return 0


def merge(paths, valid_uids=None, criteria=None):
    """Collect every ``done`` batch's valid result into ``SN.json`` (OG's shape).

    Returns ``(sn, report)``.  A batch whose result no longer validates is skipped
    and reported; nothing is guessed.  ``saved_at`` is the result file's mtime.
    """
    state = load_state(paths)
    sn, skipped, unmarked = {}, [], []
    for bid, rec in sorted(state["batches"].items()):
        has = os.path.isfile(paths.result(bid))
        if rec["status"] != "done":
            if has and rec["status"] == "running" and not check_batch(paths, bid, criteria)[1]:
                unmarked.append(bid)
            continue
        entries, problems = check_batch(paths, bid, criteria)
        if problems:
            skipped.append((bid, problems[0]))
            continue
        stamp = time.strftime("%Y-%m-%dT%H:%M:%S",
                              time.localtime(os.path.getmtime(paths.result(bid))))
        for uid in batch_ans(paths, bid):                 # batch order = deterministic
            sn[uid] = L.build_entry(uid, entries[uid], stamp, criteria)
    problems = L.validate_sn_file(sn, valid_uids)
    report = {"records": len(sn), "skipped": skipped, "valid_but_unmarked": unmarked,
              "problems": problems}
    return sn, report


def cmd_merge(paths, project, criteria=None):
    records = L.read_records(project)
    sn, report = merge(paths, {r["uid"] for r in records}, criteria)
    if report["problems"]:
        print(f"SN.json NOT written: {len(report['problems'])} problem(s)")
        for p in report["problems"][:15]:
            print("  -", p)
        return 1
    L.write_json(paths.sn, sn)
    dec = {}
    for entry in sn.values():
        dec[entry["decision"] or "(incomplete)"] = dec.get(entry["decision"] or "(incomplete)", 0) + 1
    print(f"SN.json: {len(sn)} records -> {paths.sn}")
    print("  decisions: " + ", ".join(f"{k}={v}" for k, v in sorted(dec.items())))
    for bid, why in report["skipped"]:
        print(f"  skipped {bid}: {why}")
    if report["valid_but_unmarked"]:
        print("  valid result but still 'running' (run --sweep): "
              + ", ".join(report["valid_but_unmarked"]))
    return 0


# ------------------------------------------------------------------ prompts
def coder_prompt(paths, bid):
    """The exact prompt a coding subagent receives for one batch."""
    return f"""You are a blind abstract-screening coder (coder tag SN) for a systematic review.
Your whole job is ONE batch: {bid}.

1. Read the coder brief FIRST and follow it exactly:
   {INSTRUCTIONS}
2. Read your input batch (JSON, the records to screen):
   {paths.batch(bid)}
3. Code EVERY record of the batch against C1-C4 using only its title and abstract, and
   write the result as ONE JSON list to:
   {paths.result(bid)}
   (one object per record: an, C1, C2, C3, C4 - the exact format is in the brief).
4. Validate it and fix every problem it reports until it prints OK:
   python "{SELF}" --check {bid} --data "{paths.data}"

You are BLIND: do NOT open any file under Screening/, master_dataset.xlsx, Codings/,
Extraction/ or any other coder's output, do not search the repository or the data
folder, and do not read the state file or other batches. Your only inputs are the
brief and {bid}.json. Judge each record yourself; do not guess what another coder said.

When the check prints OK, reply with exactly one line: "{bid} OK n=<records coded>".
If you cannot finish, reply "{bid} FAILED: <reason>" and do not write a partial file."""


def cmd_prompt(paths, bid):
    state = load_state(paths)
    if bid not in state["batches"]:
        print(f"unknown batch {bid}")
        return 2
    print(coder_prompt(paths, bid))
    return 0


# ------------------------------------------------------------------ main
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--data", default=None, help="the route's data folder")
    ap.add_argument("--project", default=None, help="the real project (read-only)")
    ap.add_argument("--plan", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--size", type=int, default=DEFAULT_SIZE)
    ap.add_argument("--seed", type=int, default=DEFAULT_SEED)
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--next", type=int, metavar="N")
    ap.add_argument("--peek", type=int, metavar="N")
    ap.add_argument("--prompt", metavar="BATCH")
    ap.add_argument("--check", metavar="BATCH")
    ap.add_argument("--mark", metavar="BATCH")
    ap.add_argument("--set-status", choices=("done", "failed", "todo", "running"))
    ap.add_argument("--sweep", action="store_true")
    ap.add_argument("--merge", action="store_true")
    args = ap.parse_args(argv)
    paths = Paths(args.data)
    project = args.project or L.DEFAULT_PROJECT
    if args.plan:
        criteria = L.load_criteria(project)
        records = L.read_records(project)
        og = L.read_json(os.path.join(project, "Screening", "OG.json"))
        state = make_plan(paths, records, og, args.size, args.seed, criteria, args.force)
        print(f"planned {len(state['batches'])} batches over {state['records']} records")
        for ph in state["phases"]:
            print(f"  {ph['name']:<18} B{ph['first']:04d}-B{ph['last']:04d} {ph['records']} records")
        return 0
    criteria = None
    if args.check or args.mark or args.sweep or args.merge:
        criteria = L.load_criteria(project)
    if args.status:
        return cmd_status(paths)
    if args.next is not None:
        return cmd_next(paths, args.next)
    if args.peek is not None:
        return cmd_next(paths, args.peek, peek=True)
    if args.prompt:
        return cmd_prompt(paths, args.prompt)
    if args.check:
        return cmd_check(paths, args.check, criteria)
    if args.mark:
        if not args.set_status:
            ap.error("--mark needs --set-status")
        return cmd_mark(paths, args.mark, args.set_status, criteria)
    if args.sweep:
        return cmd_sweep(paths, criteria)
    if args.merge:
        return cmd_merge(paths, project, criteria)
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
