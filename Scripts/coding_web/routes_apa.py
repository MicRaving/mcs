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
from agreement_lib import _LABEL_MAX_LEVELS, _agreement_index, _field_case_map, gwet_ac
from analysis_lib import SUSCEPTIBILITY, _APA_LAYER, _APA_SPEC, _apply_study_filter, _apa_domain, _apa_metric, _apa_spec, _bayes_rows, _CONTRAST_NAMES, _figure_index, _figure_path, _figures_dir, _human_mod_label, _level_cap, _loo_summary, _mod_label, _moderator_catalog, _moderator_figures, _moderator_level_effects, _mods_for_row, _pooled_for, _pool_rows, _sel_rows, _spec_rows_for, _study_moderators
from statslib import _bayes_meta, _bayes_pool, _dl_pool, _mat_inv, _resolve_bayes_priors, _study_level, _t_ppf, _t_sf, _two_level_components, _wls_cluster, typical_variance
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
    return f"{f:.{d}f}"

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
_PRISMA_COUNTS_VERSION = 3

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
    """The files the PRISMA count is derived from.

    The canonical counter (``prisma_report``) resolves its paths at import
    time, and the track split reads ``S.ROOT``'s master explicitly; both are
    inputs, so both are stamped.  Mirrors make them different files.
    """
    report_master = getattr(_PR_REPORT, "MASTER", None) if "_PR_REPORT" in globals() else None
    report_agreed = (getattr(_PR_REPORT, "AGREED_FULLTEXT", None)
                     if "_PR_REPORT" in globals() else None)
    report_extraction = (getattr(_PR_REPORT, "EXTRACTION", None)
                         if "_PR_REPORT" in globals() else None)
    return {
        "root": S.ROOT,
        "masters": [report_master, os.path.join(S.ROOT, "master_dataset.xlsx")],
        "agreed": [report_agreed,
                   os.path.join(S.SCREENING or os.path.join(S.ROOT, "Screening"),
                                "fulltext_agreed.json")],
        "extraction": [report_extraction, S.EXTRACTION],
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
        flow = _PRISMA.flow(master_df) if master_df is not None else _PRISMA.flow()
    except Exception:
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
    db = {"records": 0, "identified": 0, "abstract_excluded": 0,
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

def _excl_types_txt(counts, top=8):
    """The actual full-text exclusion reasons (canonical, most frequent first)."""
    r = counts.get("fulltext_reasons") or {}
    if not r:
        return "the named review criteria"
    items = list(r.items())[:top]
    txt = "; ".join(f"{k} (n = {v:,})" for k, v in items)
    extra = len(r) - len(items)
    if extra > 0:
        txt += f"; {extra} further reason(s)"
    return txt


def _coded_excl_txt(counts):
    """The criterion breakdown of the coded-but-excluded branch (C1-C4)."""
    r = counts.get("coded_excluded_reasons") or {}
    if not r:
        return "no criterion recorded"
    return "; ".join(f"{k} (n = {v:,})" for k, v in r.items())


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
        tables.append({"title": "Age group",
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
    if "control" in keys:
        c = dist("control_group_type")
        tables.append({"title": "Control group type",
                       "columns": ["Control type", "Experiments"],
                       "rows": [{"Control type": k, "Experiments": v} for k, v in c.most_common()]})
    if "intervention" in keys:
        c = collections.Counter()
        for r in records:
            for v in set(_values(r.get("Intervention_Type"))):
                if v not in (None, ""):
                    c[_human_mod_label(v)] += 1
        tables.append({"title": "Intervention type (multi-label membership)",
                       "columns": ["Intervention type", "Experiments"],
                       "rows": [{"Intervention type": k, "Experiments": v}
                                for k, v in c.most_common()]})
    if "domains" in keys:
        # the contrasts that are pooled, not every coded outcome of their studies
        c = collections.Counter(_apa_domain(r.get("dv_domain")) or "Not coded"
                                for r in pooled_rows)
        tables.append({"title": "Outcome Domains of the Pooled Contrasts",
                       "columns": ["Outcome domain", "Contrasts"],
                       "rows": [{"Outcome domain": k, "Contrasts": v}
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
            med = ys[len(ys) // 2]
            tables.append({"title": "Publication year",
                           "columns": ["Statistic", "Value"],
                           "rows": [{"Statistic": "Median", "Value": med},
                                    {"Statistic": "Range", "Value": f"{ys[0]}–{ys[-1]}"},
                                    {"Statistic": "k (with year)", "Value": len(ys)}]})
    if "wereid" in keys:
        c = dist("WEIRD_Western")
        tables.append({"title": "Western sample",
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
                "lo": (two["lo"] if two else math.nan),
                "hi": (two["hi"] if two else math.nan)},
        "cluster": {"est": clus_est, "se": clus_se,
                    "lo": clus_est - 1.96 * clus_se if fit else math.nan,
                    "hi": clus_est + 1.96 * clus_se if fit else math.nan},
        "variance": _variance_decomposition(rows, dep, layer),
        "estimand": "intervention-vs-control" if layer == "sdt" else "reported effect",
    }

def _apa_fit_design(y, v, groups, X, terms, model, priors, k_by_term=None):
    """Two-level fit (frequentist or Bayesian) for a prepared design matrix.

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
        bfit = _bayes_meta(st_y, st_X, st_v, mu_sd=mu_sd, tau_sd=tau_sd, tau_prior=tau_prior)
        if not bfit:
            return None
        for a, term in enumerate(terms):
            t = bfit["terms"][a]
            out_rows.append({"Term": term, "k": k_by_term.get(term),
                             "Post. mean": _ap_num(t["estimate"]),
                             "95% CrI": _ap_ci(t["lo"], t["hi"]),
                             "BF₁₀": t["bf10"], "p": _ap_p(t["p"])})
    else:
        fit = fit_re
        if not fit:
            return None
        # One inference convention (D2/H4): t(G-1) with the cluster-robust (CR1)
        # sandwich — no normal-approximation fallback.
        gdf = max(1, int(fit.get("n_studies") or 1) - 1)
        tcrit = _t_ppf(0.975, gdf)
        for a, term in enumerate(terms):
            z = fit["beta"][a] / fit["se"][a] if fit["se"][a] > 0 else float("nan")
            sf = _t_sf(abs(z), gdf) if math.isfinite(z) else None
            p = 2.0 * sf if sf is not None else float("nan")
            lo = fit["beta"][a] - tcrit * fit["se"][a] if tcrit is not None else math.nan
            hi = fit["beta"][a] + tcrit * fit["se"][a] if tcrit is not None else math.nan
            out_rows.append({"Term": term, "k": k_by_term.get(term),
                             "Estimate": _ap_num(fit["beta"][a]),
                             "SE": _ap_num(fit["se"][a]),
                             "95% CI": _ap_ci(lo, hi),
                             "p": _ap_p(p)})
    return {"rows": out_rows, "k": comp["k"], "tau_between": comp["tau2_between"],
            "tau_within": comp["tau2_within"], "model": model,
            "tau2_between": tau2_null, "r2_tau": r2_tau}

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
    note = (f"Between-study τ² = {_ap_num(fit.get('tau_between'), 3)}; "
            f"within-study τ² = {_ap_num(fit.get('tau_within'), 3)}")
    if fit.get("r2_tau") is not None:
        note += f"; R² among τ = {_ap_num(fit['r2_tau'], 2)}"
    if fit.get("centered_at") is not None:
        note += (f"; the continuous moderator was mean-centered "
                 f"(center = {_ap_num(fit['centered_at'], 3)})")
    ref = fit.get("reference_level") or fit.get("reference_levels")
    if ref:
        if isinstance(ref, dict):
            ref = ", ".join(f"{k} = {v}" for k, v in ref.items())
            note += f"; reference level = most common ({ref})"
        else:
            note += f"; reference level = most common ({ref})"
    for sub in (fit.get("substitutions") or []):
        note += (f"; {sub.get('n_studies', 0)} study(ies) with a multi-valued cell "
                 "were assigned their first value")
    ob = fit.get("other_bucket") or fit.get("other_buckets")
    if ob:
        note += "; rare levels are pooled into an explicit Other bucket"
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
        fit = _apa_fit_design(y, v, groups, X, terms, model, priors, k_by_term=k_by_term)
        if not fit:
            return None, data
        fit["title"] = f"Two-level meta-regression: {label}"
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
    fit = _apa_fit_design(y, v, groups, X, terms, model, priors, k_by_term=k_by_term)
    if not fit:
        return None, data
    fit["title"] = f"Two-level meta-regression: {label}"
    fit["reference_level"] = _level_label(moderator, ref)
    if multi_studies:
        fit["substitutions"] = [{
            "moderator": moderator, "n_studies": len(multi_studies),
            "note": "multi-valued studies assigned their first value"}]
    if rest:
        fit["other_bucket"] = f"Other ({len(rest)} levels)"
    return fit, data

def _apa_combined_moderators(names, interactions, rows, model, priors):
    """One combined model with all selected moderators and their interactions.

    Values are resolved as in the single-moderator models (contrast-level fields
    from the effect row, per-intervention overrides otherwise).
    """
    merged = {}
    multi_studies = set()
    for n in names:
        kept, multi = _apa_moderator_rows(n, "categorical", rows)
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
    k_by_term = {t: int(sum(vec)) for _, t, vec in base_cols}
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
    fit = _apa_fit_design(y, v, groups, X, terms, model, priors, k_by_term=k_by_term)
    if not fit:
        return None
    fit["title"] = "Combined moderator model (all selected moderators)"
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
        for key, m in mods.items():
            if key not in studies:
                continue
            for v in set(_values(m.get(n))):
                if v not in (None, ""):
                    c[_mod_label(n, v)] += 1
        if not c:
            continue
        lab = labels.get(n, n)
        tables.append({"title": f"Moderator distribution: {lab}",
                       "columns": [lab, "Studies"],
                       "rows": [{lab: k, "Studies": v} for k, v in c.most_common()]})
    return tables

def _apa_reliability():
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
    per, wsum, acc = [], 0.0, 0.0
    for f in data["fields"]:
        cmap = _field_case_map(data["raters"], f["name"])
        case_ratings, observed = [], set()
        for key, cases in cmap.items():
            for case, vals in cases.items():
                observed.update(vals.values())
                case_ratings.append(list(vals.values()))
        n_multi = sum(1 for v in case_ratings if len(v) >= 2)
        if not n_multi:
            continue
        cats = sorted(observed) if f["multi"] else list(f["levels"]) + sorted(
            v for v in observed if v not in f["levels"])
        res = gwet_ac(case_ratings, cats) if 2 <= len(cats) < _LABEL_MAX_LEVELS else None
        if res and res["coeff"] is not None:
            per.append({"Field": f["label"], "AC1": res["coeff"], "k (items)": res["n2"]})
            acc += res["coeff"] * res["n2"]
            wsum += res["n2"]
    overall = (acc / wsum) if wsum else None
    return {"available": bool(per), "overall_ac1": overall,
            "n_fields": len(per), "n_items": wsum, "rows": per,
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


def _apa_context(payload):
    layer = (payload.get("layer") or "meta").strip()
    spec = (payload.get("spec") or "").strip()
    exclusions = (payload.get("exclusions") or "on").strip().lower()
    scope = (payload.get("scope") or "unrestricted").strip()
    model = (payload.get("model") or "freq").strip().lower()
    descriptives = payload.get("descriptives") or ["sample", "age", "setting", "design",
                                                   "control", "intervention", "domains", "year"]
    analyses = payload.get("analyses") or ["pooled_freq", "heterogeneity", "bias"]
    priors = payload.get("priors") or {}
    filter_name = str(payload.get("filter_name") or "").strip()
    filter_value = str(payload.get("filter_value") or "").strip()
    flt = (filter_name, filter_value) if filter_name and filter_value else ("", "")
    fully_within = str(payload.get("fully_within", payload.get("include_fully_within", ""))
                       ).strip().lower() in ("1", "true", "yes", "on")
    moderator_names = payload.get("moderators") or []
    apa_interactions = [tuple(x) for x in (payload.get("interactions") or []) if len(x) == 2]

    counts = _prisma_counts() or {}
    layer_label = _APA_LAYER.get(layer, layer)
    spec_label = _APA_SPEC.get(spec, spec)
    excl_label = "author exclusions applied" if exclusions == "on" else "author exclusions ignored"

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
    analyses_set_note = (f"Study characteristics describe the analysis set for "
                         f"'{spec_label}' ({excl_label}); "
                         f"{len({r.get('_key') for r in records})} studies. "
                         f"These are the studies that contribute at least one poolable "
                         f"eligible contrast to the pooled analysis — a subset of the "
                         f"{counts.get('included', 0):,} screening-included studies reported "
                         f"by the PRISMA flow (the coded corpus of "
                         f"{counts.get('coded', 0):,} papers is larger still, because "
                         f"studies excluded at full text are fully coded too).")

    # ---------------- Method ----------------
    methods = []
    methods.append({"heading": "Search strategy", "paragraphs": [
        f"Records were identified by a database search and deduplicated; "
        f"the search yielded {counts.get('total', 0):,} records. No language or date "
        f"restriction was applied beyond the eligibility criteria below."]})
    methods.append({"heading": "Eligibility criteria", "paragraphs": [
        "Records were eligible when the title/abstract indicated that (C1) the study tested an "
        "intervention aimed at reducing susceptibility to misinformation; (C2) the study included "
        "a control, placebo, or comparison group; (C3) the paper was written in English; and "
        "(C4) the study was a primary quantitative experimental or quasi-experimental study. "
        "Records failing any criterion were excluded; uncertain records were retained."]})
    methods.append({"heading": "Selection process", "paragraphs": [
        f"Records from database and register searches were screened on title/abstract against "
        f"C1–C4 ({counts.get('abstract_excluded', 0):,} excluded); records identified via other "
        f"sources (meta-analyses and reviews) went straight to full-text screening. "
        f"{counts.get('fulltext_assessed', 0):,} reports were assessed for eligibility, of which "
        f"{counts.get('fulltext_excluded', 0):,} were excluded under the review criteria "
        f"({_excl_types_txt(counts)}). "
        f"{counts.get('included', 0):,} studies were included in the review. "
        f"{counts.get('coded', 0):,} papers carry a full coding — studies that failed a "
        f"criterion are still fully coded (for the coding-reliability routes), so the coded "
        f"corpus is larger than the included set. Of the coded papers, "
        f"{counts.get('coded_excluded', 0):,} are excluded at full text and are listed as the "
        f"flow diagram's excluded branch ({_coded_excl_txt(counts)}; a paper can fail several "
        f"criteria, so the breakdown counts papers per criterion). That branch is the union of "
        f"the coding's own exclusion field ({_ft_src(counts, 'from_extraction_field'):,} coded "
        f"papers) and the agreed screening list ({_ft_src(counts, 'from_agreed_file'):,} coded "
        f"papers; {'present' if _ft_src(counts, 'agreed_file_present') else 'absent in this checkout'}). The master workbook separately "
        f"records {counts.get('fulltext_excluded', 0):,} full-text-excluded reports; "
        f"{_ft_src(counts, 'in_master_excluded_reports'):,} of the marked papers sit on a "
        f"master report excluded at full text, so the coding marker and the screening verdicts "
        f"agree there and diverge for the rest (a screening-layer reconciliation, reported here "
        f"rather than forced). The pooled analyses "
        f"draw on the studies that contribute at least one poolable eligible contrast (see the "
        f"study-characteristics note."]})
    methods.append({"heading": "Data extraction and effect-size computation", "paragraphs": [
        "Each eligible study was coded for sample, design, intervention type, control type, and "
        "outcome characteristics. Reported effects were converted to a common standardised metric; "
        "pretest-corrected difference-in-differences effects were derived where pretest and posttest "
        "cell statistics were available."]})
    if model == "bayes":
        mu_sd, tau_prior, tau_sd = _resolve_bayes_priors(priors)
        methods.append({"heading": "Statistical analysis", "paragraphs": [
            f"Random-effects models were fitted for the {layer_label} under the specification "
            f"'{spec_label}' ({excl_label}). The primary estimate is the posterior mean with a 95% "
            f"credible interval from a Bayesian normal–normal random-effects model with "
            f"μ ~ N(0, {mu_sd:g}²) and τ ~ {tau_prior}({tau_sd:g}); Bayes factors were obtained by "
            f"the Savage–Dickey density ratio. Between- and within-study heterogeneity were estimated "
            f"with a two-level model (effects nested in studies)."]})
    else:
        methods.append({"heading": "Statistical analysis", "paragraphs": [
            f"Random-effects models were fitted for the {layer_label} under the specification "
            f"'{spec_label}' ({excl_label}). Dependent contrasts are handled with a multilevel "
            f"random-effects model (effects within experiments within studies; variance "
            f"components by REML, generalised least squares) and with robust variance "
            f"estimation (correlated-effects weights, ρ = .5, CR2 correction with "
            f"Satterthwaite degrees of freedom) clustered on the experiment × control-arm unit; the "
            f"DerSimonian–Laird, two-level (effects nested in studies) and fixed-effect "
            f"study-clustered (CR1) estimates are reported as comparisons. Meta-regression "
            f"coefficients use the cluster-robust covariance with a t(G−1) reference. "
            f"Heterogeneity is reported as τ² and I²."]})
    if "heterogeneity" in analyses:
        unit = _unit_name(layer)
        methods.append({"heading": "Variance components", "paragraphs": [
            "The variance of the effects was decomposed with the multilevel model, which has four "
            f"levels: sampling error (Level 1), contrasts within one {unit} (Level 2), {unit}s "
            "within a study (Level 3) and studies (Level 4). The variances of Levels 2\u20134 were "
            "estimated by restricted maximum likelihood; the sampling variances of Level 1 are "
            "known from each effect. I\u00b2 was computed per level as that level's variance divided "
            "by the sum of the three variance components and the typical sampling variance "
            "(Higgins & Thompson, 2002; Cheung, 2014; Assink & Wibbelink, 2016)."]})
    if layer == "sdt":
        methods.append({"heading": "Signal-detection estimand", "paragraphs": [
            "The signal-detection layer estimates the intervention effect on discrimination: "
            "d′ = z(HR) − z(FAR), where HR is the hit rate for true (non-manipulative) stimuli and "
            "FAR the false-alarm rate for false (manipulative) stimuli; per participant, d′ is "
            "computed within each arm and the pooled quantity is the intervention-vs-control "
            "difference d′_intervention − d′_control. Studies or cells without a no-misinformation "
            "control arm are excluded from the effect (and counted in the run audit). The "
            "arm-pooled discrimination level is an auxiliary descriptive quantity "
            "('AUXILIARY arm-pooled discrimination level'), not the intervention effect. Because the "
            "outcome is a within-person discrimination index, the meta-analytic small-study-effect "
            "battery is not applicable; the mean endorsement of true stimuli (true score), of false "
            "stimuli (fake score) and the response bias (criterion c = −0.5[z(HR) + z(FAR)]) are "
            "reported separately."]})
    else:
        methods.append({"heading": "Publication bias", "paragraphs": [
            "Small-study effects were assessed with Egger's regression test, PET-PEESE, trim-and-fill "
            "(Duval & Tweedie L0), and p-curve where enough significant p values were available."]})
    # Inter-rater reliability belongs in ONE place: the Method.  The coefficient
    # and its table are reported here and are NOT repeated in the Results.
    rel_irr = _apa_reliability()
    _rel_tables = []
    _irr_para = ("Reliability of the deterministic coding labels was quantified with Gwet's AC1 "
                 "(nominal) and AC2 (linear weights for ordered labels), which accommodate raters "
                 "who do not all code the same items.")
    if "reliability" in analyses:
        if rel_irr.get("available"):
            _rel_rows = [{"Field": x["Field"], "AC1": _ap_num(x["AC1"], 3),
                          "k (items)": x["k (items)"]}
                         for x in sorted(rel_irr["rows"], key=lambda z: -z["AC1"])[:20]]
            _rel_tables.append({"title": "Gwet's AC1 by deterministic coding label",
                                "columns": ["Field", "AC1", "k (items)"], "rows": _rel_rows})
            _irr_para += (f" Across {rel_irr['n_fields']} deterministic labels "
                          f"({rel_irr['n_items']:,} item cells), the item-weighted mean Gwet's AC1 "
                          f"was {_ap_num(rel_irr['overall_ac1'], 3)}.")
        else:
            _irr_para += " " + rel_irr.get("note", "Not available.")
    methods.append({"heading": "Inter-rater reliability", "paragraphs": [_irr_para],
                    "tables": _rel_tables})
    methods.append({"heading": "Software", "paragraphs": [
        "Screening, coding, the analysis suite, the reliability computation, the PRISMA diagram and "
        "this report were produced by the Coding Studio application and its Python analysis scripts; "
        "the APA 7 document was assembled automatically from those outputs."]})

    # ---------------- Results ----------------
    results = []
    fig = _prisma_figure()
    src = counts.get("sources") or {}
    src_txt = ", ".join(f"{n:,} from {k.lower()}" for k, n in src.items())
    sel_txt = (f"{counts.get('total', 0):,} records were identified ({src_txt or 'no sources recorded'}). "
               f"{counts.get('duplicates', 0):,} duplicate records were removed before screening, "
               f"leaving {counts.get('screened', 0):,} reports; "
               f"{counts.get('abstract_excluded', 0):,} reports were excluded during "
               f"title/abstract screening; records identified via other sources went straight to "
               f"full-text screening. {counts.get('fulltext_assessed', 0):,} reports were assessed for "
               f"eligibility; {counts.get('fulltext_excluded', 0):,} were excluded for the named "
               f"criteria ({_excl_types_txt(counts)}), and {counts.get('included', 0):,} studies were "
               f"included in the review ({counts.get('coded', 0):,} papers are coded in total — "
               f"studies excluded at full text are still coded — so the coded corpus is larger "
               f"than the included set; of the coded papers, {counts.get('coded_excluded', 0):,} "
               f"are excluded at full text and form the diagram's excluded branch, "
               f"{_coded_excl_txt(counts)}).")
    prisma_sec = {"heading": "Study selection", "paragraphs": [sel_txt], "tables": []}
    if fig:
        prisma_sec["figures"] = [{"title": "PRISMA 2020 flow diagram", "path": fig}]
    results.append(prisma_sec)

    desc_tables = _apa_descriptive_tables(descriptives, records, rows) \
        + _apa_moderator_descriptives(moderator_names, _pool_studies)
    results.append({"heading": "Study characteristics",
                    "paragraphs": [analyses_set_note,
                                   f"The synthesis comprised {len(records):,} experiments from "
                                   f"{len({r.get('_key') for r in records}):,} studies."],
                    "tables": desc_tables})

    synth_tables, synth_paras = [], []
    freq = _apa_freq_models(rows, layer)
    if freq and ("pooled_freq" in analyses or "heterogeneity" in analyses):
        if "pooled_freq" in analyses:
            dep = freq.get("dep") or {}
            synth_tables.append({
                "title": "Pooled Effect Estimates (Frequentist)",
                "columns": ["Model", "k", "Studies", "Estimate", "95% CI"],
                "rows": [
                    {"Model": "DerSimonian–Laird random effects", "k": freq["k"],
                     "Studies": freq["n_studies"], "Estimate": _ap_num(freq["dl"]["est"]),
                     "95% CI": _ap_ci(freq["dl"]["lo"], freq["dl"]["hi"])},
                    {"Model": "Three-level (effects in experiments in studies)", "k": freq["k"],
                     "Studies": freq["n_studies"], "Estimate": _ap_num(dep.get("three_est")),
                     "95% CI": _ap_ci(dep.get("three_lo"), dep.get("three_hi"))},
                    {"Model": "RVE (cluster-robust, ρ = .5)", "k": freq["k"],
                     "Studies": freq["n_studies"], "Estimate": _ap_num(dep.get("rve_est")),
                     "95% CI": _ap_ci(dep.get("rve_lo"), dep.get("rve_hi"))},
                    {"Model": "Two-level (effects nested in studies)", "k": freq["k"],
                     "Studies": freq["n_studies"], "Estimate": _ap_num(freq["two"].get("est")),
                     "95% CI": _ap_ci(freq["two"].get("lo"), freq["two"].get("hi"))},
                    {"Model": "Fixed effect, study-clustered (CR1)", "k": freq["k"],
                     "Studies": freq["n_studies"], "Estimate": _ap_num(freq["cluster"]["est"]),
                     "95% CI": _ap_ci(freq["cluster"]["lo"], freq["cluster"]["hi"])},
                ],
                "note": "CR1 = cluster-robust standard errors; the two-level model combines "
                        "effects within each study before pooling across studies; the "
                        "dependence-aware three-level/RVE models cluster on the experiment × "
                        "control-arm unit (same rule as the pipeline)."})
            if layer == "sdt":
                _dep = freq.get("dep") or {}
                _pe, _plo, _phi = _dep.get("three_est"), _dep.get("three_lo"), _dep.get("three_hi")
                if _pe is None or not math.isfinite(float(_pe)):
                    _pe, _plo, _phi = freq["dl"]["est"], freq["dl"]["lo"], freq["dl"]["hi"]
                synth_paras.append(
                    f"The pooled intervention effect on discrimination (three-level model) was "
                    f"Δd′ = {_ap_num(_pe)} (95% CI {_ap_ci(_plo, _phi)}; k = {freq['k']}, "
                    f"{freq['n_studies']} studies).")
            else:
                # the multilevel estimate is the headline; DL stands beside it
                _dep = freq.get("dep") or {}
                _pe = _dep.get("three_est")
                if _pe is not None and math.isfinite(float(_pe)):
                    synth_paras.append(
                        f"The pooled effect (three-level model) was {_ap_num(_pe)} "
                        f"(95% CI {_ap_ci(_dep.get('three_lo'), _dep.get('three_hi'))}; "
                        f"k = {freq['k']}, {freq['n_studies']} studies); the single-level "
                        f"(DerSimonian–Laird) estimate was {_ap_num(freq['dl']['est'])} "
                        f"(95% CI {_ap_ci(freq['dl']['lo'], freq['dl']['hi'])}).")
                else:
                    synth_paras.append(
                        f"The pooled random-effects estimate was {_ap_num(freq['dl']['est'])} "
                        f"(95% CI {_ap_ci(freq['dl']['lo'], freq['dl']['hi'])}; k = {freq['k']}, "
                        f"{freq['n_studies']} studies).")
        if "heterogeneity" in analyses:
            var = freq["variance"]
            rows_ = [{"Level": x["level"], "Source of variance": x["label"],
                      "Variance": _ap_num(x["var"], 4) if x["estimated"] else "0 (fixed)",
                      "% of total": _ap_num(x["share"], 1)} for x in var["levels"]]
            unit = _unit_name(layer)
            note = ("Components of the multilevel random-effects model (restricted maximum "
                    "likelihood). Level 1 is the typical sampling variance (Higgins & Thompson, "
                    "2002), not an estimated parameter. The percentages of Levels 2\u20134 are the "
                    f"I\u00b2 of each level and add up to the total I\u00b2 of "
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
    if freq and "pooled_bayes" in analyses:
        mu_sd, tau_prior, tau_sd = _resolve_bayes_priors(priors)
        bp = _bayes_pool([r["effect"] for r in rows], [r["var"] for r in rows],
                         mu_sd=mu_sd, tau_sd=tau_sd, tau_prior=tau_prior)
        if bp:
            def _bf(x):
                try:
                    x = float(x)
                except (TypeError, ValueError):
                    return "–"
                if not math.isfinite(x) or x > 1000:
                    return "> 1,000"
                if x < 0.001:
                    return "< 0.001"
                return f"{x:.3f}"
            synth_tables.append({
                "title": "Bayesian random-effects estimate",
                "columns": ["Estimate", "95% CrI", "τ", "BF₁₀ (effect)", "BF₀₁ (τ = 0)"],
                "rows": [{"Estimate": _ap_num(bp["est"]), "95% CrI": _ap_ci(bp["lo"], bp["hi"]),
                          "τ": _ap_num(bp["tau"], 3), "BF₁₀ (effect)": _bf(bp.get("bf10")),
                          "BF₀₁ (τ = 0)": _bf(bp.get("bf01_tau0"))}],
                "note": f"Prior: μ ~ N(0, {bp.get('prior_mu_sd', 10):g}²); "
                        f"τ ~ {bp.get('tau_prior', 'half-normal')}({bp.get('prior_tau_sd', 0.5):g}); "
                        f"τ grid truncated at {bp.get('tau_max', 3.0):g} (disclosed)."})
            synth_paras.append(
                f"Under the Bayesian model the posterior mean was {_ap_num(bp['est'])} "
                f"(95% CrI {_ap_ci(bp['lo'], bp['hi'])}), τ = {_ap_num(bp['tau'], 3)}.")
            # Bayes-appropriate small-study-effect analysis: the frequentist
            # Egger/PET battery is not a Bayesian procedure, so the report carries
            # the Bayesian analogue (meta-regression of the effect on its SE).
            if layer != "sdt" and not flt[0] and scope != "restricted" \
                    and _stored_tables_match(layer, spec, exclusions, rows)[0]:
                _, bpb = _sel_rows(os.path.join(S.ROOT, "temp", "pb_bayes_pooled.csv"),
                                   layer, spec, exclusions)
                if bpb:
                    b0 = bpb[0]
                    _gslo = b0.get("bayes_egger_slope_lo")
                    _gshi = b0.get("bayes_egger_slope_hi")
                    _ppos = b0.get("bayes_egger_slope_p_pos")
                    if _ap_num(b0.get("bayes_egger_slope")) not in ("–", None):
                        synth_tables.append({
                            "title": "Bayesian small-study-effect analysis",
                            "columns": ["Term", "Estimate", "95% CrI"],
                            "rows": [
                                {"Term": "PET (SE-regression intercept)",
                                 "Estimate": _ap_num(b0.get("bayes_pet_intercept")),
                                 "95% CrI": _ap_ci(b0.get("bayes_pet_lo"), b0.get("bayes_pet_hi"))},
                                {"Term": "Egger asymmetry (slope on SE)",
                                 "Estimate": _ap_num(b0.get("bayes_egger_slope")),
                                 "95% CrI": _ap_ci(_gslo, _gshi)},
                            ],
                            "note": (f"Bayesian meta-regression of the effect on its standard error "
                                     f"(k = {b0.get('k')}); posterior P(slope > 0) = "
                                     f"{_ap_num(_ppos, 3)}. Positive slope = small-study effect.")})
                        synth_paras.append(
                            f"A Bayesian meta-regression of the effect on its standard error gave an "
                            f"intercept (PET) of {_ap_num(b0.get('bayes_pet_intercept'))} and a slope "
                            f"(Egger asymmetry) of {_ap_num(b0.get('bayes_egger_slope'))} "
                            f"(95% CrI {_ap_ci(_gslo, _gshi)}).")
    results.append({"heading": "Synthesis of effects", "paragraphs": synth_paras,
                    "tables": synth_tables})

    rows_all = rows
    sub_tables = []
    # The pipeline's robustness tables are only quoted when they describe the
    # same rows as this report; otherwise the report says what it left out.
    base = _apa_rows(layer, spec, exclusions, include_fully_within=fully_within)
    stored_ok, stored_k = _stored_tables_match(layer, spec, exclusions, base)
    whole_set = not flt[0] and scope != "restricted"
    use_stored = stored_ok and whole_set
    _stored_sections = [("domain", "outcome domain"), ("intervention", "intervention type"),
                        ("data_available", "primary-data availability"),
                        ("metric", "effect-size metric"), ("r_sensitivity", "pretest correlation"),
                        ("exclusions", "author exclusions"), ("leave_one_out", "leave-one-out"),
                        ("bias", "publication bias")]
    domain_ok = stored_ok and not flt[0]
    omitted = [label for key, label in _stored_sections
               if key in analyses and not use_stored and not (key == "domain" and domain_ok)
               and not (key == "bias" and layer == "sdt" and use_stored)]
    omitted_note = ""
    if omitted:
        why = ("the report is restricted to a subgroup or to susceptibility outcomes and the "
               "stored tables cover the whole specification" if stored_ok else
               "the stored tables do not match the current rows of this specification "
               "(recompute the analysis, or they are not built for this specification)")
        omitted_note = (f"The following analyses are not reported because {why}: "
                        + ", ".join(omitted) + ".")
    if "domain" in analyses and domain_ok:
        cols, rows = _sel_rows(os.path.join(S.ROOT, "temp", "pb_domain.csv"), layer, spec, exclusions)
        if scope == "restricted":
            rows = [r for r in rows if r.get("dv_domain") in SUSCEPTIBILITY]
        if rows:
            t = [{"Outcome domain": _apa_domain(r.get("dv_domain")), "k": r.get("k"),
                  "Studies": r.get("n_studies"), "Estimate": _ap_num(r.get("est")),
                  "95% CI": _ap_ci(r.get("lo"), r.get("hi"))} for r in rows]
            sub_tables.append({"title": "Pooled effects by outcome domain",
                               "columns": ["Outcome domain", "k", "Studies", "Estimate", "95% CI"],
                               "rows": t})
    if "intervention" in analyses and use_stored:
        cols, rows = _sel_rows(os.path.join(S.ROOT, "temp", "pb_intervention_type.csv"),
                               layer, spec, exclusions)
        if rows:
            t = [{"Intervention type": r.get("intervention_type"), "k": r.get("k"),
                  "Studies": r.get("n_studies"), "Estimate": _ap_num(r.get("est")),
                  "95% CI": _ap_ci(r.get("lo"), r.get("hi"))} for r in rows]
            sub_tables.append({"title": "Pooled effects by intervention type",
                               "columns": ["Intervention type", "k", "Studies", "Estimate", "95% CI"],
                               "rows": t})
    if "data_available" in analyses and use_stored:
        cols, rows = _sel_rows(os.path.join(S.ROOT, "temp", "pb_moderator.csv"), layer, spec, exclusions)
        if rows:
            t = [{"Moderator": r.get("moderator"), "Level": r.get("level_label"), "k": r.get("k"),
                  "Estimate": _ap_num(r.get("est")), "95% CI": _ap_ci(r.get("lo"), r.get("hi"))}
                 for r in rows]
            sub_tables.append({"title": "Pooled effects by primary-data availability",
                               "columns": ["Moderator", "Level", "k", "Estimate", "95% CI"],
                               "rows": t})
    if "metric" in analyses and use_stored:
        cols, rows = _sel_rows(os.path.join(S.ROOT, "temp", "pb_metric_family.csv"), layer, spec, exclusions)
        if rows:
            t = [{"Metric family": _apa_metric(r.get("metric")), "k": r.get("k"), "Estimate": _ap_num(r.get("est")),
                  "95% CI": _ap_ci(r.get("lo"), r.get("hi"))} for r in rows]
            sub_tables.append({"title": "Pooled effects by effect-size metric family",
                               "columns": ["Metric family", "k", "Estimate", "95% CI"], "rows": t})
    if "r_sensitivity" in analyses and layer == "meta" and use_stored:
        cols, rows = _sel_rows(os.path.join(S.ROOT, "temp", "pb_r_sensitivity.csv"), layer, spec, exclusions)
        if rows:
            t = [{"Specification": _apa_spec(r.get("spec")), "r": r.get("r_used"), "k": r.get("k"),
                  "Estimate": _ap_num(r.get("est")), "95% CI": _ap_ci(r.get("lo"), r.get("hi"))}
                 for r in rows]
            sub_tables.append({"title": "Sensitivity to the assumed pretest correlation (r)",
                               "columns": ["Specification", "r", "k", "Estimate", "95% CI"], "rows": t})
    if "exclusions" in analyses and use_stored:
        cols, rows = _sel_rows(os.path.join(S.ROOT, "temp", "pb_exclusions_onoff.csv"),
                               layer, spec, exclusions)
        if rows:
            t = [{"Specification": _apa_spec(r.get("spec")), "k (applied)": r.get("on_k"),
                  "Estimate (applied)": _ap_num(r.get("on_est")),
                  "Estimate (ignored)": _ap_num(r.get("off_est")),
                  "Change": _ap_num(r.get("delta_off_minus_on"))} for r in rows]
            sub_tables.append({"title": "Author exclusions: applied vs ignored",
                               "columns": ["Specification", "k (applied)", "Estimate (applied)",
                                           "Estimate (ignored)", "Change"], "rows": t})
    _cat = _moderator_catalog()
    kind_of = _cat["kinds"]
    label_of = {m["name"]: m.get("label", m["name"]) for m in _cat["moderators"]}
    mod_para = []
    mod_figures = []
    # Bookkeeping for the export's own verification: which selected moderators
    # produced a subgroup table, which produced a figure, and which were
    # skipped (no fitted model, or no estimated levels to draw).
    mod_audit = {"fitted": [], "figure": [], "skipped_no_fit": {},
                 "skipped_empty_figure": []}
    for name in moderator_names:
        label = label_of.get(name, name)
        kind = kind_of.get(name, "categorical")
        try:
            fit, kept = _apa_moderator(name, label, kind, rows_all, model, priors)
        except Exception:
            fit, kept = None, []
        if not fit:
            mod_audit["skipped_no_fit"][name] = (
                "too few contrasts carry this moderator" if len(kept) < 6 else
                "the two-level design could not be fitted "
                "(fewer studies than moderator levels)")
            continue
        cols = (["Term", "k", "Post. mean", "95% CrI", "BF₁₀", "p"] if model == "bayes"
                else ["Term", "k", "Estimate", "SE", "95% CI", "p"])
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
                mod_figures.append({"title": f"Moderator: {label}", "path": _p})
                mod_audit["figure"].append(name)
            else:
                mod_audit["skipped_empty_figure"].append(name)
        except Exception:
            mod_audit["skipped_empty_figure"].append(name)
    if moderator_names:
        comb = _apa_combined_moderators(moderator_names, apa_interactions,
                                        rows_all, model, priors)
        if comb:
            cols = (["Term", "k", "Post. mean", "95% CrI", "BF₁₀", "p"] if model == "bayes"
                    else ["Term", "k", "Estimate", "SE", "95% CI", "p"])
            note = _model_note(comb)
            if comb.get("dropped_terms"):
                note += " Dropped collinear term(s): " + "; ".join(comb["dropped_terms"]) + "."
            sub_tables.append({"title": comb["title"], "columns": cols, "rows": comb["rows"],
                               "note": note})
            mod_para.append(f"A combined model including all {len(moderator_names)} selected "
                            f"moderator(s) was also fitted.")
    if "leave_one_out" in analyses and use_stored:
        loo_cols, loo_rows = _loo_summary(layer, spec, exclusions)
        if loo_rows:
            sub_tables.append({"title": "Leave-one-out influence", "columns": loo_cols,
                               "rows": loo_rows,
                               "note": "Each row omits one contrast or study and re-pools; "
                                       "influential cases are flagged where omission moves the "
                                       "estimate markedly."})
    if sub_tables:
        results.append({"heading": "Subgroup and moderator analyses",
                        "paragraphs": mod_para, "tables": sub_tables})

    if "bias" in analyses and layer == "sdt" and use_stored:
        # For the SDT layer the meta publication-bias battery is not meaningful;
        # report the decomposition into true score, fake score and response bias
        # (discrimination is already the pooled effect in the synthesis table).
        _, comps = _sel_rows(os.path.join(S.ROOT, "temp", "pb_sdt_components.csv"),
                             layer, spec, exclusions)
        if comps:
            rows = [{"Component": c.get("component"), "k": c.get("k"),
                     "n_studies": c.get("n_studies"), "Estimate": _ap_num(c.get("est")),
                     "95% CI": _ap_ci(c.get("lo"), c.get("hi"))} for c in comps]
            para = ("Signal-detection components: the estimated mean endorsement of true "
                    "stimuli (true score), of false stimuli (fake score) and the response bias "
                    "(criterion c = −0.5[z(HR) + z(FAR)]; positive = conservative, "
                    "negative = liberal) are reported separately as intervention-vs-control "
                    "differences. The intervention effect on discrimination (Δd′, "
                    "d′ = z(HR) − z(FAR)) is given in the synthesis table above; the arm-pooled "
                    "discrimination level is an auxiliary quantity, not the effect.")
            results.append({"heading": "SDT components (true score, fake score, response bias)",
                            "paragraphs": [para],
                            "tables": [{"title": "True score, fake score and response bias",
                                        "columns": ["Component", "k", "n_studies", "Estimate", "95% CI"],
                                        "rows": rows}]})
    elif "bias" in analyses and layer != "sdt" and use_stored:
        cols, rows = _sel_rows(os.path.join(S.ROOT, "temp", "pb_publication_bias.csv"),
                               layer, spec, exclusions)
        if rows:
            r = rows[0]
            bias = [{"Test": "Egger's asymmetry (slope on SE)", "Value": _ap_num(r.get("egger_slope")),
                     "Statistic": f"t = {_ap_num(r.get('egger_slope_t'))}",
                     "p": _ap_p(r.get("egger_slope_p"))},
                    {"Test": "PET (Egger intercept)", "Value": _ap_num(r.get("egger_intercept")),
                     "Statistic": f"t = {_ap_num(r.get('egger_t'))}", "p": _ap_p(r.get("egger_p"))},
                    {"Test": "PEESE", "Value": _ap_num(r.get("peese")),
                     "Statistic": "", "p": _ap_p(r.get("peese_p"))},
                    {"Test": "Trim-and-fill (adjusted)", "Value": _ap_num(r.get("tf_adj_est")),
                     "Statistic": f"k0 = {r.get('tf_k0')}", "p": ""}]
            results.append({"heading": "Publication bias", "paragraphs": [
                f"Egger's regression asymmetry test (slope of the effect on its standard error) "
                f"was {_ap_num(r.get('egger_slope'))} (t = {_ap_num(r.get('egger_slope_t'))}, "
                f"p {_ap_p(r.get('egger_slope_p'))}); the PET bias-adjusted estimate was "
                f"{_ap_num(r.get('egger_intercept'))}. Preferred PET-PEESE estimator: "
                f"{r.get('pet_peese_prefer', '–')} = {_ap_num(r.get('pet_peese_est'))}."],
                "tables": [{"title": "Publication-bias analyses",
                            "columns": ["Test", "Value", "Statistic", "p"], "rows": bias}]})

    if omitted_note:
        results.append({"heading": "Analyses not reported", "paragraphs": [omitted_note]})

    # (Inter-rater reliability is reported once, in the Method above — not here.)

    if "figures" in analyses:
        figs = _figure_index()
        forest = [f for f in figs if f.get("ext") == ".png" and f.get("kind") == "forest"
                  and f.get("layer") == layer and f.get("spec") == spec] if use_stored else []
        section = {"heading": "Figures", "paragraphs": [], "tables": [], "figures": []}
        n_forest = 0
        for f in forest[:1]:
            p = os.path.join(_figures_dir(), f["stem"] + ".png")
            if os.path.isfile(p):
                section["figures"].append({"title": _human_mod_label(f.get("stem")), "path": p})
                n_forest += 1
        # One figure for EACH moderator that was included (never a DV-type fallback).
        section["figures"] += mod_figures
        if section["figures"]:
            _bits = []
            if n_forest:
                _bits.append("the specification forest")
            if mod_figures:
                _bits.append(f"one figure per moderator ({len(mod_figures)})")
            section["paragraphs"] = [
                f"Figures for the {_APA_LAYER.get(layer, layer)} layer "
                f"({_APA_SPEC.get(spec, spec)}) are reproduced below: "
                + " and ".join(_bits) + "."]
            results.append(section)

    generated = datetime.now().strftime("%Y-%m-%d %H:%M")
    ctx = {
        "title": "Methods and Results",
        "generated": generated,
        "priors": priors,
        "methods": methods,
        "results": results,
        "_table_no": 1, "_figure_no": 1,
        "prisma": counts,
        "layer": layer, "spec": spec, "exclusions": exclusions, "model": model,
        "_moderator_audit": mod_audit,
    }
    return ctx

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
