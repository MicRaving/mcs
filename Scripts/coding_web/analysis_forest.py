"""Forest-plot data for the Analysis tab's right bar.

The right bar draws its forest plots in the browser (SVG), so they need no saved figure,
no matplotlib and no Recompute: they follow whatever the page has selected (question,
layer, estimation, filters, credibility scope, fully-within) because they are pooled from
the same spec rows as every table, with the same functions:

* ``by = domain``: one row per outcome domain plus the overall pool;
* ``by = moderators``: ONE forest per ticked moderator - rows are the moderator's levels
  with their own pooled estimate and interval, plus the overall pool of the selection.
  Each moderator is pooled on its own rows (those that carry a value for *it*), never
  jointly with another moderator, so there is no interaction between the plots.

The estimator is the page's: multilevel REML (the headline) for the frequentist reading,
the three-level Bayesian posterior mean and 95% credible interval (contrasts in experiments
in studies, the same dependence structure) for Bayes.
"""
from __future__ import annotations

import math

import analysis_lib as _AL
from analysis_lib import (SUSCEPTIBILITY, _CONTRAST_NAMES, _apply_study_filter, _bayes_rows,
                          _forest_style, _human_mod_label, _inputs_fingerprint, _level_cap,
                          _mod_label, _moderator_catalog, _mods_for_row, _participant_cov_names,
                          _participant_rows_for, _pool_rows, _spec_files_key, _spec_rows_for)
from analysis_lib import _bayes_pool_rows
from studio_lib import _norm, _values
from studio_state import S

#: levels shown per moderator at most (the remainder is pooled into one "Other" row when
#: the moderator's own cap says so, else listed as not shown)
MAX_ROWS = 16
#: tertile rows of a continuous moderator
CONTINUOUS_BINS = 3


def cached(params, build, limit: int = 64):
    """``build()`` once per (project, saved tables, codings, request): a Bayesian pool takes
    seconds and the right bar asks again for every change the page makes elsewhere."""
    key = (S.ROOT, _spec_files_key(), _inputs_fingerprint(), tuple(params))
    hit = _AL._FOREST_CACHE.get(key)
    if hit is None:
        hit = build()
        _AL._FOREST_CACHE[key] = hit
        while len(_AL._FOREST_CACHE) > limit:
            _AL._FOREST_CACHE.popitem(last=False)
    return hit


def _finite(x) -> bool:
    try:
        return math.isfinite(float(x))
    except (TypeError, ValueError):
        return False


def _num(x):
    return float(x) if _finite(x) else None


def pool_row(rows, label, key, layer="meta", model="freq", priors=None):
    """``{key, label, k, n_studies, est, lo, hi, estimator}`` of one row set, or ``None``."""
    rows = _bayes_rows(rows)                       # finite effect, positive variance
    if not rows:
        return None
    n_studies = len({r.get("study_key") for r in rows})
    if model == "bayes":
        mu_sd, tau_prior, tau_sd = priors or (None, None, None)
        kw = {k: v for k, v in (("mu_sd", mu_sd), ("tau_prior", tau_prior), ("tau_sd", tau_sd))
              if v is not None}
        res = _bayes_pool_rows(rows, **kw)
        if not res:
            return None
        return {"key": key, "label": label, "k": int(res["k"]), "n_studies": n_studies,
                "est": _num(res["est"]), "lo": _num(res["lo"]), "hi": _num(res["hi"]),
                "estimator": "bayes"}
    res = _pool_rows(rows, layer)
    if _finite(res.get("three_est")):
        est, lo, hi, how = res["three_est"], res.get("three_lo"), res.get("three_hi"), "multilevel"
    else:                                          # a pool too small for the three-level model
        est, lo, hi, how = res.get("dl_est"), res.get("dl_lo"), res.get("dl_hi"), "dl"
    return {"key": key, "label": label, "k": int(res["k"]), "n_studies": n_studies,
            "est": _num(est), "lo": _num(lo), "hi": _num(hi), "estimator": how}


def domain_label(token) -> str:
    fs = _forest_style()
    if fs is not None:
        return fs.domain_label(token)
    return _human_mod_label(token)


def _selection_rows(layer, spec, exclusions, scope, filter_name, filter_value):
    rows = _spec_rows_for(layer, spec, exclusions)
    if scope == "restricted":
        rows = [r for r in rows if r.get("dv_domain") in SUSCEPTIBILITY]
    return _apply_study_filter(rows, filter_name, filter_value)


def _estimator_of(overall, rows):
    kinds = {x["estimator"] for x in ([overall] if overall else []) + list(rows) if x}
    return "bayes" if "bayes" in kinds else ("multilevel" if "multilevel" in kinds else "dl")


def domain_forest(layer, spec, exclusions, scope="unrestricted", filter_name=None,
                  filter_value=None, model="freq", priors=None):
    rows = _selection_rows(layer, spec, exclusions, scope, filter_name, filter_value)
    overall = pool_row(rows, "All contrasts", "__all__", layer, model, priors)
    groups = {}
    for r in rows:
        groups.setdefault(r.get("dv_domain") or "other", []).append(r)
    out = []
    for dom, gg in groups.items():
        row = pool_row(gg, domain_label(dom), dom, layer, model, priors)
        if row:
            out.append(row)
    out.sort(key=lambda x: (x["est"] is None, x["est"]))
    return {"by": "domain", "overall": overall, "rows": out,
            "estimator": _estimator_of(overall, out), "title": "Outcome domains"}


def _level_groups(name, rows, kind, pcov):
    """``{level value: rows}`` for one moderator, each row in every level it carries."""
    groups = {}
    if pcov:
        for r in rows:
            v = _norm(r.get("participant_level"))
            if v:
                groups.setdefault(v, []).append(r)
        return groups
    if name in _CONTRAST_NAMES:
        for r in rows:
            v = _norm(r.get(name))
            if v:
                groups.setdefault(v, []).append(r)
        return groups
    for r in rows:
        seen = set()
        for v in _values(_mods_for_row(r).get(name)):
            if v in (None, ""):
                continue
            v = _norm(v)
            if v and v not in seen:
                seen.add(v)
                groups.setdefault(v, []).append(r)
    return groups


def _continuous_groups(name, rows, pcov):
    """Tertiles of a continuous moderator: ``[(label, key, rows)]`` (empty when it has no spread)."""
    pts = []
    for r in rows:
        raw = (r.get("participant_level") if pcov else
               (r.get(name) if name in _CONTRAST_NAMES else
                next(iter(_values(_mods_for_row(r).get(name))), None)))
        try:
            x = float(raw)
        except (TypeError, ValueError):
            continue
        if math.isfinite(x):
            pts.append((x, r))
    if len(pts) < 6:
        return []
    xs = sorted(x for x, _ in pts)
    cuts = [xs[int(len(xs) * i / CONTINUOUS_BINS)] for i in range(1, CONTINUOUS_BINS)]
    if len(set(cuts)) < len(cuts) or cuts[0] == xs[0]:
        return []
    bins = [[] for _ in range(CONTINUOUS_BINS)]
    for x, r in pts:
        i = sum(1 for c in cuts if x >= c)
        bins[i].append(r)

    def g(x):
        return f"{x:.3g}"

    labels = [f"Lowest third (< {g(cuts[0])})",
              f"Middle third ({g(cuts[0])} to < {g(cuts[1])})",
              f"Highest third (≥ {g(cuts[1])})"]
    return [(lab, f"bin{i}", b) for i, (lab, b) in enumerate(zip(labels, bins)) if b]


def moderator_forest(name, layer, spec, exclusions, scope="unrestricted", filter_name=None,
                     filter_value=None, model="freq", priors=None, catalog=None):
    """One forest for one moderator, pooled on the rows that carry a value for it."""
    cat = catalog or _moderator_catalog()
    kind = (cat.get("kinds") or {}).get(name)
    label = next((m["label"] for m in cat.get("moderators", []) if m["name"] == name),
                 _human_mod_label(name))
    if kind is None:
        return {"by": "moderator", "name": name, "label": label, "rows": [], "overall": None,
                "error": "unknown moderator"}
    pcov = name in _participant_cov_names()
    if pcov:
        rows = _participant_rows_for(name, layer, spec, exclusions)
        if scope == "restricted":
            rows = [r for r in rows if r.get("dv_domain") in SUSCEPTIBILITY]
        rows = _apply_study_filter(rows, filter_name, filter_value)
    else:
        rows = _selection_rows(layer, spec, exclusions, scope, filter_name, filter_value)
    overall = pool_row(rows, "All contrasts", "__all__", layer, model, priors)
    note = ""
    entries = []
    if kind == "continuous":
        for lab, key, gg in _continuous_groups(name, rows, pcov):
            row = pool_row(gg, lab, key, layer, model, priors)
            if row:
                entries.append(row)
        if not entries:
            note = "This variable has too little spread to split into thirds."
        else:
            note = "Continuous: the contrasts are split into thirds of this variable."
    else:
        groups = _level_groups(name, rows, kind, pcov)
        ranked = sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0]))
        cap = _level_cap(name, len(ranked))
        limit = min(MAX_ROWS, cap) if cap else MAX_ROWS
        shown, rest = ranked[:limit], ranked[limit:]
        for v, gg in shown:
            row = pool_row(gg, _mod_label(name, v), v, layer, model, priors)
            if row:
                entries.append(row)
        if rest:
            merged = [r for _, gg in rest for r in gg]
            if cap:    # the moderator's own bound: the rare levels form one row
                row = pool_row(merged, f"Other ({len(rest)} levels)", "__other__", layer, model,
                               priors)
                if row:
                    entries.append(row)
            else:
                note = f"{len(rest)} further level{'s' if len(rest) != 1 else ''} with fewer " \
                       f"contrasts not shown."
    entries.sort(key=lambda x: (x["est"] is None, x["est"]))
    return {"by": "moderator", "name": name, "label": label, "kind": kind, "rows": entries,
            "overall": overall, "note": note, "estimator": _estimator_of(overall, entries)}


def moderator_forests(names, layer, spec, exclusions, scope="unrestricted", filter_name=None,
                      filter_value=None, model="freq", priors=None):
    """``{plots: [one forest per moderator, in the order asked], overall}``."""
    cat = _moderator_catalog()
    plots = [moderator_forest(n, layer, spec, exclusions, scope, filter_name, filter_value,
                              model, priors, catalog=cat) for n in names]
    overall = next((p["overall"] for p in plots if p.get("overall")), None)
    return {"by": "moderators", "plots": plots, "overall": overall}
