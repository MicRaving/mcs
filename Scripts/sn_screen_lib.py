"""Shared pieces of the SN (Sonnet) abstract-screening reliability route.

The SN route is a blind second coder for ABSTRACT screening.  It produces a
``SN.json`` in exactly the shape of ``Screening/OG.json`` so that the app (and
the IRR script) read SN as one more coder::

    {uid: {"an", "coder", "criteria": {C1..C4: {verdict, certainty, rationale}},
           "decision", "id", "saved_at"}}

Everything that more than one script needs lives here: the criteria (read from
the scheme, never retyped), the record ids (the SAME uid rule the app uses), the
decision rule (``screening_lib.screen_outcome``, re-implemented so the route has
no dependency on the app's server modules), validation, and atomic JSON IO.
"""
from __future__ import annotations

import csv
import gzip
import json
import math
import os
import tempfile
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

#: The real project (READ-ONLY for the route) and the route's own data folder.
DEFAULT_PROJECT = os.environ.get(
    "SN_PROJECT", r"C:\Users\marvi\Nextcloud\Studium\Studies\Inoculation_Meta\meta")
DEFAULT_DATA = os.environ.get("SN_DATA", r"C:\Users\marvi\mcs-ux\scr_data")

CODER = "SN"
CRITERIA = ("C1", "C2", "C3", "C4")
VERDICTS = ("Yes", "No", "Unsure")
CERTAINTIES = ("High", "Medium", "Low")
RATIONALE_MAX = 400          # the app allows 2000; the brief asks for one sentence
BATCH_FIELDS = ("an", "title", "abstract", "year", "authors", "doi")
#: Fields that must NEVER appear in a batch file (the blind).
LEAK_FIELDS = frozenset({"decision", "criteria", "verdict", "certainty", "rationale",
                         "coder", "saved_at", "C1", "C2", "C3", "C4", "stratum", "og"})

#: OG decision strata, in the owner's priority order.
STRATA = ("Unsure", "(incomplete)", "Exclude", "Include")


# ------------------------------------------------------------------ small IO
def read_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def write_json(path, payload, indent=None):
    """Atomic write: temp file in the same folder, then replace."""
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp_", suffix=".json", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=indent,
                      sort_keys=indent is not None)
        for attempt in range(8):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if attempt == 7:
                    raise
                import time
                time.sleep(0.05 * (attempt + 1))
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def now_iso():
    return datetime.now().replace(microsecond=0).isoformat()


# ------------------------------------------------------------------ criteria
def criteria_path(project=None):
    """The scheme's ``criteria.json`` (the app's vocabulary), else the project's copy.

    The scheme folder sits next to the app (``Scripts/coding_web/Schemes/<id>``);
    the project carries a mirror in ``Project/criteria.json``.
    """
    candidates = []
    for base in (project, ROOT):
        if not base:
            continue
        scheme = "misinformation"
        try:
            scheme = read_json(os.path.join(base, "Project", "project.json")).get(
                "criteria") or scheme
        except Exception:
            pass
        candidates.append(os.path.join(base, "Scripts", "coding_web", "Schemes", scheme,
                                       "criteria.json"))
        candidates.append(os.path.join(base, "Project", "criteria.json"))
    for path in candidates:
        if os.path.isfile(path):
            return path
    raise FileNotFoundError("criteria.json not found; looked in: " + "; ".join(candidates))


def load_criteria(project=None):
    """The ABSTRACT criteria (list of dicts with key/label/prompt_text/pass_values ...)."""
    doc = read_json(criteria_path(project))
    out = [c for c in doc.get("abstract", []) if (c.get("key") or c.get("label"))]
    if [c["key"] for c in out] != list(CRITERIA):
        raise ValueError(f"unexpected abstract criteria {[c.get('key') for c in out]}")
    return out


# --------------------------------------------------------------- record ids
def _id_text(value):
    """An id cell as text (the app's ``_id_text``): 186260530.0 reads "186260530"."""
    value = (value or "").strip()
    if value.endswith(".0") and value[:-2].isdigit():
        value = value[:-2]
    return value


def read_records(project=None, path=None):
    """The decision-free record list as ``[{uid, an, title, abstract, year, authors, doi}]``.

    The uid is the key ``Screening/OG.json`` uses: the accession number, else
    ``row-<sheet row>``; the SECOND and later occurrence of an accession number is
    keyed by its row alias ``row-<n>`` (the app's own spelling would be ``X#2``;
    it accepts both, ``screening_lib.decision_for``).  The row number counts the
    header as row 1 (so the first data row is row 2), like the workbook the ids
    were minted from.
    """
    path = path or os.path.join(project or DEFAULT_PROJECT, "Project", "master_records.csv.gz")
    opener = gzip.open if path.endswith(".gz") else open
    seen, out = {}, []
    with opener(path, "rt", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        for rownum, row in enumerate(reader, start=2):
            if not any((v or "").strip() for v in row.values()):
                continue
            an = _id_text(row.get("an"))
            uid = an or f"row-{rownum}"
            if uid in seen:
                # a repeated accession number: OG.json keys the repeat by its row
                # alias (the app reads both "X#2" and "row-<n>"), so SN does too
                uid = f"row-{rownum}"
            else:
                seen[uid] = 1
            year = (row.get("year") or "").strip()
            try:
                year = int(float(year)) if year else ""
            except ValueError:
                pass
            out.append({"uid": uid, "an": uid, "title": (row.get("title") or "").strip(),
                        "abstract": (row.get("abstract") or "").strip(), "year": year,
                        "authors": (row.get("authors") or "").strip(),
                        "doi": (row.get("doi") or "").strip()})
    return out


# ----------------------------------------------------------- decision rule
def derive_decision(verdicts, criteria=None):
    """The app's four-valued outcome over the gating criteria (``screen_outcome``).

    * a verdict that is neither a pass value ("Yes") nor "Unsure" fails -> ``Exclude``
    * every criterion passes                                           -> ``Include``
    * every criterion answered, none failing, at least one Unsure      -> ``Unsure``
    * anything left blank                                              -> ``""``

    *verdicts* maps criterion -> verdict string.  *criteria* (the scheme's list)
    supplies the pass values and the gating flag; without it C1-C4 with pass
    value "Yes" are assumed.
    """
    gating = ([c for c in criteria if c.get("gating", True) and c.get("kind") != "classify"]
              if criteria else [{"key": k, "pass_values": ["Yes"]} for k in CRITERIA])
    blank = unsure = False
    for crit in gating:
        verdict = str(verdicts.get(crit["key"]) or "").strip()
        if not verdict:
            blank = True
            continue
        passes = {str(v).strip().lower() for v in (crit.get("pass_values") or ["Yes"])}
        if verdict.lower() in passes:
            continue
        if verdict.lower() == "unsure":
            unsure = True
            continue
        return "Exclude"
    if blank:
        return ""
    return "Unsure" if unsure else "Include"


def entry_verdicts(entry):
    """``{C1..C4: verdict}`` of a stored decision; anything but Yes/No/Unsure is blank
    (OG carries ``Unscreened`` for records it never opened)."""
    crits = (entry or {}).get("criteria") or {}
    out = {}
    for key in CRITERIA:
        item = crits.get(key)
        verdict = str(item.get("verdict") or "").strip() if isinstance(item, dict) else ""
        out[key] = verdict if verdict in VERDICTS else ""
    return out


def entry_decision(entry, criteria=None):
    """A coder's outcome the way the app reads it: the criteria decide; the stored
    ``decision`` is only the fallback for a record without any verdict
    (``screening_lib.human_screen_outcome``)."""
    if not entry:
        return ""
    verdicts = entry_verdicts(entry)
    if any(verdicts.values()):
        return derive_decision(verdicts, criteria)
    stored = str((entry or {}).get("decision") or "").strip()
    return stored if stored in ("Include", "Exclude", "Unsure") else ""


# --------------------------------------------------------------- validation
def _norm_choice(value, options):
    raw = str(value or "").strip()
    for option in options:
        if option.lower() == raw.lower():
            return option
    return None


def normalise_item(item, criteria=None):
    """One coded record from a batch result -> ``(entry_criteria, problems)``.

    Accepted per-criterion forms: ``"C1": ["Yes", "High", "why"]`` (the brief's
    compact form) or ``"C1": {"verdict", "certainty", "rationale"}``.  Returns the
    criteria dict in OG's shape.
    """
    problems = []
    crits = {}
    for key in CRITERIA:
        raw = item.get(key)
        if raw is None and isinstance(item.get("criteria"), dict):
            raw = item["criteria"].get(key)
        if isinstance(raw, (list, tuple)) and len(raw) == 3:      # the brief's compact form
            raw = {"verdict": raw[0], "certainty": raw[1], "rationale": raw[2]}
        if not isinstance(raw, dict):
            problems.append(f"{key}: missing or not [verdict, certainty, rationale]")
            continue
        verdict = _norm_choice(raw.get("verdict"), VERDICTS)
        certainty = _norm_choice(raw.get("certainty"), CERTAINTIES)
        rationale = str(raw.get("rationale") or "").strip()
        if verdict is None:
            problems.append(f"{key}: verdict {raw.get('verdict')!r} is not Yes/No/Unsure")
        if certainty is None:
            problems.append(f"{key}: certainty {raw.get('certainty')!r} is not High/Medium/Low")
        if not rationale:
            problems.append(f"{key}: empty rationale")
        if len(rationale) > RATIONALE_MAX:
            problems.append(f"{key}: rationale longer than {RATIONALE_MAX} characters")
        crits[key] = {"verdict": verdict or "", "certainty": certainty or "",
                      "rationale": rationale}
    return crits, problems


def build_entry(uid, crits, saved_at, criteria=None):
    """A stored decision in OG's shape (the key order of OG.json)."""
    decision = derive_decision({k: v["verdict"] for k, v in crits.items()}, criteria)
    return {"an": uid, "coder": CODER, "criteria": crits, "decision": decision,
            "id": uid, "saved_at": saved_at}


def validate_result(batch_ans, items, criteria=None):
    """Check a batch's coded items against the batch's record list.

    Returns ``(entries, problems)``: ``entries`` is ``{uid: criteria dict}`` of the
    items that are fine, ``problems`` a list of strings.  A batch is complete only
    when ``problems`` is empty and every record of the batch is covered.
    """
    problems, entries = [], {}
    if isinstance(items, dict):                       # {an: item} is accepted too
        items = [dict(v, an=v.get("an", k)) if isinstance(v, dict) else v
                 for k, v in items.items()]
    if not isinstance(items, list):
        return {}, ["the result is not a JSON list of objects"]
    wanted = set(batch_ans)
    for n, item in enumerate(items):
        if not isinstance(item, dict):
            problems.append(f"item {n}: not an object")
            continue
        uid = str(item.get("an") or "").strip()
        if uid not in wanted:
            problems.append(f"item {n}: an {uid!r} is not in this batch")
            continue
        if uid in entries:
            problems.append(f"{uid}: coded twice")
            continue
        crits, bad = normalise_item(item, criteria)
        if bad:
            problems.extend(f"{uid}: {b}" for b in bad)
            continue
        entries[uid] = crits
    missing = [a for a in batch_ans if a not in entries]
    if missing:
        problems.append(f"{len(missing)} record(s) of the batch not coded (first: {missing[:5]})")
    return entries, problems


def validate_sn_file(sn, valid_uids=None):
    """Structural check of a merged ``SN.json`` (OG's shape).  Returns problems."""
    problems = []
    if not isinstance(sn, dict):
        return ["SN.json is not an object"]
    for uid, entry in sn.items():
        if valid_uids is not None and uid not in valid_uids:
            problems.append(f"{uid}: not a record id")
        if not isinstance(entry, dict):
            problems.append(f"{uid}: not an object")
            continue
        if set(entry) != {"an", "coder", "criteria", "decision", "id", "saved_at"}:
            problems.append(f"{uid}: keys {sorted(entry)}")
        if entry.get("an") != uid or entry.get("id") != uid or entry.get("coder") != CODER:
            problems.append(f"{uid}: an/id/coder mismatch")
        crits = entry.get("criteria") or {}
        if set(crits) != set(CRITERIA):
            problems.append(f"{uid}: criteria {sorted(crits)}")
            continue
        for key, item in crits.items():
            if (set(item) != {"certainty", "rationale", "verdict"}
                    or item["verdict"] not in VERDICTS
                    or item["certainty"] not in CERTAINTIES):
                problems.append(f"{uid}: bad {key} entry")
        if entry.get("decision") != derive_decision(
                {k: (crits.get(k) or {}).get("verdict") for k in CRITERIA}):
            problems.append(f"{uid}: decision does not follow from the criteria")
    return problems


# ------------------------------------------------------- statistics (no numpy)
def cohen_kappa(matrix, labels=None):
    """Cohen's kappa of a square confusion matrix (``matrix[i][j]`` = rater A said i,
    rater B said j; counts or weights).  ``None`` when undefined (no data, or chance
    agreement is 1)."""
    size = len(matrix)
    total = sum(sum(row) for row in matrix)
    if total <= 0:
        return None
    po = sum(matrix[i][i] for i in range(size)) / total
    row = [sum(matrix[i]) / total for i in range(size)]
    col = [sum(matrix[i][j] for i in range(size)) / total for j in range(size)]
    pe = sum(row[i] * col[i] for i in range(size))
    if pe >= 1 - 1e-12:
        return None
    return (po - pe) / (1 - pe)


def pabak(matrix):
    """Prevalence- and bias-adjusted kappa: ``(k * po - 1) / (k - 1)`` for k categories."""
    total = sum(sum(row) for row in matrix)
    size = len(matrix)
    if total <= 0 or size < 2:
        return None
    po = sum(matrix[i][i] for i in range(size)) / total
    return (size * po - 1) / (size - 1)


def gwet_ac1(matrix):
    """Gwet's AC1 for two raters: ``(po - pe) / (1 - pe)`` with chance agreement
    ``pe = sum_q pi_q (1 - pi_q) / (k - 1)`` and ``pi_q`` the mean of the two raters'
    marginal shares of category q.  Unlike kappa it does not collapse when one
    category is very prevalent (the prevalence paradox)."""
    total = sum(sum(row) for row in matrix)
    size = len(matrix)
    if total <= 0 or size < 2:
        return None
    po = sum(matrix[i][i] for i in range(size)) / total
    pe = 0.0
    for q in range(size):
        pi = (sum(matrix[q]) + sum(matrix[i][q] for i in range(size))) / (2 * total)
        pe += pi * (1 - pi)
    pe /= size - 1
    if pe >= 1 - 1e-12:
        return None
    return (po - pe) / (1 - pe)


def percent_agreement(matrix):
    total = sum(sum(row) for row in matrix)
    return None if total <= 0 else sum(matrix[i][i] for i in range(len(matrix))) / total


def wilson(k, n, z=1.959963984540054):
    """Wilson score interval ``(p, low, high)`` for k successes in n trials."""
    if n <= 0:
        return None, None, None
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return p, max(0.0, centre - half), min(1.0, centre + half)
