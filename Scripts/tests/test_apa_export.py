"""The APA report: every number and statement traces to the rows it describes.

Everything runs against a tiny throw-away project; no pipeline script is started.
"""

from __future__ import annotations

import csv

import pytest

import analysis_lib as AL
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
