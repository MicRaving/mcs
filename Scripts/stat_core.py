"""The single home of every estimator used by the pipeline **and** the app.

Moved verbatim out of ``suite_common`` / ``statslib`` / ``metaanalysis`` so no
formula is implemented twice.  ``suite_common`` re-exports every name for
back-compat (dict-taking wrappers where the signature differs).

Decision fixes baked in here (see ``Results/PLAN_codingstudio_harmonizer_reproduction_2026-09-22.md``):
* **D2** — one WLS/CRVE fitter (``wls``); when clusters are supplied the reported
  inference is ``t(G-1)`` with an exchangeable working correlation and the
  model-based ``t(k-2)`` is kept as a ``*_model`` sensitivity column.
* **D3** — ``cluster_robust`` uses the full CR1 small-sample factor
  ``(G/(G-1))*((n-1)/(n-p))`` (p = 1 for the intercept-only pool, so numerically
  identical to the old ``G/(G-1)``; the dead ``(k-1)/(k-1)`` is gone).
* **D4** — ``probit``/``dprime`` support the Hautus (1995) log-linear correction;
  call sites pass the number of trials/items ``n``.
* **D5** — the Bayesian estimators formerly only in the app's ``statslib`` live
  here so ``run_analysis`` can reproduce every app number.
"""
from __future__ import annotations

import math
import re

import numpy as np

import contract as CT  # stdlib-only canonical contracts


class _LazyScipy:
    """``scipy.stats``, imported on first use and never at module import.

    scipy is ~50 MB resident when a process is the only one mapping it; the
    coding app imports this module (through ``suite_common`` ->
    ``routes_analysis``) in every browser worker, but most workers only code and
    never run an analysis.  A lazy proxy keeps the analysis numbers unchanged
    while letting such a worker skip the import (measured: ~14 MB less private
    memory per browser worker).  Attribute access imports scipy exactly as
    before.
    """

    __slots__ = ("_stats", "_failed")

    def __init__(self):
        self._stats = None
        self._failed = False

    def _load(self):
        if self._stats is None and not self._failed:
            try:  # pragma: no cover - present in every supported environment
                from scipy import stats as stats_mod
            except Exception:  # noqa: BLE001 - the call sites handle "absent"
                self._failed = True
            else:
                self._stats = stats_mod
        return self._stats

    def __getattr__(self, name):
        mod = self._load()
        if mod is None:
            raise AttributeError(name)
        return getattr(mod, name)

    def __bool__(self):
        return self._load() is not None

    def __repr__(self):
        return "<lazy scipy.stats>" if self._stats is None else repr(self._stats)


_st = _LazyScipy()
_NDTRI = {}


def has_scipy() -> bool:
    """True when scipy imports (the call sites' old "scipy is present" test)."""
    return bool(_st)


def _ndtri(arr):
    """``scipy.special.ndtri`` (imported lazily; NaN when scipy is absent)."""
    fn = _NDTRI.get("fn")
    if fn is None and "failed" not in _NDTRI:
        try:  # pragma: no cover - present in every supported environment
            from scipy.special import ndtri as fn_mod
        except Exception:  # noqa: BLE001
            _NDTRI["failed"] = True
            fn = None
        else:
            _NDTRI["fn"] = fn = fn_mod
    if fn is None:
        return np.full(np.shape(arr), np.nan)
    return fn(arr)

polarity_sign = CT.polarity_sign


def num(x):
    try:
        if x is None or (isinstance(x, float) and math.isnan(x)):
            return np.nan
        return float(x)
    except (TypeError, ValueError):
        return np.nan


# ---------------------------------------------------------------------------
# probit / d'  (D4: pass n for the Hautus log-linear correction)
# ---------------------------------------------------------------------------
_PROBIT_EPS = 1e-4


def probit(x, n=None):
    """Inverse standard-normal CDF (NaN passes through).

    ``n`` is the number of trials behind a rate: when given, the Hautus (1995)
    log-linear correction ``(x*n + 0.5)/(n + 1)`` is applied before the
    transform, so hit/false-alarm rates of exactly 0 or 1 are not mapped to a
    fixed z regardless of sample size.  Without ``n`` the rate is clipped to
    ``[_PROBIT_EPS, 1-_PROBIT_EPS]``.
    """
    arr = np.asarray(x, float)
    if n is not None:
        nn = np.asarray(n, float)
        arr = (arr * nn + 0.5) / (nn + 1.0)
    arr = np.clip(arr, _PROBIT_EPS, 1.0 - _PROBIT_EPS)
    # scipy.special.ndtri is the kernel norm.ppf itself calls; on the clipped
    # domain (and NaN) the two are bit-identical, but ndtri skips ppf's
    # per-call argument machinery (~0.2 ms), which dominated the SDT melt
    # (~675k scalar calls per collect_datasets pass).
    return _ndtri(arr)


def dprime(hits, false_alarms, n=None):
    """SDT discrimination ``d' = z(HR) - z(FAR)`` (element-wise)."""
    return probit(hits, n=n) - probit(false_alarms, n=n)


# back-compat aliases
_probit = probit
_dprime = dprime

# Items behind a rate when the sidecar does not say (owner decision Q-OWN-1222-I1).
# Most harmonized DVs are already a mean over items, so the number of columns is
# only a lower bound of the number of items.
SDT_DEFAULT_ITEMS = 10


def sdt_items(n_columns, n_items=None):
    """Number of items ``n`` behind a rate, for the extreme-value correction.

    ``n_items`` is the explicit number (sidecar column ``n_items``, summed over the
    columns averaged into the rate).  Where it is missing, ``n`` is the number of
    columns, but at least ``SDT_DEFAULT_ITEMS``.  d' and c both use this ``n``.
    """
    n = np.maximum(np.asarray(n_columns, float), SDT_DEFAULT_ITEMS)
    if n_items is None:
        return n
    k = np.asarray(n_items, float)
    return np.where(np.isfinite(k) & (k > 0), k, n)


# ---------------------------------------------------------------------------
# one-level pooling
# ---------------------------------------------------------------------------
def dl_random(yi, vi):
    """DerSimonian-Laird random-effects pooled estimate.

    Contract: non-finite / ``vi <= 0`` rows are dropped; ``k == 0`` returns
    NaN estimands; ``k == 1`` yields ``tau2 = 0`` (the single effect).
    """
    yi, vi = np.asarray(yi, float), np.asarray(vi, float)
    m = np.isfinite(yi) & np.isfinite(vi) & (vi > 0)
    yi, vi = yi[m], vi[m]
    k = len(yi)
    if k == 0:
        return dict(k=0, est=np.nan, se=np.nan, lo=np.nan, hi=np.nan,
                    tau2=np.nan, i2=np.nan, q=np.nan)
    w = 1 / vi
    fe = np.sum(w * yi) / np.sum(w)
    q = np.sum(w * (yi - fe) ** 2)
    c = np.sum(w) - np.sum(w ** 2) / np.sum(w)
    tau2 = max(0.0, (q - (k - 1)) / c) if c > 0 else 0.0
    ws = 1 / (vi + tau2)
    est = np.sum(ws * yi) / np.sum(ws)
    se = math.sqrt(1 / np.sum(ws))
    i2 = max(0.0, (q - (k - 1)) / q) * 100 if q > 0 else 0.0
    return dict(k=k, est=est, se=se, lo=est - 1.96 * se, hi=est + 1.96 * se,
                tau2=tau2, i2=i2, q=q)


def fe_pool(yi, vi):
    """Fixed-effect (inverse-variance) pooled estimate."""
    yi, vi = np.asarray(yi, float), np.asarray(vi, float)
    m = np.isfinite(yi) & np.isfinite(vi) & (vi > 0)
    yi, vi = yi[m], vi[m]
    k = len(yi)
    if k == 0:
        return dict(k=0, est=np.nan, se=np.nan, lo=np.nan, hi=np.nan)
    w = 1 / vi
    est = np.sum(w * yi) / np.sum(w)
    se = math.sqrt(1 / np.sum(w))
    return dict(k=k, est=est, se=se, lo=est - 1.96 * se, hi=est + 1.96 * se)


# ---------------------------------------------------------------------------
# WLS / CRVE meta-regression (D2: one fitter, t(G-1) CRVE when clustered)
# ---------------------------------------------------------------------------
def wls(y, x, w, groups=None, rho=0.0):
    """Weighted least squares ``y = a + b*x`` with fixed (known) variances.

    Without ``groups`` the inference is model-based: coefficient covariance
    ``sigma2 * (X'WX)^-1`` with ``sigma2`` the residual variance, t on ``n-2``
    df.  With ``groups`` the inference is cluster-robust (CR1) using an
    exchangeable working correlation ``rho`` within each cluster and t on
    ``G-1`` df; the model-based result is kept as ``*_model`` sensitivity keys.

    Returned keys (back-compat): ``k, a, se_a, t_a, p_a, b, se_b, t_b, p_b, tau2``.
    """
    y = np.asarray(y, float)
    x = np.asarray(x, float)
    w = np.asarray(w, float)
    if groups is None or len(np.asarray(groups)) != len(y):
        keep = np.isfinite(y) & np.isfinite(x) & np.isfinite(w) & (w > 0)
        y, x, w, g = y[keep], x[keep], w[keep], None
    else:
        g = np.asarray([str(v) for v in groups])
        keep = np.isfinite(y) & np.isfinite(x) & np.isfinite(w) & (w > 0)
        y, x, w, g = y[keep], x[keep], w[keep], g[keep]
    k = len(y)
    nan = dict(k=k, a=np.nan, se_a=np.nan, t_a=np.nan, p_a=np.nan, b=np.nan,
               se_b=np.nan, t_b=np.nan, p_b=np.nan, tau2=np.nan,
               se_b_model=np.nan, t_b_model=np.nan, p_b_model=np.nan, df=np.nan)
    if k < 3:
        return nan
    X = np.column_stack([np.ones(k), x])
    XtWX = X.T @ (X * w[:, None])
    try:
        XtWX_inv = np.linalg.inv(XtWX)
    except np.linalg.LinAlgError:
        return nan
    beta = XtWX_inv @ (X.T @ (w * y))
    resid = y - X @ beta
    dof_model = k - 2
    sigma2 = float(resid @ (w * resid)) / dof_model if dof_model > 0 else np.nan
    se_a_model = math.sqrt(max(sigma2 * XtWX_inv[0, 0], 0)) if np.isfinite(sigma2) else np.nan
    se_b_model = math.sqrt(max(sigma2 * XtWX_inv[1, 1], 0)) if np.isfinite(sigma2) else np.nan
    t_a_model = beta[0] / se_a_model if se_a_model and np.isfinite(se_a_model) else np.nan
    t_b_model = beta[1] / se_b_model if se_b_model and np.isfinite(se_b_model) else np.nan
    out = dict(k=k, a=beta[0], b=beta[1], tau2=dl_random(y, 1 / w)["tau2"],
               se_a=se_a_model, t_a=t_a_model,
               p_a=(2 * _st.t.sf(abs(t_a_model), dof_model)
                    if (bool(_st) and np.isfinite(t_a_model)) else np.nan),
               se_b=se_b_model, t_b=t_b_model,
               p_b=(2 * _st.t.sf(abs(t_b_model), dof_model)
                    if (bool(_st) and np.isfinite(t_b_model)) else np.nan),
               se_b_model=se_b_model, t_b_model=t_b_model,
               p_b_model=(2 * _st.t.sf(abs(t_b_model), dof_model)
                          if (bool(_st) and np.isfinite(t_b_model)) else np.nan),
               df=float(dof_model))
    if g is None:
        return out
    # cluster-robust (CR1) sandwich with an exchangeable working correlation
    clusters = list(dict.fromkeys(g))
    G = len(clusters)
    if G < 2:
        return out
    XtWX_c = X.T @ (X * w[:, None])
    try:
        bread = np.linalg.inv(XtWX_c)
    except np.linalg.LinAlgError:
        return out
    meat = np.zeros((2, 2))
    for c in clusters:
        idx = g == c
        xc = X[idx]
        wc = w[idx]
        ec = resid[idx]
        if rho and len(ec) > 1:
            # exchangeable working correlation within the cluster (weighted score)
            v = 1.0 / wc
            a_, b_ = _exchangeable_inverse(v, rho)
            s = np.sqrt(v)
            invs = 1.0 / s
            Dg = a_ * np.sum(invs ** 2) + b_ * (np.sum(invs)) ** 2
            u = (a_ * np.sum(ec / v) + b_ * np.sum(ec / s) * np.sum(invs)) / Dg
            score = u * (xc.T @ wc)  # working-GLS score direction
        else:
            score = xc.T @ (wc * ec)
        meat += np.outer(score, score)
    cov = bread @ meat @ bread
    f = (G / (G - 1.0)) * ((k - 1.0) / (k - 2.0)) if k > 2 else (G / (G - 1.0))
    cov = cov * f
    se_a = math.sqrt(max(cov[0, 0], 0.0))
    se_b = math.sqrt(max(cov[1, 1], 0.0))
    df = G - 1
    tc = float(_st.t.ppf(0.975, df)) if bool(_st) else 1.96
    out.update({
        "se_a": se_a, "t_a": beta[0] / se_a if se_a > 0 else np.nan,
        "p_a": (2 * _st.t.sf(abs(beta[0] / se_a), df)
                if (bool(_st) and se_a > 0) else np.nan),
        "se_b": se_b, "t_b": beta[1] / se_b if se_b > 0 else np.nan,
        "p_b": (2 * _st.t.sf(abs(beta[1] / se_b), df)
                if (bool(_st) and se_b > 0) else np.nan),
        "b_lo": beta[1] - tc * se_b, "b_hi": beta[1] + tc * se_b,
        "n_clusters": G, "df_crve": df,
    })
    return out


# back-compat aliases
_wls = wls


def moderator_contrast(yi, vi, study, x):
    """Single-moderator meta-regression contrast (WLS of effect on ``x``)."""
    y = np.asarray(yi, float)
    v = np.asarray(vi, float)
    xx = np.asarray(x, float)
    m = np.isfinite(y) & np.isfinite(v) & (v > 0) & np.isfinite(xx)
    if m.sum() < 3:
        return None
    r = wls(y[m], xx[m], 1.0 / v[m])
    return {"moderator": "moderator", "k": r["k"], "est": r["b"], "se": r["se_b"],
            "lo": r["b"] - 1.96 * r["se_b"], "hi": r["b"] + 1.96 * r["se_b"],
            "t": r["t_b"], "p": r["p_b"]}


# ---------------------------------------------------------------------------
# publication-bias battery
# ---------------------------------------------------------------------------
def egger_pet(yi, vi):
    """Egger's regression test and the PET estimate (WLS of effect on SE)."""
    yi, vi = np.asarray(yi, float), np.asarray(vi, float)
    se = np.sqrt(np.maximum(vi, 0.0))
    r = _wls(yi, se, 1.0 / vi)
    return dict(k=r["k"], intercept=r["a"], se=r["se_a"], t=r["t_a"], p=r["p_a"],
                slope=r["b"], slope_se=r["b"], slope_se_est=r["se_b"], slope_t=r["t_b"],
                slope_p=r["p_b"], p_slope=r["p_b"], se_label="SE")


def peese(yi, vi):
    """PEESE estimate: WLS of effect on the variance (weight 1/vi)."""
    yi, vi = np.asarray(yi, float), np.asarray(vi, float)
    r = _wls(yi, vi, 1.0 / vi)
    return dict(k=r["k"], intercept=r["a"], se=r["se_a"], t=r["t_a"], p=r["p_a"],
                slope_var=r["b"], p_slope=r["p_b"])


def pet_peese(yi, vi):
    """PET-PEESE decision rule (Stanley & Doucouliagos)."""
    pet = egger_pet(yi, vi)
    pe = peese(yi, vi)
    prefer = "PEESE" if (np.isfinite(pet["p"]) and pet["p"] < 0.05) else "PET"
    chosen = pe if prefer == "PEESE" else pet
    return {"pet": pet, "peese": pe, "prefer": prefer,
            "estimate": chosen["intercept"], "se": chosen["se"],
            "lo": chosen["intercept"] - 1.96 * chosen["se"],
            "hi": chosen["intercept"] + 1.96 * chosen["se"]}


def _midranks(a):
    """Average ranks (1..n), ties shared."""
    a = np.asarray(a, float)
    order = np.argsort(a, kind="mergesort")
    ranks = np.empty(len(a), float)
    sa = a[order]
    i = 0
    while i < len(a):
        j = i
        while j + 1 < len(a) and sa[j + 1] == sa[i]:
            j += 1
        ranks[order[i:j + 1]] = 0.5 * (i + j) + 1.0
        i = j + 1
    return ranks


def trim_and_fill(yi, vi, estimator="L0", side="auto"):
    """Duval & Tweedie trim-and-fill (random-effects, rank-based, L0)."""
    yi = np.asarray(yi, float)
    vi = np.asarray(vi, float)
    m = np.isfinite(yi) & np.isfinite(vi) & (vi > 0)
    yi, vi = yi[m], vi[m]
    n = len(yi)
    if n < 4:
        return {"k0": np.nan, "side": side, "adjusted": np.nan, "adjusted_se": np.nan,
                "adjusted_lo": np.nan, "adjusted_hi": np.nan, "n_imputed": 0,
                "observed": dl_random(yi, vi), "note": "too few studies"}

    def run(side_sign):
        order = np.argsort(yi, kind="mergesort")

        def est_on(idx):
            k = len(idx)
            if k < 3:
                return 0
            mu = dl_random(yi[idx], vi[idx])["est"]
            if not np.isfinite(mu):
                return 0
            x = yi[idx] - mu
            ranks = _midranks(np.abs(x))
            T = float(np.sum(ranks[x > 0])) if side_sign > 0 else float(np.sum(ranks[x < 0]))
            l0 = (4 * T - k * (k + 1)) / (2 * k - 1)
            return int(max(0, min(k - 1, round(l0))))

        k0 = est_on(np.arange(n))
        for _ in range(100):
            if k0 <= 0:
                break
            keep = order[:-k0] if side_sign > 0 else order[k0:]
            if len(keep) < 3:
                k0 = 0
                break
            k1 = est_on(keep)
            if k1 <= k0:
                break
            k0 = k1
        if k0 > 0:
            keep = order[:-k0] if side_sign > 0 else order[k0:]
        else:
            keep = np.arange(n)
        if len(keep) < 3:
            keep = np.arange(n)
            k0 = 0
        mu_trim = dl_random(yi[keep], vi[keep])["est"]
        trimmed = np.setdiff1d(np.arange(n), keep)
        total = int(len(trimmed))
        if total > 0:
            imp_y = 2 * mu_trim - yi[trimmed]
            imp_v = vi[trimmed]
            all_y = np.concatenate([yi, imp_y])
            all_v = np.concatenate([vi, imp_v])
        else:
            all_y, all_v = yi, vi
        adj = dl_random(all_y, all_v)
        return dict(k0=total, mu_trim=mu_trim, all_y=all_y, all_v=all_v, adj=adj)

    if side == "auto":
        cand = []
        for s in (+1, -1):
            r = run(s)
            cand.append((r["k0"], s, r))
        cand.sort(key=lambda t: (-t[0], t[1]))
        k0, s, r = cand[0]
        side_used = "left-suppressed(trim right)" if s > 0 else "right-suppressed(trim left)"
    else:
        s = +1 if side == "left" else -1
        r = run(s)
        k0 = r["k0"]
        side_used = side
    return {"k0": k0, "side": side_used, "n_imputed": k0,
            "adjusted": r["adj"]["est"], "adjusted_se": r["adj"]["se"],
            "adjusted_lo": r["adj"]["lo"], "adjusted_hi": r["adj"]["hi"],
            "observed": dl_random(yi, vi)}


def p_curve(pvals):
    """p-curve right-skew test (binomial) for the subset with p < .05."""
    p = np.asarray([x for x in np.asarray(pvals, float) if np.isfinite(x)], float)
    sig = p[p < 0.05]
    n = len(sig)
    klow = int(np.sum(sig < 0.025))
    if n == 0:
        return {"n_sig": 0, "n_below_025": 0, "prop_below_025": np.nan, "p_right_skew": np.nan}
    if bool(_st):
        pb = float(_st.binom.sf(klow - 1, n, 0.5))
    else:
        pb = np.nan
    return {"n_sig": n, "n_below_025": klow, "prop_below_025": klow / n, "p_right_skew": pb}


def p_uniform(yi, vi):
    """p-uniform effect estimate (van Assen, van Aert & Wicherts 2015)."""
    yi = np.asarray(yi, float)
    vi = np.asarray(vi, float)
    m = np.isfinite(yi) & np.isfinite(vi) & (vi > 0)
    yi, vi = yi[m], vi[m]
    if not len(yi) or not bool(_st):
        return {"delta": np.nan, "n": len(yi)}
    se = np.sqrt(vi)
    p = 2 * _st.norm.sf(np.abs(yi) / se)
    keep = p < 0.05
    y, s = yi[keep], se[keep]
    if len(y) < 3:
        return {"delta": np.nan, "n": len(y)}
    grid = np.linspace(min(-2.0, float(np.min(y)) - 2), max(2.0, float(np.max(y)) + 2), 801)
    best, best_ll = np.nan, -np.inf
    for d in grid:
        prob = (_st.norm.cdf((-1.96 * s - d) / s) + 1 - _st.norm.cdf((1.96 * s - d) / s))
        dens = (_st.norm.pdf((y - d) / s) / s)
        with np.errstate(divide="ignore", invalid="ignore"):
            ll = float(np.sum(np.log(dens) - np.log(np.maximum(prob, 1e-12))))
        if np.isfinite(ll) and ll > best_ll:
            best_ll, best = ll, d
    return {"delta": best, "n": len(y)}


# ---------------------------------------------------------------------------
# two-level / cluster-robust / RVE / three-level dependence-aware pooling
# ---------------------------------------------------------------------------
def two_level_re(yi, vi, study):
    """Two-level random-effects model (effects nested within studies).

    Two-stage implementation: within-study fixed-effect combination, then a
    DerSimonian-Laird combination across studies.
    """
    import pandas as _pd  # local import: stat_core stays importable without pandas use
    df = _pd.DataFrame({"y": yi, "v": vi, "s": np.asarray(study)}).dropna()
    df = df[np.isfinite(df["y"]) & np.isfinite(df["v"]) & (df["v"] > 0)]
    if not len(df):
        return dict(k=0, n_studies=0, est=np.nan, se=np.nan, lo=np.nan, hi=np.nan,
                    tau2_between=np.nan, i2=np.nan)
    st_est, st_var = [], []
    for _, g in df.groupby("s"):
        w = 1 / g["v"].to_numpy(float)
        y = g["y"].to_numpy(float)
        st_est.append(float(np.sum(w * y) / np.sum(w)))
        st_var.append(float(1 / np.sum(w)))
    r = dl_random(st_est, st_var)
    return dict(k=len(df), n_studies=len(st_est), est=r["est"], se=r["se"],
                lo=r["lo"], hi=r["hi"], tau2_between=r["tau2"], i2=r["i2"])


def cluster_robust(yi, vi, study, p=1):
    """Fixed-effect pooled estimate with study-clustered (CR1) sandwich SE.

    D3: full CR1 finite-sample factor ``(G/(G-1))*((n-1)/(n-p))`` (p = 1 for the
    intercept-only pool, so numerically identical to the previous ``G/(G-1)``;
    the dead ``(k-1)/(k-1)`` is gone and the general formula is now exercised).
    """
    import pandas as _pd
    df = _pd.DataFrame({"y": np.asarray(yi, float), "v": np.asarray(vi, float),
                        "s": np.asarray(study)}).dropna()
    df = df[np.isfinite(df["y"]) & np.isfinite(df["v"]) & (df["v"] > 0)]
    k = len(df)
    if k < 2:
        return dict(k=k, n_clusters=0, est=np.nan, se=np.nan, lo=np.nan, hi=np.nan)
    w = 1 / df["v"].to_numpy(float)
    y = df["y"].to_numpy(float)
    est = float(np.sum(w * y) / np.sum(w))
    e = y - est
    clusters = df["s"].astype(str).to_numpy()
    j = len(set(clusters))
    u = np.array([np.sum(w[clusters == c] * e[clusters == c]) for c in set(clusters)])
    bread = np.sum(w)
    var = np.sum(u ** 2) / bread ** 2
    if j > 1 and k > p:
        var *= (j / (j - 1)) * ((k - 1.0) / (k - p))
    se = math.sqrt(max(var, 0))
    return dict(k=k, n_clusters=j, est=est, se=se, lo=est - 1.96 * se, hi=est + 1.96 * se)


def _cluster_seq(clusters):
    """Ordered unique cluster labels (as strings)."""
    return list(dict.fromkeys(str(c) for c in clusters))


def _exchangeable_inverse(v, rho):
    """Return ``(a, b)`` with ``(V^-1)_ij = (a*delta_ij + b)/(s_i s_j)``.

    ``V`` is the exchangeable working covariance ``V_ij = rho*sqrt(v_i v_j)``
    (i != j), ``V_ii = v_i``; ``s_i = sqrt(v_i)``.
    """
    n = len(v)
    if n == 1:
        return 1.0 / float(v[0]), 0.0
    rho = min(max(float(rho), -1.0 / (n - 1) + 1e-9), 1.0 - 1e-9)
    a = 1.0 / (1.0 - rho)
    b = -rho / ((1.0 - rho) * (1.0 + (n - 1) * rho))
    return a, b


def rve_intercept(yi, vi, cluster, rho=0.5):
    """Intercept-only robust variance estimation, correlated-effects model.

    * **Weights** (Hedges, Tipton & Johnson 2010, as in ``robumeta`` with
      ``modelweights="CORR"``): every effect of cluster ``j`` gets
      ``w_j = 1 / (k_j * (mean v_j + tau2))``, so a cluster's total weight is
      ``1 / (mean v_j + tau2)`` whatever its number of effects.
    * **tau2**: their method-of-moments estimator from the residuals under the
      preliminary weights ``1 / (k_j * mean v_j)``.  ``rho`` (the assumed
      within-cluster correlation of the sampling errors) enters here only.
    * **Inference** (Tipton 2015): CR2 bias-reduced linearisation with the
      inverse weights as working model, Satterthwaite degrees of freedom and a
      ``t(df)`` interval (``clubSandwich``'s ``CR2`` / ``coef_test``).  With
      ``df < 4`` the interval is not trustworthy (Tipton 2015).
    """
    y = np.asarray(yi, float)
    v = np.asarray(vi, float)
    g = np.asarray([str(c) for c in cluster])
    m = np.isfinite(y) & np.isfinite(v) & (v > 0)
    y, v, g = y[m], v[m], g[m]
    k = len(y)
    clusters = _cluster_seq(g)
    G = len(clusters)
    estimator = "CE-CR2"
    nan = dict(k=k, n_clusters=G, est=np.nan, se=np.nan, lo=np.nan, hi=np.nan,
               max_weight_share=np.nan, max_weight_cluster="", df=np.nan,
               tau2=np.nan, estimator=estimator)
    if k < 2 or G < 1:
        return nan
    if G < 2:
        w = 1.0 / v
        est = float(np.sum(w * y) / np.sum(w))
        se = float(math.sqrt(1.0 / np.sum(w)))
        return dict(k=k, n_clusters=1, est=est, se=se, lo=est - 1.96 * se,
                    hi=est + 1.96 * se, max_weight_share=1.0,
                    max_weight_cluster=clusters[0], df=0, tau2=0.0, estimator=estimator)
    code = {c: j for j, c in enumerate(clusters)}
    j = np.array([code[c] for c in g])
    kj = np.bincount(j).astype(float)
    vbar = np.bincount(j, weights=v) / kj
    ybar = np.bincount(j, weights=y) / kj
    rho = min(max(float(rho), 0.0), 1.0)
    # method-of-moments tau2 under the preliminary weights w0 = 1/(k_j vbar_j)
    W0 = 1.0 / vbar                       # cluster totals k_j * w0_j
    w0 = W0 / kj
    S0 = float(np.sum(W0))
    b0 = float(np.sum(W0 * ybar)) / S0
    q = float(np.sum(w0[j] * (y - b0) ** 2))
    null_q = G - float(np.sum(w0 * (1.0 + rho * (kj - 1.0)))) / S0   # E[Q | tau2=0]
    slope = S0 - float(np.sum(W0 ** 2)) / S0
    tau2 = max(0.0, (q - null_q) / slope) if slope > 0 else 0.0
    # estimate, CR2 variance and Satterthwaite df (closed forms for an intercept
    # with weights constant within cluster)
    W = 1.0 / (vbar + tau2)
    p = W / float(np.sum(W))
    est = float(np.sum(p * ybar))
    one_minus = np.maximum(1.0 - p, 1e-12)
    se = math.sqrt(max(float(np.sum((p * (ybar - est)) ** 2 / one_minus)), 0.0))
    a2 = p ** 2 / one_minus
    denom = float(np.sum(p ** 2) + np.sum(a2) ** 2 - np.sum(a2 ** 2))
    df = 1.0 / denom if denom > 0 else float(G - 1)
    tc = float(_st.t.ppf(0.975, df)) if bool(_st) else 1.96
    top = int(np.argmax(p))
    return dict(k=k, n_clusters=G, est=est, se=se, lo=est - tc * se, hi=est + tc * se,
                max_weight_share=float(p[top]), max_weight_cluster=clusters[top],
                df=df, tau2=tau2, estimator=estimator)


def _nested_eval(theta, y, v, cl, st, cl_study, derivs=False):
    """REML log-likelihood of the nested intercept model at ``theta``.

    ``theta = (tau2_effect, tau2_cluster, tau2_study)``; ``cl``/``st`` index the
    cluster and study of every effect and ``cl_study`` the study of every
    cluster.  The marginal covariance is block diagonal by study,
    ``diag(v + t_e) + t_c * [same cluster] + t_s * [same study]``, and is
    inverted exactly by applying Sherman-Morrison twice, in O(k).
    """
    t_e, t_c, t_s = theta
    nc, ns = len(cl_study), int(st.max()) + 1
    d = v + t_e
    inv_d = 1.0 / d
    a = np.bincount(cl, weights=inv_d, minlength=nc)
    qc = 1.0 + t_c * a
    ac = a / qc                                    # 1' A_cluster^-1 1
    b = np.bincount(cl_study, weights=ac, minlength=ns)
    qs = 1.0 + t_s * b

    def solve(z):
        """V^-1 z."""
        zc = np.bincount(cl, weights=z * inv_d, minlength=nc)
        u = (z - (t_c * zc / qc)[cl]) * inv_d      # A^-1 z
        us = np.bincount(cl_study, weights=zc / qc, minlength=ns)
        return u - inv_d / qc[cl] * (t_s * us / qs)[st]

    x = solve(np.ones_like(y))
    xtx = float(np.sum(x))                         # 1' V^-1 1
    mu = float(np.dot(x, y)) / xtx
    e = y - mu
    r = solve(e)                                   # = P y
    logdet = float(np.sum(np.log(d)) + np.sum(np.log(qc)) + np.sum(np.log(qs)))
    ll = -0.5 * (logdet + math.log(xtx) + float(np.dot(e, r)))
    out = dict(ll=ll, mu=mu, var=1.0 / xtx)
    if not derivs:
        return out

    def csum(z):
        return np.bincount(cl, weights=z, minlength=nc)

    def ssum(z):
        return np.bincount(st, weights=z, minlength=ns)

    h = inv_d / qc[cl]                             # A^-1 1
    cs = t_s / qs
    tr = np.array([
        np.sum(inv_d - (t_c / qc)[cl] * inv_d ** 2 - cs[st] * h ** 2),
        np.sum(ac - cs[cl_study] * ac ** 2),
        np.sum(b / qs)])
    rr = np.array([np.dot(r, r), np.sum(csum(r) ** 2), np.sum(ssum(r) ** 2)])
    xx = np.array([np.dot(x, x), np.sum(csum(x) ** 2), np.sum(ssum(x) ** 2)])
    out["grad"] = 0.5 * (rr - tr + xx / xtx)
    work = [r, csum(r)[cl], ssum(r)[st]]
    pw = [solve(w) - x * float(np.dot(x, w)) / xtx for w in work]
    out["ai"] = 0.5 * np.array([[float(np.dot(wk, pl)) for pl in pw] for wk in work])
    return out


def _nested_eval_x(theta, y, X, v, cl, st, cl_study, derivs=False):
    """REML log-likelihood of the nested model with fixed effects ``X`` (k x p) at ``theta``.

    The meta-regression twin of :func:`_nested_eval` (same covariance, same exact
    Sherman-Morrison inverse, same constant-free REML log-likelihood
    ``-0.5 (log|V| + log|X'V^-1X| + e'V^-1 e)``); with ``X`` a column of ones it is the
    intercept model.  Adds ``beta`` and ``cov`` (``(X'V^-1X)^-1``) to the result.
    """
    t_e, t_c, t_s = theta
    nc, ns = len(cl_study), int(st.max()) + 1
    d = v + t_e
    inv_d = 1.0 / d
    a = np.bincount(cl, weights=inv_d, minlength=nc)
    qc = 1.0 + t_c * a
    ac = a / qc
    b = np.bincount(cl_study, weights=ac, minlength=ns)
    qs = 1.0 + t_s * b

    def solve(z):
        zc = np.bincount(cl, weights=z * inv_d, minlength=nc)
        u = (z - (t_c * zc / qc)[cl]) * inv_d
        us = np.bincount(cl_study, weights=zc / qc, minlength=ns)
        return u - inv_d / qc[cl] * (t_s * us / qs)[st]

    p = X.shape[1]
    Xs = np.column_stack([solve(X[:, j]) for j in range(p)])     # V^-1 X
    M = X.T @ Xs
    Minv = np.linalg.inv(M)
    beta = Minv @ (Xs.T @ y)
    e = y - X @ beta
    r = solve(e)                                                   # = P y
    sign, logdet_m = np.linalg.slogdet(M)
    logdet = float(np.sum(np.log(d)) + np.sum(np.log(qc)) + np.sum(np.log(qs)))
    ll = -0.5 * (logdet + float(logdet_m) + float(np.dot(e, r)))
    out = dict(ll=ll, beta=beta, cov=Minv, q=float(np.dot(e, r)))
    if not derivs:
        return out

    def csum(z):
        return np.bincount(cl, weights=z, minlength=nc)

    def ssum(z):
        return np.bincount(st, weights=z, minlength=ns)

    h = inv_d / qc[cl]
    cs = t_s / qs
    tr = np.array([
        np.sum(inv_d - (t_c / qc)[cl] * inv_d ** 2 - cs[st] * h ** 2),
        np.sum(ac - cs[cl_study] * ac ** 2),
        np.sum(b / qs)])
    rr = np.array([np.dot(r, r), np.sum(csum(r) ** 2), np.sum(ssum(r) ** 2)])
    C = np.column_stack([csum(Xs[:, j]) for j in range(p)])
    S = np.column_stack([ssum(Xs[:, j]) for j in range(p)])
    xx = np.array([np.trace(Minv @ (G.T @ G)) for G in (Xs, C, S)])
    out["grad"] = 0.5 * (rr - tr + xx)
    work = [r, csum(r)[cl], ssum(r)[st]]
    pw = [solve(w) - Xs @ (Minv @ (Xs.T @ w)) for w in work]
    out["ai"] = 0.5 * np.array([[float(np.dot(wk, pl)) for pl in pw] for wk in work])
    return out


def _nested_reml(y, v, cl, st, cl_study, free, ev=None):
    """REML variance components (average-information Newton, kept >= 0).

    ``free`` flags the components that are estimated; the rest stay 0.  Returns
    ``(theta, converged)``.  ``ev(theta, derivs)`` replaces the intercept model's
    likelihood (the meta-regression passes its own); the default path is unchanged.
    """
    if ev is None:
        def ev(t, derivs=False):
            return _nested_eval(t, y, v, cl, st, cl_study, derivs=derivs)
    theta = np.zeros(3)
    if not free.any():
        return theta, True
    start = max(float(np.var(y, ddof=1)) - float(np.median(v)), 0.01)
    theta[free] = start / int(free.sum())
    for _ in range(200):
        cur = ev(theta, derivs=True)
        grad, ai = cur["grad"], cur["ai"]
        act = free & ((theta > 0) | (grad > 0))
        if not act.any():
            return theta, True
        diag = np.maximum(np.diag(ai)[act], 1e-12)
        try:
            newton = np.linalg.solve(ai[np.ix_(act, act)], grad[act])
        except np.linalg.LinAlgError:
            newton = grad[act] / diag
        new = None
        for step in (newton, grad[act] / diag):    # Newton, else scaled gradient
            for halving in range(50):
                cand = theta.copy()
                cand[act] = np.maximum(theta[act] + step * 0.5 ** halving, 0.0)
                if ev(cand)["ll"] > cur["ll"]:
                    new = cand
                    break
            if new is not None:
                break
        if new is None:                            # no uphill step left
            break
        moved = float(np.max(np.abs(new - theta)))
        theta = new
        if moved < 1e-10 * (1.0 + float(np.max(theta))):
            break
    else:
        return theta, False
    return _nested_polish(theta, y, v, cl, st, cl_study, free, ev=ev), True


def _nested_polish(theta, y, v, cl, st, cl_study, free, ev=None):
    """Newton steps judged by the score, past the log-likelihood's rounding noise.

    Keeps the result independent of row order to well within the 1e-9 parity
    tolerance between the app and the published tables.
    """
    if ev is None:
        def ev(t, derivs=False):
            return _nested_eval(t, y, v, cl, st, cl_study, derivs=derivs)

    def score(t):
        r = ev(t, derivs=True)
        act = free & ((t > 0) | (r["grad"] > 0))
        return r, act, float(np.max(np.abs(r["grad"][act]))) if act.any() else 0.0

    cur, act, size = score(theta)
    for _ in range(30):
        if size == 0.0:
            break
        try:
            step = np.linalg.solve(cur["ai"][np.ix_(act, act)], cur["grad"][act])
        except np.linalg.LinAlgError:
            break
        cand = theta.copy()
        cand[act] = np.maximum(theta[act] + step, 0.0)
        nxt, nxt_act, nxt_size = score(cand)
        if not nxt_size < size:
            break
        theta, cur, act, size = cand, nxt, nxt_act, nxt_size
    return theta


def typical_variance(vi):
    """Typical within-study sampling variance (Higgins & Thompson, 2002).

    ``(k - 1) * sum(w) / (sum(w)^2 - sum(w^2))`` with ``w = 1/v``: the sampling
    term in the I^2 of every level of the multilevel model (Cheung, 2014).
    """
    v = np.asarray(vi, float)
    v = v[np.isfinite(v) & (v > 0)]
    if len(v) < 2:
        return float(v[0]) if len(v) else np.nan
    w = 1.0 / v
    spread = float(np.sum(w) ** 2 - np.sum(w ** 2))
    return (len(v) - 1) * float(np.sum(w)) / spread


def three_level_re(yi, vi, cluster, study, effect_level=True):
    """Multilevel random-effects model: effects in experiments in studies (REML).

    ``y = mu + u_study + u_experiment + u_effect + sampling error``, i.e.
    ``metafor::rma.mv(yi, vi, random = ~ 1 | study/cluster/effect)``.  The
    estimate is GLS under the block-structured marginal covariance and
    ``se = sqrt(1 / 1'V^-1 1)`` with a normal 95% interval, so dependent
    contrasts of one study are not counted as independent.

    ``effect_level=False`` drops the contrast-level component
    (``~ 1 | study/cluster``), which assumes that all contrasts of one
    experiment share one true effect.

    A component the data cannot separate from the level above it (no study with
    two experiments, no experiment with two contrasts, a single study) is fixed
    at 0 and its variance is carried by the level above.

    ``tau2_study`` / ``tau2_cluster`` / ``tau2_effect`` are the variances
    between studies, between experiments of one study and between contrasts of
    one experiment; ``i2`` is the share of all three in the total variance.
    """
    y = np.asarray(yi, float)
    v = np.asarray(vi, float)
    g = np.asarray([str(c) for c in cluster])
    s = np.asarray([str(x) for x in study])
    m = np.isfinite(y) & np.isfinite(v) & (v > 0)
    y, v, g, s = y[m], v[m], g[m], s[m]
    k = len(y)
    nan = dict(k=k, n_clusters=0, n_studies=0, est=np.nan, se=np.nan, lo=np.nan,
               hi=np.nan, tau2_cluster=np.nan, tau2_study=np.nan,
               tau2_effect=np.nan, i2=np.nan, estimator="REML", converged=False)
    if k == 0:
        return nan
    studies = _cluster_seq(s)
    study_code = {x: i for i, x in enumerate(studies)}
    st = np.array([study_code[x] for x in s])
    # experiments are nested in studies: key them by (study, cluster)
    pairs = {}
    cl = np.array([pairs.setdefault(key, len(pairs)) for key in zip(s, g)])
    cl_study = np.array([study_code[key[0]] for key in pairs])
    free = np.array([
        effect_level and k > len(pairs),            # an experiment with 2+ contrasts
        len(pairs) > len(studies),                  # a study with 2+ experiments
        len(studies) > 1])
    if k > 1:
        theta, converged = _nested_reml(y, v, cl, st, cl_study, free)
    else:
        theta, converged = np.zeros(3), True
    fit = _nested_eval(theta, y, v, cl, st, cl_study)
    est, se = fit["mu"], math.sqrt(fit["var"])
    total = float(np.sum(theta))
    i2 = 0.0
    if k > 1:
        i2 = 100.0 * total / (total + typical_variance(v))
    return dict(k=k, n_clusters=len(_cluster_seq(g)), n_studies=len(studies),
                est=est, se=se, lo=est - 1.96 * se, hi=est + 1.96 * se,
                tau2_cluster=float(theta[1]), tau2_study=float(theta[2]),
                tau2_effect=float(theta[0]), i2=i2, estimator="REML",
                converged=bool(converged))


def three_level_meta_reg(yi, X, vi, cluster, study, effect_level=True, terms=None):
    """Three-level random-effects meta-regression (REML): the moderator model of the headline.

    ``y = X beta + u_study + u_experiment + u_effect + sampling error``, i.e.
    ``metafor::rma.mv(yi, vi, mods = X, random = ~ 1 | study/cluster/effect)`` with the
    dependence structure of :func:`three_level_re` (``cluster`` = experiment id and
    ``study`` = study key of every contrast, experiments keyed by (study, cluster); a level
    the data cannot separate is fixed at 0 exactly as there).  ``X`` carries its own
    intercept column.  Inference is model-based, like ``rma.mv``'s default and the REML
    headline: ``se = sqrt(diag((X'V^-1X)^-1))`` at the REML variances, z tests and normal
    95% intervals; ``qm`` is the Wald chi-square of every column but the first.

    Returns ``None`` when there are not more contrasts than coefficients or ``X`` is rank
    deficient.  With ``X`` a column of ones the estimate and the variances are those of
    ``three_level_re`` (tested to 1e-6).
    """
    y = np.asarray(yi, float)
    Xa = np.asarray(X, float)
    if Xa.ndim == 1:
        Xa = Xa[:, None]
    v = np.asarray(vi, float)
    g = np.asarray([str(c) for c in cluster])
    s = np.asarray([str(x) for x in study])
    m = np.isfinite(y) & np.isfinite(v) & (v > 0) & np.all(np.isfinite(Xa), axis=1)
    y, Xa, v, g, s = y[m], Xa[m], v[m], g[m], s[m]
    k, p = Xa.shape
    if k <= p or np.linalg.matrix_rank(Xa) < p:
        return None
    studies = _cluster_seq(s)
    study_code = {x: i for i, x in enumerate(studies)}
    st = np.array([study_code[x] for x in s])
    pairs = {}
    cl = np.array([pairs.setdefault(key, len(pairs)) for key in zip(s, g)])
    cl_study = np.array([study_code[key[0]] for key in pairs])
    free = np.array([
        effect_level and k > len(pairs),
        len(pairs) > len(studies),
        len(studies) > 1])

    def ev(t, derivs=False):
        return _nested_eval_x(t, y, Xa, v, cl, st, cl_study, derivs=derivs)

    theta, converged = _nested_reml(y, v, cl, st, cl_study, free, ev=ev)
    fit = ev(theta)
    beta, cov = fit["beta"], fit["cov"]
    se = np.sqrt(np.maximum(np.diag(cov), 0.0))
    names = list(terms) if terms is not None else (
        ["Intercept"] + [f"x{j}" for j in range(1, p)])
    out_terms = []
    for j in range(p):
        z = float(beta[j] / se[j]) if se[j] > 0 else float("nan")
        pz = math.erfc(abs(z) / math.sqrt(2.0)) if math.isfinite(z) else float("nan")
        out_terms.append({"term": names[j], "estimate": float(beta[j]), "se": float(se[j]),
                          "z": z, "p": pz, "lo": float(beta[j] - 1.96 * se[j]),
                          "hi": float(beta[j] + 1.96 * se[j])})
    qm = qm_p = None
    qm_df = p - 1
    if p > 1:
        b = beta[1:]
        try:
            qm = float(b @ np.linalg.solve(cov[1:, 1:], b))
            qm_p = (float(_st.chi2.sf(qm, qm_df)) if bool(_st)
                    else float("nan"))
        except np.linalg.LinAlgError:
            qm = qm_p = None
    # GLS R^2: the moderators' share of the generalised residual sum of squares of the
    # intercept-only model, both under the fitted covariance (descriptive)
    q0 = _nested_eval_x(theta, y, np.ones((k, 1)), v, cl, st, cl_study)["q"]
    r2 = (1.0 - fit["q"] / q0) if (p > 1 and q0 > 0) else None
    return dict(k=k, p=p, r2=r2, n_studies=len(studies), n_experiments=len(pairs),
                terms=out_terms, beta=[float(x) for x in beta],
                se=[float(x) for x in se], cov=cov.tolist(),
                tau2_effect=float(theta[0]), tau2_cluster=float(theta[1]),
                tau2_study=float(theta[2]), tau2_total=float(np.sum(theta)),
                free_levels={"contrast": bool(free[0]), "experiment": bool(free[1]),
                             "study": bool(free[2])},
                qm=qm, qm_df=qm_df if p > 1 else None, qm_p=qm_p, ll_reml=float(fit["ll"]),
                estimator="REML", model="three_level", converged=bool(converged))


def three_level_moderator(yi, X, vi, cluster, study, terms=None):
    """:func:`three_level_meta_reg` plus the fit statistics the moderator tables show.

    ``r2_tau``: proportional reduction of the total three-level tau^2 against the
    intercept-only :func:`three_level_re` of the same rows (floored at 0), ``r2_tau_study``
    the same for the between-study tau^2; ``r2`` a GLS R^2 (residual vs intercept-only
    sum of squares under the moderator model's covariance).  ``tau2_null_*`` are the
    intercept-only variances.
    """
    fit = three_level_meta_reg(yi, X, vi, cluster, study, terms=terms)
    if fit is None:
        return None
    y = np.asarray(yi, float)
    v = np.asarray(vi, float)
    null = three_level_re(y, v, cluster, study)
    tot0 = null["tau2_study"] + null["tau2_cluster"] + null["tau2_effect"]
    fit["tau2_null_study"] = null["tau2_study"]
    fit["tau2_null_cluster"] = null["tau2_cluster"]
    fit["tau2_null_effect"] = null["tau2_effect"]
    fit["r2_tau"] = (max(0.0, 1.0 - fit["tau2_total"] / tot0) if tot0 > 0 else None)
    fit["r2_tau_study"] = (max(0.0, 1.0 - fit["tau2_study"] / null["tau2_study"])
                           if null["tau2_study"] > 0 else None)
    fit["i2"] = (100.0 * fit["tau2_total"] / (fit["tau2_total"] + typical_variance(v))
                 if len(v) > 1 else 0.0)
    return fit


def three_level_difference(yi, vi, cluster, study, x):
    """One-moderator three-level contrast: the slope of a 0/1 (or numeric) ``x``.

    The suite's "Difference (meta-regression)" rows: ``est/se/lo/hi/z/p`` of the slope of
    :func:`three_level_meta_reg` with ``[1, x]``, plus ``k`` and the variances.  ``None``
    when the model cannot be fitted.
    """
    xx = np.asarray(x, float)
    fit = three_level_meta_reg(yi, np.column_stack([np.ones(len(xx)), xx]), vi, cluster, study)
    if fit is None:
        return None
    t = fit["terms"][1]
    return {"k": fit["k"], "est": t["estimate"], "se": t["se"], "lo": t["lo"], "hi": t["hi"],
            "z": t["z"], "p": t["p"], "n_studies": fit["n_studies"],
            "n_experiments": fit["n_experiments"], "tau2_study": fit["tau2_study"],
            "tau2_cluster": fit["tau2_cluster"], "tau2_effect": fit["tau2_effect"],
            "model": "three_level_reml", "converged": fit["converged"]}

def max_weight_share(yi, vi, cluster, tau2=0.0):
    """Largest cluster share of inverse-variance weight ``1/(vi + tau2)``."""
    y = np.asarray(yi, float)
    v = np.asarray(vi, float)
    g = np.asarray([str(c) for c in cluster])
    m = np.isfinite(y) & np.isfinite(v) & (v > 0)
    v, g = v[m], g[m]
    if not len(v):
        return np.nan, ""
    w = 1.0 / (v + float(tau2))
    tot = float(np.sum(w))
    if tot <= 0:
        return np.nan, ""
    shares = {c: float(np.sum(w[g == c])) / tot for c in _cluster_seq(g)}
    top = max(shares, key=shares.get)
    return shares[top], top


def pool_dependence(yi, vi, cluster, study, rho_values=(0.5, 0.8)):
    """All dependence-aware pooled estimates for one pool, with the DL comparison.

    The multilevel model nests contrasts in experiments (``cluster``) in studies.
    RVE clusters by ``study`` (owner decision): experiments of one paper are not
    treated as independent, so ``rve_n_clusters`` counts studies and
    ``max_weight_share_rve`` is the largest study's share.
    """
    y = np.asarray(yi, float)
    v = np.asarray(vi, float)
    g = np.asarray([str(c) for c in cluster])
    s = np.asarray([str(x) for x in study])
    m = np.isfinite(y) & np.isfinite(v) & (v > 0)
    y, v, g, s = y[m], v[m], g[m], s[m]
    dl = dl_random(y, v)
    tl = three_level_re(y, v, g, s)
    dlshare, dlcl = max_weight_share(y, v, g, tau2=dl["tau2"])
    out = {
        "dl_k": dl["k"], "dl_est": dl["est"], "dl_se": dl["se"], "dl_lo": dl["lo"],
        "dl_hi": dl["hi"], "dl_tau2": dl["tau2"], "dl_i2": dl["i2"],
        "max_weight_share_dl": dlshare, "max_weight_cluster_dl": dlcl,
        "three_k": tl["k"], "three_est": tl["est"], "three_se": tl["se"],
        "three_lo": tl["lo"], "three_hi": tl["hi"], "tau2_cluster": tl["tau2_cluster"],
        "tau2_study": tl["tau2_study"], "three_i2": tl["i2"],
        "tau2_effect": tl["tau2_effect"], "three_converged": tl["converged"],
        "n_clusters": tl["n_clusters"], "n_studies": tl["n_studies"],
    }
    for rho in rho_values:
        tag = "rve" if float(rho) == 0.5 else f"rve_rho{int(round(float(rho) * 100))}"
        r = rve_intercept(y, v, s, rho=rho)
        out.update({
            f"{tag}_est": r["est"], f"{tag}_se": r["se"],
            f"{tag}_lo": r["lo"], f"{tag}_hi": r["hi"],
            f"{tag}_df": r["df"], f"{tag}_n_clusters": r["n_clusters"],
            f"{tag}_tau2": r["tau2"],
            f"max_weight_share_{tag}": r["max_weight_share"],
            f"max_weight_cluster_{tag}": r["max_weight_cluster"],
        })
    return out


def leave_one_out(yi, vi, unit, is_study=False):
    """Leave-one-out influence diagnostics (DL on the reduced set)."""
    import pandas as _pd
    df = _pd.DataFrame({"y": np.asarray(yi, float), "v": np.asarray(vi, float),
                        "u": np.asarray(unit, dtype=object)}).dropna()
    df = df[np.isfinite(df["y"]) & np.isfinite(df["v"]) & (df["v"] > 0)]
    full = dl_random(df["y"], df["v"])
    rows = []
    if is_study:
        groups = [(str(u), np.where(df["u"].astype(str) == str(u))[0]) for u in df["u"].unique()]
    else:
        groups = [(str(u), np.array([i])) for i, u in enumerate(df["u"])]
    for name, idx in groups:
        mask = np.ones(len(df), bool)
        mask[idx] = False
        if mask.sum() < 2:
            continue
        r = dl_random(df["y"].to_numpy()[mask], df["v"].to_numpy()[mask])
        infl = bool(np.isfinite(r["lo"]) and np.isfinite(full["est"]) and
                    ((r["lo"] > full["est"]) or (r["hi"] < full["est"])))
        rows.append({"omitted": name, "k_omitted": int(mask.sum()), "est": r["est"],
                     "se": r["se"], "lo": r["lo"], "hi": r["hi"], "tau2": r["tau2"],
                     "i2": r["i2"], "delta": r["est"] - full["est"], "influential": infl})
    return full, _pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# effect builders (moved from suite_common / metaanalysis)
# ---------------------------------------------------------------------------
_RAW_EFFECT_RE = __import__("re").compile(
    # NOTE: `_` is a WORD character, so the original `\b(beta|odds|...)\b` form
    # never matched the `_`-joined spellings that real codings use
    # (`odds_ratio`, `log_odds`, `logistic_regression`, `unstandardized_beta`,
    # `risk_ratio`, `hazard_ratio`, `mean_difference`, ...).  Match any such form
    # by allowing a leading non-alphanumeric boundary plus the joined variants.
    r"(?<![a-z0-9])(unstandardis|unstandardiz|beta|log[_\s-]*odds|logit|logistic|odds|"
    r"coef|coefficient|regression|b)(?![a-z0-9])",
    __import__("re").I)
# `unstandardised/ized` NEGATES a standardised marker: `standardized_beta` is a
# standardised effect, `unstandardized_beta` is a raw one.  The negation has to be
# tested explicitly because the stem "standardiz" is a substring of both.
_NEGATED_STD_RE = __import__("re").compile(r"unstandardis|unstandardiz", __import__("re").I)
# Reported-type values that carry NO usable scale information.  A bare reported
# `yi`/`vi` with one of these cannot be told apart from a raw-scale effect, so it
# is refused (fail closed) unless the `src` already proves a standardisation.
_BLANK_TYPE = {"other", "none", "n/a", "na", "unclear", "unknown", "not stated", "not stated."}
_STD_MARKER_RE = __import__("re").compile(
    r"\bhedges\b|\bcohen\b|\bsmd\b|\bfisher\b|\bstandardis|\bstandardiz|"
    r"\betasq|\bd\b|\bg\b|\bz\b", __import__("re").I)

def is_standardised_metric(metric):
    """True when a derived effect metric is on a standardised (d/g/z) scale."""
    m = str(metric or "").strip().lower()
    return m not in ("", "beta", "none")


def conversion_text(dv):
    """Concatenated free-text conversion metadata of one coded DV."""
    return " ".join(str(dv.get(k) or "") for k in ("conversion_method", "conversion_inputs"))


def source_is_standardised(src, reported_type="", conv_text=""):
    """True when the pooled effect behind ``src`` is standardised."""
    s = str(src or "").strip().lower()
    # The follow-up and pre->post questions prefix the route; a coded d/g (or a
    # converted statistic) is the same value there as at the posttest and must be
    # judged the same.  ``reported_type`` says what the PAPER reported (a beta, an
    # odds ratio), not what the coded d/g is.
    for prefix in ("reported:followup:", "reported:prepost:"):
        if s.startswith(prefix):
            s = s[len(prefix):]
    if s in ("g", "d", "t->z", "r->z"):
        return True
    if s.endswith("->g") or any(tok in s for tok in ("t->z", "r->z", "means/sd")):
        return True
    if s in ("paper_only", "harmonized_unmatched"):
        return True
    if s.startswith(("cells:", "fields:", "harm:", "means/sd", "derived")):
        return True
    r = str(reported_type or "")
    if _RAW_EFFECT_RE.search(r):
        # A raw reported type is REFUSED unless the type itself also carries a
        # genuine standardised marker, and never when that marker is negated.
        # The conversion free text deliberately NO LONGER rescues the row: a note
        # that merely mentioned "d"/"g"/"z"/"standardised" was re-admitting ~1,734
        # raw-`beta` rows (SB_SHARED_CODE_TRAPS.md #3/#4).
        if _NEGATED_STD_RE.search(r) or not _STD_MARKER_RE.search(r):
            return False
        return True
    if str(r).strip().lower() in _BLANK_TYPE:
        # FAIL CLOSED on an explicitly generic type ("other"/"none"/...): a bare
        # reported `yi` on a raw scale (0-100 accuracy, minutes, a log-odds) must
        # not pool beside d/g/z.  A genuinely empty `reported_type` is left open
        # on purpose -- many codings place a *reported* standardised effect in
        # `yi` without restating its type, and refusing those would drop valid
        # rows; the derived families already returned above.
        return False
    return True


def first_num(dv, *keys):
    """First non-null numeric value among ``keys`` (present-but-null falls through)."""
    for k in keys:
        v = dv.get(k)
        if v is None:
            continue
        n = num(v)
        if not np.isnan(n):
            return n
    return np.nan


def arm_n(dv, arm):
    """Size of arm 1 or 2: ``n<arm>i``, else its posttest twin ``n<arm>i_post``."""
    return first_num(dv, f"n{arm}i", f"n{arm}i_post")


#: Record facts an arm-size split depends on.
ARM_CONTEXT = ("n_arms", "N_Analyzed", "N_Inference_Method")


def with_arm_context(dv, record):
    """The DV row plus the facts of its experiment that :func:`split_arm_size` reads."""
    return {**dv, "_arms": {k: (record or {}).get(k) for k in ARM_CONTEXT}}


def split_arm_size(dv, total):
    """Size of each compared arm when the row only gives their ``total``, or nan.

    Half of it - unless the experiment has more than two arms and ``total`` is
    more than two of them can hold (a model fitted to the whole sample).  Then it
    is ``total / n_arms`` if the coding says the arms were split equally
    (``N_Inference_Method`` 2), and unknown otherwise.  A factorial main effect
    (``contrast_type`` 5) does compare the two halves of the whole sample.
    """
    if not total > 0:
        return np.nan
    facts = dv.get("_arms") or {}
    arms, analysed = num(facts.get("n_arms")), num(facts.get("N_Analyzed"))
    if (not arms > 2 or str(dv.get("contrast_type")).strip() in ("5", "5.0")
            or (analysed > 0 and total <= 1.25 * 2 * analysed / arms)):
        return total / 2
    if str(facts.get("N_Inference_Method")).strip() in ("2", "2.0"):
        return total / arms
    return np.nan


def is_halved_larger_n(dv, yi, vi):
    """True when a coded ``yi``/``vi`` was converted with half of a larger N per arm.

    Recognised from the numbers: the row names no arm sizes, ``vi`` is exactly
    ``4/N + yi^2/(2N)`` of its ``n_total``, and :func:`split_arm_size` would not
    halve that N.
    """
    total = num(dv.get("n_total"))
    if (arm_n(dv, 1) > 0 and arm_n(dv, 2) > 0) or not total > 2:
        return False
    if split_arm_size(dv, total) == total / 2:
        return False
    return abs(vi - (4 / total + yi * yi / (2 * total))) <= 0.005 * vi


def _redo_halved(dv, yi):
    """``(g, vi, "t->g")`` for a :func:`is_halved_larger_n` value, or None.

    Only when the row's own t (or coefficient / SE) reproduces the stored value
    and the arm size is known (equal split of the whole sample).
    """
    total = num(dv.get("n_total"))
    n = split_arm_size(dv, total)
    t = num(dv.get("t_val"))
    if np.isnan(t):
        b, se = num(dv.get("beta_val")), num(dv.get("beta_se"))
        t = b / se if se > 0 else np.nan
    if not (n > 1 and abs(abs(yi) - abs(t) * 2 / math.sqrt(total)) <= 0.01 * max(abs(yi), 0.01)):
        return None
    g, vi, _metric, how = _d_to_g(math.copysign(abs(t) * math.sqrt(2 / n), yi), n, n, "t->g")
    return g, vi, how


def _clamp_r(r):
    return max(min(r, 0.999999), -0.999999)


def _d_to_g(d, n1, n2, how):
    """Hedges' g and its variance from a two-sample d and the arm sizes."""
    df = n1 + n2 - 2
    J = 1 - 3 / (4 * df - 1)
    g = d * J
    vi = (n1 + n2) / (n1 * n2) + g * g / (2 * (n1 + n2))
    return g, vi, "g", how


# ---------------------------------------------------------------------------
# t / r -> Hedges' g: the ONE conversion both effect builders use
# ---------------------------------------------------------------------------
# t and r are converted to the SAME scale as the means/SD route (Hedges' g), not
# to Fisher's z: z is about d/2, so pooling it beside g understated every t/r
# effect by half (decision of 2026-11-08).
def t_to_g(dv):
    """``(g, vi, "t->g")`` from a two-group t, or None.

    ``d = t * sqrt(1/n1 + 1/n2)`` with the arm sizes (else ``n_total`` or
    ``df + 2`` split by :func:`split_arm_size`), Hedges-corrected.
    """
    t = num(dv.get("t_val"))
    if np.isnan(t):
        return None
    n1, n2 = arm_n(dv, 1), arm_n(dv, 2)
    if np.isnan(n1) or np.isnan(n2):
        total = num(dv.get("n_total"))
        if np.isnan(total):
            df = first_num(dv, "df", "df1")
            total = df + 2 if df > 1 else np.nan
        n1 = n2 = split_arm_size(dv, total)
    if not (n1 > 0 and n2 > 0 and n1 + n2 > 2):
        return None
    g, vi, _metric, how = _d_to_g(t * math.sqrt(1 / n1 + 1 / n2), n1, n2, "t->g")
    return g, vi, how


def effect_r_to_g(r, dv, how="r->g"):
    """``(g, vi, how)`` from a two-group effect-size correlation, or None.

    ``r`` is read as the point-biserial correlation of the outcome with the arm
    (also phi of a 2x2 table, sqrt(partial eta2) of a one-df effect, or a
    rank-test ``z / sqrt(N)``) - the only correlations that belong in a pool of
    intervention-vs-control contrasts.  With the arm sizes
    ``d = r * sqrt((N-2) * (1/n1 + 1/n2)) / sqrt(1-r^2)`` (the exact inverse of
    the t route); otherwise ``d = 2r / sqrt(1-r^2)`` (equal arms; Borenstein et
    al. 2009).  Arms that add up to far more than ``n_total`` are the same people
    measured twice and are ignored.
    """
    if np.isnan(r) or not abs(r) < 1:
        return None
    r = _clamp_r(r)
    n1, n2, n = arm_n(dv, 1), arm_n(dv, 2), num(dv.get("n_total"))
    if n1 > 0 and n2 > 0 and n1 + n2 > 4 and not n1 + n2 > 1.5 * n:
        d = r * math.sqrt((n1 + n2 - 2) * (1 / n1 + 1 / n2)) / math.sqrt(1 - r * r)
        g, vi, _metric, how = _d_to_g(d, n1, n2, how)
        return g, vi, how
    if not n > 4:
        return None
    d = 2 * r / math.sqrt(1 - r * r)
    vd = 4 / ((n - 1) * (1 - r * r))
    J = 1 - 3 / (4 * (n - 2) - 1)
    return d * J, vd * J * J, how


def r_to_g(dv):
    """:func:`effect_r_to_g` of the coded ``r_val``."""
    return effect_r_to_g(num(dv.get("r_val")), dv)


def fisher_z_to_g(dv):
    """``(g, vi, "z->g")`` from the coded ``fisher_z``, or None.

    ``r = tanh(z)`` (the sign is the coded one), then :func:`effect_r_to_g`, so
    the variance is the r -> d one for the coded sample sizes.  ``fisher_z_se``
    is used only when the row has no sample size: it stands for
    ``n = 1/se^2 + 3``, the n behind ``var(z) = 1/(n-3)``.
    """
    z = num(dv.get("fisher_z"))
    if np.isnan(z):
        return None
    r = math.tanh(z)
    converted = effect_r_to_g(r, dv, "z->g")
    if converted:
        return converted
    se = num(dv.get("fisher_z_se"))
    return effect_r_to_g(r, {"n_total": 1 / se ** 2 + 3}, "z->g") if se > 0 else None


def _split_sizes(dv):
    """Arm sizes of a row; :func:`split_arm_size` of ``n_total`` when it names none."""
    n1, n2 = arm_n(dv, 1), arm_n(dv, 2)
    if np.isnan(n1) or np.isnan(n2):
        n1 = n2 = split_arm_size(dv, num(dv.get("n_total")))
    return n1, n2


def _means_to_g(dv):
    """``(g, vi, "means/sd")`` from the arm descriptives at posttest, or None."""
    n1, n2 = _split_sizes(dv)
    g, v = hedges_g(first_num(dv, "m1i_post", "m1i"), first_num(dv, "sd1i_post", "sd1i"), n1,
                    first_num(dv, "m2i_post", "m2i"), first_num(dv, "sd2i_post", "sd2i"), n2)
    return None if np.isnan(g) else (g, v, "means/sd")


# ---------------------------------------------------------------------------
# the arm statistics a change is built from
# ---------------------------------------------------------------------------
_CHANGE_CELL_RE = re.compile(r"change|gain|diff|delta", re.I)


def _cell_kind(timepoint, dv):
    """``"pre"``, ``"post"``, ``"change"`` or ``""`` for a cell's timepoint label."""
    text = str(timepoint or "").strip().lower()
    if ("pre" in text and "post" in text) or _CHANGE_CELL_RE.search(text):
        return "change"
    kind = CT.classify_timepoint(text, dv=dv) if text else ""
    return kind if kind in ("pre", "post") else ""


def _label_words(text):
    return set(re.findall(r"[a-z0-9]+", str(text or "").lower()))


def _arm_cells(dv, kind):
    """``(cell of arm 1, cell of arm 2)`` of one kind, matched by the group labels."""
    cells = [c for c in (dv.get("cell_descriptives") or []) if isinstance(c, dict)
             and c.get("group") and _cell_kind(c.get("timepoint"), dv) == kind]
    groups = list(dict.fromkeys(str(c["group"]) for c in cells))
    if len(groups) < 2:
        return None, None

    def score(group, label):
        a, b = _label_words(group), _label_words(label)
        return len(a & b) / len(a | b) if a and b else 0.0

    labels = (dv.get("group1_label"), dv.get("group2_label"))
    first, second = max(((g1, g2) for g1 in groups for g2 in groups if g1 != g2),
                        key=lambda pair: score(pair[0], labels[0]) + score(pair[1], labels[1]))
    if not (score(first, labels[0]) > 0 or score(second, labels[1]) > 0):
        return None, None          # which arm is which is not known
    return tuple(next(c for c in cells if str(c["group"]) == g) for g in (first, second))


def arm_stats(dv, kind):
    """``[(mean, sd, n), (mean, sd, n)]`` of the compared arms at ``kind``.

    ``kind`` is ``"pre"``, ``"post"`` or ``"change"``.  Only values that say what
    they are count: the ``_pre`` / ``_post`` fields and cells with such a
    timepoint.  A plain ``sd1i`` may be a posttest or a change SD and is not read.
    """
    cells = _arm_cells(dv, kind)
    out = []
    for arm, cell in zip((1, 2), cells):
        mean = sd = n = np.nan
        if kind != "change":
            mean, sd = num(dv.get(f"m{arm}i_{kind}")), num(dv.get(f"sd{arm}i_{kind}"))
            n = num(dv.get(f"n{arm}i_{kind}"))
        if cell is not None:
            if np.isnan(mean):
                mean = first_num(cell, "mean", "m")
            if np.isnan(sd):
                sd = num(cell.get("sd"))
            if np.isnan(n):
                n = num(cell.get("n"))
        if np.isnan(n):
            n = arm_n(dv, arm)
        out.append((mean, sd, n))
    return out


def holds_change_means(dv):
    """True when the plain ``m1i`` / ``m2i`` are mean changes, not posttest means."""
    values = (num(dv.get("m1i")), num(dv.get("m2i")))
    cells = _arm_cells(dv, "change")
    return any(c is not None and not np.isnan(v) and first_num(c, "mean", "m") == v
               for v, c in zip(values, cells))


def _pooled_sd(stats):
    (_m1, s1, n1), (_m2, s2, n2) = stats
    if not (s1 > 0 and s2 > 0):
        return np.nan
    if not (n1 > 1 and n2 > 1):
        n1 = n2 = 2
    return math.sqrt(((n1 - 1) * s1 ** 2 + (n2 - 1) * s2 ** 2) / (n1 + n2 - 2))


def _mean_change_difference(dv):
    """``change(arm 1) - change(arm 2)`` from the coded means, or nan."""
    change = arm_stats(dv, "change")
    if not (np.isnan(change[0][0]) or np.isnan(change[1][0])):
        return change[0][0] - change[1][0]
    pre, post = arm_stats(dv, "pre"), arm_stats(dv, "post")
    return (post[0][0] - pre[0][0]) - (post[1][0] - pre[1][0])


def raw_scale_conversion(dv, value, r=None):
    """``(k, basis)`` that puts a change-score or residual-SD effect on the raw
    scale: the effect is multiplied by ``k``, its variance by ``k^2``.  None when
    the row does not say it needs converting.

    With the arms' pretest SDs the raw scale is the pretest SD (policy
    ``raw_pre``), by the first of these the row supports:

    * ``"pretest SD, change SD"``: ``k = SD_change / SD_pre``;
    * ``"pretest SD, mean change"`` (change scores only): the effect becomes the
      coded difference in mean change over ``SD_pre``;
    * ``"pretest SD, posttest SD"``: ``SD_change`` (or the residual SD) from the
      pretest SD, the posttest SD and r.

    Otherwise ``"equal SDs assumed"`` (``contract.raw_scale_variance_factor``).
    """
    factor = CT.raw_scale_variance_factor(dv, r)
    if factor is None:
        return None
    change_score = CT.effect_standardiser(dv) == "change_score"
    r = CT.prepost_r(dv, r)[0]
    pre, post = arm_stats(dv, "pre"), arm_stats(dv, "post")
    sd_pre = _pooled_sd(pre)
    if sd_pre > 0:
        if change_score:
            sd_change = _pooled_sd(arm_stats(dv, "change"))
            if sd_change > 0:
                return sd_change / sd_pre, "pretest SD, change SD"
            difference = _mean_change_difference(dv)
            # rounded means cannot carry a very small effect; a ratio outside the
            # range of any pre-post correlation means the numbers do not belong
            if not np.isnan(difference) and abs(value) >= 0.1:
                k = difference / sd_pre / value
                if 0.2 <= k <= 2:
                    return k, "pretest SD, mean change"
        if _pooled_sd(post) > 0:
            used = [(math.sqrt(max(1e-12, a[1] ** 2 + b[1] ** 2 - 2 * r * a[1] * b[1]
                               )) if change_score else b[1] * math.sqrt(1 - r * r), a[2])
                    for a, b in zip(pre, post)]
            sd_used = _pooled_sd([(0, used[0][0], used[0][1]), (0, used[1][0], used[1][1])])
            return sd_used / sd_pre, "pretest SD, posttest SD"
    return math.sqrt(factor), "equal SDs assumed"


def meta_effect(dv, change=False, r=None):
    """Return (yi, vi, metric, how) for one coded DV contrast.

    :func:`_coded_effect`, then on the raw-score scale
    (:func:`raw_scale_conversion`, with the study's ``prepost_r``, else ``r``,
    else ``contract.DEFAULT_PREPOST_R``).  Effects computed from the arm
    descriptives already use the raw-score SD.
    """
    yi, vi, metric, how = _coded_effect(dv, change)
    if how in ("means/sd", "none"):
        return yi, vi, metric, how
    converted = raw_scale_conversion(dv, yi, r)
    if converted is None:
        return yi, vi, metric, how
    k = converted[0]
    return yi * k, vi * k * k, metric, how


def _coded_effect(dv, change=False):
    """``(yi, vi, metric, how)`` as the coding states it, before any rescaling.

    The one route order of both effect builders: a coded standardised effect
    (``yi``/``vi``, ``g_val``, ``d_val``, ``fisher_z``), then the arm
    descriptives, then the test statistics (``t_val``, ``r_val``).  A raw
    regression coefficient (``beta_val``) is never an effect size: it has no
    standardised scale unless the coding holds it as one of the above.

    ``change`` marks a pre->post contrast.  Posttest descriptives do not measure
    a change, so they are then only the last resort (and a pre->post question
    must not accept them at all).
    """
    yi, vi = num(dv.get("yi")), num(dv.get("vi"))
    reported = str(dv.get("effect_size_type_reported") or "").lower()
    halved = None                 # a stored value that rests on a wrong half split
    if not np.isnan(yi) and not np.isnan(vi) and vi > 0:
        usable = source_is_standardised("yi/vi", reported, conversion_text(dv))
        if is_halved_larger_n(dv, yi, vi):
            halved = yi
            redone = _redo_halved(dv, yi) if usable else None
            if redone:
                return redone[0], redone[1], "g", redone[2]
        elif usable:
            return yi, vi, "yi", "yi/vi"
    for metric in ("g", "d"):
        value = num(dv.get(f"{metric}_val"))
        if np.isnan(value) or (halved is not None
                               and abs(abs(value) - abs(halved)) <= 0.01 * abs(halved)):
            continue
        n1, n2 = _split_sizes(dv)
        if not np.isnan(n1) and not np.isnan(n2) and n1 + n2 > 2:
            return value, (n1 + n2) / (n1 * n2) + value * value / (2 * (n1 + n2)), metric, metric
    converted = fisher_z_to_g(dv)
    if not converted:
        routes = (_means_to_g, t_to_g, r_to_g)
        if change:
            routes = (t_to_g, r_to_g, _means_to_g)
        converted = next((out for out in (route(dv) for route in routes) if out), None)
    if converted:
        return converted[0], converted[1], "g", converted[2]
    return np.nan, np.nan, "none", "none"


def reported_effect(dv, change=False, r=None):
    """One coded/reported effect ``(yi, vi, how)``: :func:`meta_effect` without the metric."""
    yi, vi, _metric, how = meta_effect(dv, change, r)
    return yi, vi, how


def hedges_g(m1, s1, n1, m2, s2, n2):
    """Hedges' g with its sampling variance from means/SDs."""
    if any(np.isnan(x) for x in (m1, s1, n1, m2, s2, n2)) or s1 <= 0 or s2 <= 0 or n1 + n2 <= 2:
        return np.nan, np.nan
    sp = math.sqrt(((n1 - 1) * s1 ** 2 + (n2 - 1) * s2 ** 2) / (n1 + n2 - 2))
    if sp <= 0:
        return np.nan, np.nan
    g = (m1 - m2) / sp * (1 - 3 / (4 * (n1 + n2) - 9))
    v = (n1 + n2) / (n1 * n2) + g * g / (2 * (n1 + n2))
    return g, v


# (estimate, variance) columns of one participant-data contrast.  ``d`` / ``vi`` is the
# headline (Hedges' g); the others are additional results.
SDT_MEASURES = (("md_raw", "md_raw_var"), ("dprime", "dprime_var"),
                ("criterion_score", "criterion_var"),
                ("true_score", "true_var"), ("fake_score", "fake_var"))


def sdt_arm_contrast(ig, cg):
    """Intervention minus control from two cells of ``reanalysis._cell_dprime``.

    ``d`` / ``vi``: Hedges' g of the participants' true-minus-false difference
    (owner decision Q-OWN-1222-I1).  ``md_raw``: the same difference on the 0-1
    scale.  ``dprime``, ``criterion_score``, ``true_score``, ``fake_score``: plain
    differences.  Each of these has the sum of the two variances of the mean.
    ``d`` is NaN when an arm has no spread (SD 0).
    """
    g, v = hedges_g(ig["diff"], ig["diff_sd"], ig["diff_n"],
                    cg["diff"], cg["diff_sd"], cg["diff_n"])
    out = {"d": g, "vi": v}
    for score, var in SDT_MEASURES:
        a, b = ("diff", "diff_var") if score == "md_raw" else (score, var)
        out[score] = float(ig[a]) - float(cg[a])
        out[var] = float(ig[b]) + float(cg[b])
    return out


def meta_did(dv, r=CT.DEFAULT_PREPOST_R):
    """DiD from a coded DV: (post_IG - pre_IG) - (post_CG - pre_CG).

    ``r`` enters the variance only; a coded ``prepost_r`` replaces it."""
    r = CT.prepost_r(dv, r)[0]
    changes = holds_change_means(dv)          # then m1i / sd1i are not posttest values

    def arm(i):
        return (num(dv.get(f"m{i}i_pre")), num(dv.get(f"sd{i}i_pre")),
                num(dv.get(f"n{i}i_pre")),
                first_num(dv, f"m{i}i_post", *([] if changes else [f"m{i}i"])),
                first_num(dv, f"sd{i}i_post", *([] if changes else [f"sd{i}i"])),
                first_num(dv, f"n{i}i_post", f"n{i}i"))

    a1, a2 = arm(1), arm(2)
    src = "coded m/sd pre-post"
    if any(np.isnan(v) for v in a1 + a2):
        cells = dv.get("cell_descriptives") or []
        rec = {}
        for c in cells:
            if not isinstance(c, dict):
                continue
            g = str(c.get("group") or "").strip()
            tp = str(c.get("timepoint") or "").strip().lower()
            if _cell_kind(tp, dv) == "change":
                continue
            mm, ss, nn = first_num(c, "mean", "m"), num(c.get("sd")), num(c.get("n"))
            if g and tp and not np.isnan(mm):
                rec.setdefault(g, {})[tp] = (mm, ss, nn)
        g1, g2 = str(dv.get("group1_label") or "").strip(), str(dv.get("group2_label") or "").strip()
        if len(rec) >= 2:
            def find(lab):
                if lab in rec:
                    return lab
                for k in rec:
                    if lab and (k.lower().startswith(lab.lower()) or lab.lower().startswith(k.lower())):
                        return k
                return None
            k1, k2 = find(g1), find(g2)
            if k1 is None or k2 is None:
                keys = list(rec)
                k1, k2 = keys[0], keys[1]

            def pick(grp):
                pre = post = None
                for tp, val in rec.get(grp, {}).items():
                    if CT.classify_timepoint(tp) == "pre":
                        pre = val
                    elif CT.classify_timepoint(tp) == "post":
                        post = val
                return pre, post
            p1, q1 = pick(k1)
            p2, q2 = pick(k2)
            if p1 and q1 and p2 and q2:
                a1 = (p1[0], p1[1], p1[2], q1[0], q1[1], q1[2])
                a2 = (p2[0], p2[1], p2[2], q2[0], q2[1], q2[2])
                src = "cell_descriptives"
    m1pre, s1pre, n1, m1post, s1post, _ = a1
    m2pre, s2pre, n2, m2post, s2post, _ = a2
    if any(np.isnan(v) for v in (m1pre, s1pre, m1post, s1post, m2pre, s2pre, m2post, s2post)):
        return None
    if any(v <= 0 for v in (s1pre, s1post, s2pre, s2post)):
        return None
    if np.isnan(n1) or np.isnan(n2):
        # Arm sizes: the pre-measurement n, else the post/plain n of the SAME arm, else
        # half of the total.  (This used `num(a) or num(b)`, which never falls
        # through because NaN is truthy, and halved an arm size as if it were a
        # total; 21 DiD rows were silently dropped.)
        if np.isnan(n1):
            n1 = first_num(dv, "n1i_post", "n1i")
        if np.isnan(n2):
            n2 = first_num(dv, "n2i_post", "n2i")
        if np.isnan(n1) and np.isnan(n2):
            n1 = n2 = split_arm_size(dv, num(dv.get("n_total")))
        elif np.isnan(n1):
            n1 = n2
        elif np.isnan(n2):
            n2 = n1
    if np.isnan(n1) or np.isnan(n2) or n1 < 2 or n2 < 2:
        return None
    dc1 = m1post - m1pre
    dc2 = m2post - m2pre
    sp = math.sqrt(((n1 - 1) * s1pre ** 2 + (n2 - 1) * s2pre ** 2) / (n1 + n2 - 2))
    if sp <= 0:
        return None
    # Baseline-imbalance guard (2026-09-27, SB_SHARED_CODE_TRAPS.md #10).
    # The default r is a WITHIN-PERSON pre/post correlation.  When the arms
    # are already separated at baseline the change-score route is unreliable, and
    # r=0.5 can make the derived SE far smaller than the authors' own (Wineburg et
    # al. (2022): 0.099 vs the paper's 0.44 -> ~20x the authors' weight).  Above a
    # 0.25 pooled-SD baseline gap we take the conservative r=0 variance -- which is
    # never smaller than any r>0 -- and flag the row so a reviewer can see that the
    # assumption changed.  Will (2002) derived r=0.494 from its own paired t, so
    # the 0.5 default is fine for balanced arms and is left untouched there.
    baseline_gap = abs(m1pre - m2pre) / sp
    imbalanced = baseline_gap > 0.25
    r_used = 0.0 if imbalanced else r
    v1 = max((s1pre ** 2 + s1post ** 2 - 2 * r_used * s1pre * s1post) / n1, 1e-12)
    v2 = max((s2pre ** 2 + s2post ** 2 - 2 * r_used * s2pre * s2post) / n2, 1e-12)
    d = (dc1 - dc2) / sp
    var = (v1 + v2) / sp ** 2
    return dict(effect=d, var=var, n1=n1, n2=n2, r=r_used, source=src,
                baseline_gap=baseline_gap, baseline_imbalance=bool(imbalanced))


# back-compat alias
_meta_did = meta_did


# ---------------------------------------------------------------------------
# Bayesian estimators (D5: moved from Scripts/coding_web/statslib.py)
# ---------------------------------------------------------------------------
def _mat_inv(A):
    n = len(A)
    M = [list(row) + [1.0 if i == j else 0.0 for j in range(n)] for i, row in enumerate(A)]
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(M[r][col]))
        if abs(M[piv][col]) < 1e-12:
            return None
        M[col], M[piv] = M[piv], M[col]
        pv = M[col][col]
        M[col] = [v / pv for v in M[col]]
        for r in range(n):
            if r != col and M[r][col] != 0.0:
                f = M[r][col]
                M[r] = [a - f * b for a, b in zip(M[r], M[col])]
    return [row[n:] for row in M]


def _wls_cluster(y, X, w, groups):
    """WLS with a cluster-robust (CR1) sandwich -- the app's moderator fitter."""
    n, p = len(y), len(X[0])
    XtWX = [[sum(w[i] * X[i][a] * X[i][b] for i in range(n)) for b in range(p)] for a in range(p)]
    XtWy = [sum(w[i] * X[i][a] * y[i] for i in range(n)) for a in range(p)]
    inv = _mat_inv(XtWX)
    if inv is None:
        return None
    beta = [sum(inv[a][b] * XtWy[b] for b in range(p)) for a in range(p)]
    resid = [y[i] - sum(X[i][a] * beta[a] for a in range(p)) for i in range(n)]
    by_group = {}
    for i, g in enumerate(groups):
        by_group.setdefault(g, []).append(i)
    meat = [[0.0] * p for _ in range(p)]
    for idxs in by_group.values():
        s = [sum(w[i] * X[i][a] * resid[i] for i in idxs) for a in range(p)]
        for a in range(p):
            for b in range(p):
                meat[a][b] += s[a] * s[b]
    tmp = [[sum(meat[k][l] * inv[l][b] for l in range(p)) for b in range(p)] for k in range(p)]
    cov = [[sum(inv[a][k] * tmp[k][b] for k in range(p)) for b in range(p)] for a in range(p)]
    G = len(by_group)
    if G > 1 and n > p:
        f = (G / (G - 1.0)) * ((n - 1.0) / (n - p))
        cov = [[v * f for v in row] for row in cov]
    se = [math.sqrt(max(cov[a][a], 0.0)) for a in range(p)]
    return {"beta": beta, "cov": cov, "inv": inv, "se": se, "resid": resid,
            "n_studies": G, "n": n, "p": p}


def _dl_tau2(y, v):
    if not y:
        return 0.0
    w = [1.0 / x for x in v]
    sw = sum(w)
    fe = sum(wi * yi for wi, yi in zip(w, y)) / sw
    q = sum(wi * (yi - fe) ** 2 for wi, yi in zip(w, y))
    c = sw - sum(wi * wi for wi in w) / sw
    k = len(y)
    return max(0.0, (q - (k - 1)) / c) if c > 0 else 0.0


def _chi2_sf(x, df):
    try:
        from scipy import stats
        return float(stats.chi2.sf(x, df))
    except Exception:
        return None


def _t_sf(x, df):
    try:
        from scipy import stats
        return float(stats.t.sf(x, df))
    except Exception:
        return None


def _t_ppf(q, df):
    try:
        from scipy import stats
        return float(stats.t.ppf(q, df))
    except Exception:
        return None


def _dl_pool(y, v):
    """DerSimonian-Laird pooled estimate (list-based app twin of ``dl_random``)."""
    r = dl_random(np.asarray(y, float), np.asarray(v, float))
    return {"k": r["k"], "est": r["est"], "se": r["se"], "lo": r["lo"], "hi": r["hi"],
            "tau2": r["tau2"], "i2": r["i2"]}


def _study_blocks(groups):
    by = {}
    for i, g in enumerate(groups):
        by.setdefault(g, []).append(i)
    return by


def _two_level_components(y, v, groups):
    """Method-of-moments tau^2_between / tau^2_within (+ per-level I^2)."""
    by = _study_blocks(groups)
    q_w = c_w = 0.0
    df_w = 0
    st_y, st_v = [], []
    for idxs in by.values():
        ws = {i: 1.0 / v[i] for i in idxs}
        sw = sum(ws.values())
        ybar = sum(ws[i] * y[i] for i in idxs) / sw
        st_y.append(ybar)
        st_v.append(1.0 / sw)
        q_w += sum(ws[i] * (y[i] - ybar) ** 2 for i in idxs)
        c_w += sw - sum(wi * wi for wi in ws.values()) / sw
        df_w += max(0, len(idxs) - 1)
    tau2_w = max(0.0, (q_w - df_w) / c_w) if c_w > 0 else 0.0
    k = len(st_y)
    w = [1.0 / x for x in st_v]
    sw = sum(w)
    fe = sum(wi * yi for wi, yi in zip(w, st_y)) / sw if sw else 0.0
    q_b = sum(wi * (yi - fe) ** 2 for wi, yi in zip(w, st_y))
    c_b = sw - sum(wi * wi for wi in w) / sw
    tau2_b = max(0.0, (q_b - (k - 1)) / c_b) if c_b > 0 else 0.0
    sv = sorted(v)
    nv = len(sv)
    vbar = (sv[nv // 2] if nv % 2 else 0.5 * (sv[nv // 2 - 1] + sv[nv // 2])) if nv else 0.0
    total = vbar + tau2_w + tau2_b
    shares = {
        "sampling": (vbar / total) if total > 0 else 0.0,
        "within": (tau2_w / total) if total > 0 else 0.0,
        "between": (tau2_b / total) if total > 0 else 0.0,
    }
    return {
        "k": k, "n_studies": k,
        "tau2_between": tau2_b, "tau2_within": tau2_w,
        "sigma2_between": tau2_b, "tau2_within_effects": tau2_w,
        "vbar": vbar, "v_total": total, "shares": shares,
        "i2_sampling": shares["sampling"] * 100,
        "i2_within_alloc": shares["within"] * 100,
        "i2_between_alloc": shares["between"] * 100,
        "q_between": q_b, "df_between": max(0, k - 1),
        "q_within": q_w, "df_within": df_w,
        "i2_between": (max(0.0, (q_b - (k - 1)) / q_b) * 100 if q_b > 0 else 0.0),
        "i2_within": (max(0.0, (q_w - df_w) / q_w) * 100 if q_w > 0 else 0.0),
    }


def _study_level(y, X, v, groups):
    """Stage-1 fixed-effect combination of effects (and study-level moderators)."""
    by = _study_blocks(groups)
    st_y, st_v, st_X, st_ids = [], [], [], []
    p = len(X[0]) if X else 0
    for g, idxs in by.items():
        ws = {i: 1.0 / v[i] for i in idxs}
        sw = sum(ws.values())
        st_y.append(sum(ws[i] * y[i] for i in idxs) / sw)
        st_v.append(1.0 / sw)
        st_X.append([sum(ws[i] * X[i][a] for i in idxs) / sw for a in range(p)])
        st_ids.append(g)
    return st_y, st_v, st_X, st_ids


def bayes_tau_within(y, v, groups, grid_n=201, tau_sd=None, tau_prior=None):
    """Posterior of the within-study SD from the per-study heterogeneity Q."""
    if tau_sd is None:
        tau_sd = BAYES_TAU_SD
    if tau_prior is None:
        tau_prior = "half-normal"
    stt = []
    for idxs in _study_blocks(groups).values():
        if len(idxs) < 2:
            continue
        ws = {i: 1.0 / v[i] for i in idxs}
        sw = sum(ws.values())
        ybar = sum(ws[i] * y[i] for i in idxs) / sw
        q = sum(ws[i] * (y[i] - ybar) ** 2 for i in idxs)
        c = sw - sum(wi * wi for wi in ws.values()) / sw
        stt.append((len(idxs) - 1, q, c))
    if not stt:
        return None

    def loglik(tau):
        t2 = tau * tau
        ll = 0.0
        for nu, q, c in stt:
            s = 1.0 + c * t2 / nu
            x = q / s
            ll += (-math.log(s) + (nu / 2.0 - 1.0) * math.log(max(x, 1e-300))
                   - x / 2.0 - (nu / 2.0) * math.log(2.0) - math.lgamma(nu / 2.0))
        return ll

    grid = _bayes_tau_grid(grid_n)
    logpost = [loglik(t) + _tau_log_prior(t, tau_sd, tau_prior) for t in grid]
    w = _bayes_log_weights(logpost)
    mean = sum(wi * t for wi, t in zip(w, grid))
    cum = 0.0
    lo = hi = None
    for wi, t in zip(w, grid):
        cum += wi
        if lo is None and cum >= 0.025:
            lo = t
        if hi is None and cum >= 0.975:
            hi = t
    return {"tau": mean, "lo": lo, "hi": hi, "tau2": mean * mean, "n_studies": len(stt)}


BAYES_MU_SD = 10.0
BAYES_TAU_SD = 0.5
BAYES_TAU_MAX = 3.0
BAYES_MU_SD_PRESETS = (1.0, 5.0, 10.0, 100.0)
BAYES_TAU_PRIOR_KINDS = ("half-normal", "half-cauchy")
BAYES_TAU_PRESETS = (("half-normal", 0.25), ("half-normal", 0.5), ("half-normal", 1.0),
                     ("half-cauchy", 0.5), ("half-cauchy", 1.0))


def _tau_log_prior(tau, sd, kind):
    if kind == "half-cauchy":
        return -math.log1p((tau / sd) ** 2)
    return -0.5 * (tau / sd) ** 2


def _tau_prior_density0(sd, kind):
    if kind == "half-cauchy":
        return 2.0 / (math.pi * sd)
    return 2.0 / (sd * math.sqrt(2.0 * math.pi))


def _resolve_bayes_priors(payload_or_args):
    """Pick the (mu_sd, tau_prior, tau_sd) from the request, clamped to presets."""
    def g(k, default=None):
        try:
            return payload_or_args.get(k)
        except AttributeError:
            return default
    try:
        mu_sd = float(g("mu_sd", BAYES_MU_SD))
    except (TypeError, ValueError):
        mu_sd = BAYES_MU_SD
    if not any(abs(mu_sd - p) < 1e-9 for p in BAYES_MU_SD_PRESETS):
        mu_sd = BAYES_MU_SD
    kind = str(g("tau_prior", "half-normal") or "half-normal").strip().lower()
    if kind not in BAYES_TAU_PRIOR_KINDS:
        kind = "half-normal"
    try:
        tau_sd = float(g("tau_sd", BAYES_TAU_SD))
    except (TypeError, ValueError):
        tau_sd = BAYES_TAU_SD
    if not any(k == kind and abs(tau_sd - s) < 1e-9 for k, s in BAYES_TAU_PRESETS):
        kind, tau_sd = "half-normal", BAYES_TAU_SD
    return mu_sd, kind, tau_sd


def _bayes_tau_grid(n):
    """tau grid on [0, BAYES_TAU_MAX]; note the truncation at BAYES_TAU_MAX."""
    return [BAYES_TAU_MAX * i / (n - 1) for i in range(n)]


def _norm_cdf(x):
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _chol_logdet(A):
    """log det(A) for a symmetric positive-definite matrix (pure Python)."""
    n = len(A)
    L = [[0.0] * n for _ in range(n)]
    ld = 0.0
    for i in range(n):
        for j in range(i + 1):
            s = sum(L[i][k] * L[j][k] for k in range(j))
            if i == j:
                val = A[i][i] - s
                if val <= 0:
                    return None
                L[i][j] = math.sqrt(val)
                ld += math.log(L[i][j])
            else:
                if L[j][j] == 0:
                    return None
                L[i][j] = (A[i][j] - s) / L[j][j]
    return 2.0 * ld


def _mixture_summary(weights, means, sds, taus):
    """Posterior mean/SD, 95% CrI, P(>0) and tau posterior for a normal mixture."""
    pm = sum(w * m for w, m in zip(weights, means))
    pv = sum(w * (s * s + m * m) for w, m, s in zip(weights, means, sds)) - pm * pm
    psd = math.sqrt(max(pv, 0.0))
    lo_b = min(m - 10 * s for m, s in zip(means, sds)) - 1.0
    hi_b = max(m + 10 * s for m, s in zip(means, sds)) + 1.0

    def cdf(x):
        return sum(w * _norm_cdf((x - m) / s) for w, m, s in zip(weights, means, sds))

    def quantile(q):
        lo, hi = lo_b, hi_b
        for _ in range(60):
            mid = 0.5 * (lo + hi)
            if cdf(mid) < q:
                lo = mid
            else:
                hi = mid
        return 0.5 * (lo + hi)

    p_gt0 = 1.0 - cdf(0.0)
    tau = sum(w * t for w, t in zip(weights, taus))
    tau2 = sum(w * t * t for w, t in zip(weights, taus))
    cum = 0.0
    tlo = thi = None
    for w, t in zip(weights, taus):
        cum += w
        if tlo is None and cum >= 0.025:
            tlo = t
        if thi is None and cum >= 0.975:
            thi = t
    return {"mean": pm, "sd": psd, "lo": quantile(0.025), "hi": quantile(0.975),
            "p_gt0": p_gt0, "tau": tau, "tau2": tau2, "tau_lo": tlo, "tau_hi": thi}


def _bayes_log_weights(logpost):
    m = max(logpost)
    w = [math.exp(x - m) for x in logpost]
    sw = sum(w)
    return [x / sw for x in w]


def bayes_pool(y, v, grid_n=401, mu_sd=BAYES_MU_SD, tau_sd=BAYES_TAU_SD,
               tau_prior="half-normal"):
    """Bayesian random-effects pooled estimate (posterior mean + 95% CrI)."""
    y = [float(a) for a in y]
    v = [float(a) for a in v]
    keep = [i for i in range(len(y)) if math.isfinite(y[i]) and math.isfinite(v[i]) and v[i] > 0]
    y = [y[i] for i in keep]
    v = [v[i] for i in keep]
    k = len(y)
    if k == 0:
        return None
    s2 = mu_sd * mu_sd
    grid = _bayes_tau_grid(grid_n)
    logpost, means, sds = [], [], []
    for tau in grid:
        t2 = tau * tau
        A = B = C = logdet = 0.0
        for i in range(k):
            d = v[i] + t2
            inv = 1.0 / d
            A += inv
            B += y[i] * inv
            C += y[i] * y[i] * inv
            logdet += math.log(d)
        logdet += math.log1p(s2 * A)
        quad = C - s2 * B * B / (1.0 + s2 * A)
        ll = -0.5 * (k * math.log(2.0 * math.pi) + logdet + quad)
        logpost.append(ll + _tau_log_prior(tau, tau_sd, tau_prior))
        prec = A + 1.0 / s2
        means.append(B / prec)
        sds.append(math.sqrt(1.0 / prec))
    w = _bayes_log_weights(logpost)
    s = _mixture_summary(w, means, sds, grid)
    prior_mu0 = 1.0 / (mu_sd * math.sqrt(2.0 * math.pi))
    post_mu0 = sum(w * math.exp(-0.5 * ((0.0 - m) / sd) ** 2) / (sd * math.sqrt(2.0 * math.pi))
                   for w, m, sd in zip(w, means, sds))
    dtau = grid[1] - grid[0] if len(grid) > 1 else 1.0
    mx = max(logpost)
    raw = [math.exp(x - mx) for x in logpost]
    z = dtau * (0.5 * raw[0] + sum(raw[1:-1]) + 0.5 * raw[-1])
    post_tau0 = raw[0] / z if z > 0 else 0.0
    prior_tau0 = _tau_prior_density0(tau_sd, tau_prior)
    return {"k": k, "est": s["mean"], "sd": s["sd"], "se": s["sd"],
            "lo": s["lo"], "hi": s["hi"], "p_gt0": s["p_gt0"],
            "p": 2.0 * min(s["p_gt0"], 1.0 - s["p_gt0"]),
            "tau": s["tau"], "tau2": s["tau2"], "tau_lo": s["tau_lo"], "tau_hi": s["tau_hi"],
            "bf10": (prior_mu0 / post_mu0) if post_mu0 > 0 else float("inf"),
            "bf01_tau0": (post_tau0 / prior_tau0) if prior_tau0 > 0 else None,
            "model": "bayes", "prior_mu_sd": mu_sd, "prior_tau_sd": tau_sd,
            "tau_prior": tau_prior,
            "tau_max": BAYES_TAU_MAX, "grid_n": grid_n}


def bayes_meta(y, X, v, grid_n=161, mu_sd=BAYES_MU_SD, tau_sd=BAYES_TAU_SD,
               tau_prior="half-normal"):
    """Bayesian random-effects meta-regression; posterior mean + 95% CrI per term."""
    k = len(y)
    p = len(X[0]) if X else 0
    if k == 0 or p == 0:
        return None
    s2 = mu_sd * mu_sd
    p0 = 1.0 / s2
    used = []
    for tau in _bayes_tau_grid(grid_n):
        t2 = tau * tau
        XtWX = [[0.0] * p for _ in range(p)]
        XtWy = [0.0] * p
        logdetD = yy = 0.0
        for i in range(k):
            inv = 1.0 / (v[i] + t2)
            logdetD += math.log(v[i] + t2)
            yy += y[i] * y[i] * inv
            xi = X[i]
            for a in range(p):
                xa = xi[a]
                if xa == 0.0:
                    continue
                wxa = inv * xa
                XtWy[a] += wxa * y[i]
                for b in range(a, p):
                    XtWX[a][b] += wxa * xi[b]
        for a in range(p):
            for b in range(a):
                XtWX[a][b] = XtWX[b][a]
            XtWX[a][a] += p0
        ldM = _chol_logdet(XtWX)
        invM = _mat_inv(XtWX)
        if ldM is None or invM is None:
            continue
        beta = [sum(invM[a][b] * XtWy[b] for b in range(p)) for a in range(p)]
        quad = yy - sum(XtWy[a] * beta[a] for a in range(p))
        logdet = logdetD + p * math.log(s2) + ldM
        ll = -0.5 * (k * math.log(2.0 * math.pi) + logdet + quad)
        used.append((tau, beta, invM, ll + _tau_log_prior(tau, tau_sd, tau_prior)))
    if not used:
        return None
    w = _bayes_log_weights([u[3] for u in used])
    taus = [u[0] for u in used]
    terms = []
    prior_b0 = 1.0 / (mu_sd * math.sqrt(2.0 * math.pi))
    for a in range(p):
        means = [u[1][a] for u in used]
        sds = [math.sqrt(max(u[2][a][a], 0.0)) for u in used]
        s = _mixture_summary(w, means, sds, taus)
        post_b0 = sum(wi * math.exp(-0.5 * ((0.0 - m) / sd) ** 2) / (sd * math.sqrt(2.0 * math.pi))
                      for wi, m, sd in zip(w, means, sds))
        terms.append({"estimate": s["mean"], "se": s["sd"], "lo": s["lo"], "hi": s["hi"],
                      "prob_gt0": s["p_gt0"],
                      "bf10": (prior_b0 / post_b0) if post_b0 > 0 else float("inf"),
                      "p": 2.0 * min(s["p_gt0"], 1.0 - s["p_gt0"])})
    tau_m = sum(w[j] * used[j][0] for j in range(len(used)))
    tau2_m = sum(w[j] * used[j][0] * used[j][0] for j in range(len(used)))
    cum = 0.0
    tlo = thi = None
    for wi, t in zip(w, taus):
        cum += wi
        if tlo is None and cum >= 0.025:
            tlo = t
        if thi is None and cum >= 0.975:
            thi = t
    return {"terms": terms, "k": k, "p": p, "tau": tau_m, "tau2": tau2_m,
            "tau_lo": tlo, "tau_hi": thi, "model": "bayes",
            "prior_mu_sd": mu_sd, "prior_tau_sd": tau_sd, "tau_prior": tau_prior,
            "grid_n": grid_n}


# ----------------------------------------------------------------------------
# Three-level Bayesian random-effects model (contrasts in experiments in studies)
# ----------------------------------------------------------------------------
#
#   y_ijk = X b + u_k (study) + w_jk (experiment in study) + e_ijk (contrast) + sampling error v_ijk
#
# Priors: every coefficient ~ N(0, mu_sd^2); each of the three SDs independently ~ the chosen
# tau prior (half-normal / half-Cauchy, same scale).  The coefficients are integrated out
# analytically (Gaussian); the three SDs are integrated on a deterministic tensor grid that
# is first ZOOMED onto the posterior (coarse rounds, no random numbers) and then evaluated
# on a fine grid with trapezoid weights.  The marginal covariance of a study is
# ``diag(v + t_e) + t_c * [same experiment] + t_s * [same study]``; its log-determinant and
# the quadratic forms W' V^-1 W are closed forms (Sherman-Morrison applied twice, the same
# algebra as ``_nested_eval``), so one grid point costs O(k) and a whole chunk of grid points
# is one batch of array operations (``np.add.reduceat`` over the experiment / study blocks).
#
# A level the data cannot separate from its neighbours is not part of the model, exactly as
# in ``three_level_re``: no experiment with two contrasts -> no contrast level; no study with
# two experiments -> no experiment level; a single study -> no study level.  Its SD is
# reported as ``None``.

BAYES3_LEVELS = ("study", "experiment", "contrast")
_B3_ZOOM_THRESHOLD = 12.0         # log-density drop that still counts as posterior mass
_B3_COARSE_N = {1: 41, 2: 15, 3: 9}
_B3_FINE_N = {1: 161, 2: 41, 3: 21}
_B3_CACHE = {}
_B3_CACHE_LIMIT = 256
_NDTR = {}


def _ndtr(x):
    """Standard normal CDF for arrays (scipy when present, else ``math.erf``)."""
    fn = _NDTR.get("fn")
    if fn is None and "failed" not in _NDTR:
        try:  # pragma: no cover - scipy is bundled in the packaged app
            from scipy.special import ndtr as fn_mod
        except Exception:  # noqa: BLE001
            _NDTR["failed"] = True
        else:
            _NDTR["fn"] = fn = fn_mod
    if fn is None:
        erf = np.vectorize(math.erf, otypes=[float])
        return 0.5 * (1.0 + erf(np.asarray(x, float) / math.sqrt(2.0)))
    return fn(x)


def _tau_log_prior_np(tau, sd, kind):
    tau = np.asarray(tau, float)
    if kind == "half-cauchy":
        return -np.log1p((tau / sd) ** 2)
    return -0.5 * (tau / sd) ** 2


class _B3Data:
    """Study / experiment blocks of one pool, sorted so every block is contiguous."""

    def __init__(self, y, X, v, cluster, study):
        y = np.asarray(y, float)
        v = np.asarray(v, float)
        X = np.asarray(X, float)
        if X.ndim == 1:
            X = X[:, None]
        g = [str(c) for c in cluster]
        s = [str(x) for x in study]
        m = np.isfinite(y) & np.isfinite(v) & (v > 0) & np.all(np.isfinite(X), axis=1)
        keep = np.flatnonzero(m)
        self.n_dropped = int(len(y) - len(keep))
        y, v, X = y[keep], v[keep], X[keep]
        g = [g[i] for i in keep]
        s = [s[i] for i in keep]
        self.k = len(y)
        self.p = X.shape[1]
        if self.k == 0:
            self.n_studies = self.n_experiments = 0
            return
        study_code = {}
        for x in s:
            study_code.setdefault(x, len(study_code))
        pair_code = {}
        for key in zip(s, g):
            pair_code.setdefault(key, len(pair_code))
        st = np.array([study_code[x] for x in s])
        pc = np.array([pair_code[key] for key in zip(s, g)])
        order = np.lexsort((pc, st))              # study first, then experiment
        y, v, X, st, pc = y[order], v[order], X[order], st[order], pc[order]
        new_cl = np.r_[True, pc[1:] != pc[:-1]]
        self.cl_starts = np.flatnonzero(new_cl)
        cl_study = st[self.cl_starts]
        self.st_starts = np.flatnonzero(np.r_[True, cl_study[1:] != cl_study[:-1]])
        self.y, self.v, self.X = y, v, X
        self.n_experiments = len(self.cl_starts)
        self.n_studies = len(self.st_starts)
        # the same identifiability rule as three_level_re (contrast, experiment, study)
        self.free_levels = [self.n_studies > 1, self.n_experiments > self.n_studies,
                            self.k > self.n_experiments]
        pn = self.p + 1
        self.W = np.column_stack([X, y])           # columns: X..., y
        iu = np.triu_indices(pn)
        self.iu = iu
        self.pairs = self.W[:, iu[0]] * self.W[:, iu[1]]
        self.first_is_ones = bool(np.all(X[:, 0] == 1.0))


def _b3_tensor(D, ax_s, ax_c, ax_e, s2, want_beta):
    """Log marginal likelihood (constants dropped) on a tensor grid of SDs.

    ``ax_s`` / ``ax_c`` / ``ax_e`` are the 1-D arrays of between-study, between-experiment
    and within-experiment SDs (a fixed level is ``[0.0]``).  Returns ``(ll, beta, bvar)``
    flattened in C order over (study, experiment, contrast); ``beta``/``bvar`` are the
    posterior mean and variance of every coefficient given the SDs (``None`` unless
    ``want_beta``).  The contrast variance enters only the k-sized sums, which are done
    once per contrast SD; experiment and study sums are then cheap array operations.
    """
    p, pn = D.p, D.p + 1
    ts = np.asarray(ax_s, float) ** 2
    tc = np.asarray(ax_c, float) ** 2
    A, B, C = len(ts), len(tc), len(ax_e)
    ll_all = np.empty((A, B, C))
    beta_all = np.empty((A, B, C, p)) if want_beta else None
    bvar_all = np.empty((A, B, C, p)) if want_beta else None
    idx = np.arange(p)
    for j, sd_e in enumerate(np.asarray(ax_e, float)):
        d = D.v + sd_e * sd_e
        inv = 1.0 / d
        logd = float(np.log(d).sum())
        Zc = np.empty((D.n_experiments, pn))
        for a in range(pn):
            Zc[:, a] = np.add.reduceat(inv * D.W[:, a], D.cl_starts)
        a_c = Zc[:, 0] if D.first_is_ones else np.add.reduceat(inv, D.cl_starts)
        flat = inv @ D.pairs
        S0 = np.empty((pn, pn))
        S0[D.iu[0], D.iu[1]] = flat
        S0[D.iu[1], D.iu[0]] = flat
        qc = 1.0 + tc[:, None] * a_c[None, :]                       # (B, nc)
        b_s = np.add.reduceat(a_c[None, :] / qc, D.st_starts, axis=1)  # (B, ns)
        qs = 1.0 + ts[:, None, None] * b_s[None, :, :]               # (A, B, ns)
        logdet_v = (logd + np.log(qc).sum(axis=1)[None, :] + np.log(qs).sum(axis=2))  # (A, B)
        # experiment level: Zc' diag(tc/qc) Zc
        Qc = np.matmul((Zc[None, :, :] * (tc[:, None] / qc)[:, :, None]).transpose(0, 2, 1),
                       Zc[None, :, :])                                # (B, pn, pn)
        us = np.add.reduceat(Zc[None, :, :] / qc[:, :, None], D.st_starts, axis=1)  # (B,ns,pn)
        # study level: sum_s ts/qs * us_i us_j
        ws = ts[:, None, None] / qs                                   # (A, B, ns)
        pair = us[:, :, D.iu[0]] * us[:, :, D.iu[1]]                  # (B, ns, npairs)
        qflat = np.matmul(ws.transpose(1, 0, 2), pair).transpose(1, 0, 2)  # (A, B, npairs)
        Qs = np.empty((A, B, pn, pn))
        Qs[:, :, D.iu[0], D.iu[1]] = qflat
        Qs[:, :, D.iu[1], D.iu[0]] = qflat
        T = S0[None, None] - Qc[None] - Qs                            # (A, B, pn, pn)
        M = T[:, :, :p, :p].copy()
        M[:, :, idx, idx] += 1.0 / s2
        bvec = T[:, :, :p, p]
        yvy = T[:, :, p, p]
        if p == 1:
            m00 = M[:, :, 0, 0]
            quad = yvy - bvec[:, :, 0] ** 2 / m00
            logdet_m = np.log(m00)
            if want_beta:
                beta_all[:, :, j, 0] = bvec[:, :, 0] / m00
                bvar_all[:, :, j, 0] = 1.0 / m00
        else:
            sol = np.linalg.solve(M, bvec[..., None])[..., 0]
            quad = yvy - np.einsum("abi,abi->ab", bvec, sol)
            _, logdet_m = np.linalg.slogdet(M)
            if want_beta:
                beta_all[:, :, j, :] = sol
                bvar_all[:, :, j, :] = np.einsum("abii->abi", np.linalg.inv(M))
        ll_all[:, :, j] = -0.5 * (logdet_v + p * math.log(s2) + logdet_m + quad)
    if not want_beta:
        return ll_all.ravel(), None, None
    return ll_all.ravel(), beta_all.reshape(-1, p), bvar_all.reshape(-1, p)


def _b3_trap(n):
    w = np.ones(n)
    w[0] = w[-1] = 0.5
    return w


def _b3_grid(D, free_idx, s2, tau_sd, tau_prior, fine_n=None, want_beta=True):
    """Posterior grid over the free SDs: zoom onto the mass, then a fine trapezoid grid.

    Returns a dict ``axes`` (list of 1-D arrays), ``lp`` (log posterior kernel on the
    fine grid, flattened C-order), ``wgt`` (trapezoid weights), ``beta``/``bvar`` and
    ``log_z`` (log of the integral of exp(lp) over the grid box, in the tau units).
    """
    d = len(free_idx)

    def lp_of(axes, beta_too):
        full = [np.zeros(1), np.zeros(1), np.zeros(1)]
        for ax, i in zip(axes, free_idx):
            full[i] = ax
        ll, be, bv = _b3_tensor(D, full[0], full[1], full[2], s2, beta_too)
        prior = np.zeros(len(ll))
        if d:
            pts = np.stack([a.ravel() for a in np.meshgrid(*axes, indexing="ij")], axis=1)
            prior = np.sum(_tau_log_prior_np(pts, tau_sd, tau_prior), axis=1)
        return ll + prior, be, bv

    if d == 0:
        lp, be, bv = lp_of([], want_beta)
        return {"axes": [], "lp": lp, "wgt": np.ones(1), "beta": be, "bvar": bv,
                "log_z": float(lp[0]), "n": 1}
    lo = np.zeros(d)
    hi = np.full(d, float(BAYES_TAU_MAX))
    nc = _B3_COARSE_N[d]
    for _ in range(10):
        axes = [np.linspace(lo[i], hi[i], nc) for i in range(d)]
        pts = np.stack([a.ravel() for a in np.meshgrid(*axes, indexing="ij")], axis=1)
        lp, _, _ = lp_of(axes, False)
        mass = lp >= lp.max() - _B3_ZOOM_THRESHOLD
        cell = (hi - lo) / (nc - 1)
        nlo = np.maximum(lo, pts[mass].min(axis=0) - cell)
        nhi = np.minimum(hi, pts[mass].max(axis=0) + cell)
        if np.all((nhi - nlo) > 0.7 * (hi - lo)):
            break
        lo, hi = nlo, nhi
    nf = int(fine_n or _B3_FINE_N[d])
    axes = [np.linspace(lo[i], hi[i], nf) for i in range(d)]
    lp, be, bv = lp_of(axes, want_beta)
    w1 = _b3_trap(nf)
    wgt = w1
    for _ in range(d - 1):
        wgt = np.multiply.outer(wgt, w1)
    wgt = wgt.ravel()
    vol = float(np.prod((hi - lo) / (nf - 1)))
    mx = float(lp.max())
    log_z = mx + math.log(float(np.sum(wgt * np.exp(lp - mx)))) + math.log(vol)
    return {"axes": axes, "lp": lp, "wgt": wgt, "beta": be, "bvar": bv, "log_z": log_z,
            "n": nf}


def _b3_mixture(w, means, sds):
    """Posterior summary of one coefficient from a weighted normal mixture."""
    keep = w > w.max() * 1e-12
    w, m, s = w[keep], means[keep], np.maximum(sds[keep], 1e-12)
    w = w / w.sum()
    pm = float(np.sum(w * m))
    pv = float(np.sum(w * (s * s + m * m)) - pm * pm)
    lo_b = float(np.min(m - 10 * s)) - 1.0
    hi_b = float(np.max(m + 10 * s)) + 1.0

    def quant(q):
        lo, hi = lo_b, hi_b
        for _ in range(55):
            mid = 0.5 * (lo + hi)
            if float(np.sum(w * _ndtr((mid - m) / s))) < q:
                lo = mid
            else:
                hi = mid
        return 0.5 * (lo + hi)

    p_gt0 = float(np.sum(w * _ndtr(m / s)))
    logpdf0 = -0.5 * (m / s) ** 2 - np.log(s) - 0.5 * math.log(2.0 * math.pi)
    mx = float(np.max(np.log(w) + logpdf0))
    log_post0 = mx + math.log(float(np.sum(np.exp(np.log(w) + logpdf0 - mx))))
    return {"mean": pm, "sd": math.sqrt(max(pv, 0.0)), "lo": quant(0.025), "hi": quant(0.975),
            "p_gt0": p_gt0, "log_post0": log_post0}


def _b3_marginal(axis, mass):
    """Mean and 95% interval of one SD from its (trapezoid) marginal on a grid axis."""
    if len(axis) < 2 or float(mass.sum()) <= 0:
        return float(axis[0]) if len(axis) else 0.0, float(axis[0]), float(axis[0])
    dx = np.diff(axis)
    cum = np.r_[0.0, np.cumsum(0.5 * (mass[1:] + mass[:-1]) * dx)]
    tot = cum[-1]
    cum = cum / tot
    mean = float(np.sum(0.5 * (axis[1:] * mass[1:] + axis[:-1] * mass[:-1]) * dx) / tot)
    lo = float(np.interp(0.025, cum, axis))
    hi = float(np.interp(0.975, cum, axis))
    return mean, lo, hi


def _b3_weighted_quantiles(x, w, qs):
    order = np.argsort(x)
    xs, cw = x[order], np.cumsum(w[order])
    cw = cw / cw[-1]
    return [float(xs[min(int(np.searchsorted(cw, q)), len(xs) - 1)]) for q in qs]


def _b3_key(y, X, v, cluster, study, kw):
    return (np.asarray(y, float).tobytes(), np.asarray(X, float).tobytes(),
            np.asarray(v, float).tobytes(), tuple(str(c) for c in cluster),
            tuple(str(c) for c in study), tuple(sorted(kw.items())))


def _bayes3_fit(y, X, v, cluster, study, mu_sd, tau_sd, tau_prior, grid_n, bf):
    D = _B3Data(y, X, v, cluster, study)
    if D.k == 0:
        return None
    s2 = float(mu_sd) ** 2
    free_idx = [i for i in range(3) if D.free_levels[i]]
    g = _b3_grid(D, free_idx, s2, tau_sd, tau_prior, fine_n=grid_n, want_beta=True)
    d = len(free_idx)
    lp = g["lp"]
    w = np.exp(lp - lp.max()) * g["wgt"]
    w = w / w.sum()
    p = D.p
    terms = []
    prior_log0 = -math.log(float(mu_sd) * math.sqrt(2.0 * math.pi))
    for a in range(p):
        s = _b3_mixture(w, g["beta"][:, a], np.sqrt(np.maximum(g["bvar"][:, a], 0.0)))
        log_bf10 = prior_log0 - s["log_post0"]
        terms.append({"estimate": s["mean"], "se": s["sd"], "lo": s["lo"], "hi": s["hi"],
                      "prob_gt0": s["p_gt0"],
                      "p": 2.0 * min(s["p_gt0"], 1.0 - s["p_gt0"]),
                      "bf10": (math.exp(log_bf10) if log_bf10 < 690 else 1e300),
                      "log10_bf10": log_bf10 / math.log(10.0)})
    # SD posteriors: per level (marginals on the grid) and the total heterogeneity SD
    levels = {name: None for name in BAYES3_LEVELS}
    pts = None
    if d:
        shape = (g["n"],) * d
        wk = np.exp(lp - lp.max()).reshape(shape)
        trap = _b3_trap(g["n"])
        for pos, idx in enumerate(free_idx):
            other = wk
            for ax in sorted((j for j in range(d) if j != pos), reverse=True):
                shape_ax = [1] * other.ndim
                shape_ax[ax] = g["n"]
                other = np.sum(other * trap.reshape(shape_ax), axis=ax)
            mean, lo, hi = _b3_marginal(g["axes"][pos], other)
            levels[BAYES3_LEVELS[idx]] = {"tau": mean, "lo": lo, "hi": hi}
        pts = np.stack([a.ravel() for a in np.meshgrid(*g["axes"], indexing="ij")], axis=1)
        tot = np.sqrt(np.sum(pts * pts, axis=1))
        tau = float(np.sum(w * tot))
        tau2 = float(np.sum(w * tot * tot))
        tlo, thi = _b3_weighted_quantiles(tot, w, (0.025, 0.975))
    else:
        tau = tau2 = tlo = thi = 0.0
    out = {"k": D.k, "n_studies": D.n_studies, "n_experiments": D.n_experiments, "p": p,
           "terms": terms,
           "tau": tau, "tau2": tau2, "tau_lo": tlo, "tau_hi": thi,
           "tau_study": (levels["study"] or {}).get("tau"),
           "tau_study_lo": (levels["study"] or {}).get("lo"),
           "tau_study_hi": (levels["study"] or {}).get("hi"),
           "tau_experiment": (levels["experiment"] or {}).get("tau"),
           "tau_experiment_lo": (levels["experiment"] or {}).get("lo"),
           "tau_experiment_hi": (levels["experiment"] or {}).get("hi"),
           "tau_contrast": (levels["contrast"] or {}).get("tau"),
           "tau_contrast_lo": (levels["contrast"] or {}).get("lo"),
           "tau_contrast_hi": (levels["contrast"] or {}).get("hi"),
           "free_levels": {name: bool(D.free_levels[i]) for i, name in enumerate(BAYES3_LEVELS)},
           "model": "bayes3", "prior_mu_sd": mu_sd, "prior_tau_sd": tau_sd,
           "tau_prior": tau_prior, "tau_max": BAYES_TAU_MAX, "grid_n": g["n"],
           "grid_dims": d, "grid_points": int(len(lp))}
    if bf and d:
        out.update(_b3_heterogeneity_bf(D, free_idx, g["log_z"], s2, tau_sd, tau_prior,
                                        grid_n,
                                        per_level=(False if bf == "total"
                                                   else ("study",) if bf == "study" else True)))
    elif bf:
        out.update({"bf01_tau0": None, "bf01_study": None, "bf01_experiment": None,
                    "bf01_contrast": None})
    return out


def _b3_heterogeneity_bf(D, free_idx, log_z_full, s2, tau_sd, tau_prior, grid_n,
                         per_level=True):
    """Savage-Dickey Bayes factors for "no heterogeneity" (all SDs 0) and per level.

    ``bf01_tau0``: every free SD = 0 (the model without random effects, the direct
    analogue of the single-level tau = 0 test); ``bf01_<level>``: that level's SD = 0
    with the other free levels estimated.  A value above 1 favours the restriction.
    The marginal posterior density at 0 is the integral of the kernel over the other
    SDs with this one fixed at 0 (a smaller zoomed grid), divided by the full integral.
    """
    from math import log
    prior0 = _tau_prior_density0(tau_sd, tau_prior)
    ll0, _, _ = _b3_tensor(D, [0.0], [0.0], [0.0], s2, False)
    log_bf_all = float(ll0[0]) - log_z_full - len(free_idx) * log(prior0)
    out = {"bf01_tau0": math.exp(log_bf_all) if -700 < log_bf_all < 690 else (1e300 if log_bf_all >= 690 else 0.0),
           "log10_bf01_tau0": log_bf_all / log(10.0),
           "bf01_study": None, "bf01_experiment": None, "bf01_contrast": None}
    if per_level is True:
        wanted = list(free_idx)
    elif per_level:
        # a subset of the levels by name (the prior-sensitivity table needs only the
        # between-study factor, the headline heterogeneity Bayes factor)
        wanted = [i for i in free_idx if BAYES3_LEVELS[i] in set(per_level)]
    else:
        wanted = []
    for idx in wanted:
        rest = [i for i in free_idx if i != idx]
        gs = _b3_grid(D, rest, s2, tau_sd, tau_prior, fine_n=grid_n, want_beta=False)
        lb = gs["log_z"] - log_z_full - log(prior0)
        out[f"bf01_{BAYES3_LEVELS[idx]}"] = math.exp(lb) if -700 < lb < 690 else (1e300 if lb >= 690 else 0.0)
        out[f"log10_bf01_{BAYES3_LEVELS[idx]}"] = lb / log(10.0)
    return out


def _bayes3_cached(y, X, v, cluster, study, mu_sd, tau_sd, tau_prior, grid_n, bf):
    import copy
    kw = {"mu_sd": mu_sd, "tau_sd": tau_sd, "tau_prior": tau_prior, "grid_n": grid_n,
          "bf": (bf if bf in ("total", "study") else bool(bf))}
    bf = kw["bf"]
    key = _b3_key(y, X, v, cluster, study, kw)
    hit = _B3_CACHE.get(key)
    if hit is None:
        hit = _bayes3_fit(y, X, v, cluster, study, mu_sd, tau_sd, tau_prior, grid_n, bf)
        if len(_B3_CACHE) >= _B3_CACHE_LIMIT:
            _B3_CACHE.pop(next(iter(_B3_CACHE)))
        _B3_CACHE[key] = hit
    return copy.deepcopy(hit)


def bayes_three_level_meta(y, X, v, cluster, study, mu_sd=BAYES_MU_SD, tau_sd=BAYES_TAU_SD,
                           tau_prior="half-normal", grid_n=None, bf=True):
    """Three-level Bayesian random-effects meta-regression (``terms`` per coefficient).

    ``cluster`` is the experiment id and ``study`` the study key of every contrast, exactly
    as ``three_level_re`` takes them (experiments are keyed by (study, cluster)).  Each term
    carries ``estimate/se/lo/hi/prob_gt0/p/bf10``; the result also has the SD posteriors per
    level (``tau_study`` / ``tau_experiment`` / ``tau_contrast`` with ``_lo``/``_hi``), the
    total heterogeneity SD ``tau`` and, with ``bf``, the Savage-Dickey ``bf01_tau0`` (all
    SDs 0) and ``bf01_<level>``.  ``None`` for an empty pool.
    """
    return _bayes3_cached(y, X, v, cluster, study, float(mu_sd), float(tau_sd), tau_prior,
                          grid_n, bf)


def bayes_three_level(y, v, cluster, study, mu_sd=BAYES_MU_SD, tau_sd=BAYES_TAU_SD,
                      tau_prior="half-normal", grid_n=None, bf=True):
    """Three-level Bayesian pooled effect, in the shape of ``bayes_pool`` (plus the levels).

    ``est/sd/se/lo/hi/p_gt0/p/bf10`` describe the pooled mean (posterior mean, 95%
    credible interval, Savage-Dickey BF10); ``tau`` is the posterior mean of the TOTAL
    heterogeneity SD ``sqrt(tau_study^2 + tau_experiment^2 + tau_contrast^2)``.
    """
    n = len(y)
    r = _bayes3_cached(y, np.ones((n, 1)), v, cluster, study, float(mu_sd), float(tau_sd),
                       tau_prior, grid_n, bf)
    if r is None:
        return None
    t = r.pop("terms")[0]
    r.update({"est": t["estimate"], "sd": t["se"], "se": t["se"], "lo": t["lo"],
              "hi": t["hi"], "p_gt0": t["prob_gt0"], "p": t["p"], "bf10": t["bf10"],
              "log10_bf10": t["log10_bf10"]})
    return r


# underscore aliases used by the app's statslib import surface
_bayes_three_level = bayes_three_level
_bayes_three_level_meta = bayes_three_level_meta
_bayes_pool = bayes_pool
_bayes_meta = bayes_meta
_bayes_tau_within = bayes_tau_within
_bayes_tau_grid = _bayes_tau_grid
