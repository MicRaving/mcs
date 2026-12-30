"""The ``harmonize`` stage of the inbox lane: harmonize + reproduce an acquired dataset.

Three jobs live here, all independent of the queue state:

* :func:`data_files` / :func:`has_dataset` - is there acquired RAW data in ``Datasets/<Key>/``
  (``SOURCE.md`` saying "no dataset" is not data)?
* :func:`prompt_body` - the DeepSeek worker's task text.
* the CHECK.  The corpus-wide audits read their own folder as the project, so the check runs in a
  throw-away mini project (``build_check_project``) that holds only this key: the harmonizer is
  re-run there (twice, products compared), the contract audits and the reproduction engine run
  there, and nothing in the real project is touched except that missing durable reproduction
  products (``repro_facts.json`` / ``repro_results.csv``) are copied back, never overwritten.
  The mini project executes ``python Scripts/inbox_harmonize.py --mini-check <Key>``.

See ``Scripts/INBOX_LANE.md``.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CODE = os.path.dirname(HERE)

DATA_EXT = {".csv", ".tsv", ".xlsx", ".xls", ".xlsm", ".sav", ".zsav", ".dta", ".rds", ".rdata",
            ".rda", ".json", ".jsonl", ".zip", ".parquet", ".feather", ".sas7bdat", ".por", ".ods",
            ".txt", ".gz", ".7z", ".tar", ".pkl", ".sqlite", ".db", ".mat", ".jasp", ".omv"}
#: names the lane/harmonizer produce - never "acquired raw data"
PRODUCT_RE = re.compile(
    r" - (harmonized|harmonized_variables|prepared[^/\\]*|variables|dv_direction|exclusions|conditions|"
    r"variable_assignments|repro_results|repro_facts|reproduction)\b| - retrieval| - (SB|MM|DS)\b",
    re.I)
SIZE_CAP = 1_500_000_000          # the mini copy of a folder bigger than this is refused
CLAUSES_NEEDED = 7


# ------------------------------------------------------------------ what is there
def _walk(folder):
    for base, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if d not in ("__pycache__", ".git")]
        for n in files:
            yield os.path.join(base, n)


def data_files(root, key):
    """Relative paths of acquired raw data files in ``Datasets/<Key>/`` (not notes, code or products)."""
    folder = os.path.join(root, "Datasets", key)
    out = []
    if not os.path.isdir(folder):
        return out
    for p in _walk(folder):
        n = os.path.basename(p)
        ext = os.path.splitext(n)[1].lower()
        if n.lower().endswith(".csv.gz"):
            ext = ".gz"
        if ext not in DATA_EXT or PRODUCT_RE.search(n):
            continue
        # our own note is SOURCE.<ext>; "Sources and labels.csv" is the authors' data
        if n.upper().startswith(("SOURCE.", "README")) or ext == ".txt" and n.lower().startswith(
                ("readme", "codebook", "source", "license", "licence")):
            continue
        try:
            if os.path.getsize(p) == 0:
                continue
        except OSError:
            continue
        out.append(os.path.relpath(p, folder).replace("\\", "/"))
    return sorted(out)


def has_dataset(root, key):
    return bool(data_files(root, key))


def product_paths(root, key):
    f = os.path.join(root, "Datasets", key)
    harm = os.path.join(f, key + " - harmonized.csv")
    if not os.path.isfile(harm) and os.path.isfile(harm + ".gz"):
        harm += ".gz"
    return {"harmonizer": os.path.join(f, "harmonizer.py"), "harmonized": harm,
            "harmonized_variables": os.path.join(f, key + " - harmonized_variables.csv"),
            "exclusions": os.path.join(f, key + " - exclusions.csv"),
            "conditions": os.path.join(f, key + " - conditions.csv"),
            "variables": os.path.join(f, key + " - variables.csv"),
            "reproduction_script": os.path.join(f, key + " - reproduction.py"),
            "reproduction_report": os.path.join(root, "Reproduction", key + ".md")}


def missing_products(root, key):
    return [k for k, p in product_paths(root, key).items() if not os.path.isfile(p)]


# ------------------------------------------------------------------ the prompt text
REPORT_SKELETON = """\
# Reproduction report - {key}
<!-- REPRO_DONE -->
**reproduced:** yes|no|partial
**reason:** <one line>
**Paper:** <title, journal, year>

## Data used
## (a) Original results from the paper
## (b) Reproduced results
## (c) Results without exclusions
## (d) Preparations to derive the dataset from raw data
## Exclusions
## DVs and polarity
## (e) Failures / discrepancies
"""


def prompt_body(key, files, self_cmd):
    shown = files[:40]
    inv = "\n".join("    " + f for f in shown) + ("\n    ... (%d more)" % (len(files) - len(shown))
                                                    if len(files) > len(shown) else "")
    return "\n".join([
        "TASK: harmonize and reproduce the acquired primary dataset of this paper.",
        "",
        "Acquired raw data in Datasets/%s/ (the files on disk are the truth, not the notes):" % key,
        inv,
        "",
        "Read first, in this order:",
        "  Scripts/HARMONIZER_INSTRUCTIONS.md   (the adjusted harmonizer contract and its lessons)",
        "  AGENTS.md  sections 'Pipeline' step 3 (harmonize) and 'Datasets hygiene'",
        "  Scripts/harmonizer_template.py       (starting point; NEVER trust its silent 'skipped' exit)",
        "  Datasets/%s/SOURCE.md                (what the canonical stage downloaded)" % key,
        "You may read Papers/%s.pdf, Text/%s.txt, Supplements/%s Supplement *.*, the raw files above," % (key, key, key),
        "and the canonical coding Extraction/%s.json / .md (READ ONLY: the conditions, DVs and" % key,
        "polarity it records tell you what to harmonize; if it looks wrong, report it, never edit it).",
        "Do NOT read Codings/%s - *.json (the blind coder routes)." % key,
        "",
        "Part A - harmonize.  Write, all inside Datasets/%s/ (never overwrite a non-empty file; back up" % key,
        "anything you replace under temp/harmonize/%s/):" % key,
        "  harmonizer.py                         deterministic, reads only files of its own folder, exits 0",
        "  %s - harmonized.csv    WIDE, one row per participant/session (.csv.gz is fine)" % key,
        "  %s - harmonized_variables.csv   uniform_variable, role, dv_domain, veracity, timepoint," % key,
        "                                        dv_polarity, original_variable, notes",
        "  %s - exclusions.csv    flag,keep,applies_to,reason  (header-only when there are none)" % key,
        "  %s - conditions.csv    code (= the harmonized condition value), role (intervention|control|active_control|other), evidence" % key,
        "  %s - variables.csv     the provenance mirror" % key,
        "Contract (AGENTS.md step 3): uniform DV names dv_<domain>[_<veracity>][_<time>] and cov_*; every",
        "numeric dv_/cov_ column also gets a <name>_01 twin rescaled to 0-1 within its own range;",
        "flag_* columns (the authors' attention/exclusion checks) are verbatim and get NO _01 twin; every DV",
        "oriented so that higher = more desirable, with dv_polarity (higher_is_better|higher_is_worse) recorded;",
        "veracity only where the DV truly separates true from false stimuli. If the deposit has no",
        "participant-level structure (an id, an arm, an outcome), emit the declared products with 0 rows and",
        "say why - never fabricate rows.",
        "",
        "Part B - reproduce.  Create the wrapper with",
        '  python Scripts/generate_repro_wrappers.py --key "%s"' % key,
        "(always --key: it then touches only this study), or write a bespoke",
        "Datasets/%s/%s - reproduction.py when the wrapper cannot express the analysis.  Run it directly:" % (key, key),
        '  python "Datasets/%s/%s - reproduction.py"' % (key, key),
        "and write Reproduction/%s.md from what it prints plus your own check of >= 5 printed cells of the" % key,
        "paper against your wide table.  The report MUST have exactly these headings (the audit parser reads",
        "them) - never invent numbers, say 'not reproduced' with the cell that fails:",
        "",
        REPORT_SKELETON.format(key=key),
        "",
        "HARD RULES",
        "  * NEVER run Scripts/analysis/run_harmonizers.py or run_reproducers.py (they rewrite shared files",
        "    under Results/ with just your study). Run harmonizer.py and the reproduction script directly.",
        "  * Never edit Extraction/, Papers/, Text/, Results/ or another study's folder; no absolute paths;",
        "    scratch only in temp/harmonize/%s/. Do not prune Datasets/%s/." % (key, key),
        "  * Evidence for each polarity: >= 2 sources (paper wording, the coding's dv_polarity,",
        "    Scripts/dv_polarity.expected_polarity); record any conflict in the sidecar 'notes'.",
        "  * Run the harmonizer twice: the products must be identical (gz: identical content).",
        "",
        "Before replying, the lane check must pass (it re-runs the harmonizer and the audits on a temp copy):",
        '  %s --check "%s" harmonize' % (self_cmd, key),
        "",
        "Reply with: rows x cols - #dv/#cov/#flag - how role and polarity were inferred (and any conflict) -",
        "which printed cells you reproduced - the reproduction verdict - variables you could not infer - the",
        "check output - anything in the coding that looks wrong.",
    ])


# ------------------------------------------------------------------ the check project
def build_check_project(code, root, key, dest):
    """A throw-away project that holds only this key (``dest`` is recreated)."""
    if os.path.isdir(dest):
        shutil.rmtree(dest)
    src_ds = os.path.join(root, "Datasets", key)
    size = sum(os.path.getsize(p) for p in _walk(src_ds) if os.path.isfile(p))
    if size > SIZE_CAP:
        raise RuntimeError("Datasets/%s is %.1f GB: too large for the temp-copy check (owner review)"
                           % (key, size / 1e9))
    os.makedirs(os.path.join(dest, "Scripts", "analysis"))
    os.makedirs(os.path.join(dest, "Scripts", "coding_web"))
    for sub, d in (("", "Scripts"), ("analysis", os.path.join("Scripts", "analysis"))):
        sdir = os.path.join(code, "Scripts", sub) if sub else os.path.join(code, "Scripts")
        for n in os.listdir(sdir):
            if n.endswith(".py"):
                shutil.copyfile(os.path.join(sdir, n), os.path.join(dest, d, n))
    shutil.copyfile(os.path.join(code, "Scripts", "coding_web", "schema.json"),
                    os.path.join(dest, "Scripts", "coding_web", "schema.json"))
    schemes = os.path.join(code, "Scripts", "coding_web", "Schemes")
    if os.path.isdir(schemes):
        shutil.copytree(schemes, os.path.join(dest, "Scripts", "coding_web", "Schemes"))
    if os.path.isdir(os.path.join(code, "Project")):
        shutil.copytree(os.path.join(code, "Project"), os.path.join(dest, "Project"))
    shutil.copytree(src_ds, os.path.join(dest, "Datasets", key))
    for sub, name in (("Extraction", key + ".json"), ("Extraction", key + ".md"),
                      ("Reproduction", key + ".md")):
        p = os.path.join(root, sub, name)
        if os.path.isfile(p):
            os.makedirs(os.path.join(dest, sub), exist_ok=True)
            shutil.copyfile(p, os.path.join(dest, sub, name))
    for sub in ("Results", "temp", "Text", "Papers"):
        os.makedirs(os.path.join(dest, sub), exist_ok=True)
    return dest


def run_check(code, root, key, work, timeout=3600):
    """Run the mini check for ``key``.  Returns the result dict (``ok``, ``problems``, ``warnings``,
    ``info``); durable reproduction products missing in the real folder are copied back."""
    mini = os.path.join(work, "mini_check")
    try:
        build_check_project(code, root, key, mini)
    except Exception as exc:                                    # noqa: BLE001
        return {"ok": False, "problems": ["cannot build the check project: %s" % exc],
                "warnings": [], "info": {}}
    env = dict(os.environ, PYTHONIOENCODING="utf-8", CODING_STUDIO_ROOT=mini, INBOX_ROOT=mini)
    env.pop("PYTHONPATH", None)
    try:
        r = subprocess.run([sys.executable, os.path.join(mini, "Scripts", "inbox_harmonize.py"),
                            "--mini-check", key], cwd=mini, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        return {"ok": False, "problems": ["the check timed out after %ds" % timeout], "warnings": [],
                "info": {}}
    out = os.path.join(mini, "check_result.json")
    if not os.path.isfile(out):
        return {"ok": False, "problems": ["the check did not finish: " + (r.stdout + r.stderr)[-600:]],
                "warnings": [], "info": {}}
    with open(out, encoding="utf-8") as fh:
        res = json.load(fh)
    # durable products the reproduction engine wrote: add, never overwrite
    for suffix in (" - repro_facts.json", " - repro_results.csv"):
        src = os.path.join(mini, "Datasets", key, key + suffix)
        dst = os.path.join(root, "Datasets", key, key + suffix)
        if os.path.isfile(src) and not os.path.exists(dst):
            shutil.copyfile(src, dst)
            res.setdefault("info", {}).setdefault("added_products", []).append(key + suffix)
    return res


# ------------------------------------------------------------------ inside the mini project
def _content_hash(path):
    h = hashlib.sha256()
    opener = gzip.open if path.endswith(".gz") else open
    with opener(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _run(cmd, cwd, timeout, env_extra=None):
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
    # never inside the dataset folder (cwd is Datasets/<Key>/ for the harmonizer run):
    # the bytecode cache goes to <project>/temp/pycache, as AGENTS.md prescribes
    env["PYTHONPYCACHEPREFIX"] = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "temp", "pycache")
    env.update(env_extra or {})
    try:
        r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout, env=env)
        return r.returncode, (r.stdout or ""), (r.stderr or "")
    except subprocess.TimeoutExpired:
        return -1, "", "TIMEOUT after %ds" % timeout


def _read_csv(path):
    import pandas as pd
    return pd.read_csv(path, encoding="utf-8-sig", low_memory=False)


def structural_checks(folder, key, problems, warnings, info):
    """The harmonizer contract that the audits do not cover."""
    import numpy as np  # noqa: F401  (kept for callers that patch it)
    import pandas as pd
    P = product_paths(os.path.dirname(os.path.dirname(folder)), key)
    harm = _read_csv(P["harmonized"])
    info["rows"], info["cols"] = int(harm.shape[0]), int(harm.shape[1])
    cols = list(harm.columns)
    dv = [c for c in cols if c.startswith("dv_") and not c.endswith("_01")]
    cov = [c for c in cols if c.startswith("cov_") and not c.endswith("_01")]
    flags = [c for c in cols if c.startswith("flag_")]
    info.update(n_dv=len(dv), n_cov=len(cov), n_flag=len(flags))
    bad_twin = [c for c in flags if c.endswith("_01")]
    if bad_twin:
        problems.append("flag columns carry _01 twins: %s" % bad_twin[:5])
    if info["rows"] == 0:
        warnings.append("harmonized table has 0 rows (declared no participant data?)")
    else:
        for c in dv + cov:
            col = harm[c]
            # pandas >= 3 reads text columns as StringDtype, which np.issubdtype cannot interpret
            if not pd.api.types.is_numeric_dtype(col.dtype) or pd.api.types.is_bool_dtype(col.dtype) \
                    or col.notna().sum() == 0:
                continue
            tw = c + "_01"
            if tw not in harm.columns:
                problems.append("numeric column %s has no %s twin" % (c, tw))
                continue
            t = harm[tw].dropna()
            if len(t) and (t.min() < -1e-9 or t.max() > 1 + 1e-9):
                problems.append("%s leaves 0-1 (min %.3f, max %.3f)" % (tw, t.min(), t.max()))
            elif len(t) and col.nunique() > 1 and (t.min() > 1e-6 or t.max() < 1 - 1e-6):
                problems.append("%s does not span 0-1 (min %.3f, max %.3f)" % (tw, t.min(), t.max()))
    side = _read_csv(P["harmonized_variables"])
    need = {"uniform_variable", "role", "dv_domain", "veracity", "timepoint", "dv_polarity"}
    if need - set(side.columns):
        problems.append("harmonized_variables.csv lacks columns %s" % sorted(need - set(side.columns)))
    else:
        pol = {str(x) for x in side["dv_polarity"].dropna() if str(x).strip()}
        if pol - {"higher_is_better", "higher_is_worse"}:
            problems.append("dv_polarity outside the vocabulary: %s" % sorted(pol - {
                "higher_is_better", "higher_is_worse"}))
        absent = [u for u in side["uniform_variable"].astype(str) if u not in cols]
        if absent and info["rows"]:
            warnings.append("sidecar rows for columns not in the harmonized table: %s" % absent[:6])
        undeclared = [c for c in dv if c not in set(side["uniform_variable"].astype(str))]
        if undeclared:
            problems.append("dv columns missing from the sidecar: %s" % undeclared[:6])
    with open(P["exclusions"], encoding="utf-8-sig", newline="") as fh:
        head = next(csv.reader(fh), [])
    if [h.strip() for h in head] != ["flag", "keep", "applies_to", "reason"]:
        problems.append("exclusions.csv header is %s, expected flag,keep,applies_to,reason" % head)
    else:
        ex = _read_csv(P["exclusions"])
        miss = [f for f in ex["flag"].astype(str) if f not in cols]
        if miss:       # existing studies document "(already screened)" rows this way
            warnings.append("exclusions.csv names flags that are not columns: %s" % miss[:5])
    cond = _read_csv(P["conditions"])
    if "role" not in cond.columns or "code" not in cond.columns:
        # suite_common.load_condition_map reads `code` + `role`; a file without `code` is
        # silently ignored and every arm is classified by the name heuristic (Vranken 2025)
        problems.append("conditions.csv needs a `code` column (the harmonized condition value) "
                        "and a `role` column; an `arm` column alone is ignored by the analysis")
    else:
        roles = {str(x) for x in cond["role"].dropna()}
        if roles - {"intervention", "control", "active_control", "other"}:
            problems.append("conditions.csv roles outside the vocabulary: %s" % sorted(
                roles - {"intervention", "control", "active_control", "other"}))
        if info["rows"] and not (roles & {"control"}):
            warnings.append("conditions.csv has no 'control' arm (no intervention-vs-control effect)")


def mini_check(key):
    root = os.path.dirname(HERE)
    folder = os.path.join(root, "Datasets", key)
    problems, warnings, info = [], [], {}
    result = os.path.join(root, "check_result.json")

    def finish():
        res = {"ok": not problems, "problems": problems, "warnings": warnings, "info": info}
        with open(result, "w", encoding="utf-8") as fh:
            json.dump(res, fh, indent=1, ensure_ascii=False)
        return 0

    miss = missing_products(root, key)
    if miss:
        problems.append("missing products: " + ", ".join(miss))
        return finish()
    P = product_paths(root, key)
    # 1. the harmonizer, twice, from scratch (its outputs removed; the inputs stay)
    own = ["harmonized", "harmonized_variables", "exclusions"]
    agent = {k: _content_hash(P[k]) for k in own}
    runs = []
    for i in (1, 2):
        for k in own:
            if os.path.isfile(P[k]):
                os.remove(P[k])
        rc, out, err = _run([sys.executable, "harmonizer.py"], folder, 1800)
        if rc != 0:
            problems.append("harmonizer.py run %d exited %s: %s" % (i, rc, (err or out)[-500:]))
            return finish()
        P = product_paths(root, key)
        missing_after = [k for k in own if not os.path.isfile(P[k])]
        if missing_after:
            problems.append("harmonizer.py did not write %s" % ", ".join(missing_after))
            return finish()
        runs.append({k: _content_hash(P[k]) for k in own})
    if runs[0] != runs[1]:
        problems.append("harmonizer.py is not deterministic: %s differ between two runs" % [
            k for k in own if runs[0][k] != runs[1][k]])
    if runs[1] != agent:
        warnings.append("the re-run products differ from the delivered ones: %s" % [
            k for k in own if runs[1][k] != agent[k]])
    # 2. the contract
    try:
        structural_checks(folder, key, problems, warnings, info)
    except Exception as exc:                                    # noqa: BLE001
        problems.append("structural check failed: %r" % exc)
    py = sys.executable
    out_csv = os.path.join(root, "Results", "harmonizer_audit.csv")
    rc, out, err = _run([py, os.path.join(root, "Scripts", "audit_harmonizers.py"), "--out", out_csv], root, 600)
    try:
        rows = [r for r in csv.DictReader(open(out_csv, encoding="utf-8-sig")) if r["key"] == key]
        bad = [r["clause"] for r in rows if r["ok"] not in ("True", "true", "1")]
        info["audit_harmonizers"] = "%d/%d clauses" % (len(rows) - len(bad), len(rows))
        if bad or len(rows) < CLAUSES_NEEDED:
            problems.append("audit_harmonizers: failing %s (%d clauses seen)" % (bad, len(rows)))
    except Exception as exc:                                    # noqa: BLE001
        problems.append("audit_harmonizers produced no result (%r): %s" % (exc, (err or out)[-300:]))
    pol_csv = os.path.join(root, "Results", "polarity_audit.csv")
    rc, out, err = _run([py, os.path.join(root, "Scripts", "audit_polarity.py"), "--out", pol_csv], root, 600)
    try:
        rows = [r for r in csv.DictReader(open(pol_csv, encoding="utf-8-sig")) if r["key"] == key]
        mism = [r["uniform_variable"] for r in rows if r["mismatch"] in ("True", "true", "1")]
        info["audit_polarity"] = "%d dv rows, %d mismatches" % (len(rows), len(mism))
        if mism:
            problems.append("audit_polarity: stored dv_polarity differs from the resolved one for %s" % mism[:6])
    except Exception as exc:                                    # noqa: BLE001
        warnings.append("audit_polarity produced no rows (%r)" % exc)
    rc, out, err = _run([py, os.path.join(root, "Scripts", "validate_polarity.py"), "--quiet"], root, 600)
    info["validate_polarity"] = "PASS" if rc == 0 else "FAIL"
    if rc != 0:
        problems.append("validate_polarity: " + (out or err)[-400:])
    rc, out, err = _run([py, os.path.join(root, "Scripts", "harmonization_coverage.py")], root, 600)
    cov_csv = os.path.join(root, "Results", "harmonization_coverage.csv")
    if os.path.isfile(cov_csv):
        try:
            for r in csv.DictReader(open(cov_csv, encoding="utf-8-sig")):
                if r.get("key") == key or r.get("study") == key:
                    info["coverage"] = {k: v for k, v in r.items() if k not in ("key", "study")}
        except Exception:                                       # noqa: BLE001
            pass
    # 3. the reproduction
    rc, out, err = _run([py, os.path.join(root, "Scripts", "analysis", "run_reproducers.py"),
                         "--only", key, "--timeout", "900"], root, 1800)
    facts = os.path.join(folder, key + " - repro_facts.json")
    if not os.path.isfile(facts):
        problems.append("the reproduction engine produced no repro_facts.json: " + (err or out)[-400:])
    else:
        try:
            f = json.load(open(facts, encoding="utf-8"))
            info["repro_rc"] = f.get("rc")
            info["repro_status"] = f.get("status") or f.get("machine_status") or ""
            if f.get("rc") not in (0, None) or f.get("error"):
                problems.append("reproduction script crashed: %s" % str(f.get("error"))[:300])
        except Exception as exc:                                # noqa: BLE001
            problems.append("repro_facts.json unreadable: %r" % exc)
    if not os.path.isfile(os.path.join(folder, key + " - repro_results.csv")):
        warnings.append("no repro_results.csv was produced (no recomputable contrast)")
    # 4. the report
    sys.path.insert(0, os.path.join(root, "Scripts"))
    try:
        import parse_reproduction_reports as PR
        rec = PR.parse_report(P["reproduction_report"])
        info["report"] = {"status": rec["status"], "size": rec["size_bytes"]}
        elements = (("(a) original results", "has_a_original"),
                    ("(b) reproduced results", "has_b_reproduced"),
                    ("(c) results without exclusions", "has_c_without_exclusions"),
                    ("(d) preparations", "has_d_preparations"),
                    ("(e) failures/discrepancies", "has_e_failures"))
        absent = [lab for lab, col in elements if not rec[col]]
        if absent:
            problems.append("reproduction report lacks: " + ", ".join(absent))
        if rec["is_stub"]:
            problems.append("reproduction report is a stub (< 1.2 KB)")
        if rec["status"] not in ("yes", "no", "partial"):
            problems.append("reproduction report has no '**reproduced:** yes|no|partial' line")
        if rec["is_not_run"]:
            problems.append("reproduction report says 'status: not run'")
        if rec["dangling_refs"]:
            warnings.append("dangling references: " + rec["dangling_refs"])
    except Exception as exc:                                    # noqa: BLE001
        problems.append("report parse failed: %r" % exc)
    return finish()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--mini-check", metavar="KEY")
    args = ap.parse_args(argv)
    if args.mini_check:
        return mini_check(args.mini_check)
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
