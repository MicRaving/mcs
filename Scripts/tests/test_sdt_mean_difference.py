"""Participant-data re-analysis: the mean difference leads (owner decision Q-OWN-1222-I1).

Hedges' g of the difference between belief in true and in false items is the headline; the
0-1 difference, d' and c are additional and d' and c share one correction (10 items when the
number of items is unknown).
"""
import os
import sys

import numpy as np
import pandas as pd
import pytest

_SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (_SCRIPTS, os.path.join(_SCRIPTS, "analysis")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import reanalysis as RA  # noqa: E402
import stat_core as ST  # noqa: E402

z = ST.probit


def cell(true, false, pid=True, n_items=None):
    """Long frame of one arm: one list of column values per participant (or bare values)."""
    rows = []
    for ver, people in (("true", true), ("false", false)):
        for i, vals in enumerate(people):
            for v in np.atleast_1d(vals):
                rows.append({"pid": i, "veracity": ver, "value_0_1": float(v)})
    d = pd.DataFrame(rows)
    if n_items is not None:
        d["n_items"] = n_items
    return d if pid else d.drop(columns="pid")


RNG = np.random.default_rng(3)
IG_T, IG_F = RNG.uniform(.3, 1, 30), RNG.uniform(.4, 1, 30)
CG_T, CG_F = RNG.uniform(.2, .9, 25), RNG.uniform(.2, 1, 25)


def test_items_default_columns_and_explicit():
    assert ST.SDT_DEFAULT_ITEMS == 10
    assert list(ST.sdt_items([1, 10, 14])) == [10, 10, 14]
    assert list(ST.sdt_items([1, 2, 3], [4, np.nan, 0])) == [4, 10, 10]


def test_one_column_behaves_like_ten_items():
    r = RA._cell_dprime(cell([1.0, .5], [.5, 1.0]))
    hi = z(10.5 / 11)
    assert r["dprime"] == pytest.approx(hi)              # one rate of 1 and one of .5 each
    assert r["criterion_score"] == pytest.approx(0)      # (-hi/2 + hi/2) / 2


def test_dprime_and_c_use_the_same_n():
    """d'/2 - c = z(HR) and d'/2 + c = -z(FAR), so both come from one pair of rates."""
    r = RA._cell_dprime(cell(IG_T, IG_F))
    zh, zf = z(IG_T, n=10), z(1 - IG_F, n=10)
    assert r["dprime"] / 2 - r["criterion_score"] == pytest.approx(zh.mean())
    assert r["dprime"] / 2 + r["criterion_score"] == pytest.approx(-zf.mean())


def test_explicit_n_items_are_summed_over_the_columns():
    people = [[1.0, 1.0], [.5, .5]]
    r = RA._cell_dprime(cell(people, people, n_items=15))
    want = np.mean([z(1.0, n=30) - z(0.0, n=30), 0.0])
    assert r["dprime"] == pytest.approx(want)
    # one column without a stated number: the default rule applies to the participant
    half = cell(people, people)
    half["n_items"] = [15, np.nan] * 4
    assert RA._cell_dprime(half)["dprime"] == pytest.approx(
        np.mean([z(1.0, n=10) - z(0.0, n=10), 0.0]))


def test_many_columns_are_counted():
    r = RA._cell_dprime(cell([[1.0] * 12, [.5] * 12], [[1.0] * 12, [.5] * 12]))
    assert r["dprime"] == pytest.approx((z(1.0, n=12) - z(0.0, n=12)) / 2)


def test_paired_contrast_is_hedges_g_of_the_participant_scores():
    ig, cg = RA._cell_dprime(cell(IG_T, IG_F)), RA._cell_dprime(cell(CG_T, CG_F))
    e = ST.sdt_arm_contrast(ig, cg)
    a, b = IG_T + IG_F - 1, CG_T + CG_F - 1
    assert (e["d"], e["vi"]) == pytest.approx(
        ST.hedges_g(a.mean(), a.std(ddof=1), 30, b.mean(), b.std(ddof=1), 25))
    assert e["md_raw"] == pytest.approx(a.mean() - b.mean())
    assert e["md_raw_var"] == pytest.approx(a.var(ddof=1) / 30 + b.var(ddof=1) / 25)
    assert e["true_score"] == pytest.approx(IG_T.mean() - CG_T.mean())


def test_unpaired_adds_the_variances():
    r = RA._cell_dprime(cell(IG_T, IG_F, pid=False))
    vt, vf = IG_T.var(ddof=1), IG_F.var(ddof=1)
    assert r["diff"] == pytest.approx(IG_T.mean() + IG_F.mean() - 1)
    assert r["diff_sd"] == pytest.approx(np.sqrt(vt + vf))
    assert r["diff_var"] == pytest.approx(vt / 30 + vf / 30)
    # g uses the n that reproduces this variance, so its variance fits the mean's
    assert r["diff_sd"] ** 2 / r["diff_n"] == pytest.approx(r["diff_var"])
    assert r["dprime"] == pytest.approx(z(IG_T.mean(), n=300) - z(1 - IG_F.mean(), n=300))
    assert r["criterion_score"] == pytest.approx(
        -.5 * (z(IG_T.mean(), n=300) + z(1 - IG_F.mean(), n=300)))
    assert r["criterion_var"] == pytest.approx(r["dprime_var"] / 4)


def test_unpaired_items_per_value():
    r = RA._cell_dprime(cell([1.0, .8], [1.0, .6], pid=False, n_items=5))
    assert r["dprime"] == pytest.approx(z(.9, n=10) - z(.2, n=10))


def test_arm_without_spread_has_no_g():
    flat = RA._cell_dprime(cell([.7] * 5, [.3] * 5))
    assert flat["diff_sd"] == 0
    e = ST.sdt_arm_contrast(flat, RA._cell_dprime(cell(CG_T, CG_F)))
    assert np.isnan(e["d"]) and np.isfinite(e["md_raw"])


def test_did_subtracts_every_measure():
    base = {"study_key": "S", "artifact": "a", "dv_domain": "credibility"}
    rows = [{**base, "timepoint": tp, "d": d, "vi": .02, "md_raw": d / 5, "md_raw_var": .001,
             "dprime": d * 2, "dprime_var": .03, "criterion_score": d / 10, "criterion_var": .01,
             "true_score": 0., "true_var": .1, "fake_score": 0., "fake_var": .1}
            for tp, d in (("pre", .1), ("post", .4))]
    did = RA.build_did(RA._make_disc(rows)).iloc[0]
    assert (did["d"], did["vi"]) == pytest.approx((.3, .04))
    assert (did["md_raw"], did["md_raw_var"]) == pytest.approx((.06, .002))
    assert (did["dprime"], did["dprime_var"]) == pytest.approx((.6, .06))
    assert (did["criterion_score"], did["criterion_var"]) == pytest.approx((.03, .02))


@pytest.fixture
def project(tmp_path, monkeypatch):
    """Three small datasets: A normal (with n_items), B control arm without spread, C no control."""
    def write(key, arms, items=None, one_value_control=False):
        folder = tmp_path / key
        folder.mkdir()
        rng = np.random.default_rng(len(key) + ord(key[0]))
        w = pd.DataFrame({"study_key": key, "artifact": "Exp1", "pid": range(60),
                          "condition": np.repeat(arms, 30)})
        for c in ("dv_credibility_true_post_01", "dv_credibility_false_post_01"):
            w[c] = rng.uniform(.2, 1, 60)
            if one_value_control:
                w.loc[w["condition"] == "control", c] = .5
        w.to_csv(folder / f"{key} - harmonized.csv", index=False)
        side = pd.DataFrame({
            "uniform_variable": ["dv_credibility_true_post", "dv_credibility_false_post"],
            "dv_domain": "credibility", "veracity": ["true", "false"], "timepoint": "post",
            "dv_polarity": "higher_is_better"})
        if items:
            side["n_items"] = items
        side.to_csv(folder / f"{key} - harmonized_variables.csv", index=False)
        pd.DataFrame({"code": ["treat", "control"], "role": ["intervention", "control"],
                      "label": "", "evidence": "", "artifact": "*"}).to_csv(
            folder / f"{key} - conditions.csv", index=False)
        return w

    data = {"Aa (2020)": write("Aa (2020)", ["treat", "control"], items=4),
            "Bb (2020)": write("Bb (2020)", ["treat", "control"], one_value_control=True),
            "Cc (2020)": write("Cc (2020)", ["treat", "treat"])}
    monkeypatch.setattr(RA, "DS", str(tmp_path))
    monkeypatch.setattr(RA, "_FORCE", True)
    monkeypatch.setattr(RA, "_LOG_ACTIVE", False)
    return data


def test_collect_datasets_rows_level_and_zero_sd_count(project):
    res = RA.collect_datasets(False, write_catalog=False)
    assert res["zero_sd_cells"] == 1 and res["no_control_cells"] == 1
    disc = pd.DataFrame(res["disc_rows"])
    assert list(disc["study_key"]) == ["Aa (2020)"]
    w = project["Aa (2020)"]
    t, f = w["dv_credibility_true_post_01"], w["dv_credibility_false_post_01"]
    diff, ig = t + f - 1, w["condition"] == "treat"
    r = disc.iloc[0]
    assert (r["d"], r["vi"]) == pytest.approx(ST.hedges_g(
        diff[ig].mean(), diff[ig].std(), 30, diff[~ig].mean(), diff[~ig].std(), 30))
    dp = z(t.to_numpy(), n=4) - z(1 - f.to_numpy(), n=4)      # n_items of the sidecar
    assert r["dprime"] == pytest.approx(dp[ig].mean() - dp[~ig].mean())
    level = pd.DataFrame(res["level_rows"]).set_index("study_key").loc["Aa (2020)"]
    assert (level["d"], level["vi"]) == pytest.approx((diff.mean(), diff.var() / 60))
    assert level["dprime"] == pytest.approx(dp.mean())


def test_spec_row_carries_the_additional_measures(project):
    import suite_common as SC
    disc = RA._make_disc(RA.collect_datasets(False, write_catalog=False)["disc_rows"])
    row = SC._sdt_spec_rows(disc, disc.iloc[0:0], disc.iloc[0:0], "on", {})[0]
    assert row["effect"] == disc.iloc[0]["d"] and row["var"] == disc.iloc[0]["vi"]
    for c in ("md_raw", "md_raw_var", "dprime", "dprime_var", "criterion_score"):
        assert row[c] == disc.iloc[0][c] and c in SC.SPEC_COLS


def test_the_multiverse_suite_uses_the_same_correction_for_c(project):
    import analysis_multiverse_sdt as AMS
    for key, n in (("Aa (2020)", 4), ("Bb (2020)", 10)):       # stated items / default
        comp, _ = AMS.build_study(os.path.join(RA.DS, key), True, with_components=True)
        comp = comp.sort_values("pid")
        w = project[key]
        want = -.5 * (z(w["dv_credibility_true_post_01"].to_numpy(), n=n)
                      + z(1 - w["dv_credibility_false_post_01"].to_numpy(), n=n))
        assert comp["criterion"].to_numpy() == pytest.approx(want)


def test_an_old_spec_table_is_stale(tmp_path, monkeypatch):
    """A table built before the decision holds d' as the effect and must be rebuilt."""
    import suite_common as SC
    monkeypatch.setattr(SC, "_newest_spec_input_mtime", lambda layer="meta": 0.0)
    p = tmp_path / "sdt_specs_pb.csv"
    old = {c: [1.0] for c in SC.SPEC_COLS if c not in ("md_raw", "dprime")}
    pd.DataFrame(old).to_csv(p, index=False)
    assert SC._specs_stale(str(p), "sdt")
    pd.DataFrame({**old, "md_raw": [1.0], "dprime": [1.0]}).to_csv(p, index=False)
    assert not SC._specs_stale(str(p), "sdt")


def test_component_table_is_multilevel_and_marks_every_measure():
    import publication_bias as PB
    import suite_common as SC
    rng = np.random.default_rng(1)
    n = 12
    d = pd.DataFrame({"layer": "sdt", "spec": "post_all", "exclusions": "on",
                      "study_key": [f"S{i // 2}" for i in range(n)],
                      "cluster_id": [f"S{i // 2}|{i % 2}" for i in range(n)],
                      "effect": rng.normal(.2, .1, n), "var": .02,
                      "dv_domain": "credibility", "md_raw": rng.normal(.04, .02, n),
                      "md_raw_var": .0005, "dprime": rng.normal(.3, .1, n), "dprime_var": .03,
                      "criterion_score": rng.normal(0, .1, n), "criterion_var": .01})
    d = SC._normalize_specs(d, "sdt")
    rows = {r["component"]: r for r in PB.sdt_component_rows(d, "sdt", "post_all", "on")}
    assert list(rows) == ["Difference, 0–1 scale", "d′", "Response bias (criterion c)"]
    want = ST.pool_dependence(d["dprime"], d["dprime_var"], d["cluster_id"], d["study_key"])
    assert rows["d′"]["est"] == pytest.approx(want["three_est"])


def test_independent_audit_agrees():
    import audit_sdt_reanalysis as AU
    for kw in ({}, {"pid": False}, {"n_items": 6}):
        frames = [cell(IG_T, IG_F, **kw), cell(CG_T, CG_F, **kw)]
        ours = ST.sdt_arm_contrast(*[RA._cell_dprime(f) for f in frames])
        hand = AU.arm_contrast(*[AU.cell_stats(f) for f in frames])
        for name, val in hand.items():
            assert val == pytest.approx(ours[name[5:]], rel=1e-5), name
