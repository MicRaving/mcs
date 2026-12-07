"""run_reproducers counts verdicts per contrast, also when outcome names hold commas.

Only the report parser is exercised, on a hand-written report; nothing runs.
"""

from __future__ import annotations

import importlib.util
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent


@pytest.fixture
def rr(tmp_path, monkeypatch):
    """run_reproducers loaded from a copy, so its import-time folders stay in tmp."""
    monkeypatch.setattr(tempfile, "tempdir", tempfile.tempdir)
    monkeypatch.setattr(sys, "path", list(sys.path))
    target = tmp_path / "Scripts" / "analysis" / "run_reproducers.py"
    target.parent.mkdir(parents=True)
    shutil.copy(SCRIPTS / "analysis" / "run_reproducers.py", target)
    spec = importlib.util.spec_from_file_location("counts_run_reproducers", target)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _report(rows):
    """A repro_lib report in its printed layout."""
    table, lists = [], {}
    for domain, name, verdict in rows:
        table += [f"  {domain:<26} {'yi=0.1000':<32} {'NA':>9} | {verdict}",
                  f"      contrast: {name}", "      note: a note, with a comma | and a bar"]
        lists.setdefault(verdict, []).append(f"{domain}: {name}")
    joined = lambda v: ", ".join(lists.get(v, [])) or "none"       # noqa: E731
    return "\n".join([
        "REPRODUCTION REPORT - X", "", "REPRODUCED VS NOT",
        f"  coded contrasts: {len(rows)} eligible-primary contrast(s) coded in x",
        "  domain | coded effect | recalc twin | verdict", *table, "", "  summary:",
        f"    REPRODUCED (within ~2%, same-scale): {joined('REPRODUCED')}",
        "    reproduced in direction (scale-mismatched coded metric): "
        f"{joined('reproduced in direction')}",
        f"    NOT REPRODUCED {joined('NOT REPRODUCED')}",
        "    NOT COMPARABLE (unsigned coded metric, no sign to compare): "
        f"{joined('NOT COMPARABLE')}",
        f"    NOT CHECKABLE {joined('NOT CHECKABLE')}", "", "=" * 72, ""])


def test_names_with_commas_are_counted_once(rr):
    rows = [
        ("trust", "Trust in Science (21-item composite, 1-5)", "NOT CHECKABLE"),
        ("other", "Intentions (2-factor, Factor 1: handwashing, coughs)", "NOT CHECKABLE"),
        ("other", "Sharing | liking, composite", "NOT CHECKABLE"),
        ("credibility", "Belief, false items", "REPRODUCED"),
        ("credibility", "Belief, true items", "reproduced in direction"),
        ("credibility", "Belief, gap, pooled", "NOT REPRODUCED"),
        ("credibility", "Belief, unsigned", "NOT COMPARABLE"),
    ]
    facts = rr.parse_wrapper(_report(rows))
    assert len(facts["contrasts"]) == len(rows)          # the lists add no extra rows
    rr.classify_wrapper_status(facts)
    assert (facts["n_reproduced"], facts["n_direction"], facts["n_not_reproduced"],
            facts["n_not_comparable"], facts["n_not_checkable"]) == (1, 1, 1, 1, 3)


def test_a_report_without_a_table_counts_nothing(rr):
    facts = rr.parse_wrapper("REPRODUCTION REPORT - X\n\nREPRODUCED VS NOT\n"
                             "  no eligible-primary contrasts coded\n" + "=" * 72)
    assert facts["summary"] == {} and facts["contrasts"] == []
