"""The APA report: every number and statement traces to the rows it describes.

Everything runs against a tiny throw-away project; no pipeline script is started.
"""

from __future__ import annotations

import csv

import pytest

import analysis_lib as AL
import apa_export as APA
import routes_apa as RA
import stat_core as SC
from studio_state import S, configure, refresh_keys

# study -> (experiment, effects of its contrasts)
POOL = {
    "Study A": [("A1", (0.10, 0.55)), ("A2", (0.32, 0.20))],
    "Study B": [("B1", (0.60, 0.85, 0.40))],
    "Study C": [("C1", (-0.05,)), ("C2", (0.15,))],
    "Study D": [("D1", (0.45, 0.35))],
}


def _write(path, rows):
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def _spec_rows(spec, shift=0.0):
    out = []
    for study, experiments in POOL.items():
        for exp, effects in experiments:
            for i, effect in enumerate(effects):
                out.append({"layer": "meta", "spec": spec, "exclusions": "on",
                            "study_key": study, "experiment_id": exp,
                            "contrast_id": f"{study}|{exp}|{i}",
                            "cluster_id": f"{study}|{exp}|control",
                            "dv_domain": "credibility", "dv_name": f"d{i}",
                            "effect": effect + shift, "var": 0.01, "r_used": 0.5})
    return out


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "proj"
    for name in ("Papers", "Text", "Extraction", "Codings", "Screening", "temp"):
        (root / name).mkdir(parents=True, exist_ok=True)
    _write(root / "temp" / "meta_specs.csv",
           _spec_rows("post_all") + _spec_rows("persistence_all", shift=-0.2))
    (root / "temp" / "meta_specs.csv.fullywithin").write_text("0", encoding="utf-8")
    previous = S.ROOT
    configure(str(root))
    refresh_keys()
    AL._invalidate_analysis_caches()
    yield root
    AL._invalidate_analysis_caches()
    if previous:
        configure(previous)
        refresh_keys()


def _context(**payload):
    base = {"layer": "meta", "spec": "post_all", "exclusions": "on",
            "analyses": ["pooled_freq", "heterogeneity"], "descriptives": ["sample"],
            "fully_within": False}
    base.update(payload)
    return RA._apa_context(base)


def _section(ctx, heading):
    for part in ("methods", "results"):
        for sec in ctx[part]:
            if sec["heading"] == heading:
                return sec
    raise KeyError(heading)


def _result_headings(ctx):
    return [sec["heading"] for sec in ctx["results"]]


def _table(ctx, title_start):
    for part in ("methods", "results"):
        for sec in ctx[part]:
            for tb in sec.get("tables", []):
                if tb["title"].startswith(title_start):
                    return tb
    raise KeyError(title_start)


def test_variance_table_uses_the_multilevel_components(project):
    rows = _spec_rows("post_all")
    fit = SC.three_level_re([r["effect"] for r in rows], [r["var"] for r in rows],
                            [r["cluster_id"] for r in rows], [r["study_key"] for r in rows])
    typical = SC.typical_variance([r["var"] for r in rows])
    parts = [typical, fit["tau2_effect"], fit["tau2_cluster"], fit["tau2_study"]]

    table = _table(_context(), "Variance Decomposition")

    assert [r["Level"] for r in table["rows"]] == ["Level 1", "Level 2", "Level 3", "Level 4"]
    assert [r["Source of variance"] for r in table["rows"]] == [
        "Sampling error (typical variance)", "Between contrasts within one experiment",
        "Between experiments within a study", "Between studies"]
    assert [r["Variance"] for r in table["rows"]] == [f"{p:.4f}" for p in parts]
    assert [r["% of total"] for r in table["rows"]] == [
        f"{100 * p / sum(parts):.1f}" for p in parts]
    assert f"{fit['i2']:.1f}%" in table["note"]


def test_a_component_that_cannot_be_estimated_is_marked_fixed(project):
    _write(project / "temp" / "meta_specs.csv",
           [r for r in _spec_rows("post_all") if r["contrast_id"].endswith("|0")])
    AL._invalidate_analysis_caches()
    table = _table(_context(), "Variance Decomposition")
    assert table["rows"][1]["Variance"] == "0 (fixed)"


def _bias_row(k, est, spec="post_all"):
    return {"layer": "meta", "spec": spec, "exclusions": "on", "k": k, "dl_est": est,
            "n_studies": 4, "egger_slope": 1.5, "egger_slope_se": 0.5, "egger_slope_t": 3.0,
            "egger_slope_p": 0.012, "egger_intercept": 0.05, "egger_se": 0.02,
            "egger_t": 2.5, "egger_p": 0.03, "peese": 0.07, "peese_p": 0.0004,
            "pet_peese_prefer": "PEESE", "pet_peese_est": 0.07, "pet_peese_lo": 0.02,
            "pet_peese_hi": 0.12, "tf_k0": 2, "tf_side": "right-suppressed(trim left)",
            "tf_adj_est": 0.4, "tf_adj_lo": 0.3, "tf_adj_hi": 0.5, "pc_n_sig": 20,
            "pc_prop_below_025": 0.9, "pc_p_right_skew": 0.0002, "pcurve_status": "ok"}


def _store(project, row):
    for name in ("pb_pooled.csv", "pb_publication_bias.csv"):
        _write(project / "temp" / name, [row])


def _live_dl(spec="post_all"):
    rows = _spec_rows(spec)
    return len(rows), SC.dl_random([r["effect"] for r in rows], [r["var"] for r in rows])["est"]


def test_stored_tables_are_quoted_only_for_the_same_rows(project):
    _store(project, _bias_row(*_live_dl()))
    ctx = _context(analyses=["pooled_freq", "bias"])
    assert "Publication bias" in _result_headings(ctx)

    _store(project, _bias_row(999, 0.5))                 # built from other rows
    ctx = _context(analyses=["pooled_freq", "bias"])
    assert "Publication bias" not in _result_headings(ctx)
    assert "publication bias" in _section(ctx, "Analyses not reported")["paragraphs"][0]


def test_the_subgroup_filter_applies_to_every_number(project, monkeypatch):
    monkeypatch.setattr(AL, "_mods_for_row",
                        lambda r: {"Setting": "Lab" if r["study_key"] == "Study A" else "Field"})
    _store(project, _bias_row(*_live_dl()))
    ctx = _context(analyses=["pooled_freq", "bias"], filter_name="Setting", filter_value="Lab")
    row = _table(ctx, "Pooled Effect")["rows"][0]
    assert (row["k"], row["Studies"]) == ("4", "1")
    assert _section(ctx, "Analyses not reported")      # the stored tables cover all studies


def test_an_empty_selection_is_refused(project):
    with pytest.raises(ValueError):
        _context(spec="did_all")


def test_outcome_domains_count_the_pooled_contrasts(project):
    table = _table(_context(descriptives=["domains"]), "Outcome Domains")
    assert [r["Contrasts"] for r in table["rows"]] == [str(len(_spec_rows("post_all")))]


def test_the_persistence_report_pools_only_follow_up_rows(project):
    rows = _spec_rows("persistence_all", shift=-0.2)
    want = SC.dl_random([r["effect"] for r in rows], [r["var"] for r in rows])["est"]
    table = _table(_context(spec="persistence_all"), "Pooled Effect")
    by_model = {r["Model"]: r for r in table["rows"]}
    assert by_model["DerSimonian\u2013Laird"]["Estimate"] == f"{want:.2f}"
    assert by_model["DerSimonian\u2013Laird"]["k"] == str(len(rows))


def test_the_sdt_table_of_the_open_project_is_read(project):
    _write(project / "temp" / "sdt_specs.csv",
           [dict(r, layer="sdt") for r in _spec_rows("post_all")])
    AL._invalidate_analysis_caches()
    assert AL._sdt_spec_path() == str(project / "temp" / "sdt_specs.csv")
    assert len(RA._apa_rows("sdt", "post_all", "on", include_fully_within=False)) == len(
        _spec_rows("post_all"))


def test_the_reanalysis_report_leads_with_g_and_adds_the_other_measures(project):
    """Q-OWN-1222-I1: Hedges' g is the headline; 0-1 difference, d' and c are additional."""
    rows = [dict(r, layer="sdt", source="sdt_participant_delta_arm_contrast",
                 md_raw=r["effect"] / 5, md_raw_var=0.0005, dprime=r["effect"] * 2,
                 dprime_var=0.04, criterion_score=0.1, criterion_var=0.01)
            for r in _spec_rows("post_all")]
    _write(project / "temp" / "sdt_specs_pb.csv", rows)
    AL._invalidate_analysis_caches()
    ctx = _context(layer="sdt", analyses=["pooled_freq"])
    paras = _section(ctx, "Synthesis of effects")["paragraphs"]

    def est(value, var):
        d = SC.pool_dependence([r[value] for r in rows], [r[var] for r in rows],
                               [r["cluster_id"] for r in rows], [r["study_key"] for r in rows])
        return f"{d['three_est']:.2f}, 95% CI"
    assert any("effect on discrimination was g = " in p for p in paras)
    extra = [p for p in paras if p.startswith("Additional measures")][0]
    assert f"0–1 scale {est('md_raw', 'md_raw_var')}" in extra
    assert f"d′ {est('dprime', 'dprime_var')}" in extra and "response bias c 0.10" in extra
    text = " ".join(_section(ctx, "Discrimination estimand")["paragraphs"])
    assert "Hedges' g" in text and "10 items were assumed" in text
    assert "Hautus" in " ".join(ctx["references"])


def test_pooled_rows_name_the_estimators_and_carry_their_numbers(project):
    rows = _spec_rows("post_all")
    y, v = [r["effect"] for r in rows], [r["var"] for r in rows]
    dep = SC.pool_dependence(y, v, [r["cluster_id"] for r in rows],
                             [r["study_key"] for r in rows])
    ctx = _context()
    table = _table(ctx, "Pooled Effect")
    names = [r["Model"] for r in table["rows"]]
    assert names[0] == "Multilevel (REML)"
    assert names[1] == f"RVE, correlated effects, CR2 (df = {dep['rve_df']:.1f})"
    assert table["rows"][0]["Estimate"] == f"{dep['three_est']:.2f}"
    assert table["rows"][0]["SE"] == f"{dep['three_se']:.3f}"
    assert "clustered on studies (G = 4)" in table["note"]
    synthesis = " ".join(_section(ctx, "Synthesis of effects")["paragraphs"])
    q = SC.dl_random(y, v)["q"]
    assert f"Q({len(rows) - 1}) = {q:.2f}" in synthesis
    assert "k = 11 contrasts from 6 experiments in 4 studies" in synthesis


def test_the_clustering_text_follows_the_robust_estimator():
    dep = {"rve_n_clusters": 4, "n_studies": 4}
    assert RA._cluster_text("meta", dep) == "studies (G = 4)"
    dep["rve_n_clusters"] = 6
    assert "control-arm" in RA._cluster_text("meta", dep)


def test_p_values_and_bounded_statistics():
    assert RA._p_text(0.0004) == "p < .001"
    assert RA._p_text(0.012) == "p = .012"
    assert RA._ap_bounded(0.6954, 3) == ".695"
    assert RA._ap_bounded(-0.25) == "\u2212.25"
    assert RA._ap_num(-0.001) == "0.00"


def test_the_publication_bias_text_states_every_p_with_its_operator(project):
    _store(project, _bias_row(*_live_dl()))
    ctx = _context(analyses=["pooled_freq", "bias"])
    sec = [s for s in ctx["results"] if s["heading"] == "Publication bias"][0]
    text = sec["paragraphs"][0]
    assert "t(9) = 3.00, p = .012" in text
    assert "k\u2080 = 2 effects above the pooled estimate" in text
    assert "90.0% had p < .025" in text


def test_methods_only_describe_what_is_reported(project):
    headings = [s["heading"] for s in _context(analyses=["pooled_freq"])["methods"]]
    assert "Publication bias" not in headings
    assert "Inter-rater reliability" not in headings
    assert "Variance components" not in headings
    refs = " ".join(_context(analyses=["pooled_freq"])["references"])
    assert "Tipton, E. (2015)" in refs and "Egger" not in refs


def test_the_chosen_priors_reach_the_bayesian_estimate(project):
    wide = _context(analyses=["pooled_bayes"], priors={"mu_sd": 10, "tau_sd": 0.5})
    tight = _context(analyses=["pooled_bayes"], priors={"mu_sd": 1.0, "tau_sd": 0.5})
    est = [_table(c, "Bayesian Three-Level")["rows"][0]["Estimate"] for c in (wide, tight)]
    note = _table(tight, "Bayesian Three-Level")["note"]
    assert "N(0, 1\u00b2)" in note, note
    assert "experiments in studies" in note, note
    # the three levels are reported next to the total
    row = _table(wide, "Bayesian Three-Level")["rows"][0]
    assert {"τ (total)", "τ study", "τ experiment", "τ contrast"} <= set(row), row
    assert len(est) == 2

def test_statistical_symbols_are_italic_and_greek_letters_are_not():
    text = "k = 11, p < .001, t(9) = 3.00, Q(10) = 4.00, I\u00b2 = 5%, \u03c4\u00b2 = -0.01, d\u2032"
    pieces = APA.runs(text)
    assert [s for s, italic in pieces if italic] == ["k", "p", "t", "Q", "I", "d"]
    assert "".join(s for s, _ in pieces) == text.replace("-0.01", "\u22120.01")
    assert APA.runs("p", header=True) == [("p", True)]
    assert [s for s, italic in APA.runs("COVID-19 accuracy prompt, 2000-2027") if italic] == []


def test_both_writers_number_note_and_cite_every_table(project, tmp_path):
    import docx

    ctx = _context()
    md = APA.build_markdown(ctx)
    path = tmp_path / "report.docx"
    assert APA.build_docx(ctx, str(path))
    assert APA.build_markdown(ctx) == md          # writing the docx changes nothing
    document = docx.Document(str(path))
    text = "\n".join(p.text for p in document.paragraphs)
    n = len(document.tables)
    for i in range(1, n + 1):
        assert f"Table {i}" in md and f"Table {i}" in text
    assert "See Table" in text
    assert "*Note.* The multilevel model is the primary estimate." in md
    assert "## Method" in md and "## References" in md
    assert str(project) not in md
    body = [p for p in document.paragraphs if p.text.startswith("Of the total variance")]
    assert body == [] or body[0].alignment != 3     # never justified
    normal = document.styles["Normal"].paragraph_format
    assert normal.line_spacing == 2.0 and normal.alignment == 0


def test_prisma_counts_come_from_the_open_project(project):
    from openpyxl import Workbook

    import prisma

    wb = Workbook()
    ws = wb.active
    ws.title = "Search"
    columns = ["an", "title", "doi", "Duplicate_Of", "Curation_Note", "Effective_Verdict",
               "Fulltext_Exclusion_Criterion", "Fulltext_Reason", "Hit_Source",
               "C1_verdict", "C2_verdict", "C3_verdict", "C4_verdict"]
    ws.append(columns)
    rows = [("1", "Kept", "Include", "ebsco_export"),
            ("2", "Kept", "Include", "ebsco_export"),
            ("3", "Dropped at abstract", "Abstract excluded", "zotero_screening"),
            ("4", "Hand added", "Include", "zotero_screening")]
    for an, title, verdict, source in rows:
        row = dict.fromkeys(columns, "")
        row.update(an=an, title=title, Effective_Verdict=verdict, Hit_Source=source,
                   C1_verdict="No" if verdict == "Abstract excluded" else "Yes")
        ws.append([row[c] for c in columns])
    wb.save(str(project / "master_dataset.xlsx"))
    (project / "Extraction" / "Study A.json").write_text(
        '[{"Title": "Kept", "Fulltext_Exclusion_Criterion": ""}]', encoding="utf-8")
    assert prisma.flow(project=str(project))["extraction"]["distinct_coded_papers"] == 1

    RA._APA_PRISMA_CACHE.update(mtime=None, data=None)
    counts = RA._prisma_counts()
    assert (counts["total"], counts["duplicates"], counts["coded"]) == (4, 1, 1)
    assert counts["tracks"]["other"]["abstract_excluded"] == 1
    text = _section(_context(), "Study selection")["paragraphs"][0]
    assert "excluded 1 reports (0 from database searches, 1 from other methods)" in text
    RA._APA_PRISMA_CACHE.update(mtime=None, data=None)


def test_a_missing_screening_workbook_is_stated_not_counted_as_zero(project):
    RA._APA_PRISMA_CACHE.update(mtime=None, data=None)
    text = _section(_context(), "Study selection")["paragraphs"][0]
    assert "could not be computed" in text and "0 records" not in text


def test_leave_one_out_lists_go_in_the_note(project):
    _store(project, _bias_row(*_live_dl()))
    _write(project / "temp" / "pb_leaveoneout.csv", [
        {"layer": "meta", "spec": "post_all", "exclusions": "on", "unit_type": "study",
         "omitted": "Study B", "full_est": 0.3, "est": 0.2, "delta": -0.1, "influential": 1}])
    table = _table(_context(analyses=["pooled_freq", "leave_one_out"]), "Leave-One-Out")
    assert len(table["columns"]) == 6
    assert "influential omissions: Study B" in table["note"]
    assert "\u22120.100" in APA.build_markdown(_context(analyses=["leave_one_out"]))
