"""APA / PRISMA routes: the PRISMA figure and the APA Methods and Results document."""

from datetime import datetime
from flask import Blueprint, abort, jsonify, request, send_file
import apa_export as _APA
import collections
import glob
import json
import math
import os
import re
import statistics
import study_exclusions as SE
from agreement_lib import _agreement_index, reliability_rows
from analysis_lib import SUSCEPTIBILITY, _APA_LAYER, _APA_SPEC, _apply_study_filter, _apa_metric, _bayes_rows, _CONTRAST_NAMES, _figure_index, _figure_path, _figures_dir, _human_mod_label, _level_cap, _loo_summary, _mod_label, _moderator_catalog, _moderator_figures, _moderator_level_effects, _mods_for_row, _pooled_for, _pool_rows, _sel_rows, _spec_rows_for, _study_moderators
from contract import DEFAULT_PREPOST_R
from stat_core import SDT_DEFAULT_ITEMS as _SDT_ITEMS
from statslib import _bayes_three_level, _bayes_three_level_meta, _dl_pool, _mat_inv, _resolve_bayes_priors, _study_level, _t_ppf, _t_sf, _two_level_components, _wls_cluster, typical_variance, _chi2_sf, dl_random as _dl_full, three_level_moderator
from studio_lib import _norm, _values, load_extraction
from studio_state import S, paper_keys

# ONE PRISMA counter (interface §4 / audit H6): the app must not re-count.
import sys as _sys
if S.ROOT and os.path.join(S.ROOT, "Scripts") not in _sys.path:
    _sys.path.insert(0, os.path.join(S.ROOT, "Scripts"))
try:
    import prisma as _PRISMA
except Exception:  # pragma: no cover - source layout fallback
    for _d in (os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
               os.path.join(S.ROOT, "Scripts")):
        if _d and _d not in _sys.path:
            _sys.path.insert(0, _d)
    import prisma as _PRISMA  # noqa: E402

bp = Blueprint("apa", __name__)


# Review-criterion labels come from the canonical counter, NOT a local copy:
# the old hand-written set ("Unrelated topic", "No control group", …) drifted from
# the master-dataset vocabulary and shipped outdated exclusion types in the figure.
try:
    import prisma_report as _PR_REPORT
    _APA_CRIT = dict(getattr(_PR_REPORT, "CRITERION_REASON", {}))
    _APA_DUP = getattr(_PR_REPORT, "DUP_CRITERION",
                       "Duplicate/non-independent report of an included study")
except Exception:  # pragma: no cover - prisma_report is always present in-repo
    _APA_CRIT = {
        "C1": "No misinformation intervention (C1)",
        "C2": "No control/comparison group (C2)",
        "C3": "Not English (C3)",
        "C4": "Not a primary experimental study (C4)",
    }
    _APA_DUP = "Duplicate/non-independent report of an included study"
if not _APA_CRIT:
    _APA_CRIT = {"C1": "No misinformation intervention (C1)",
                 "C2": "No control/comparison group (C2)",
                 "C3": "Not English (C3)",
                 "C4": "Not a primary experimental study (C4)"}

def _ap_num(v, d=2):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return "–"
    if not math.isfinite(f):
        return "–"
    text = f"{f:.{d}f}"
    if text.startswith("-"):
        text = text[1:] if float(text) == 0 else "\u2212" + text[1:]
    return text

def _ap_p(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return "–"
    if not math.isfinite(f):
        return "–"
    if f < 0.001:
        return "< .001"
    return f"{f:.3f}".lstrip("0")

def _ap_ci(lo, hi, d=2):
    return f"[{_ap_num(lo, d)}, {_ap_num(hi, d)}]"

_APA_PRISMA_CACHE = {"mtime": None, "data": None}

# Bumped whenever the PRISMA counting/presentation itself changes, so a
# long-running process never keeps serving a cached dict computed by older
# code (the master's mtime alone cannot see a code change).  Reloading the
# code still needs an app restart; this only guarantees the fresh code
# re-counts instead of returning the stale shape.
_PRISMA_COUNTS_VERSION = 5

# The counts are a pure function of the master workbook, the full-text agreed
# file and the coded corpus, and they cost ~100 s + a 340 MB pandas peak on the
# real corpus (plan §6.3.2).  The in-memory cache only covers the life of one
# process, so every browser-worker restart paid for the pass again.  The result
# is therefore also kept in temp/prisma_counts.json, keyed by the exact input
# stamps; a changed master/agreement file/Extraction record changes the key.
_PRISMA_DISK_VERSION = 1
_PRISMA_DISK_NAME = "prisma_counts.json"


def _short_ft_reason(reason):
    """Shorten the long master-workbook full-text criterion labels for the diagram."""
    r = str(reason or "").strip()
    r = r.replace(" (or their advertising)", "")
    r = r.replace(" rather than misinformation susceptibility", "")
    r = r.replace("Intervention/outcome concerns a non-information behaviour or a "
                  "non-misinformation experiment",
                  "Non-information behaviour / non-misinformation experiment")
    r = r.replace("Outcome is eyewitness/memory performance, not misinformation susceptibility",
                  "Outcome is eyewitness/memory performance")
    r = r.replace("Stored full text is a different document (source mismatch); no valid "
                  "primary study data", "Stored full text is a different document")
    return r or "(unspecified)"

# Full-text exclusion categories are the master dataset's REAL review reasons
# (shortened for the diagram), collected dynamically per run — not a collapsed,
# hard-coded bucket list ("Unrelated topic", "No control group", …) that dropped
# the specific reasons (substance-use/body-image/sexual-health/advertising topics,
# eyewitness outcomes, no eligible contrast, …).
def _prisma_ft_group(reason):
    """Map a master-workbook full-text criterion to its diagram label."""
    return _short_ft_reason(reason)


def _file_stamp(path):
    """``[size, mtime_ns]`` of one input file, ``None`` when it is absent."""
    try:
        st = os.stat(path)
    except (OSError, TypeError):
        return None
    return [st.st_size, st.st_mtime_ns]


def _prisma_inputs():
    """The files the PRISMA count is derived from: those of the OPEN project."""
    return {
        "root": S.ROOT,
        "masters": [os.path.join(S.ROOT, "master_dataset.xlsx")],
        "agreed": [os.path.join(S.SCREENING or os.path.join(S.ROOT, "Screening"),
                                "fulltext_agreed.json")],
        "extraction": [S.EXTRACTION],
    }


def _prisma_cache_key():
    """The identity of one PRISMA count: every input's stamp + the code version."""
    inputs = _prisma_inputs()
    masters = sorted({p for p in inputs["masters"] if p})
    agreed = sorted({p for p in inputs["agreed"] if p})
    folders = sorted({p for p in inputs["extraction"] if p})
    extraction = []
    for folder in folders:
        listing = []
        try:
            with os.scandir(folder) as it:
                for entry in it:
                    if not entry.name.lower().endswith(".json"):
                        continue
                    try:
                        st = entry.stat()
                    except OSError:
                        continue
                    listing.append([entry.name, st.st_size, st.st_mtime_ns])
        except OSError:
            pass
        extraction.append([folder, sorted(listing)])
    return [inputs["root"], _PRISMA_COUNTS_VERSION, _PRISMA_DISK_VERSION,
            [[p, _file_stamp(p)] for p in masters],
            [[p, _file_stamp(p)] for p in agreed],
            extraction]


def _prisma_disk_path():
    """The cache file, or ``None`` before the app has a temp folder."""
    if not S.TEMP:
        return None
    return os.path.join(S.TEMP, _PRISMA_DISK_NAME)


def _load_prisma_counts(key):
    """The stored count for *key*, or ``None`` (a missing/broken cache is a miss)."""
    path = _prisma_disk_path()
    if not path:
        return None
    try:
        with open(path, encoding="utf-8") as fh:
            blob = json.load(fh)
    except (OSError, ValueError, TypeError):
        return None
    if (isinstance(blob, dict) and blob.get("key") == key
            and isinstance(blob.get("data"), dict)):
        return blob["data"]
    return None


def _save_prisma_counts(key, data):
    path = _prisma_disk_path()
    if not path:
        return
    tmp = path + ".tmp"
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"key": key, "data": data}, fh, ensure_ascii=False)
        os.replace(tmp, path)
    except (OSError, TypeError, ValueError) as exc:  # noqa: BLE001
        try:
            from studio_state import log as _log

            _log(f"prisma counts not cached: {exc!r}")
        except Exception:  # noqa: BLE001
            pass
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass


def _crit_label(reason):
    """Map a canonical abstract-exclusion reason to the review criterion label."""
    s = str(reason or "").lower()
    for tok, crit in (("c1", "C1"), ("c2", "C2"), ("c3", "C3"), ("c4", "C4")):
        if tok in s:
            return _APA_CRIT[crit]
    if "no misinformation" in s or "unrelated" in s:
        return _APA_CRIT["C1"]
    if "control" in s or "comparison" in s:
        return _APA_CRIT["C2"]
    if "english" in s:
        return _APA_CRIT["C3"]
    if "primary" in s or "experimental" in s:
        return _APA_CRIT["C4"]
    return _short_ft_reason(reason)

def _prisma_counts():
    """PRISMA 2020 flow counts — canonical counter + presentation split.

    The **totals** come from ``Scripts/prisma.py`` (a facade over
    ``prisma_report.py``), so the app no longer maintains a second, divergent
    count (audit H6 / interface §4).  ``prisma.py`` exposes no database/other
    identification-track split, so the SAME canonical report set is re-bucketed
    here purely for the two-column diagram; the two tracks are reconciled to
    the canonical totals before returning.

    Track classification (a *record* is a master row; a *report* is a
    deduplicated master component): a row is a DATABASE record when it carries
    the ``ebsco_export`` tag or, untagged, still names its database export
    (``shortDBName`` / ``longDBName`` / ``src_file``) — later exports arrive
    without the tag and must not be misfiled as "other sources".  OTHER-source
    rows are itemised as: reference lists of prior meta-analyses (including
    the untagged records carried over from an earlier corpus version, which
    entered that way and are merged into that line), references of the
    included works (hand-added Zotero records) and unpublished work (records
    added during coding).

    The diagram's populations, all labelled there:
      * "Records identified"  — every master row (``identified_records``);
      * "Records screened"     — deduplicated reports (``reports``);
      * "Studies included in review" — reports whose screening verdict is
        Include (``included_studies``); coded papers beyond the included set
        are NOT a diagram population — the excluded ones appear only as the
        flow's excluded branch ("coded but excluded at full text"), and
        nothing else is reported on the diagram (the former "Also reported"
        note panel was removed 2026-11-19: not in any PRISMA specification).
    The pooled analysis draws on yet another subset (studies with at least one
    poolable eligible contrast — the Analysis tab's "Contrasts (k)" card);
    the APA text says so explicitly rather than letting the numbers contradict.

    Returns the structure consumed by ``apa_export.prisma_png`` and the APA
    Methods text (``total``, ``duplicates``, ``abstract_excluded``,
    ``fulltext_assessed``, ``fulltext_excluded``, ``included``, ``coded``,
    ``coded_excluded`` (coded papers carrying a full-text exclusion, with
    ``coded_excluded_reasons`` / ``coded_excluded_detail`` for the box's
    excluded branch and the report's reconciliation note),
    ``tracks``, ...).
    """
    path = os.path.join(S.ROOT, "master_dataset.xlsx")
    if not os.path.isfile(path):
        return None
    cache_key = _prisma_cache_key()
    if (_APA_PRISMA_CACHE["data"] is not None
            and _APA_PRISMA_CACHE["mtime"] == cache_key):
        return _APA_PRISMA_CACHE["data"]
    stored = _load_prisma_counts(cache_key)
    if stored is not None:
        _APA_PRISMA_CACHE.update(mtime=cache_key, data=stored)
        return stored
    # ONE read of the workbook for both the canonical flow and the track split:
    # the pandas parse costs ~36 s of the ~85 s cold count, and the route used
    # to read it twice.  Reading S.ROOT's master (not the counter module's
    # import-time path) is also what a browser worker needs: it only holds its
    # own mirror.
    master_df = None
    try:
        import prisma_report as _PR_MASTER
    except Exception:  # noqa: BLE001
        _PR_MASTER = None
    if _PR_MASTER is not None:
        try:
            master_df = _PR_MASTER.load_master(path)
        except Exception:  # noqa: BLE001 - fall back to the counter's own path
            master_df = None
    try:
        flow = _PRISMA.flow(master_df, project=S.ROOT)
    except Exception as exc:  # noqa: BLE001 - reported, never counted as zero
        from studio_state import log as _log
        _log(f"prisma counts failed: {exc!r}")
        return None
    if not flow:
        return None

    # ---- canonical totals (ONE counter) -------------------------------------
    total = int(flow.get("identified_records") or 0)
    duplicates = int(flow.get("duplicates_removed") or 0)
    reports = int(flow.get("reports") or 0)
    abstract_excluded = int(flow.get("abstract_excluded") or 0)
    fulltext_excluded = int(flow.get("fulltext_excluded") or 0)
    reports_included = int(flow.get("included_studies") or 0)
    fulltext_assessed = int(flow.get("fulltext_assessed") or 0)
    sought = int(flow.get("sought_for_retrieval") or 0)
    not_retrieved = int(flow.get("not_retrieved") or 0)
    extraction = flow.get("extraction") or {}
    coded = int(extraction.get("distinct_coded_papers") or 0)
    dup_reports = int(flow.get("duplicate_included_records") or 0)
    # Coded papers carrying a full-text exclusion - the PRISMA box's excluded
    # branch.  ONE source (prisma_report.coded_fulltext_excluded, the union of
    # the coding's own criterion field and the agreed screening file), with
    # the per-source counts and the master-verdict reconciliation figures.
    coded_excl = int(flow.get("coded_fulltext_excluded") or 0)
    coded_excl_reasons = dict(flow.get("coded_fulltext_excluded_by_criterion") or {})
    coded_excl_detail = dict(flow.get("coded_fulltext_excluded_detail") or {})

    abstract_reasons = {_APA_CRIT[c]: 0 for c in ("C1", "C2", "C3", "C4")}
    for reason, n in (flow.get("abstract_excluded_by_reason") or {}).items():
        lab = _crit_label(reason)
        abstract_reasons[lab] = abstract_reasons.get(lab, 0) + int(n)
    fulltext_reasons = collections.Counter()
    for reason, n in (flow.get("fulltext_excluded_by_reason") or {}).items():
        fulltext_reasons[_short_ft_reason(reason)] += int(n)
    # The diagram's full-text exclusion categories are these canonical reasons
    # (ordered by frequency) — never a collapsed/outdated bucket list.
    ft_labels = [lab for lab, _n in fulltext_reasons.most_common()]

    # ---- presentational track split over the SAME canonical rows/reports ----
    # A *record* is one master row; a *report* is one deduplicated component.
    # The identification boxes are counted in RECORDS (PRISMA 2020: "records
    # identified", then "duplicate records removed"); the screening and
    # assessment boxes are counted in REPORTS.
    db = {"records": 0, "by_database": collections.Counter(),
          "identified": 0, "abstract_excluded": 0,
          "abstract_reasons": collections.Counter(),
          "include": 0, "exclude": 0, "ft_groups": collections.Counter()}
    other = {"records": 0, "identified": 0, "abstract_excluded": 0,
             "abstract_reasons": collections.Counter(), "sources": collections.Counter(),
             "include": 0, "exclude": 0, "ft_groups": collections.Counter()}
    try:
        import prisma_report as _PR
        df = master_df if master_df is not None else _PR.load_master(path)
        roots = _PR.report_ids(df)
        stages = _PR.report_stages(df, roots)
        members = collections.defaultdict(list)
        for i, r in enumerate(roots):
            members[r].append(i)

        def _is_db_record(i):
            hit = str(df.at[i, "Hit_Source"]).strip() if "Hit_Source" in df.columns else ""
            if hit == "ebsco_export":
                return True
            if hit:
                return False
            # Untagged rows that still name their database export are database
            # records (later EBSCO exports arrived without the Hit_Source tag).
            for col in ("shortDBName", "longDBName", "src_file"):
                if col in df.columns and str(df.at[i, col]).strip():
                    return True
            return False

        # The other-methods box's source lines (owner decision 2026-11-19):
        #   * records carried over from an earlier corpus version carry no
        #     Hit_Source tag - they entered through reference lists, so they
        #     are MERGED into that line and the label says so;
        #   * hand-added Zotero records are references of the included works;
        #   * records added during coding are unpublished work.
        _REF_LISTS = ("Reference lists of prior meta-analyses and records "
                      "carried over from an earlier corpus")

        def _other_label(i):
            hit = str(df.at[i, "Hit_Source"]).strip() if "Hit_Source" in df.columns else ""
            if hit == "zotero_screening":
                return "References of included works"
            if hit == "coded_extraction":
                return "Unpublished work"
            # a tagged reference-list row and an untagged carried-over row: one line
            return _REF_LISTS

        for i in range(len(df)):
            if _is_db_record(i):
                db["records"] += 1
                # OpenAlex was searched beside the EBSCOhost databases (owner
                # decision Q-OWN-1230-I); its rows name it in shortDBName.
                short = (str(df.at[i, "shortDBName"]).strip().lower()
                         if "shortDBName" in df.columns else "")
                db["by_database"]["OpenAlex" if short == "openalex" else "EBSCOhost"] += 1
            else:
                other["records"] += 1
                other["sources"][_other_label(i)] += 1
        for root, stage in stages.items():
            idxs = members[root]
            is_db = any(_is_db_record(i) for i in idxs)
            T = db if is_db else other
            T["identified"] += 1
            if stage == "Include":
                T["include"] += 1
            elif stage == "Exclude":
                T["exclude"] += 1
                T["ft_groups"][_prisma_ft_group(_PR._reason_for_fulltext(df, idxs))] += 1
            elif stage == "Abstract excluded":
                T["abstract_excluded"] += 1
                T["abstract_reasons"][_crit_label(_PR._reason_for_abstract(df, idxs))] += 1
            else:
                T["ft_groups"]["Fulltext irretrievable"] += 1
    except Exception:
        # If the split cannot be computed, put every record/report on the
        # database track (the totals below then match by construction).
        db["records"], other["records"] = total, 0
        db["by_database"] = collections.Counter()
        other["sources"] = collections.Counter()
        db["identified"], db["abstract_excluded"], db["include"], db["exclude"] = (
            reports, abstract_excluded, reports_included, fulltext_excluded)

    # Reconcile the presentational split with the canonical totals: any
    # residual is assigned to the database track, so the diagram's boxes never
    # contradict prisma.py.
    for key, want in (("records", total), ("identified", reports),
                      ("abstract_excluded", abstract_excluded),
                      ("include", reports_included), ("exclude", fulltext_excluded)):
        got = db[key] + other[key]
        if got != want:
            db[key] += want - got

    # include every label actually seen in either track (canonical order, then extras)
    for _T in (db, other):
        for _lab in _T["ft_groups"]:
            if _lab not in ft_labels:
                ft_labels.append(_lab)
    db_excl = sum(db["ft_groups"].get(g, 0) for g in ft_labels)
    other_excl = sum(other["ft_groups"].get(g, 0) for g in ft_labels)

    def _group_line(T):
        return {g: T["ft_groups"].get(g, 0) for g in ft_labels}

    db_groups = _group_line(db)
    other_groups = _group_line(other)
    tracks = {
        "database": {
            "records": db["records"],
            "by_database": dict(db["by_database"].most_common()),
            "identified": db["identified"], "screened": db["identified"],
            "abstract_excluded": db["abstract_excluded"],
            "abstract_reasons": {_APA_CRIT[c]: db["abstract_reasons"].get(_APA_CRIT[c], 0)
                                 for c in ("C1", "C2", "C3", "C4")
                                 if db["abstract_reasons"].get(_APA_CRIT[c])},
            "sought": max(0, db["identified"] - db["abstract_excluded"]),
            "assessed": db["include"] + db["exclude"],
            "excluded_groups": db_groups, "excluded_total": db_excl,
            "included_reports": db["include"],
        },
        "other": {
            "records": other["records"],
            "identified": other["identified"],
            "sources": dict(other["sources"].most_common())
                       if other["records"] else {},
            "abstract_excluded": other["abstract_excluded"],
            "abstract_reasons": {_APA_CRIT[c]: other["abstract_reasons"].get(_APA_CRIT[c], 0)
                                 for c in ("C1", "C2", "C3", "C4")
                                 if other["abstract_reasons"].get(_APA_CRIT[c])},
            "sought": max(0, other["identified"] - other["abstract_excluded"]),
            "assessed": other["include"] + other["exclude"],
            "excluded_groups": other_groups, "excluded_total": other_excl,
            "included_reports": other["include"],
        },
    }
    data = {
        "total": total, "duplicates": duplicates, "screened": reports,
        "sources": {k: v for k, v in (("Database searches", db["records"]),
                                      ("Other sources", other["records"])) if v},
        "abstract_excluded": abstract_excluded,
        "abstract_reasons": {k: v for k, v in abstract_reasons.items() if v},
        "sought": sought, "not_retrieved": not_retrieved,
        "fulltext_assessed": fulltext_assessed, "fulltext_excluded": fulltext_excluded,
        "fulltext_reasons": dict(fulltext_reasons.most_common()),
        "reports_included": reports_included, "duplicate_reports": dup_reports,
        # PRISMA's "studies included in review" = the screening-included
        # reports.  The coded-papers count is a DIFFERENT population (studies
        # excluded at full text are still coded by design) and is reported
        # separately as "coded" — never as the included-studies box.
        "included": reports_included, "coded": coded,
        # the flow's excluded branch: coded papers that carry a full-text
        # exclusion (union of the coding criterion field and the agreed
        # screening file), with the criterion breakdown for the box.
        "coded_excluded": coded_excl,
        "coded_excluded_reasons": coded_excl_reasons,
        "coded_excluded_detail": coded_excl_detail,
        "included_records": int(flow.get("included_records") or 0),
        "tracks": tracks, "ft_groups": ft_labels,
        "canonical": {"identified_records": total, "reports": reports,
                      "abstract_excluded": abstract_excluded,
                      "fulltext_excluded": fulltext_excluded,
                      "included_studies": reports_included,
                      "distinct_coded_papers": coded,
                      "coded_fulltext_excluded": coded_excl},
    }
    _APA_PRISMA_CACHE.update(mtime=cache_key, data=data)
    _save_prisma_counts(cache_key, data)
    return data

def _prisma_figure():
    counts = _prisma_counts() or {}
    out = os.path.join(S.TEMP, "apa_prisma.png")
    try:
        _APA.prisma_png(counts, out)
        return out
    except Exception:
        return None

def _excl_types_txt(counts):
    """Every full-text exclusion reason (canonical, most frequent first)."""
    r = counts.get("fulltext_reasons") or {}
    if not r:
        return "the named review criteria"
    # a report that failed several criteria carries them ";"-joined: keep those
    # apart from the list separator
    # inside the sentence's parentheses, so the criterion codes take brackets (APA)
    return "; ".join(f"{k.replace('; ', ' and ').replace('(', '[').replace(')', ']')}: {v:,}"
                     for k, v in r.items())


def _coded_excl_txt(counts):
    """The criterion breakdown of the coded-but-excluded branch (C1-C4)."""
    r = counts.get("coded_excluded_reasons") or {}
    if not r:
        return "no criterion recorded"
    return "; ".join(f"{k}: {v:,}" for k, v in r.items())


def _ft_src(counts, key):
    """One figure from the coded-but-excluded detail dict (reconciliation)."""
    return (counts.get("coded_excluded_detail") or {}).get(key, 0)


def _apa_descriptive_tables(keys, records, pooled_rows):
    tables = []

    def dist(field, multi=False):
        c = collections.Counter()
        for r in records:
            for v in _values(r.get(field)):
                if v not in (None, ""):
                    c[_mod_label(field, v)] += 1
        return c

    if "sample" in keys:
        n_studies = len({r.get("_key") for r in records})
        ns = []
        for r in records:
            try:
                ns.append(float(r.get("N_Analyzed")))
            except (TypeError, ValueError):
                pass
        total_n = int(sum(ns)) if ns else None
        rows = [{"Characteristic": "Studies", "Value": f"{n_studies:,}"},
                {"Characteristic": "Experiments", "Value": f"{len(records):,}"},
                {"Characteristic": "Participants (sum of analysed N)", "Value": f"{total_n:,}" if total_n else "–"}]
        tables.append({"title": "Sample Sizes", "columns": ["Characteristic", "Value"], "rows": rows,
                       "note": f"Analysed N was reported for {len(ns):,} of {len(records):,} experiments."})
    if "age" in keys:
        c = dist("Age_Group")
        tables.append({"title": "Age Group",
                       "columns": ["Age group", "Experiments"],
                       "rows": [{"Age group": k, "Experiments": v} for k, v in c.most_common()]})
    if "setting" in keys:
        c = dist("Setting")
        tables.append({"title": "Setting",
                       "columns": ["Setting", "Experiments"],
                       "rows": [{"Setting": k, "Experiments": v} for k, v in c.most_common()]})
    if "design" in keys:
        c = dist("within_between")
        tables.append({"title": "Design",
                       "columns": ["Design", "Experiments"],
                       "rows": [{"Design": k, "Experiments": v} for k, v in c.most_common()]})
    if "randomisation" in keys:
        c = dist("randomisation")
        if c:
            tables.append({"title": "Assignment of Participants",
                           "columns": ["Assignment", "Experiments"],
                           "rows": [{"Assignment": k, "Experiments": v} for k, v in c.most_common()],
                           "note": "How participants were assigned to the arms, as coded; "
                                   "experiments without a coded value are not counted."})
    if "paradigm" in keys:
        c = dist("paradigm")
        if c:
            tables.append({"title": "Research Paradigm",
                           "columns": ["Paradigm", "Experiments"],
                           "rows": [{"Paradigm": k, "Experiments": v} for k, v in c.most_common()],
                           "note": "The kind of misinformation research, as coded; experiments "
                                   "without a coded value are not counted."})
    if "control" in keys:
        c = dist("control_group_type")
        tables.append({"title": "Control Group Type",
                       "columns": ["Control type", "Experiments"],
                       "rows": [{"Control type": k, "Experiments": v} for k, v in c.most_common()]})
    if "intervention" in keys:
        c = collections.Counter()
        for r in records:
            for v in set(_values(r.get("Intervention_Type"))):
                if v not in (None, ""):
                    c[_human_mod_label(v)] += 1
        tables.append({"title": "Intervention Type",
                       "columns": ["Intervention type", "Experiments"],
                       "rows": [{"Intervention type": k, "Experiments": v}
                                for k, v in c.most_common()]})
    if "domains" in keys:
        # the contrasts that are pooled, not every coded outcome of their studies
        c = collections.Counter(_level_label("dv_domain", r.get("dv_domain") or "") or "Not coded"
                                for r in pooled_rows)
        tables.append({"title": "Outcome Domains of the Pooled Contrasts",
                       "columns": ["Outcome domain", "Contrasts"],
                       "rows": [{"Outcome domain": k, "Contrasts": f"{v:,}"}
                                for k, v in c.most_common()]})
    if "year" in keys:
        ys = []
        for r in records:
            try:
                ys.append(int(float(r.get("Year"))))
            except (TypeError, ValueError):
                pass
        if ys:
            ys.sort()
            med = statistics.median(ys)
            med = int(med) if med == int(med) else med
            tables.append({"title": "Publication Year",
                           "columns": ["Statistic", "Value"],
                           "rows": [{"Statistic": "Median", "Value": med},
                                    {"Statistic": "Range", "Value": f"{ys[0]}–{ys[-1]}"},
                                    {"Statistic": "Experiments with a year", "Value": len(ys)}]})
    if "wereid" in keys:
        c = dist("WEIRD_Western")
        tables.append({"title": "Western Samples",
                       "columns": ["WEIRD (Western)", "Experiments"],
                       "rows": [{"WEIRD (Western)": k, "Experiments": v} for k, v in c.most_common()]})
    return tables

def _apa_records():
    out = []
    for key in paper_keys():
        for r in (load_extraction(key) or []):
            if isinstance(r, dict):
                out.append(dict(r, _key=key))
    return out

def _unit_name(layer):
    """What the middle level of the multilevel model is in one layer."""
    return "dataset" if layer == "sdt" else "experiment"


def _variance_decomposition(rows, dep, layer):
    """Variance of one pool split over the four levels of the multilevel model.

    The components are the REML estimates behind the multilevel pooled effect
    (``pool_dependence``).  Level 1 is the typical sampling variance (Higgins &
    Thompson, 2002); the share of level 2-4 is that level's I^2 (Cheung, 2014;
    Assink & Wibbelink, 2016).  A component the pool cannot separate from the
    level above is fixed at 0 by the model and flagged ``estimated=False``.
    """
    clusters = collections.Counter((r["study_key"], r.get("cluster_id") or r["study_key"])
                                   for r in rows)
    per_study = collections.Counter(study for study, _ in clusters)
    unit = _unit_name(layer)
    levels = [
        ("effect", "Level 2", f"Between contrasts within one {unit}", dep.get("tau2_effect"),
         any(n > 1 for n in clusters.values())),
        ("cluster", "Level 3", f"Between {unit}s within a study", dep.get("tau2_cluster"),
         any(n > 1 for n in per_study.values())),
        ("study", "Level 4", "Between studies", dep.get("tau2_study"), len(per_study) > 1),
    ]
    sampling = typical_variance([r["var"] for r in rows])
    total = sampling + sum(float(x[3] or 0.0) for x in levels)

    def share(v):
        return 100.0 * v / total if total > 0 else 0.0

    out = [{"key": "sampling", "level": "Level 1", "label": "Sampling error (typical variance)",
            "var": sampling, "share": share(sampling), "estimated": True}]
    for key, level, label, value, estimated in levels:
        out.append({"key": key, "level": level, "label": label, "var": float(value or 0.0),
                    "share": share(float(value or 0.0)), "estimated": bool(estimated)})
    split = collections.Counter((r["study_key"], r.get("experiment_id"), r.get("cluster_id"))
                                for r in rows)
    experiments = collections.Counter((s_, e) for s_, e, _ in split)
    return {"levels": out, "total_i2": share(total - sampling),
            "tau2_total": total - sampling,
            "n_units": len(clusters), "n_split": sum(1 for n in experiments.values() if n > 1),
            "n_experiments": len(experiments)}


def _apa_rows(layer, spec, exclusions, scope="unrestricted", flt=("", ""),
              include_fully_within=None):
    """The rows of one report: the ONE selection every number is computed from.

    The shared selector, then the susceptibility restriction and the subgroup
    filter the Analysis tab applies, then finite effects only.
    """
    rows = _spec_rows_for(layer, spec, exclusions, include_fully_within=include_fully_within)
    if scope == "restricted":
        rows = [r for r in rows if r["dv_domain"] in SUSCEPTIBILITY]
    rows = _apply_study_filter(rows, flt[0], flt[1])
    return _bayes_rows(rows)


def _apa_freq_models(rows, layer):
    # Every model below is fitted on the report's one row set, so ``k`` and the
    # estimate can never come from different sets (audit C2).  The
    # dependence-aware pool (multilevel + RVE) is reported alongside (audit H1).
    if not rows:
        return None
    y = [r["effect"] for r in rows]
    v = [r["var"] for r in rows]
    groups = [r["study_key"] for r in rows]
    dep = _pool_rows(rows, layer)
    dl = {"est": dep.get("dl_est"), "lo": dep.get("dl_lo"), "hi": dep.get("dl_hi"),
          "k": dep.get("dl_k"), "se": dep.get("dl_se")}
    # Two-level pooled estimate: stage-1 combines effects within each study, then
    # a DL random-effects model across the study-level estimates.
    st_y, st_v, _stX, _ids = _study_level(y, [[1.0] for _ in y], v, groups)
    two = _dl_pool(st_y, st_v) if st_y else None
    # cluster-robust intercept-only model
    fit = _wls_cluster(y, [[1.0] for _ in y], [1.0 / vi for vi in v], groups)
    clus_est = fit["beta"][0] if fit else float("nan")
    clus_se = fit["se"][0] if fit else float("nan")
    return {
        "k": len(rows), "n_studies": len(set(groups)),
        "dl": dl,
        "dep": dep,
        "two": {"est": (two["est"] if two else math.nan),
                "se": (two["se"] if two else math.nan),
                "lo": (two["lo"] if two else math.nan),
                "hi": (two["hi"] if two else math.nan)},
        "cluster": {"est": clus_est, "se": clus_se,
                    "lo": clus_est - 1.96 * clus_se if fit else math.nan,
                    "hi": clus_est + 1.96 * clus_se if fit else math.nan},
        "variance": _variance_decomposition(rows, dep, layer),
        "estimand": "intervention-vs-control" if layer == "sdt" else "reported effect",
    }

def _sdt_additional(rows):
    """[(name, pooled)] of the additional measures of the re-analysis (Q-OWN-1222-I1)."""
    out = []
    for name, est, var in (("difference on the 0–1 scale", "md_raw", "md_raw_var"),
                           ("d′", "dprime", "dprime_var"),
                           ("response bias c", "criterion_score", "criterion_var")):
        sel = [{**r, "effect": r[est], "var": r[var]} for r in rows
               if r.get(est) is not None and r.get(var)]
        if sel:
            out.append((name, _pool_rows(sel, "sdt")))
    return out


def _apa_fit_design(y, v, groups, X, terms, model, priors, k_by_term=None, clusters=None):
    """Meta-regression for a prepared design matrix: three-level, frequentist (REML) or Bayesian.

    Both models are fitted on the contrasts themselves (contrasts in experiments in
    studies; ``clusters`` = the experiment id of every row, the study when omitted); the
    frequentist one is ``three_level_moderator`` (owner decision 2026-12-20, previously a
    two-stage study-level regression).

    Also returns R² among τ (proportional reduction in the method-of-moments
    residual between-study variance relative to the intercept-only model, on the
    same weights) and ``k`` per term when supplied.
    """
    mu_sd, tau_prior, tau_sd = _resolve_bayes_priors(priors or {})
    comp = _two_level_components(y, v, groups)
    if comp["k"] < len(terms) + 2:
        return None
    k_by_term = k_by_term or {}
    st_y, st_v, st_X, st_ids = _study_level(y, X, v, groups)
    tau2_null = comp["tau2_between"]
    # R² among τ from a method-of-moments residual fit (same weights as the null).
    w_re = [1.0 / (vi + tau2_null) for vi in st_v]
    fit_re = _wls_cluster(st_y, st_X, w_re, st_ids)
    r2_tau = None
    if fit_re:
        sw = sum(w_re)
        c = sw - sum(x * x for x in w_re) / sw if sw > 0 else 0.0
        if c > 0:
            q_res = sum(w_re[i] * fit_re["resid"][i] ** 2 for i in range(len(w_re)))
            tau2_res = max(0.0, (q_res - (len(w_re) - len(terms))) / c)
            ybar = sum(wi * yi for wi, yi in zip(w_re, st_y)) / sw
            q_nul = sum(wi * (yi - ybar) ** 2 for wi, yi in zip(w_re, st_y))
            tau2_nul = max(0.0, (q_nul - (len(w_re) - 1)) / c)
            if tau2_nul > 0:
                r2_tau = 1.0 - tau2_res / tau2_nul
    out_rows = []
    if model == "bayes":
        bfit = _bayes_three_level_meta(y, X, v, clusters or groups, groups, mu_sd=mu_sd,
                                       tau_sd=tau_sd, tau_prior=tau_prior, bf=False)
        if not bfit:
            return None
        for a, term in enumerate(terms):
            t = bfit["terms"][a]
            out_rows.append({"Term": term, "k": _n(k_by_term.get(term)),
                             "Post. mean": _ap_num(t["estimate"]),
                             "95% CrI": _ap_ci(t["lo"], t["hi"]),
                             "BF₁₀": _bf_text(t["bf10"]),
                             "P(β > 0)": _ap_bounded(t.get("prob_gt0"), 3)})
    else:
        # owner decision 2026-12-20: the frequentist moderator model is three-level (REML)
        # on the contrasts, the dependence structure of the multilevel headline; model-based
        # SEs, z tests and normal intervals as rma.mv and three_level_re
        tl = three_level_moderator(y, X, v, clusters or groups, groups, terms=terms)
        if not tl:
            return None
        r2_tau = tl["r2_tau"]
        for a, term in enumerate(terms):
            t = tl["terms"][a]
            out_rows.append({"Term": term, "k": _n(k_by_term.get(term)),
                             "Estimate": _ap_num(t["estimate"]),
                             "SE": _ap_num(t["se"], 3),
                             "95% CI": _ap_ci(t["lo"], t["hi"]),
                             "z": _ap_num(t["z"]),
                             "p": _ap_p(t["p"])})
    out = {"rows": out_rows, "k": comp["k"], "tau_between": comp["tau2_between"],
           "tau_within": comp["tau2_within"], "model": model,
           "tau2_between": tau2_null, "r2_tau": r2_tau}
    if model == "bayes":
        out["three_level"] = {key: bfit.get(key) for key in (
            "tau_study", "tau_experiment", "tau_contrast", "tau_study_lo", "tau_study_hi",
            "tau_experiment_lo", "tau_experiment_hi", "tau_contrast_lo", "tau_contrast_hi",
            "n_experiments")}
    else:
        _fl = tl["free_levels"]
        _sd = lambda x, free: math.sqrt(max(x, 0.0)) if free else None
        out["three_level"] = {
            "tau_study": _sd(tl["tau2_study"], _fl["study"]),
            "tau_experiment": _sd(tl["tau2_cluster"], _fl["experiment"]),
            "tau_contrast": _sd(tl["tau2_effect"], _fl["contrast"]),
            "n_experiments": tl["n_experiments"], "qm": tl["qm"], "qm_df": tl["qm_df"],
            "qm_p": tl["qm_p"]}
        out["tau_between"] = tl["tau2_study"]
        out["tau_within"] = tl["tau2_cluster"] + tl["tau2_effect"]
    return out

def _level_label(name, value):
    """Presentation label for a moderator level (humanises raw snake_case tokens)."""
    lab = _mod_label(name, value)
    if lab == value and "_" in str(value):
        return _human_mod_label(value)
    return lab

def _model_note(fit):
    """Heterogeneity note for a moderator model, including R² among τ.

    Also discloses the moderator policy (audit H5): the reference level, the
    first-value substitution for multi-valued cells, and the explicit "Other"
    bucket for rare levels.
    """
    tl = fit.get("three_level")
    if fit.get("model") != "bayes" and tl:
        note = (f"k = contrasts at that level (intercept: reference level). Three-level "
                f"REML model fitted on the contrasts (τ: studies "
                f"{_ap_num(tl.get('tau_study'), 3)}, experiments "
                f"{_ap_num(tl.get('tau_experiment'), 3)}, contrasts "
                f"{_ap_num(tl.get('tau_contrast'), 3)}; a dash marks a level the data cannot "
                f"separate); model-based standard errors, z tests")
        if tl.get("qm") is not None:
            _qp = _ap_p(tl.get("qm_p"))
            note += (f"; Q_M({tl.get('qm_df')}) = {_ap_num(tl.get('qm'), 2)}, "
                     f"p {_qp if _qp.startswith('<') else '= ' + _qp}")
    elif fit.get("model") == "bayes" and tl:
        note = (f"k = contrasts at that level (intercept: reference level). Three-level "
                f"model fitted on the contrasts (posterior mean τ: studies "
                f"{_ap_num(tl.get('tau_study'), 3)}, experiments "
                f"{_ap_num(tl.get('tau_experiment'), 3)}, contrasts "
                f"{_ap_num(tl.get('tau_contrast'), 3)}; a dash marks a level the data cannot "
                f"separate)")
    else:
        note = (f"k = contrasts at that level (intercept: reference level). Method-of-moments "
                f"between-study τ² before the moderator = {_ap_num(fit.get('tau_between'), 3)}, "
                f"within-study τ² = {_ap_num(fit.get('tau_within'), 3)}")
    if fit.get("r2_tau") is not None:
        note += (f"; R² (proportional reduction of the "
                 + ("between-study variance" if fit.get("model") == "bayes"
                    else "total three-level variance") + ") = "
                 f"{_ap_bounded(max(0.0, fit['r2_tau']), 2)}")
    if fit.get("centered_at") is not None:
        note += (f"; the continuous moderator was mean-centered "
                 f"(center = {_ap_num(fit['centered_at'], 3)})")
    ref = fit.get("reference_level") or fit.get("reference_levels")
    if ref:
        if isinstance(ref, dict):
            ref = ", ".join(f"{_human_mod_label(k)}: {v}" for k, v in ref.items())
        note += f"; reference level (most common): {ref}"
    for sub in (fit.get("substitutions") or []):
        note += (f"; {sub.get('n_studies', 0)} studies with several codes were assigned "
                 "their first code")
    ob = fit.get("other_bucket") or fit.get("other_buckets")
    if ob:
        note += "; rare levels are pooled into an explicit Other category"
    return note + "."

def _apa_moderator_rows(moderator, kind, rows):
    """Rows for one moderator with the moderator value attached to each row.

    Resolution mirrors the Analysis tab's moderator panel
    (``/api/analysis/moderate``): contrast-level fields are read from the effect
    row itself, every other field from the row's effective coding
    (per-intervention override aware via ``_mods_for_row``), a multi-valued
    cell takes the study's first value, and only rows that carry the moderator
    are kept — so the exported table AND its figure describe the same rows the
    tab describes.
    """
    kept, multi = [], set()
    for r in rows:
        rec = dict(r)
        if moderator in _CONTRAST_NAMES:
            rec[moderator] = _norm(r.get(moderator))
        else:
            vals = [str(v).strip() for v in _values(_mods_for_row(r).get(moderator))
                    if str(v).strip()]
            if not vals:
                continue
            if len(vals) > 1:
                multi.add(r["study_key"])
            rec[moderator] = _norm(vals[0])
        if rec.get(moderator) in (None, ""):
            continue
        if kind == "continuous":
            try:
                float(rec[moderator])
            except (TypeError, ValueError):
                continue
        kept.append(rec)
    return kept, multi


def _apa_moderator(moderator, label, kind, rows, model, priors):
    """Two-level meta-regression for one moderator; returns (fit, rows).

    The rows are returned so the caller can draw the per-moderator figure from
    the very rows the model was fitted on.

    H5 (audit): one moderator policy, shared with the Analysis tab —
    multi-valued cells use the study's FIRST value (disclosed), a categorical
    moderator beyond the disclosure cap gets an explicit "Other (n levels)"
    dummy (never a silent levels[1:9] truncation), and the reference level is
    the most common level (documented in the table note).  A continuous
    moderator enters as a single mean-centered term exactly as the tab fits it
    (a dummy per unique value cannot be fitted and used to drop the moderator
    from the report silently).
    """
    data, multi_studies = _apa_moderator_rows(moderator, kind, rows)
    if len(data) < 6:
        return None, data
    y = [r["effect"] for r in data]
    v = [r["var"] for r in data]
    groups = [r["study_key"] for r in data]
    if kind == "continuous":
        xs = [float(r[moderator]) for r in data]
        mu = sum(xs) / len(xs)
        X = [[1.0, x - mu] for x in xs]
        terms = ["Intercept", f"{label} (centered)"]
        k_by_term = {"Intercept": len(data), terms[1]: len(data)}
        fit = _apa_fit_design(y, v, groups, X, terms, model, priors, k_by_term=k_by_term,
                              clusters=[r.get("cluster_id") or r["study_key"] for r in data])
        if not fit:
            return None, data
        fit["title"] = f"Meta-Regression on {label}"
        fit["centered_at"] = mu
        if multi_studies:
            fit["substitutions"] = [{
                "moderator": moderator, "n_studies": len(multi_studies),
                "note": "multi-valued studies assigned their first value"}]
        return fit, data
    counts = collections.Counter(r[moderator] for r in data)
    if len(counts) < 2:
        return None, data
    ranked = [lv for lv, _ in counts.most_common()]
    ref = ranked[0]                       # reference level = most common
    cap = _level_cap(moderator, len(ranked))
    shown = ranked[1:] if cap is None else ranked[1:cap]
    shown_set = set(shown)
    rest = [lv for lv in ranked[1:] if lv not in shown_set]
    base_levels = list(shown) + (["__other__"] if rest else [])
    rest_set = set(rest)

    def _vec(val, lv):
        if lv == "__other__":
            return 1.0 if val in rest_set else 0.0
        return 1.0 if val == lv else 0.0

    lvl_label = {lv: _level_label(moderator, lv) for lv in shown}
    if rest:
        lvl_label["__other__"] = f"Other ({len(rest)} levels)"
    X = [[1.0] + [_vec(r[moderator], lv) for lv in base_levels] for r in data]
    terms = ["Intercept"] + [f"{label}: {lvl_label[lv]}" for lv in base_levels]
    k_by_term = {"Intercept": counts[ref]}
    for lv, term in zip(base_levels, terms[1:]):
        k_by_term[term] = sum(counts[x] for x in rest) if lv == "__other__" else counts[lv]
    fit = _apa_fit_design(y, v, groups, X, terms, model, priors, k_by_term=k_by_term,
                          clusters=[r.get("cluster_id") or r["study_key"] for r in data])
    if not fit:
        return None, data
    fit["title"] = f"Meta-Regression on {label}"
    fit["reference_level"] = _level_label(moderator, ref)
    if multi_studies:
        fit["substitutions"] = [{
            "moderator": moderator, "n_studies": len(multi_studies),
            "note": "multi-valued studies assigned their first value"}]
    if rest:
        fit["other_bucket"] = f"Other ({len(rest)} levels)"
    return fit, data

def _apa_combined_moderators(names, interactions, rows, model, priors, kind_of=None):
    """One combined model with all selected moderators and their interactions.

    Values are resolved as in the single-moderator models (contrast-level fields
    from the effect row, per-intervention overrides otherwise).
    """
    merged = {}
    multi_studies = set()
    for n in names:
        kept, multi = _apa_moderator_rows(n, (kind_of or {}).get(n, "categorical"), rows)
        multi_studies |= multi
        values = {r["contrast_key"]: r[n] for r in kept}
        for key, value in values.items():
            merged.setdefault(key, {})[n] = value
    data = [(r, merged[r["contrast_key"]]) for r in rows
            if len(merged.get(r.get("contrast_key"), {})) == len(set(names))]
    if len(data) < 6:
        return None
    labels = {m["name"]: m.get("label", m["name"]) for m in _moderator_catalog()["moderators"]}
    base_cols = []
    ref_of = {}
    other_terms = {}
    lvl_terms = {}
    for n in names:
        counts = collections.Counter(vv[n] for _, vv in data)
        if len(counts) < 2:
            continue
        if (kind_of or {}).get(n) == "continuous":
            xs = [float(vv[n]) for _, vv in data]
            mean = sum(xs) / len(xs)
            term = f"{labels.get(n, n)} (centered)"
            base_cols.append((n, term, [x - mean for x in xs]))
            continue
        ranked = [lv for lv, _ in counts.most_common()]
        ref_of[n] = ranked[0]                  # reference = most common
        cap = _level_cap(n, len(ranked))
        shown = ranked[1:] if cap is None else ranked[1:cap]
        shown_set = set(shown)
        rest = [lv for lv in ranked[1:] if lv not in shown_set]
        rest_set = set(rest)
        for lv in shown:
            vec = [1.0 if vv[n] == lv else 0.0 for _, vv in data]
            term = f"{labels.get(n, n)}: {_level_label(n, lv)}"
            base_cols.append((n, term, vec))
            lvl_terms[(n, lv)] = term
        if rest:
            vec = [1.0 if vv[n] in rest_set else 0.0 for _, vv in data]
            term = f"{labels.get(n, n)}: Other ({len(rest)} levels)"
            base_cols.append((n, term, vec))
            other_terms[n] = term
    if not base_cols:
        return None
    terms = ["Intercept"] + [t for _, t, _ in base_cols]
    cols = [[1.0] * len(data)] + [vec for _, _, vec in base_cols]
    k_by_term = {t: (len(data) if (kind_of or {}).get(n) == "continuous" else int(sum(vec)))
                 for n, t, vec in base_cols}
    k_by_term["Intercept"] = (sum(1 for _, vv in data
                                  if all(vv[n] == ref_of[n] for n in ref_of))
                              if ref_of else len(data))
    for a, b in interactions:
        for _, ta, va in [c for c in base_cols if c[0] == a]:
            for _, tb, vb in [c for c in base_cols if c[0] == b]:
                term = f"{ta} × {tb}"
                vec = [x * y for x, y in zip(va, vb)]
                terms.append(term)
                cols.append(vec)
                k_by_term[term] = int(sum(vec))
    keep, dropped = [0], []
    for j in range(1, len(cols)):
        cand = keep + [j]
        M = [[sum(cols[a][i] * cols[b][i] for i in range(len(cols[a]))) for b in cand]
             for a in cand]
        if _mat_inv(M) is not None:
            keep.append(j)
    dropped = [terms[j] for j in range(len(terms)) if j not in keep]
    cols = [cols[j] for j in keep]
    terms = [terms[j] for j in keep]
    X = [[cols[c][i] for c in range(len(cols))] for i in range(len(data))]
    y = [r["effect"] for r, _ in data]
    v = [r["var"] for r, _ in data]
    groups = [r["study_key"] for r, _ in data]
    fit = _apa_fit_design(y, v, groups, X, terms, model, priors, k_by_term=k_by_term,
                          clusters=[r.get("cluster_id") or r["study_key"] for r, _ in data])
    if not fit:
        return None
    fit["title"] = "Combined Meta-Regression on All Selected Moderators"
    fit["dropped_terms"] = dropped
    fit["n_terms"] = len(terms)
    fit["reference_levels"] = {n: _level_label(n, ref_of[n]) for n in ref_of}
    if multi_studies:
        fit["substitutions"] = [{
            "moderator": " / ".join(names), "n_studies": len(multi_studies),
            "note": "multi-valued studies assigned their first value"}]
    if other_terms:
        fit["other_buckets"] = list(other_terms.values())
    return fit

def _apa_moderator_descriptives(names, studies):
    """Level distributions of the moderators carried over from the Moderator tab."""
    mods = _study_moderators()
    labels = {m["name"]: m.get("label", m["name"]) for m in _moderator_catalog()["moderators"]}
    tables = []
    for n in names:
        c = collections.Counter()
        # one study counts once under each code it carries
        for key, m in mods.items():
            if key not in studies:
                continue
            for v in set(_values(m.get(n))):
                if v not in (None, ""):
                    c[_mod_label(n, v)] += 1
        if not c:
            continue
        lab = labels.get(n, n)
        tables.append({"title": f"Studies by {lab}",
                       "columns": [lab, "Studies"],
                       "rows": [{lab: k, "Studies": v} for k, v in c.most_common()]})
    return tables

def _apa_reliability():
    """Gwet's AC per coding label, from the Agreement tab's own implementation."""
    try:
        data = _agreement_index()
    except Exception:
        return {"available": False, "note": "Agreement backend unavailable."}
    fetch = data.get("rater_fetch") or {}
    missing = list(fetch.get("missing") or [])
    raters = data.get("rater_names") or []
    if len(raters) < 2:
        note = (f"Only {len(raters)} rater(s) available "
                f"({', '.join(raters) or 'none'}), so Gwet's AC could not be computed; "
                "at least two coders (or coder files) are required.")
        if missing:
            note += (" Not available offline: " + ", ".join(os.path.basename(p) for p in missing[:5])
                     + (f" and {len(missing) - 5} more" if len(missing) > 5 else "") + ".")
        return {"available": False, "note": note, "not_available_offline": missing}
    scored, overall, _summary = reliability_rows(data)
    per = [{"label": r["label"], "ac1": r["ac1"], "ac2": r["ac2"], "items": r["n_multi"]}
           for r in scored if r["ac1"] is not None]
    return {"available": bool(per), "overall_ac1": overall["ac1"], "n_fields": len(per),
            "rows": sorted(per, key=lambda r: -r["ac1"]),
            "raters": data.get("rater_summary") or [],
            "not_available_offline": missing}

def _stored_tables_match(layer, spec, exclusions, rows):
    """Whether the pipeline's ``temp/pb_*.csv`` describe exactly these rows.

    They are written together, so ``pb_pooled.csv``'s k and DL estimate identify
    the row set of all of them.  Returns ``(ok, stored_k)``.
    """
    _cols, stored = _sel_rows(os.path.join(S.ROOT, "temp", "pb_pooled.csv"),
                              layer, spec, exclusions)
    if not stored or not rows:
        return False, None
    try:
        k = int(float(stored[0].get("k")))
        est = float(stored[0].get("dl_est"))
    except (TypeError, ValueError):
        return False, None
    live = _dl_pool([r["effect"] for r in rows], [r["var"] for r in rows])
    return (k == len(rows) and abs(live["est"] - est) < 1e-6), k


def _p_text(v):
    """``p < .001`` / ``p = .012`` (``p`` alone is italicised by the writer)."""
    p = _ap_p(v)
    if p == "–":
        return "p = –"
    return f"p {p}" if p.startswith("<") else f"p = {p}"


def _ap_bounded(v, d=2):
    """A statistic that cannot exceed 1 in absolute value: no leading zero."""
    text = _ap_num(v, d)
    return text.replace("0.", ".", 1) if text.lstrip("−").startswith("0.") else text


def _n(v):
    """An integer count with thousands separators."""
    try:
        return f"{int(float(v)):,}"
    except (TypeError, ValueError):
        return "–"


def _z_p(est, se):
    try:
        return math.erfc(abs(float(est) / float(se)) / math.sqrt(2.0))
    except (TypeError, ValueError, ZeroDivisionError):
        return math.nan


def _cluster_text(layer, dep):
    """What the robust variance estimator clusters on, read from its own result."""
    g, studies = dep.get("rve_n_clusters"), dep.get("n_studies")
    if g and studies and int(g) == int(studies):
        return f"studies (G = {_n(g)})"
    unit = ("study × dataset units" if layer == "sdt"
            else "experiment × control-arm units")
    return f"{unit} (G = {_n(g)})"


_R_DEFAULT_TEXT = "r = " + f"{DEFAULT_PREPOST_R:g}".lstrip("0")

# what each base specification measures, and what it never mixes in
_SPEC_TIMING = {
    "post": "Only effects measured at the immediate posttest were pooled. Follow-up "
            "measurements are a separate question and are not pooled with them.",
    "persistence": "Only follow-up (delayed) measurements were pooled, as the question of "
                   "persistence. They are not pooled with the immediate posttest.",
    "did": "Effects are pretest-corrected differences in differences: the pre-to-post change "
           "of the intervention arm minus that of the control arm, divided by the pooled "
           "pretest standard deviation (Morris, 2008). The sampling variance assumes a "
           "pre–post correlation of " + _R_DEFAULT_TEXT + " where the study's own is not "
           "coded. Where only a reported pre-to-post contrast was available, it was used; "
           "contrasts coded as standardised by a change-score or model residual standard "
           "deviation were converted to the raw-score scale with the same correlation. "
           "Values with |d| > 3 were excluded as implausible.",
}
_SPEC_MIXED = ("This specification combines two measurement types (the preferred one where a "
               "contrast has it, the immediate posttest otherwise). It is a sensitivity "
               "analysis and does not answer the immediate, persistence or pretest-corrected "
               "question on its own.")


def _timing_text(spec):
    base = spec.rsplit("_", 1)[0]
    text = _SPEC_TIMING.get(base, _SPEC_MIXED)
    if spec.endswith("_cred"):
        text += (" The outcomes were restricted to credibility judgements, with sharing "
                 "intentions used where a study reports no credibility outcome.")
    return text


_REFERENCES = {
    "assink": ("Assink, M., & Wibbelink, C. J. M. (2016). Fitting three-level meta-analytic models "
        "in R: A step-by-step tutorial. *The Quantitative Methods for Psychology, 12*(3), "
        "154–174. https://doi.org/10.20982/tqmp.12.3.p154"),
    "cheung": ("Cheung, M. W.-L. (2014). Modeling dependent effect sizes with three-level "
        "meta-analyses: A structural equation modeling approach. *Psychological Methods, "
        "19*(2), 211–229. https://doi.org/10.1037/a0032968"),
    "dl": ("DerSimonian, R., & Laird, N. (1986). Meta-analysis in clinical trials. *Controlled "
        "Clinical Trials, 7*(3), 177–188. https://doi.org/10.1016/0197-2456(86)90046-2"),
    "duval": ("Duval, S., & Tweedie, R. (2000). Trim and fill: A simple funnel-plot-based method of "
        "testing and adjusting for publication bias in meta-analysis. *Biometrics, 56*(2), "
        "455–463. https://doi.org/10.1111/j.0006-341X.2000.00455.x"),
    "egger": ("Egger, M., Davey Smith, G., Schneider, M., & Minder, C. (1997). Bias in "
        "meta-analysis detected by a simple, graphical test. *BMJ, 315*(7109), 629–634. "
        "https://doi.org/10.1136/bmj.315.7109.629"),
    "gwet": ("Gwet, K. L. (2008). Computing inter-rater reliability and its variance in the "
        "presence of high agreement. *British Journal of Mathematical and Statistical "
        "Psychology, 61*(1), 29–48. https://doi.org/10.1348/000711006X126600"),
    "hautus": ("Hautus, M. J. (1995). Corrections for extreme proportions and their biasing effects "
        "on estimated values of d′. *Behavior Research Methods, Instruments, & Computers, "
        "27*(1), 46–51. https://doi.org/10.3758/BF03203619"),
    "hedges": ("Hedges, L. V. (1981). Distribution theory for Glass's estimator of effect size and "
        "related estimators. *Journal of Educational Statistics, 6*(2), 107–128. "
        "https://doi.org/10.3102/10769986006002107"),
    "rve": ("Hedges, L. V., Tipton, E., & Johnson, M. C. (2010). Robust variance estimation in "
        "meta-regression with dependent effect size estimates. *Research Synthesis Methods, "
        "1*(1), 39–65. https://doi.org/10.1002/jrsm.5"),
    "higgins": ("Higgins, J. P. T., & Thompson, S. G. (2002). Quantifying heterogeneity in a "
        "meta-analysis. *Statistics in Medicine, 21*(11), 1539–1558. "
        "https://doi.org/10.1002/sim.1186"),
    "konst": ("Konstantopoulos, S. (2011). Fixed effects and variance components estimation in "
        "three-level meta-analysis. *Research Synthesis Methods, 2*(1), 61–76. "
        "https://doi.org/10.1002/jrsm.35"),
    "morris": ("Morris, S. B. (2008). Estimating effect sizes from pretest-posttest-control group "
        "designs. *Organizational Research Methods, 11*(2), 364–386. "
        "https://doi.org/10.1177/1094428106291059"),
    "prisma": ("Page, M. J., McKenzie, J. E., Bossuyt, P. M., Boutron, I., Hoffmann, T. C., Mulrow, "
        "C. D., Shamseer, L., Tetzlaff, J. M., Akl, E. A., Brennan, S. E., Chou, R., "
        "Glanville, J., Grimshaw, J. M., Hróbjartsson, A., Lalu, M. M., Li, T., Loder, E. W., "
        "Mayo-Wilson, E., McDonald, S., . . . Moher, D. (2021). The PRISMA 2020 statement: An "
        "updated guideline for reporting systematic reviews. *BMJ, 372*, Article n71. "
        "https://doi.org/10.1136/bmj.n71"),
    "pcurve": ("Simonsohn, U., Nelson, L. D., & Simmons, J. P. (2014). P-curve: A key to the "
        "file-drawer. *Journal of Experimental Psychology: General, 143*(2), 534–547. "
        "https://doi.org/10.1037/a0033242"),
    "stanley": ("Stanley, T. D., & Doucouliagos, H. (2014). Meta-regression approximations to reduce "
        "publication selection bias. *Research Synthesis Methods, 5*(1), 60–78. "
        "https://doi.org/10.1002/jrsm.1095"),
    "tipton": ("Tipton, E. (2015). Small sample adjustments for robust variance estimation with "
        "meta-regression. *Psychological Methods, 20*(3), 375–393. "
        "https://doi.org/10.1037/met0000011"),
    "wagen": ("Wagenmakers, E.-J., Lodewyckx, T., Kuriyal, H., & Grasman, R. (2010). Bayesian "
        "hypothesis testing for psychologists: A tutorial on the Savage–Dickey method. "
        "*Cognitive Psychology, 60*(3), 158–189. "
        "https://doi.org/10.1016/j.cogpsych.2009.12.001"),
}


def _bf_text(x):
    try:
        x = float(x)
    except (TypeError, ValueError):
        return "–"
    if math.isnan(x):
        return "–"
    if x > 1000:
        return "> 1,000"
    if x < 0.001:
        return "< 0.001"
    return f"{x:.3f}"


def _apa_context(payload):
    layer = (payload.get("layer") or "meta").strip()
    spec = (payload.get("spec") or "").strip()
    exclusions = (payload.get("exclusions") or "on").strip().lower()
    scope = (payload.get("scope") or "unrestricted").strip()
    model = (payload.get("model") or "freq").strip().lower()
    descriptives = payload.get("descriptives") or ["sample", "age", "setting", "design",
                                                   "randomisation", "paradigm", "control",
                                                   "intervention",
                                                   "domains", "year"]
    analyses = payload.get("analyses") or ["pooled_freq", "heterogeneity", "bias"]
    priors = payload.get("priors") or {}
    filter_name = str(payload.get("filter_name") or "").strip()
    filter_value = str(payload.get("filter_value") or "").strip()
    flt = (filter_name, filter_value) if filter_name and filter_value else ("", "")
    fully_within = str(payload.get("fully_within", payload.get("include_fully_within", ""))
                       ).strip().lower() in ("1", "true", "yes", "on")
    moderator_names = payload.get("moderators") or []
    apa_interactions = [tuple(x) for x in (payload.get("interactions") or []) if len(x) == 2]
    refs = {"prisma"}

    counts = _prisma_counts() or {}
    layer_label = _APA_LAYER.get(layer, layer)
    spec_label = _APA_SPEC.get(spec, spec)
    excl_label = "author exclusions applied" if exclusions == "on" else "author exclusions ignored"
    unit = _unit_name(layer)

    # Analysis set (audit M6): the descriptive tables describe the same studies /
    # experiments that contribute to the pool, and every model is fitted on the
    # same rows (author exclusions, eligibility, fully-within, scope, filter).
    rows = _apa_rows(layer, spec, exclusions, scope, flt, fully_within)
    if not rows:
        raise ValueError("no eligible contrasts for this selection, so there is nothing to "
                         "report (check the layer, the specification and the subgroup, or "
                         "recompute the analysis tables)")
    rows = [dict(r, contrast_key=i) for i, r in enumerate(rows)]
    _pool_studies = {r["study_key"] for r in rows}
    n_exp = len({(r["study_key"], r.get("experiment_id")) for r in rows})
    size_txt = (f"k = {len(rows):,} contrasts from {n_exp:,} "
                f"{'datasets' if layer == 'sdt' else 'experiments'} in {len(_pool_studies):,} "
                "studies")
    records_all = _apa_records()
    if layer == "meta":
        _exp_ids = {(r["study_key"], str(r.get("experiment_id") or "")) for r in rows}
        records = [r for r in records_all
                   if (r.get("_key"), str(r.get("Study_ID") or "")) in _exp_ids]
        # a study whose experiment ids do not match its coding keeps all records
        _matched = {r.get("_key") for r in records}
        records += [r for r in records_all
                    if r.get("_key") in _pool_studies and r.get("_key") not in _matched]
    else:
        records = [r for r in records_all if r.get("_key") in _pool_studies]

    base = _apa_rows(layer, spec, exclusions, include_fully_within=fully_within)
    stored_ok, _stored_k = _stored_tables_match(layer, spec, exclusions, base)
    use_stored = stored_ok and not flt[0] and scope != "restricted"
    domain_ok = stored_ok and not flt[0]

    restriction = []
    if scope == "restricted":
        restriction.append("susceptibility outcomes only (credibility, sharing intention and "
                           "technique recognition)")
    if flt[0]:
        names = {m["name"]: m.get("label", m["name"]) for m in _moderator_catalog()["moderators"]}
        restriction.append(f"the subgroup {names.get(flt[0], flt[0])}: "
                           f"{_level_label(flt[0], flt[1])}")
    restriction_txt = (" The report is restricted to " + " and ".join(restriction) + "."
                       if restriction else "")

    freq = _apa_freq_models(rows, layer)
    dep = freq["dep"]
    cluster_txt = _cluster_text(layer, dep)
    want_freq = "pooled_freq" in analyses or "heterogeneity" in analyses
    want_bayes = "pooled_bayes" in analyses or model == "bayes"
    mu_sd, tau_prior, tau_sd = _resolve_bayes_priors(priors)

    # ---------------- Method ----------------
    methods = []

    def method(heading, *paragraphs, **extra):
        methods.append(dict({"heading": heading, "paragraphs": list(paragraphs)}, **extra))

    tracks = counts.get("tracks") or {}
    db, oth = tracks.get("database") or {}, tracks.get("other") or {}
    other_sources = "; ".join(f"{k.lower()}: {v:,}" for k, v in (oth.get("sources") or {}).items())
    # a failed count is stated as missing: never printed as zeros
    no_prisma = ("The PRISMA counts could not be computed from this project's screening "
                 "workbook (master_dataset.xlsx), so they are not reported.")
    by_db = db.get("by_database") or {}
    openalex = "OpenAlex" in by_db
    if counts:
        method("Search strategy",
               f"Database searches yielded {db.get('records', counts.get('total', 0)):,} records"
               + (" (" + "; ".join(f"{k}: {v:,}" for k, v in by_db.items()) + ")"
                  if openalex else "") + " and "
               f"other methods a further {oth.get('records', 0):,}"
               + (f" ({other_sources})" if other_sources else "")
               + (". The OpenAlex search was limited to English-language records published from "
                  "2016 onwards; no other language or date restriction was applied beyond the "
                  "eligibility criteria below. The review" if openalex else
                  ". No language or date restriction was applied beyond the eligibility criteria "
                  "below. The review") +
                 " is reported following PRISMA 2020 (Page et al., 2021).")
    else:
        method("Search strategy", no_prisma)
    method("Eligibility criteria",
           "Records were eligible when the title/abstract indicated that (C1) the study tested an "
           "intervention aimed at reducing susceptibility to misinformation; (C2) the study "
           "included a control, placebo, or comparison group; (C3) the paper was written in "
           "English; and (C4) the study was a primary quantitative experimental or "
           "quasi-experimental study. Records failing any criterion were excluded; uncertain "
           "records were retained. At full text, reports were additionally excluded when no copy "
           "could be obtained, no eligible contrast was reported, the report duplicated an "
           "included study, or the outcome lay outside misinformation susceptibility.")
    if counts:
        method("Selection process",
               "After removal of duplicate records, reports were screened on title and abstract "
               "against C1–C4 and the remaining reports were assessed at full text. Studies that "
               f"failed a criterion at full text were still coded: {counts.get('coded', 0):,} papers "
               f"carry a full coding, of which {counts.get('coded_excluded', 0):,} carry a full-text "
               f"exclusion ({_coded_excl_txt(counts)}; a paper can fail several criteria). "
               f"Of these, {_ft_src(counts, 'in_master_excluded_reports'):,} are also excluded at full "
               "text in the screening list. Excluded studies are not pooled.")

    if layer == "sdt":
        refs.update(("hautus", "hedges"))
        extraction = (
            "The effects of this analysis were computed from the participant data of studies "
            "with public datasets, not from reported statistics. Outcomes were rescaled to "
            "0–1 and oriented so that higher values are more desirable.")
    else:
        if not spec.startswith("did"):
            refs.add("hedges")
        extraction = (
            "Each study was coded for sample, design, intervention type, control type and "
            "outcomes. Only contrasts of a misinformation intervention with a control that "
            "received no misinformation intervention were eligible. Effects are standardised "
            "intervention-minus-control differences, oriented so that positive values are more "
            "desirable" + ("." if spec.startswith("did") else
                           ": a reported standardised effect was used where available, and "
                           "otherwise it was derived from test statistics or cell means and "
                           "standard deviations (Hedges' g; Hedges, 1981).") + " "
            "Where an outcome was reported for true and for false "
            "items separately and combined, the combined index was pooled (built from the two "
            "separate effects where possible), never together with its own components.")
        n_z = sum(1 for r in rows if r.get("metric") == "z")
        if n_z:
            extraction += (f" Of the pooled effects, {n_z:,} are on the Fisher z scale (derived "
                           "from t or r) and were pooled with the standardised differences "
                           "without rescaling.")
    if "_did" in "_" + spec:
        refs.add("morris")
    method("Data extraction and effect-size computation", extraction,
           _timing_text(spec) + restriction_txt)

    paragraphs = [f"The analyses concern the {layer_label} under the specification "
                  f"“{spec_label}” ({excl_label})."]
    bayes_text, freq_text = [], []
    if want_bayes:
        refs.add("wagen")
        bayes_text.append(
            ("The primary estimate is the posterior mean with a 95% credible interval from a "
             if model == "bayes" else "In addition, we fitted a ")
            + f"Bayesian three-level random-effects model with contrasts nested in {unit}s "
              "nested in studies, the dependence structure of the multilevel model below "
              f"(y = μ + study + {unit} + contrast + sampling error). Priors were "
              f"μ ~ N(0, {mu_sd:g}²) and, for each of the three between-level standard "
              f"deviations, τ ~ {tau_prior}({tau_sd:g}). μ was integrated out analytically; the "
              "three standard deviations were integrated on a deterministic grid from 0 to 3 "
              "(zoomed onto the posterior, trapezoid rule), so no random numbers are involved. "
              "A level the data cannot separate (for example no study with two experiments) "
              "was left out of the model, as in the multilevel REML model. Bayes factors were "
              "obtained with the Savage–Dickey density ratio (Wagenmakers et al., 2010): "
              "BF₁₀ for the pooled effect and, as the heterogeneity test, BF₀₁ for no "
              "between-study heterogeneity (the between-study standard deviation 0, the "
              "other levels estimated); BF₀₁ for no heterogeneity at all (all three "
              "standard deviations 0) is reported as detail.")
    if want_freq:
        refs.update(("cheung", "konst", "rve", "tipton", "dl", "higgins"))
        freq_text.append(
            ("The frequentist models are reported alongside. " if model == "bayes" else
             "The primary model was ")
            + ("In the primary frequentist model, " if model == "bayes" else "")
            + f"a multilevel random-effects model with sampling error, contrasts, {unit}s and "
              "studies as levels (Cheung, 2014; Konstantopoulos, 2011). Variance components were "
              "estimated by restricted maximum likelihood and the pooled effect by generalised "
              "least squares, with a normal-theory 95% CI. Because the assumed dependence "
              "structure may be wrong, we also used robust variance estimation with "
              "correlated-effects weights (Hedges et al., 2010; assumed correlation of the "
              "sampling errors ρ = .5, which enters the τ² estimate), the CR2 "
              "small-sample correction and Satterthwaite degrees of freedom (Tipton, 2015), "
              f"clustered on {cluster_txt}.")
        freq_text.append(
            "Three further estimates are given for comparison: DerSimonian–Laird random effects "
            "over all contrasts (DerSimonian & Laird, 1986), which treats them as independent; a "
            "two-stage estimate, which averages the contrasts within each study by inverse "
            "variance and then applies DerSimonian–Laird across studies; and a fixed-effect "
            "estimate with study-clustered (CR1) standard errors and a normal-theory CI. "
            "Heterogeneity is described by Cochran's Q over all contrasts (which also assumes "
            "independence), the variance components and I².")
    paragraphs += (bayes_text + freq_text if model == "bayes"
                   else freq_text + bayes_text)
    method("Statistical analysis", *paragraphs)

    if "heterogeneity" in analyses:
        refs.update(("assink", "cheung", "higgins"))
        method("Variance components",
               "The variance of the effects was decomposed with the multilevel model, which has "
               f"four levels: sampling error (Level 1), contrasts within one {unit} (Level 2), "
               f"{unit}s within a study (Level 3) and studies (Level 4). The variances of Levels "
               "2–4 were estimated by restricted maximum likelihood; the sampling variances of "
               "Level 1 are known from each effect. I² was computed per level as that level's "
               "variance divided by the sum of the three variance components and the typical "
               "sampling variance (Higgins & Thompson, 2002; Cheung, 2014; Assink & Wibbelink, "
               "2016).")
    if layer == "sdt":
        method("Discrimination estimand",
               "The outcome is discrimination: each participant's belief in true items minus "
               "their belief in false items, on the 0–1 scale. The pooled effect is Hedges' g "
               "of this difference between the intervention arm and the "
               "no-misinformation-intervention control arm (Hedges, 1981). It has the same unit "
               "as the effects of the meta-analysis of reported statistics, but it rests on "
               "fewer studies. Where participants were not identified, true and false items were "
               "treated as independent samples. Studies without such a control arm do not enter. "
               "Three additional measures were computed from the same contrasts: the difference "
               "between arms on the 0–1 scale, d′ = z(HR) − z(FAR), and the response bias "
               "c = −0.5[z(HR) + z(FAR)]. HR is the hit rate for true items and FAR the "
               "false-alarm rate for false items. Both rates received the log-linear correction "
               f"of Hautus (1995). Where the number of items was unknown, {_SDT_ITEMS} items were "
               "assumed. Because these effects come from the data of studies with public "
               "datasets, tests for publication bias were not applied to them.")

    if moderator_names:
        method("Moderator analyses",
               ("Each moderator was tested in a Bayesian three-level meta-regression of the "
                "contrasts, " if model == "bayes" else
                "Each moderator was tested in a three-level meta-regression of the contrasts "
                "(contrasts in experiments in studies, the structure of the multilevel model), ")
               + (f"in a Bayesian three-level random-effects model (priors β ~ N(0, {mu_sd:g}²), "
                  f"τ ~ {tau_prior}({tau_sd:g}) at each level; contrasts in experiments in "
                  "studies, fitted on the contrasts themselves)." if model == "bayes" else
                  "with the variance components estimated by restricted maximum likelihood, "
                  "model-based standard errors, z tests and the Wald test Q_M of the moderators "
                  "(Cheung, 2014; Konstantopoulos, 2011).")
               + " The most common level is the reference category. A study with several codes "
                 "for one moderator was assigned its first code.")
    subgroup_keys = {"domain", "intervention", "data_available", "metric", "r_sensitivity",
                     "one_sided", "non_randomised", "quality", "family", "exclusions",
                     "leave_one_out"}
    if subgroup_keys & set(analyses) and (use_stored or domain_ok):
        refs.add("dl")
        method("Subgroup and sensitivity analyses",
               "Subgroup, sensitivity and leave-one-out analyses are DerSimonian–Laird "
               "random-effects models (DerSimonian & Laird, 1986) fitted to each subset. They "
               "treat contrasts as independent, so their intervals are narrower than those of "
               "the multilevel model; they are descriptive.")
    if "bias" in analyses and layer != "sdt" and use_stored:
        refs.update(("egger", "stanley", "duval", "pcurve"))
        method("Publication bias",
               "Small-study effects were examined with Egger's regression (Egger et al., 1997), "
               "a weighted least-squares regression of the effect on its standard error with "
               "weights 1/v and t(k − 2) tests: the slope tests funnel-plot asymmetry and the "
               "intercept is the precision-effect test (PET) estimate. The precision-effect "
               "estimate with standard error (PEESE) regresses on the variance instead and was "
               "preferred when the PET intercept differed from zero at two-sided p < .05 "
               "(Stanley & Doucouliagos, 2014). We also applied trim-and-fill (L0 estimator; "
               "Duval & Tweedie, 2000) and a binomial p-curve test of right skew (Simonsohn et "
               "al., 2014) to two-sided p values recomputed from each effect and its variance. "
               "All of these treat contrasts as independent and should be read as indicative.")

    # Inter-rater reliability belongs in ONE place: the Method.  The coefficient
    # and its table are reported here and are NOT repeated in the Results.
    if "reliability" in analyses:
        refs.add("gwet")
        rel = _apa_reliability()
        text = ("Agreement on the closed coding labels was quantified with Gwet's AC1 "
                "(Gwet, 2008) and, for ordered labels, AC2 with linear weights; both "
                "accommodate coders who did not all code the same items.")
        tables = []
        if rel.get("available"):
            text += (" Coders (number of papers coded): "
                     + ", ".join(f"{r['rater']} ({r['keys']:,})" for r in rel["raters"]) + ". "
                     f"Across {rel['n_fields']} labels, the mean AC1 weighted by the number of "
                     f"doubly coded items was {_ap_bounded(rel['overall_ac1'], 3)}.")
            tables.append({"title": "Agreement by Coding Label",
                           "columns": ["Label", "AC1", "AC2", "Items"],
                           "rows": [{"Label": x["label"], "AC1": _ap_bounded(x["ac1"], 3),
                                     "AC2": "" if x["ac2"] is None else _ap_bounded(x["ac2"], 3),
                                     "Items": _n(x["items"])} for x in rel["rows"]],
                           "note": "Items = cases rated by at least two coders (outcome-level "
                                   "labels: matched outcome pairs)."})
        else:
            text += " " + rel.get("note", "Not available.")
        method("Inter-rater reliability", text, tables=tables)
    method("Software",
           "Screening, coding, the analyses, the reliability computation, the PRISMA diagram and "
           "this report were produced with the Coding Studio application and its Python analysis "
           "scripts.")

    # ---------------- Results ----------------
    results = []
    if counts:
        fig = _prisma_figure()
        sel_txt = (
            f"Of {counts.get('total', 0):,} records identified, {counts.get('duplicates', 0):,} "
            f"duplicates were removed, leaving {counts.get('screened', 0):,} reports. "
            f"Title and abstract screening excluded {counts.get('abstract_excluded', 0):,} reports "
            f"({db.get('abstract_excluded', 0):,} from database searches, "
            f"{oth.get('abstract_excluded', 0):,} from other methods). Of the "
            f"{counts.get('fulltext_assessed', 0):,} reports assessed at full text, "
            f"{counts.get('fulltext_excluded', 0):,} were excluded ({_excl_types_txt(counts)}), and "
            f"{counts.get('included', 0):,} studies were included in the review.")
        prisma_sec = {"heading": "Study selection", "paragraphs": [sel_txt], "tables": []}
        if fig:
            prisma_sec["figures"] = [{"title": "PRISMA 2020 Flow Diagram", "path": fig}]
        results.append(prisma_sec)
    else:
        results.append({"heading": "Study selection", "paragraphs": [no_prisma]})

    desc_tables = _apa_descriptive_tables(descriptives, records, rows) \
        + _apa_moderator_descriptives(moderator_names, _pool_studies)
    characteristics = (
        f"The analysis of “{spec_label}” ({excl_label}) comprised {size_txt}.")
    if counts:
        characteristics += (
            " These are the studies with at least one poolable eligible contrast for this "
            f"specification, not all {counts.get('included', 0):,} studies included in the "
            "review.")
    if records:
        characteristics += (
            f" The study characteristics below describe {len(records):,} coded experiments of "
            f"{len({r.get('_key') for r in records}):,} of these studies.")
        if layer == "sdt":
            characteristics += (" They cover all coded experiments of those studies, including "
                                "any that did not contribute data to this analysis.")
    results.append({"heading": "Study characteristics", "paragraphs": [characteristics],
                    "tables": desc_tables})

    # ---------------- synthesis ----------------
    synth_tables, synth_paras = [], []
    bayes_tables, bayes_paras = [], []
    if want_bayes:
        bp = _bayes_three_level([r["effect"] for r in rows], [r["var"] for r in rows],
                                [r.get("cluster_id") or r.get("study_key") for r in rows],
                                [r.get("study_key") for r in rows],
                                mu_sd=mu_sd, tau_sd=tau_sd, tau_prior=tau_prior, bf=True)
        if bp:
            bayes_tables.append({
                "title": "Bayesian Three-Level Random-Effects Estimate",
                "columns": ["k", "Studies", "Estimate", "95% CrI", "τ (total)", "τ study",
                            "τ experiment", "τ contrast", "BF₁₀ (effect)",
                            "BF₀₁ (τ study = 0)", "BF₀₁ (τ = 0)"],
                "rows": [{"k": _n(len(rows)), "Studies": _n(len(_pool_studies)),
                          "Estimate": _ap_num(bp["est"]), "95% CrI": _ap_ci(bp["lo"], bp["hi"]),
                          "τ (total)": _ap_num(bp["tau"], 3),
                          "τ study": _ap_num(bp.get("tau_study"), 3),
                          "τ experiment": _ap_num(bp.get("tau_experiment"), 3),
                          "τ contrast": _ap_num(bp.get("tau_contrast"), 3),
                          "BF₁₀ (effect)": _bf_text(bp.get("bf10")),
                          "BF₀₁ (τ study = 0)": _bf_text(bp.get("bf01_study")),
                          "BF₀₁ (τ = 0)": _bf_text(bp.get("bf01_tau0"))}],
                "note": f"Priors: μ ~ N(0, {mu_sd:g}²); τ ~ {tau_prior}({tau_sd:g}) at each of "
                        "the three levels. CrI = credible interval. Contrasts are nested in "
                        "experiments in studies; τ (total) is the posterior mean of "
                        "√(τ²study + τ²experiment + τ²contrast); a dash marks a level the data "
                        "cannot separate. BF₀₁ (τ study = 0) tests no between-study "
                        "heterogeneity with the other levels estimated (the heterogeneity "
                        "Bayes factor reported in the text); BF₀₁ (τ = 0) tests all standard "
                        "deviations = 0."})
            _bf_study = bp.get("bf01_study")
            bayes_paras.append(
                ("The posterior mean of " + ("the pooled effect on discrimination (Hedges' g)"
                                             if layer == "sdt" else
                                             "the pooled standardised effect")
                 + f" was {_ap_num(bp['est'])}, 95% CrI {_ap_ci(bp['lo'], bp['hi'])}, with "
                   f"total τ = {_ap_num(bp['tau'], 3)} (Bayesian three-level model; {size_txt})."
                 + (f" The Bayes factor for no between-study heterogeneity was BF₀₁ = "
                    f"{_bf_text(_bf_study)}." if _bf_study is not None else "")))
    if want_freq:
        if "pooled_freq" in analyses:
            two, cl = freq["two"], freq["cluster"]
            dl = freq["dl"]
            rve_df = dep.get("rve_df")
            table = []

            def line(name, est, se, lo, hi, p):
                table.append({"Model": name, "k": _n(freq["k"]),
                              "Studies": _n(freq["n_studies"]),
                              "Estimate": _ap_num(est), "SE": _ap_num(se, 3),
                              "95% CI": _ap_ci(lo, hi), "p": _ap_p(p)})

            line("Multilevel (REML)", dep.get("three_est"), dep.get("three_se"),
                 dep.get("three_lo"), dep.get("three_hi"),
                 _z_p(dep.get("three_est"), dep.get("three_se")))
            try:
                t = abs(float(dep.get("rve_est")) / float(dep.get("rve_se")))
                rve_p = 2.0 * _t_sf(t, float(rve_df))
            except (TypeError, ValueError, ZeroDivisionError):
                rve_p = math.nan
            line(f"RVE, correlated effects, CR2 (df = {_ap_num(rve_df, 1)})", dep.get("rve_est"),
                 dep.get("rve_se"), dep.get("rve_lo"), dep.get("rve_hi"), rve_p)
            line("DerSimonian–Laird", dl["est"], dl["se"], dl["lo"], dl["hi"],
                 _z_p(dl["est"], dl["se"]))
            line("Two-stage (study means, then DerSimonian–Laird)", two["est"], two["se"],
                 two["lo"], two["hi"], _z_p(two["est"], two["se"]))
            line("Fixed effect, study-clustered (CR1)", cl["est"], cl["se"], cl["lo"], cl["hi"],
                 _z_p(cl["est"], cl["se"]))
            note = ("The multilevel model is the primary estimate. RVE = robust variance "
                    f"estimation, clustered on {cluster_txt}. DerSimonian–Laird treats all "
                    "contrasts as independent. SE = standard error; CI = confidence interval.")
            try:
                if float(rve_df) < 4:
                    note += (" With fewer than 4 degrees of freedom the RVE interval is not "
                             "trustworthy (Tipton, 2015).")
            except (TypeError, ValueError):
                pass
            if not dep.get("three_converged", True):
                note += " The REML estimation of the multilevel model did not converge."
            synth_tables.append({
                "title": "Pooled Effect Estimates (Frequentist)",
                "columns": ["Model", "k", "Studies", "Estimate", "SE", "95% CI", "p"],
                "rows": table, "note": note})
            if math.isfinite(float(dep.get("three_est", math.nan))):
                lead = (f"The pooled intervention effect on discrimination was "
                        f"g = {_ap_num(dep['three_est'])}" if layer == "sdt" else
                        f"The pooled standardised effect was {_ap_num(dep['three_est'])}")
                synth_paras.append(
                    f"{lead}, SE = {_ap_num(dep.get('three_se'), 3)}, 95% CI "
                    f"{_ap_ci(dep.get('three_lo'), dep.get('three_hi'))}, "
                    f"{_p_text(_z_p(dep['three_est'], dep.get('three_se')))} (multilevel model; "
                    f"{size_txt}). The robust variance estimate was "
                    f"{_ap_num(dep.get('rve_est'))}, 95% CI "
                    f"{_ap_ci(dep.get('rve_lo'), dep.get('rve_hi'))}, and the DerSimonian–Laird "
                    f"estimate {_ap_num(dl['est'])}, 95% CI {_ap_ci(dl['lo'], dl['hi'])}.")
                extra = _sdt_additional(rows) if layer == "sdt" else []
                if extra:
                    synth_paras.append(
                        "Additional measures of the same contrasts (multilevel model, "
                        "intervention minus control): " + "; ".join(
                            f"{name} {_ap_num(p['three_est'])}, 95% CI "
                            f"{_ap_ci(p['three_lo'], p['three_hi'])}" for name, p in extra)
                        + ". A positive c means more conservative responding.")
        if "heterogeneity" in analyses:
            var = freq["variance"]
            q = _dl_full([r["effect"] for r in rows], [r["var"] for r in rows])["q"]
            df_q = len(rows) - 1
            if df_q > 0:
                synth_paras.append(
                    f"Heterogeneity was Q({df_q:,}) = {q:,.2f}, {_p_text(_chi2_sf(q, df_q))}, "
                    f"with a total between-effect variance of τ² = "
                    f"{_ap_num(var['tau2_total'], 3)} and I² = "
                    f"{_ap_num(var['total_i2'], 1)}% (multilevel model).")
            rows_ = [{"Level": x["level"], "Source of variance": x["label"],
                      "Variance": _ap_num(x["var"], 4) if x["estimated"] else "0 (fixed)",
                      "% of total": _ap_num(x["share"], 1)} for x in var["levels"]]
            note = ("Components of the multilevel random-effects model (restricted maximum "
                    "likelihood). Level 1 is the typical sampling variance (Higgins & Thompson, "
                    "2002), not an estimated parameter. The percentages of Levels 2–4 are the "
                    f"I² of each level and add up to the total I² of "
                    f"{_ap_num(var['total_i2'], 1)}% (Cheung, 2014; Assink & Wibbelink, 2016).")
            if var["n_split"]:
                note += (f" An experiment with several control arms counts as one {unit} per "
                         f"control arm ({var['n_split']:,} of {var['n_experiments']:,} experiments).")
            if not all(x["estimated"] for x in var["levels"]):
                note += (" 0 (fixed) = the data cannot separate this component from the level "
                         "above, so the model fixes it at zero.")
            synth_tables.append({
                "title": "Variance Decomposition of the Multilevel Model (Four Levels Including "
                         "Sampling Error)",
                "columns": ["Level", "Source of variance", "Variance", "% of total"],
                "rows": rows_, "note": note})
            share = {x["key"]: _ap_num(x["share"], 1) for x in var["levels"]}
            synth_paras.append(
                f"Of the total variance, {share['sampling']}% was sampling error, "
                f"{share['effect']}% lay between contrasts within one {unit}, "
                f"{share['cluster']}% between {unit}s within a study and {share['study']}% "
                f"between studies.")
    if model == "bayes":
        synth_tables[:0], synth_paras[:0] = bayes_tables, bayes_paras
    else:
        synth_tables += bayes_tables
        synth_paras += bayes_paras
    # Bayes-appropriate small-study-effect analysis: the frequentist Egger/PET
    # battery is not a Bayesian procedure, so the report carries the Bayesian
    # analogue (meta-regression of the effect on its SE).
    if want_bayes and "bias" in analyses and layer != "sdt" and use_stored:
        _, bpb = _sel_rows(os.path.join(S.ROOT, "temp", "pb_bayes_pooled.csv"),
                           layer, spec, exclusions)
        if bpb and _ap_num(bpb[0].get("bayes_egger_slope")) != "–":
            b0 = bpb[0]
            slope_ci = _ap_ci(b0.get("bayes_egger_slope_lo"), b0.get("bayes_egger_slope_hi"))
            synth_tables.append({
                "title": "Bayesian Small-Study-Effect Analysis",
                "columns": ["Term", "Estimate", "95% CrI"],
                "rows": [
                    {"Term": "PET (intercept of the regression on SE)",
                     "Estimate": _ap_num(b0.get("bayes_pet_intercept")),
                     "95% CrI": _ap_ci(b0.get("bayes_pet_lo"), b0.get("bayes_pet_hi"))},
                    {"Term": "Egger asymmetry (slope on SE)",
                     "Estimate": _ap_num(b0.get("bayes_egger_slope")), "95% CrI": slope_ci}],
                "note": f"Bayesian three-level meta-regression of the effect on its standard error with the "
                        f"default priors of the analysis pipeline (k = {_n(b0.get('k'))}). "
                        f"Posterior probability of a positive slope: "
                        f"{_ap_bounded(b0.get('bayes_egger_slope_p_pos'), 3)}."})
            synth_paras.append(
                f"A Bayesian three-level meta-regression of the effect on its standard error gave an "
                f"intercept (PET) of {_ap_num(b0.get('bayes_pet_intercept'))} and a slope of "
                f"{_ap_num(b0.get('bayes_egger_slope'))}, 95% CrI {slope_ci}.")
    results.append({"heading": "Synthesis of effects", "paragraphs": synth_paras,
                    "tables": synth_tables})

    # ---------------- subgroups, sensitivity, moderators ----------------
    sub_tables, sub_paras = [], []
    dl_note = ("DerSimonian–Laird random effects per subset; contrasts are treated as "
               "independent.")

    def stored(name):
        return _sel_rows(os.path.join(S.ROOT, "temp", name), layer, spec, exclusions)[1]

    def est_ci(r):
        return {"Estimate": _ap_num(r.get("est")), "95% CI": _ap_ci(r.get("lo"), r.get("hi"))}

    # The pipeline's robustness tables are only quoted when they describe the
    # same rows as this report; otherwise the report says what it left out.
    _stored_sections = [("domain", "outcome domain"), ("intervention", "intervention type"),
                        ("data_available", "primary-data availability"),
                        ("metric", "effect-size metric"), ("r_sensitivity", "pretest correlation"),
                        ("one_sided", "one-sided stand-ins"),
                        ("non_randomised", "non-randomised designs"),
                        ("quality", "studies with a quality concern"),
                        ("family", "report families"),
                        ("exclusions", "author exclusions"), ("leave_one_out", "leave-one-out"),
                        ("bias", "publication bias")]
    omitted = [label for key, label in _stored_sections
               if key in analyses and not use_stored and not (key == "domain" and domain_ok)]

    if "domain" in analyses and domain_ok:
        t = [dict({"Outcome domain": _level_label("dv_domain", r.get("dv_domain")), "k": _n(r.get("k")),
                   "Studies": _n(r.get("n_studies"))}, **est_ci(r))
             for r in stored("pb_domain.csv")
             if scope != "restricted" or r.get("dv_domain") in SUSCEPTIBILITY]
        if t:
            sub_tables.append({"title": "Pooled Effects by Outcome Domain",
                               "columns": ["Outcome domain", "k", "Studies", "Estimate", "95% CI"],
                               "rows": t, "note": dl_note})
    if "intervention" in analyses and use_stored:
        t = [dict({"Intervention type": r.get("intervention_type"), "k": _n(r.get("k")),
                   "Studies": _n(r.get("n_studies"))}, **est_ci(r))
             for r in stored("pb_intervention_type.csv")]
        if t:
            sub_tables.append({
                "title": "Pooled Effects by Intervention Type",
                "columns": ["Intervention type", "k", "Studies", "Estimate", "95% CI"], "rows": t,
                "note": dl_note + " An experiment with several intervention types counts under "
                                  "each, so these counts add up to more than the total."})
    if "data_available" in analyses and use_stored:
        t = [dict({"Level": r.get("level_label"), "k": _n(r.get("k"))},
                  **dict(est_ci(r), p=_ap_p(r.get("p")) if r.get("p") not in (None, "") else ""))
             for r in stored("pb_moderator.csv")]
        if t:
            sub_tables.append({
                "title": "Pooled Effects by Primary-Data Availability",
                "columns": ["Level", "k", "Estimate", "95% CI", "p"], "rows": t,
                "note": dl_note + " The difference is the slope of a separate three-level "
                                  "meta-regression (REML; contrasts in experiments in studies, "
                                  "model-based standard errors, z test), so it need not equal the "
                                  "difference of the two pooled values."})
    if "metric" in analyses and use_stored:
        t = [dict({"Metric family": _apa_metric(r.get("metric")), "k": _n(r.get("k"))}, **est_ci(r))
             for r in stored("pb_metric_family.csv")]
        if t:
            sub_tables.append({"title": "Pooled Effects by Effect-Size Metric Family",
                               "columns": ["Metric family", "k", "Estimate", "95% CI"], "rows": t,
                               "note": dl_note})
    if "r_sensitivity" in analyses and layer == "meta" and use_stored and spec.startswith("did"):
        with_r = [r for r in stored("pb_r_sensitivity.csv") if r.get("r_used") not in (None, "")]
        if len({r.get("r_used") for r in with_r}) > 1:
            t = [dict({"r": _ap_bounded(r.get("r_used"), 1), "k": _n(r.get("k"))}, **est_ci(r))
                 for r in with_r]
            sub_tables.append({"title": "Sensitivity to the Assumed Pretest–Posttest Correlation",
                               "columns": ["r", "k", "Estimate", "95% CI"], "rows": t,
                               "note": dl_note + " The primary value is " + _R_DEFAULT_TEXT
                                       + ". The variances of derived differences in differences "
                                         "and the contrasts converted from a change-score or "
                                         "model residual standard deviation depend on r; studies "
                                         "with their own coded value keep it."})
        else:
            sub_paras.append("Sensitivity to the assumed pretest–posttest correlation is not "
                             "reported: the stored tables hold only one value of r.")
    if "one_sided" in analyses and layer == "meta" and use_stored:
        both = stored("pb_one_sided_sensitivity.csv")
        if len({r.get("scenario") for r in both}) > 1:
            t = [dict({"Reading of the primary question": r.get("scenario"), "k": _n(r.get("k")),
                       "Studies": _n(r.get("n_studies")), "Stand-ins": _n(r.get("n_stand_in"))},
                      **est_ci(r)) for r in both]
            sub_tables.append({
                "title": "Sensitivity to One-Sided Stand-Ins",
                "columns": ["Reading of the primary question", "k", "Studies", "Stand-ins",
                            "Estimate", "95% CI"], "rows": t,
                "note": dl_note + " A comparison measured only on true or only on false items "
                                  "stands in for the combined index (a discernment difference, "
                                  "d', an overall accuracy) when it has neither a combined index "
                                  "nor a true/false pair; the second line leaves those "
                                  "comparisons out."})
        else:
            sub_paras.append("Sensitivity to one-sided stand-ins is not reported: the stored "
                             "tables hold only one reading of the primary question.")
    if "non_randomised" in analyses and layer == "meta" and use_stored:
        both = stored("pb_non_randomised_sensitivity.csv")
        if len({r.get("scenario") for r in both}) > 1:
            t = [dict({"Reading of the primary question": r.get("scenario"), "k": _n(r.get("k")),
                       "Studies": _n(r.get("n_studies")),
                       "Non-randomised": _n(r.get("n_non_randomised"))}, **est_ci(r)) for r in both]
            sub_tables.append({
                "title": "Sensitivity to Non-Randomised Designs",
                "columns": ["Reading of the primary question", "k", "Studies", "Non-randomised",
                            "Estimate", "95% CI"], "rows": t,
                "note": dl_note + " Non-randomised designs (quasi-experimental and self-selected "
                                  "assignment) are kept in the primary analysis; the second line "
                                  "leaves them out. Experiments coded as individually or "
                                  "cluster-randomised, not reported or not coded stay in both."})
        else:
            sub_paras.append("Sensitivity to non-randomised designs is not reported: the stored "
                             "tables hold only one reading of the primary question.")
    if "quality" in analyses and layer == "meta" and use_stored:
        both = stored("pb_quality_sensitivity.csv")
        if len({r.get("scenario") for r in both}) > 1:
            t = [dict({"Reading of the primary question": r.get("scenario"), "k": _n(r.get("k")),
                       "Studies": _n(r.get("n_studies")),
                       "With a concern": _n(r.get("n_quality_concern"))}, **est_ci(r)) for r in both]
            sub_tables.append({
                "title": "Sensitivity to Studies With a Quality Concern",
                "columns": ["Reading of the primary question", "k", "Studies", "With a concern",
                            "Estimate", "95% CI"], "rows": t,
                "note": dl_note + " A study marked with a quality concern (a doubt about its data "
                                  "or reporting that the coding cannot express) is kept in the "
                                  "primary analysis; the second line leaves it out."})
        else:
            sub_paras.append("Sensitivity to studies with a quality concern is not reported: the "
                             "stored tables hold only one reading of the primary question.")
    if "family" in analyses and layer == "meta" and use_stored:
        rows_f = stored("pb_family_sensitivity.csv")
        for fam_name in sorted({r.get("family") for r in rows_f if r.get("family")}):
            mine = [r for r in rows_f if r.get("family") == fam_name]
            if len({r.get("scenario") for r in mine}) > 1:
                t = [dict({"Reading of the primary question": r.get("scenario"), "k": _n(r.get("k")),
                           "Studies": _n(r.get("n_studies")),
                           "In the family": _n(r.get("n_family"))}, **est_ci(r)) for r in mine]
                why = (f" The {fam_name} have pretest standard deviations near the floor, which makes "
                       "their standardised change very large: they are kept in the primary analysis; "
                       "the second line leaves them out."
                       if fam_name in SE.SENSITIVITY_STUDY_SETS else
                       f" The reports of the {fam_name} are one trial: the primary analysis keeps one "
                       "report of it; the second line leaves the whole family out.")
                sub_tables.append({
                    "title": f"Sensitivity Without the {fam_name}",
                    "columns": ["Reading of the primary question", "k", "Studies", "In the family",
                                "Estimate", "95% CI"], "rows": t,
                    "note": dl_note + why})
    if "exclusions" in analyses and use_stored:
        # one stored row compares both settings
        t = [{"k (applied)": _n(r.get("on_k")), "Estimate (applied)": _ap_num(r.get("on_est")),
              "k (ignored)": _n(r.get("off_k")), "Estimate (ignored)": _ap_num(r.get("off_est")),
              "Change": _ap_num(r.get("delta_off_minus_on"))}
             for r in stored("pb_exclusions_onoff.csv")]
        if t:
            sub_tables.append({
                "title": "Author Exclusions Applied Versus Ignored",
                "columns": ["k (applied)", "Estimate (applied)", "k (ignored)",
                            "Estimate (ignored)", "Change"], "rows": t,
                "note": "DerSimonian–Laird estimates. " + (
                    "The exclusion rules were re-applied to the participant data."
                    if layer == "sdt" else
                    "Ignoring exclusions recomputes an effect from the participant data where "
                    "the coded contrast could be matched; other contrasts keep the coded value.")})

    _cat = _moderator_catalog()
    kind_of = _cat["kinds"]
    label_of = {m["name"]: m.get("label", m["name"]) for m in _cat["moderators"]}
    mod_figures = []
    # Bookkeeping for the export's own verification: which selected moderators
    # produced a subgroup table, which produced a figure, and which were
    # skipped (no fitted model, or no estimated levels to draw).
    mod_audit = {"fitted": [], "figure": [], "skipped_no_fit": {},
                 "skipped_empty_figure": []}
    cols = (["Term", "k", "Post. mean", "95% CrI", "BF₁₀", "P(β > 0)"]
            if model == "bayes" else ["Term", "k", "Estimate", "SE", "95% CI", "z", "p"])
    for name in moderator_names:
        label = label_of.get(name, name)
        kind = kind_of.get(name, "categorical")
        try:
            fit, kept = _apa_moderator(name, label, kind, rows, model, priors)
        except Exception:
            fit, kept = None, []
        if not fit:
            mod_audit["skipped_no_fit"][name] = (
                "too few contrasts carry this moderator" if len(kept) < 6 else
                "the two-level design could not be fitted "
                "(fewer studies than moderator levels)")
            sub_paras.append(f"No model could be fitted for {label}: too few contrasts or "
                             "studies carry the moderator.")
            continue
        sub_tables.append({"title": fit["title"], "columns": cols, "rows": fit["rows"],
                           "note": _model_note(fit)})
        mod_audit["fitted"].append(name)
        # One figure per moderator, drawn by the SAME shared machinery the
        # Analysis tab's moderator panel uses (per-level pooled forest for
        # categorical/binary moderators, bubble plot for continuous ones), on
        # the rows the table was fitted on — so the figure's levels are the
        # model's disclosed levels, never a silent uncapped enumeration and
        # never a DV-type forest fallback.  A moderator whose levels have no
        # finite estimates is skipped rather than emitted as an empty figure,
        # and a figure error must not take the export down.
        try:
            _le = _moderator_level_effects(kept, [name], kind_of, model)
            _fgs = _moderator_figures(kept, [name], kind_of, _le)
            # freshly drawn into the transient folder; an older file of the same
            # name in Results/figures must not be embedded instead
            _p = _figure_path(_fgs[0]["file"]) if _fgs else None
            if _p and os.path.isfile(_p):
                mod_figures.append({
                    "title": f"Effects by {label}", "path": _p,
                    "note": ("Each point is one contrast; the line is a weighted least-squares "
                             "fit with inverse sampling-variance weights."
                             if kind == "continuous" else
                             ("Posterior means with 95% credible intervals per level, from a "
                              "separate three-level model for each level." if model == "bayes" else
                              "DerSimonian–Laird estimates with 95% confidence intervals per "
                              "level; contrasts are treated as independent.")
                             + " These are descriptive and differ from the regression "
                               "coefficients.")})
                mod_audit["figure"].append(name)
            else:
                mod_audit["skipped_empty_figure"].append(name)
        except Exception:
            mod_audit["skipped_empty_figure"].append(name)
    if len(moderator_names) > 1:
        comb = _apa_combined_moderators(moderator_names, apa_interactions, rows, model, priors,
                                        kind_of)
        if comb:
            note = _model_note(comb)
            if comb.get("dropped_terms"):
                note += " Dropped collinear term(s): " + "; ".join(comb["dropped_terms"]) + "."
            sub_tables.append({"title": comb["title"], "columns": cols, "rows": comb["rows"],
                               "note": note})
            sub_paras.append(f"A combined model with all {len(moderator_names)} selected "
                             "moderators was also fitted.")
    if "leave_one_out" in analyses and use_stored:
        _loo_cols, loo_rows = _loo_summary(layer, spec, exclusions)
        if loo_rows:
            # the study lists are long, so they go in the note and the table stays legible
            dash = "\u2014"
            lists = " ".join(
                "{unit} \u2013 influential omissions: {infl}; largest changes: {top}.".format(
                    unit=r["Unit"], top=r["Most extreme LOO"],
                    infl="none" if r["Influential studies"] == dash else r["Influential studies"])
                for r in loo_rows)
            sub_tables.append({
                "title": "Leave-One-Out Influence",
                "columns": ["Omitted unit", "Omissions", "Full estimate", "Mean", "Minimum",
                            "Maximum"],
                "rows": [{"Omitted unit": r["Unit"], "Omissions": _n(r["k"]),
                          "Full estimate": r["Full estimate"], "Mean": r["Mean LOO"],
                          "Minimum": r["Min LOO"], "Maximum": r["Max LOO"]} for r in loo_rows],
                "note": "Each omission leaves out one contrast or one study and re-estimates "
                        "the DerSimonian\u2013Laird model. An omission is influential when the "
                        "95% CI without it excludes the full estimate. Values in parentheses "
                        "are the change of the estimate. " + lists})
    if sub_tables or sub_paras:
        results.append({"heading": "Subgroup, sensitivity and moderator analyses",
                        "paragraphs": sub_paras, "tables": sub_tables})

    if "bias" in analyses and layer == "sdt" and use_stored:
        # For the SDT layer the meta publication-bias battery is not meaningful;
        # report the additional measures and the components instead
        # (Hedges' g is already the pooled effect in the synthesis table).
        comps = stored("pb_sdt_components.csv")
        if comps:
            t = [dict({"Component": c.get("component"), "k": _n(c.get("k")),
                       "Studies": _n(c.get("n_studies"))}, **est_ci(c)) for c in comps]
            para = ("These measures are additional to the pooled Hedges' g. "
                    "Table values are intervention-minus-control differences. The difference on "
                    "the 0–1 scale is the change in belief in true minus belief in false items. "
                    "d′ is the signal-detection measure of the same ability. The true score is "
                    "the mean outcome on true items and the fake score the mean outcome on false "
                    "items, both on a 0–1 scale on which higher is correct (for false items: "
                    "more rejection). The response bias is criterion c = −0.5[z(HR) + "
                    "z(FAR)]; a positive difference means more conservative responding.")
            results.append({
                "heading": "Additional measures and components", "paragraphs": [para],
                "tables": [{"title": "Additional Measures: 0–1 Difference, d′, Response Bias and "
                                     "Component Scores",
                            "columns": ["Component", "k", "Studies", "Estimate", "95% CI"],
                            "rows": t, "note": "Multilevel (REML) estimates."}]})
    elif "bias" in analyses and layer != "sdt" and use_stored:
        bias_rows = stored("pb_publication_bias.csv")
        if bias_rows:
            results.append(_bias_section(bias_rows[0]))

    if omitted:
        why = ("the report is restricted to a subgroup or to susceptibility outcomes and the "
               "stored tables cover the whole specification" if stored_ok else
               "the stored tables do not match the current rows of this specification "
               "(recompute the analysis, or they are not built for this specification)")
        results.append({"heading": "Analyses not reported", "paragraphs": [
            f"The following analyses are not reported because {why}: " + ", ".join(omitted)
            + "."]})

    # (Inter-rater reliability is reported once, in the Method above — not here.)

    if "figures" in analyses:
        figs = _figure_index()
        forest = [f for f in figs if f.get("ext") == ".png" and f.get("kind") == "forest"
                  and f.get("layer") == layer and f.get("spec") == spec] if use_stored else []
        section = {"heading": "Figures", "paragraphs": [], "tables": [], "figures": []}
        for f in forest[:1]:
            p = os.path.join(_figures_dir(), f["stem"] + ".png")
            if os.path.isfile(p):
                section["figures"].append({"title": f"Forest Plot: {spec_label}", "path": p})
        # One figure for EACH moderator that was included (never a DV-type fallback).
        section["figures"] += mod_figures
        if section["figures"]:
            results.append(section)

    generated = datetime.now().strftime("%Y-%m-%d %H:%M")
    ctx = {
        "title": "Methods and Results",
        "generated": generated,
        "priors": priors,
        "methods": methods,
        "results": results,
        "references": sorted((_REFERENCES[k] for k in refs), key=str.lower),
        "_table_no": 1, "_figure_no": 1,
        "prisma": counts,
        "layer": layer, "spec": spec, "exclusions": exclusions, "model": model,
        "_moderator_audit": mod_audit,
    }
    return ctx


def _bias_section(r):
    """The publication-bias paragraph and table of one stored row."""
    k = int(float(r.get("k") or 0))
    df = max(0, k - 2)
    side = str(r.get("tf_side") or "")
    where = "above" if side.startswith("right") else "below" if side.startswith("left") else ""
    try:
        k0 = int(float(r.get("tf_k0")))
    except (TypeError, ValueError):
        k0 = None
    prefer = r.get("pet_peese_prefer") or "–"
    adjusted = (f"{_ap_num(r.get('pet_peese_est'))}, 95% CI "
                f"{_ap_ci(r.get('pet_peese_lo'), r.get('pet_peese_hi'))}")
    text = [
        f"In Egger's regression the slope of the effect on its standard error was b = "
        f"{_ap_num(r.get('egger_slope'))}, SE = {_ap_num(r.get('egger_slope_se'), 3)}, "
        f"t({df:,}) = {_ap_num(r.get('egger_slope_t'))}, {_p_text(r.get('egger_slope_p'))}. The "
        f"PET intercept was {_ap_num(r.get('egger_intercept'))}, "
        f"{_p_text(r.get('egger_p'))}, so the {prefer} estimate applies: {adjusted}."]
    if k0 is not None:
        text.append(
            f"Trim-and-fill imputed k₀ = {k0:,} effects"
            + (f" {where} the pooled estimate" if k0 and where else "")
            + f", giving an adjusted DerSimonian–Laird estimate of {_ap_num(r.get('tf_adj_est'))}, "
              f"95% CI {_ap_ci(r.get('tf_adj_lo'), r.get('tf_adj_hi'))}.")
    if r.get("pcurve_status") == "ok":
        text.append(
            f"Of the {_n(r.get('pc_n_sig'))} effects with p < .05, "
            f"{_ap_num(100 * float(r.get('pc_prop_below_025')), 1)}% had p < .025 (binomial test "
            f"of right skew, {_p_text(r.get('pc_p_right_skew'))}).")
    else:
        text.append("The p-curve was not assessed (too few significant effects).")
    table = [
        {"Analysis": "Egger asymmetry (slope on SE)", "Estimate": _ap_num(r.get("egger_slope")),
         "SE": _ap_num(r.get("egger_slope_se"), 3), "95% CI": "",
         "Statistic": f"t({df:,}) = {_ap_num(r.get('egger_slope_t'))}",
         "p": _ap_p(r.get("egger_slope_p"))},
        {"Analysis": "PET (intercept)", "Estimate": _ap_num(r.get("egger_intercept")),
         "SE": _ap_num(r.get("egger_se"), 3), "95% CI": "",
         "Statistic": f"t({df:,}) = {_ap_num(r.get('egger_t'))}", "p": _ap_p(r.get("egger_p"))},
        {"Analysis": "PEESE (intercept)", "Estimate": _ap_num(r.get("peese")), "SE": "",
         "95% CI": "", "Statistic": "", "p": _ap_p(r.get("peese_p"))},
        {"Analysis": "Trim-and-fill (adjusted)", "Estimate": _ap_num(r.get("tf_adj_est")),
         "SE": "", "95% CI": _ap_ci(r.get("tf_adj_lo"), r.get("tf_adj_hi")),
         "Statistic": "" if k0 is None else f"k₀ = {k0:,}", "p": ""},
    ]
    return {"heading": "Publication bias", "paragraphs": [" ".join(text)], "tables": [{
        "title": "Publication-Bias Analyses",
        "columns": ["Analysis", "Estimate", "SE", "95% CI", "Statistic", "p"], "rows": table,
        "note": f"k = {k:,} contrasts, treated as independent. PET = precision-effect test; "
                "PEESE = precision-effect estimate with standard error."}]}

@bp.get("/api/analysis/prisma.png")
def api_analysis_prisma_png():
    path = _prisma_figure()
    if not path or not os.path.isfile(path):
        abort(404)
    return send_file(path, mimetype="image/png", download_name="prisma.png", max_age=0)

@bp.get("/api/analysis/prisma/counts")
def api_analysis_prisma_counts():
    """The PRISMA flow numbers behind the diagram, each labelled.

    The UI shows these next to the figure so the populations can never be
    confused: records identified (all master rows), deduplicated reports,
    screening-included studies (the PRISMA "studies included" box), the
    coded-but-excluded-at-full-text branch (coded papers carrying a
    full-text exclusion, with the criterion breakdown), and the coded-papers
    count (a different, larger corpus by design).  Cached with the diagram
    (same master stamp + counts version).
    """
    counts = _prisma_counts()
    if not counts:
        return jsonify({"available": False,
                        "error": "master_dataset.xlsx not found or unreadable"})
    tracks = counts.get("tracks") or {}
    db = tracks.get("database") or {}
    oth = tracks.get("other") or {}
    return jsonify({
        "available": True,
        "master": "master_dataset.xlsx",
        "records_identified": counts.get("total", 0),
        "database_records": db.get("records", 0),
        "other_records": oth.get("records", 0),
        "other_sources": oth.get("sources") or {},
        "duplicates_removed": counts.get("duplicates", 0),
        "reports": counts.get("screened", 0),
        "abstract_excluded": counts.get("abstract_excluded", 0),
        "fulltext_assessed": counts.get("fulltext_assessed", 0),
        "fulltext_excluded": counts.get("fulltext_excluded", 0),
        "included_studies": counts.get("included", 0),
        # the excluded branch of the flow: coded papers carrying a full-text
        # exclusion (union of the coding criterion field and the agreed
        # screening file), with the C1-C4 breakdown for the caption.
        "coded_excluded_at_fulltext": counts.get("coded_excluded", 0),
        "coded_excluded_by_criterion": counts.get("coded_excluded_reasons") or {},
        "coded_excluded_detail": counts.get("coded_excluded_detail") or {},
        "included_records": counts.get("included_records", 0),
        "duplicate_included_records": counts.get("duplicate_reports", 0),
        "coded_papers": counts.get("coded", 0),
    })

@bp.post("/api/analysis/apa")
def api_analysis_apa():
    payload = request.get_json(force=True, silent=True) or {}
    try:
        ctx = _apa_context(payload)
    except Exception as e:  # noqa: BLE001
        return jsonify({"ok": False, "error": str(e)}), 500
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    os.makedirs(S.TEMP, exist_ok=True)
    docx_path = os.path.join(S.TEMP, f"analysis_report_{stamp}.docx")
    built = _APA.build_docx(ctx, docx_path)
    fmt = (payload.get("format") or "docx").strip().lower()
    if fmt == "md" or built is None:
        md = _APA.build_markdown(ctx)
        md_path = os.path.join(S.TEMP, f"analysis_report_{stamp}.md")
        with open(md_path, "w", encoding="utf-8") as fh:
            fh.write(md)
        return send_file(md_path, mimetype="text/markdown",
                         download_name=f"analysis_report_{stamp}.md", as_attachment=True)
    return send_file(built, mimetype="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                     download_name=f"analysis_report_{stamp}.docx", as_attachment=True)
