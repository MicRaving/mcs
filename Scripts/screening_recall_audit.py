"""How many eligible records did the abstract screener exclude?  A human-check list.

A small text classifier (TF-IDF of title + abstract, L2 logistic regression; numpy
and scipy only) learns the abstract verdicts and ranks the *excluded* records.  A
person then checks

* the ``--top`` (200) highest-ranked exclusions,
* a random sample of ``--sample`` (600) of the other exclusions, drawn in proportion
  from three score bands (fixed seed), and
* every record excluded on one criterion alone (``--also-check``, default ``C2``:
  "no control group" cannot always be seen in an abstract; ``--also-check ""`` leaves
  this out),

and ``--evaluate`` turns the verdicts into a miss rate with a one-sided 95 %
Clopper-Pearson upper bound.  The verdicts come from the Screening tab's "Recall check"
(``Screening/recall - <Tag>.json``, one rater each) and from the ``human_verdict`` column
of the CSV; the app calls :func:`estimate`, the one implementation of the arithmetic.
See ``Scripts/SCREENING_RECALL_NOTE.md``.

Products (in ``--out``, default ``<root>/Results``)
--------------------------------------------------
``screening_recall_check.csv``     the list for the person: no rank, score or stratum
``screening_recall_key.csv``       rank, score and stratum of each listed record
``screening_recall_list.json``     the same records with their stratum, rank and score: what
                                   the app reads (the check view shows none of the three)
``screening_recall_model.json``    seed, versions, inputs, cross-validation, terms
``screening_recall_estimate.json`` the estimate (written once verdicts are filled in)

A check list that already holds verdicts (in the CSV or in a ``Screening/recall - *.json``)
is never overwritten.

Usage::

    python Scripts/screening_recall_audit.py [--root DIR] [--out DIR] [--also-check ""]
    python Scripts/screening_recall_audit.py --evaluate
"""
import argparse
import csv
import hashlib
import json
import math
import os
import platform
import re
import sys
from collections import Counter

import numpy as np
import scipy
from scipy import optimize, sparse, stats

SCRIPTS = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(SCRIPTS)
sys.path.insert(0, SCRIPTS)
sys.path.insert(0, os.path.join(SCRIPTS, "coding_web"))

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

CHECK, KEY = "screening_recall_check.csv", "screening_recall_key.csv"
MODEL, ESTIMATE = "screening_recall_model.json", "screening_recall_estimate.json"
LIST = "screening_recall_list.json"
#: a person's verdicts from the app: ``Screening/recall - <Tag>.json``
RECALL_PREFIX = "recall - "
TOP, SAMPLE, ALSO = 200, 600, "C2"
CHECK_COLS = ["check_id", "record_id", "title", "authors", "year", "doi", "abstract",
              "human_verdict", "human_note"]
KEY_COLS = ["record_id", "stratum", "rank", "include_score", "screener_failed"]

SEED = 20261208
FOLDS = 5
C = 4.0                 # inverse L2 penalty, fixed (not tuned)
MIN_DF, MAX_DF = 5, 0.5
#: score bands of the exclusions below the top list: (name, share of them)
BANDS = (("high", 0.10), ("middle", 0.20), ("low", 0.70))
PASSED = ("include", "unsure")          # a record with one of these goes to full text

TOKEN_RE = re.compile(r"[a-z][a-z'\-]*[a-z]")


# --------------------------------------------------------------- input
def read_records(root):
    """``[(uid, rownum, record dict)]`` from the decision-free records table."""
    import screening_lib as SL
    path = os.path.join(root, "Project", "master_records.csv.gz")
    if not os.path.isfile(path):
        path = os.path.join(root, "master_dataset.xlsx")
    _title, header_row, head, rows, close = SL._table_source(path)
    cols, _crits = SL._locate_columns(head)
    out, seen = [], {}
    try:
        for n, row in enumerate(rows):
            rownum = header_row + 2 + n
            if not any(v not in (None, "") for v in row):
                continue
            uid = SL._unique_uid(SL._id_text(SL._cell(row, cols.get("id"))), rownum, seen)
            rec = {f: str(SL._cell(row, cols.get(f)) or "") for f in
                   ("title", "abstract", "authors", "doi")}
            rec["year"] = SL._year_of(SL._cell(row, cols.get("year"))) or ""
            out.append((uid, rownum, rec))
    finally:
        close()
    return out, path


def read_decisions(root):
    """``{tag: {uid: decision}}`` of every abstract decision file."""
    folder = os.path.join(root, "Screening")
    out = {}
    for name in sorted(os.listdir(folder)):
        tag = name[:-5]
        if not name.endswith(".json") or name.startswith(("fulltext", "_", RECALL_PREFIX)):
            continue
        with open(os.path.join(folder, name), encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            out[tag] = data
    return out


def read_stages(root):
    """``{row number: Effective_Verdict}`` of the master workbook, when there is one."""
    import screening_lib as SL
    path = os.path.join(root, "master_dataset.xlsx")
    if not os.path.isfile(path):
        return {}
    _title, header_row, head, rows, close = SL._table_source(path)
    try:
        names = [str(h) for h in head]
        if "Effective_Verdict" not in names:
            return {}
        i = names.index("Effective_Verdict")
        return {header_row + 2 + n: str(row[i] or "").strip() for n, row in enumerate(rows)
                if len(row) > i}
    finally:
        close()


#: stages of a record that was looked at beyond its abstract
BEYOND_ABSTRACT = ("Include", "Exclude", "Not retrieved / not assessed")


def verdict(text):
    t = str(text or "").strip().lower()
    return {"include": "include", "included": "include", "yes": "include", "1": "include",
            "unsure": "unsure", "maybe": "unsure", "exclude": "exclude", "excluded": "exclude",
            "no": "exclude", "0": "exclude"}.get(t, "" if not t else "?")


def label(records, decisions, screener, stages=None):
    """Per record: the screener's verdict, the person's (if any), the one used.

    A screener entry without a decision and without a failed criterion passed the
    abstract stage.  A record included in the master counts as passed whatever its
    abstract verdict was.
    """
    import screening_lib as SL
    out = []
    for uid, rownum, rec in records:
        said = {}
        for tag, table in decisions.items():
            d = SL.screening_decision_for(table, uid, rownum, title=rec["title"])
            v = verdict((d or {}).get("decision"))
            if not v and tag == screener and (d or {}).get("criteria") and not _failed(d):
                v = "unsure"
            if v in ("include", "unsure", "exclude"):
                said[tag] = (v, d)
        human = [v for tag, (v, _d) in said.items() if tag != screener]
        person = next((v for v in ("include", "unsure", "exclude") if v in human), "")
        machine = said.get(screener, ("", None))
        stage = (stages or {}).get(rownum, "")
        out.append({"id": uid, **rec, "screener": machine[0], "human": person, "stage": stage,
                    "label": "include" if stage == "Include" else person or machine[0],
                    "failed": ";".join(_failed(machine[1]))})
    return out


def _failed(decision):
    return sorted(k for k, e in ((decision or {}).get("criteria") or {}).items()
                  if str((e or {}).get("verdict")).strip().lower() == "no")


# --------------------------------------------------------------- classifier
def tokens(text):
    words = TOKEN_RE.findall(text.lower())
    return words + [f"{a} {b}" for a, b in zip(words, words[1:])]


def tfidf(texts):
    """L2-normalised sublinear TF-IDF (unigrams and bigrams) and its terms."""
    counts = [Counter(tokens(t)) for t in texts]
    df = Counter()
    for c in counts:
        df.update(c.keys())
    n = len(texts)
    lo = MIN_DF if n >= 200 else 1
    terms = sorted(t for t, k in df.items() if lo <= k and (n < 200 or k <= MAX_DF * n))
    index = {t: i for i, t in enumerate(terms)}
    idf = np.array([math.log((1 + n) / (1 + df[t])) + 1 for t in terms])
    data, cols, ptr = [], [], [0]
    for c in counts:
        mine = sorted((index[t], k) for t, k in c.items() if t in index)
        values = np.array([(1 + math.log(k)) * idf[i] for i, k in mine])
        norm = math.sqrt(float(values @ values)) if mine else 0.0
        data.extend(values / norm if norm else values)
        cols.extend(i for i, _k in mine)
        ptr.append(len(cols))
    return sparse.csr_matrix((data, cols, ptr), shape=(n, len(terms))), terms


def fit(X, y):
    """Weights and intercept of a class-balanced L2 logistic regression."""
    n, p = X.shape
    positives = max(int(y.sum()), 1)
    weight = np.where(y == 1, n / (2 * positives), n / (2 * max(n - positives, 1)))
    sign = np.where(y == 1, 1.0, -1.0)
    Xt = X.T.tocsr()

    def loss(theta):
        w, b = theta[:p], theta[p]
        margin = sign * (X @ w + b)
        value = float(weight @ np.logaddexp(0, -margin)) + float(w @ w) / (2 * C)
        g = -weight * sign * scipy.special.expit(-margin)
        return value, np.append(Xt @ g + w / C, g.sum())

    done = optimize.minimize(loss, np.zeros(p + 1), jac=True, method="L-BFGS-B",
                             options={"maxiter": 500, "ftol": 1e-10, "gtol": 1e-6})
    return done.x[:p], float(done.x[p])


def folds(groups, y, seed):
    """Fold of each record; records of one title share a fold, includes spread evenly."""
    rng = np.random.default_rng(seed)
    has_include = {}
    for g, v in zip(groups, y):
        has_include[g] = has_include.get(g, False) or bool(v)
    where = {}
    for kind in (True, False):
        mine = sorted(g for g, v in has_include.items() if v is kind)
        for i, j in enumerate(rng.permutation(len(mine))):
            where[mine[j]] = i % FOLDS
    return np.array([where[g] for g in groups])


def auc(y, score):
    ranks = stats.rankdata(score)
    pos = int(y.sum())
    neg = len(y) - pos
    return float((ranks[y == 1].sum() - pos * (pos + 1) / 2) / (pos * neg)) if pos and neg else float("nan")


def average_precision(y, score):
    order = np.argsort(-score, kind="stable")
    hits = y[order]
    precision = np.cumsum(hits) / np.arange(1, len(hits) + 1)
    return float((precision * hits).sum() / max(hits.sum(), 1))


# --------------------------------------------------------------- build
def title_key(rec):
    """One key per work: the title; with the abstract's start when the title is generic."""
    def plain(text):
        return re.sub(r"[\W_]+", "", text.lower())
    title = plain(rec["title"])
    if len(title) >= 25:
        return title
    abstract = plain(rec["abstract"])[:120]
    return f"{title}|{abstract}" if abstract else "id:" + rec["id"]


def build(root, out, screener, seed, top, sample, also=()):
    records, records_path = read_records(root)
    decisions = read_decisions(root)
    if screener not in decisions:
        raise SystemExit(f"no Screening/{screener}.json in {root}")
    stages = read_stages(root)
    rows = label(records, decisions, screener, stages)
    used = [r for r in rows if r["label"]]
    y = np.array([1 if r["label"] in PASSED else 0 for r in used])
    X, terms = tfidf([r["title"] + " . " + r["abstract"] for r in used])
    group = [title_key(r) for r in used]
    fold = folds(group, y, seed)
    score = np.zeros(len(used))
    per_fold = []
    for k in range(FOLDS):
        train, test = np.flatnonzero(fold != k), np.flatnonzero(fold == k)
        w, b = fit(X[train], y[train])
        score[test] = scipy.special.expit(X[test] @ w + b)    # scored by a model that never saw it
        per_fold.append(auc(y[test], score[test]))
    w, b = fit(X, y)

    included = {g for g, v in zip(group, y) if v}
    frame, seen, duplicates = [], set(), Counter()
    for i in np.lexsort((np.array([r["id"] for r in used]), -score)):
        r = used[i]
        if r["screener"] != "exclude" or r["human"]:
            continue
        if r["stage"] in BEYOND_ABSTRACT:
            duplicates["already assessed beyond the abstract"] += 1
        elif group[i] in included:
            duplicates["same title as an included record"] += 1
        elif group[i] in seen:
            duplicates["same title as another excluded record"] += 1
        else:
            seen.add(group[i])
            frame.append((r, float(score[i])))
    top = min(top, len(frame))
    ranked = [(r, s, rank) for rank, (r, s) in enumerate(frame, 1)]
    # every record the screener excluded on one of these criteria alone
    alone = {c: [x for x in ranked[top:] if x[0]["failed"] == c] for c in also}
    rest = [x for x in ranked[top:] if x[0]["failed"] not in also]
    rng = np.random.default_rng(seed)
    sample = min(sample, len(rest))
    strata = {"top": {"size": top, "sampled": top}}
    chosen = [(r, s, "top", rank) for r, s, rank in ranked[:top]]
    for c, members in alone.items():
        strata[f"only_{c}"] = {"size": len(members), "sampled": len(members)}
        chosen += [(r, s, f"only_{c}", rank) for r, s, rank in members]
    start = 0
    for n_band, (name, share) in enumerate(BANDS):
        end = len(rest) if n_band == len(BANDS) - 1 else start + int(round(share * len(rest)))
        want = (sample - sum(strata[b]["sampled"] for b, _s in BANDS[:n_band])
                if n_band == len(BANDS) - 1 else int(round(share * sample)))
        want = min(want, end - start)
        strata[name] = {"size": end - start, "sampled": want}
        for j in sorted(rng.choice(end - start, size=want, replace=False) if want else []):
            r, s, rank = rest[start + int(j)]
            chosen.append((r, s, name, rank))
        start = end

    os.makedirs(out, exist_ok=True)
    order = rng.permutation(len(chosen))          # the person meets them in random order
    with open(os.path.join(out, CHECK), "w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=CHECK_COLS)
        writer.writeheader()
        for number, i in enumerate(order, 1):
            r = chosen[i][0]
            writer.writerow({"check_id": number, "record_id": r["id"], "human_verdict": "",
                             "human_note": "", **{k: r[k] for k in
                                                  ("title", "authors", "year", "doi", "abstract")}})
    with open(os.path.join(out, KEY), "w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=KEY_COLS)
        writer.writeheader()
        for r, s, name, rank in chosen:
            writer.writerow({"record_id": r["id"], "stratum": name, "rank": rank,
                             "include_score": round(s, 6), "screener_failed": r["failed"]})

    ordered = np.sort(score)[::-1]
    human = [r for r in rows if r["human"] and r["screener"]]
    model = {
        "seed": seed,
        "screener": screener,
        "versions": {"python": platform.python_version(), "numpy": np.__version__,
                     "scipy": scipy.__version__},
        "classifier": {"features": "TF-IDF (sublinear, L2) of title + abstract, 1-2 grams",
                       "min_df": MIN_DF, "max_df": MAX_DF, "terms": len(terms),
                       "model": "L2 logistic regression, class-balanced", "C": C},
        "inputs": {os.path.relpath(p, root).replace(os.sep, "/"): _sha(p) for p in
                   [records_path, os.path.join(root, "Screening", screener + ".json")]},
        "records": {"all": len(rows), "labelled": len(used), "include_or_unsure": int(y.sum()),
                    "exclude": int(len(used) - y.sum()), "without_verdict": len(rows) - len(used),
                    "without_abstract": sum(not r["abstract"].strip() for r in used)},
        "labels_from_people": {
            "records": len(human),
            "people_pass_screener_excluded": sum(r["human"] in PASSED and r["screener"] == "exclude"
                                                 for r in human),
            "screener_excluded": sum(r["screener"] == "exclude" for r in human)},
        "known_misses": {
            "excluded_by_screener_but_included": sum(
                r["screener"] == "exclude" and r["stage"] == "Include" for r in rows),
            "their_failed_criteria": dict(Counter(
                r["failed"] for r in rows if r["screener"] == "exclude" and r["stage"] == "Include")),
            "stages_read": bool(stages)},
        "excluded_on_one_criterion": dict(sorted(Counter(
            r["failed"] for r, _s in frame if r["failed"] and ";" not in r["failed"]).items())),
        "cross_validation": {"folds": FOLDS, "auc": round(auc(y, score), 4),
                             "auc_per_fold": [round(a, 4) for a in per_fold],
                             "average_precision": round(average_precision(y, score), 4),
                             "includes_in_top_10_percent": round(float(
                                 (score[y == 1] >= ordered[len(ordered) // 10]).mean()), 4)},
        "frame": {"exclusions_to_check": len(frame), "left_out": dict(duplicates)},
        "strata": strata,
        "screened_in": len(included),
        "terms_for_include": [terms[i] for i in np.argsort(-w)[:40]],
        "terms_for_exclude": [terms[i] for i in np.argsort(w)[:40]],
    }
    with open(os.path.join(out, MODEL), "w", encoding="utf-8") as fh:
        json.dump(model, fh, indent=1, ensure_ascii=False)
    listed = []
    for number, i in enumerate(order, 1):
        r, s, name, rank = chosen[i]
        listed.append({"check_id": number, "record_id": r["id"], "stratum": name, "rank": rank,
                       "include_score": round(s, 6), "screener_failed": r["failed"],
                       **{k: r[k] for k in ("title", "authors", "year", "doi", "abstract")}})
    with open(os.path.join(out, LIST), "w", encoding="utf-8") as fh:
        json.dump({"seed": seed, "screener": screener, "strata": strata,
                   "screened_in": len(included), "records": listed}, fh, ensure_ascii=False)
    return model


def _sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


# --------------------------------------------------------------- evaluate
def upper_bound(k, n, level=0.95):
    """One-sided Clopper-Pearson upper bound of a proportion with ``k`` of ``n``."""
    if n <= 0:
        return 1.0
    return 1.0 if k >= n else float(stats.beta.ppf(level, k + 1, n - k))


def _read_csv(path):
    with open(path, encoding="utf-8-sig", newline="") as fh:
        sample = fh.read(4096)
        fh.seek(0)
        header = sample.splitlines()[0] if sample else ""
        # a spreadsheet may have saved the list with semicolons
        delimiter = ";" if header.count(";") > header.count(",") else ","
        return list(csv.DictReader(fh, delimiter=delimiter))


def filled(out, root=None):
    """Whether anybody has checked a record (in the CSV, or in the app)."""
    path = os.path.join(out, CHECK)
    csv.field_size_limit(10 ** 7)
    if root and any(read_recall(p) for p in recall_files(root).values()):
        return True
    return os.path.isfile(path) and any((r.get("human_verdict") or "").strip() for r in _read_csv(path))


def estimate(said, key, model):
    """The miss rates from one rater's verdicts: ``said`` is ``{record id: verdict}``,
    ``key`` the rows of the key file (stratum per record), ``model`` the model json.

    The one implementation: the command line and the app's Recall check both call it.
    """
    strata = {}
    for name, info in model["strata"].items():
        mine = [said.get(r["record_id"], "") for r in key if r["stratum"] == name]
        checked = [v for v in mine if v]
        k = sum(v in PASSED for v in checked)
        complete = name not in dict(BANDS) and len(checked) == info["size"]
        strata[name] = {
            "size": info["size"], "listed": len(mine), "checked": len(checked), "misses": k,
            "of_which_include": sum(v == "include" for v in checked),
            "miss_rate": k / len(checked) if checked else None,
            "upper_95": (k / info["size"] if complete else upper_bound(k, len(checked)))
            if checked else None}
    bands = [strata[n] for n, _s in BANDS]
    rest_size = sum(b["size"] for b in bands)
    rest_checked = sum(b["checked"] for b in bands)
    rest_misses = sum(b["misses"] for b in bands)
    census = [s for n, s in strata.items() if n not in dict(BANDS) and s["size"]]
    result = {"strata": strata, "checked": sum(s["checked"] for s in strata.values()),
              "listed": len(key), "misses_found": sum(s["misses"] for s in strata.values())}
    if rest_checked and all(s["checked"] for s in census):
        # weighted by band size; a band nobody has checked yet takes the pooled rate
        pooled = rest_misses / rest_checked
        rate = sum(b["size"] * (b["miss_rate"] if b["checked"] else pooled) for b in bands) / rest_size
        bound = upper_bound(rest_misses, rest_checked)
        total = sum(s["size"] for s in census) + rest_size
        missed = sum(s["size"] * s["miss_rate"] for s in census) + rest_size * rate
        most = sum(s["size"] * s["upper_95"] for s in census) + rest_size * max(bound, rate)
        result["sampled_part"] = {"size": rest_size, "checked": rest_checked, "misses": rest_misses,
                               "miss_rate": rate, "upper_95": bound}
        result["all_exclusions"] = {
            "size": total, "miss_rate": missed / total, "upper_95": most / total,
            "missed_records": missed, "missed_records_upper_95": most,
            "screened_in": model["screened_in"],
            "recall": model["screened_in"] / (model["screened_in"] + missed),
            "recall_lower_95": model["screened_in"] / (model["screened_in"] + most)}
    by_reason = {}
    for r in key:
        v = said.get(r["record_id"], "")
        if v:
            entry = by_reason.setdefault(r["screener_failed"] or "(none)", [0, 0])
            entry[0] += v in PASSED
            entry[1] += 1
    result["misses_by_screener_reason"] = {k: {"misses": a, "checked": b}
                                           for k, (a, b) in sorted(by_reason.items())}
    return result


def recall_files(root):
    """``{tag: path}`` of the Recall check decision files of a project."""
    folder = os.path.join(root, "Screening")
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return {}
    return {n[len(RECALL_PREFIX):-5]: os.path.join(folder, n) for n in names
            if n.startswith(RECALL_PREFIX) and n.endswith(".json")}


def read_recall(path):
    """``{record id: verdict}`` of one ``Screening/recall - <Tag>.json``."""
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {}
    return {uid: verdict(d.get("verdict")) for uid, d in (data or {}).items()
            if isinstance(d, dict) and verdict(d.get("verdict")) in ("include", "unsure", "exclude")}


def csv_verdicts(out):
    csv.field_size_limit(10 ** 7)
    path = os.path.join(out, CHECK)
    if not os.path.isfile(path):
        return {}
    said = {r["record_id"]: verdict(r.get("human_verdict")) for r in _read_csv(path)}
    unreadable = sorted(k for k, v in said.items() if v == "?")
    if unreadable:
        raise SystemExit("human_verdict must be include, unsure or exclude; unreadable for: "
                         + ", ".join(unreadable[:10]))
    return {k: v for k, v in said.items() if v}


def evaluate(out, said=None, write=True):
    """Estimate from ``said`` (one rater), else from the CSV's ``human_verdict`` column."""
    csv.field_size_limit(10 ** 7)
    if said is None:
        said = csv_verdicts(out)
    key = _read_csv(os.path.join(out, KEY))
    with open(os.path.join(out, MODEL), encoding="utf-8") as fh:
        model = json.load(fh)
    result = estimate(said, key, model)
    if write:
        with open(os.path.join(out, ESTIMATE), "w", encoding="utf-8") as fh:
            json.dump(result, fh, indent=1)
    return result


def report(result):
    print(f"checked {result['checked']} of {result['listed']} listed, "
          f"{result['misses_found']} should have gone to full text")
    for name, s in result["strata"].items():
        if s["checked"]:
            print(f"  {name:7s} {s['misses']:3d}/{s['checked']:<4d} of {s['size']:6d}: "
                  f"{100 * s['miss_rate']:.2f} % (upper 95 % {100 * s['upper_95']:.2f} %)")
    a = result.get("all_exclusions")
    if not a:
        print("  no overall estimate yet: check some records of every stratum")
        return
    print(f"all exclusions: miss rate {100 * a['miss_rate']:.2f} % (upper 95 % {100 * a['upper_95']:.2f} %), "
          f"{a['missed_records']:.0f} records (at most {a['missed_records_upper_95']:.0f})")
    print(f"screening recall {100 * a['recall']:.1f} % (lower 95 % {100 * a['recall_lower_95']:.1f} %)")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=ROOT, help="project folder (read only)")
    ap.add_argument("--out", default=None, help="folder for the products (default <root>/Results)")
    ap.add_argument("--screener", default="OG", help="tag of the screener being checked")
    ap.add_argument("--seed", type=int, default=SEED)
    ap.add_argument("--top", type=int, default=TOP)
    ap.add_argument("--sample", type=int, default=SAMPLE,
                    help="random sample of the other exclusions (default %(default)s)")
    ap.add_argument("--also-check", default=ALSO, metavar="C2",
                    help="also list every record excluded on this criterion alone "
                         "(comma-separated; default %(default)s, \"\" for none)")
    ap.add_argument("--evaluate", action="store_true", help="estimate the miss rate from the filled list")
    args = ap.parse_args(argv)
    root = os.path.abspath(args.root)
    out = os.path.abspath(args.out or os.path.join(root, "Results"))
    if args.evaluate or filled(out, root):
        if not args.evaluate:
            print(f"{os.path.join(out, CHECK)} already has checked records and is kept; evaluating them.")
        raters = {"CSV": csv_verdicts(out)}
        raters.update({tag: read_recall(path) for tag, path in recall_files(root).items()})
        raters = {t: s for t, s in raters.items() if s}
        best = max(raters, key=lambda t: len(raters[t])) if raters else None
        for tag, said in raters.items():
            print(f"--- {tag}")
            result = evaluate(out, said, write=tag == best)
            report(result)
        if not raters:
            report(evaluate(out))
        return 0
    also = tuple(c.strip() for c in args.also_check.split(",") if c.strip())
    model = build(root, out, args.screener, args.seed, args.top, args.sample, also)
    print(json.dumps({k: model[k] for k in (
        "records", "labels_from_people", "known_misses", "cross_validation", "frame", "strata",
        "excluded_on_one_criterion", "screened_in", "versions")}, indent=1))
    print("terms for include:", ", ".join(model["terms_for_include"][:20]))
    print("terms for exclude:", ", ".join(model["terms_for_exclude"][:20]))
    print("wrote", os.path.join(out, CHECK))
    return 0


if __name__ == "__main__":
    sys.exit(main())
