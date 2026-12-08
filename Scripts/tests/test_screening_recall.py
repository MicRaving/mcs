"""The screening recall check on a small synthetic screening."""
import csv
import gzip
import json
import os
import sys

import numpy as np
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "Scripts"))
import screening_recall_audit as A  # noqa: E402

TOPIC = "misinformation inoculation experiment participants control"
OTHER = "enzyme kinetics catalyst synthesis polymer"


def decision(verdict, failed=()):
    crit = {c: {"verdict": "No" if c in failed else "Yes"} for c in ("C1", "C2", "C3", "C4")}
    return {"decision": verdict, "criteria": crit}


def make(root):
    os.makedirs(root / "Project")
    os.makedirs(root / "Screening")
    rows, og = [], {}

    def add(uid, text, d, title=None):
        rows.append({"an": uid, "title": title or f"A study of record number {uid} {text[:20]}",
                     "abstract": text, "authors": "A", "year": "2020", "doi": "", "source": "x"})
        og[uid] = d

    for i in range(40):
        add(f"in{i}", f"{TOPIC} trial {i}", decision("Include"))
    for i in range(300):
        add(f"ex{i}", f"{OTHER} batch {i}", decision("Exclude", ("C1", "C2")))
    for i in range(8):
        add(f"near{i}", f"{TOPIC} survey {i}", decision("Exclude", ("C2",)))
    add("blank", f"{TOPIC} undecided", decision(""))
    add("copy", f"{TOPIC} trial 0", decision("Exclude", ("C2",)), title="A study of record number in0 " + TOPIC[:20])
    add("twice", f"{OTHER} batch 0", decision("Exclude", ("C1",)), title="A study of record number ex0 " + OTHER[:20])
    with gzip.open(root / "Project" / "master_records.csv.gz", "wt", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    (root / "Screening" / "OG.json").write_text(json.dumps(og), encoding="utf-8")
    (root / "Screening" / "MF.json").write_text(json.dumps({"ex5": decision("Exclude", ("C1",))}),
                                                encoding="utf-8")


@pytest.fixture(scope="module")
def project(tmp_path_factory):
    root = tmp_path_factory.mktemp("screening")
    make(root)
    return root


def read(path):
    with open(path, encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def build(project, out, **kw):
    options = dict(screener="OG", seed=1, top=10, sample=30)
    options.update(kw)
    return A.build(str(project), str(out), **options)


def test_the_list_hides_rank_score_and_stratum(project, tmp_path):
    model = build(project, tmp_path)
    listed = read(tmp_path / A.CHECK)
    assert list(listed[0]) == A.CHECK_COLS
    assert len(listed) == 40 and all(r["human_verdict"] == "" for r in listed)
    ids = {r["record_id"] for r in listed}
    # a copy of an included study, a repeated record and a person's decision are not listed
    assert not ids & {"copy", "ex5", "blank"}
    assert not {"ex0", "twice"} <= ids
    assert model["records"]["include_or_unsure"] == 41          # the blank entry passed
    key = {r["record_id"]: r for r in read(tmp_path / A.KEY)}
    assert {f"near{i}" for i in range(8)} <= {i for i, r in key.items() if r["stratum"] == "top"}
    assert [model["strata"][n]["sampled"] for n in ("high", "middle", "low")] == [3, 6, 21]
    assert model["cross_validation"]["auc"] > 0.9
    assert model["versions"]["numpy"] and model["seed"] == 1


def test_the_same_seed_gives_the_same_list(project, tmp_path):
    build(project, tmp_path / "a")
    build(project, tmp_path / "b")
    build(project, tmp_path / "c", seed=2)
    assert (tmp_path / "a" / A.CHECK).read_bytes() == (tmp_path / "b" / A.CHECK).read_bytes()
    assert (tmp_path / "a" / A.CHECK).read_bytes() != (tmp_path / "c" / A.CHECK).read_bytes()


def test_one_criterion_exclusions_can_be_listed_in_full(project, tmp_path):
    model = build(project, tmp_path, top=2, also=("C2",))
    assert model["strata"]["only_C2"] == {"size": 6, "sampled": 6}


def test_clopper_pearson_upper_bound():
    assert A.upper_bound(0, 300) == pytest.approx(1 - 0.05 ** (1 / 300), rel=1e-6)
    assert A.upper_bound(3, 100) == pytest.approx(0.0757, abs=1e-3)
    assert A.upper_bound(5, 5) == 1.0


def fill(out, say):
    key = {r["record_id"]: r["stratum"] for r in read(out / A.KEY)}
    rows = read(out / A.CHECK)
    for r in rows:
        r["human_verdict"] = say(r["record_id"], key[r["record_id"]])
    with open(out / A.CHECK, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=A.CHECK_COLS)
        w.writeheader()
        w.writerows(rows)


def test_the_estimate_adds_the_top_list_and_bounds_the_sample(project, tmp_path):
    model = build(project, tmp_path)
    fill(tmp_path, lambda uid, stratum: "Include" if uid.startswith("near") else "exclude")
    result = A.evaluate(str(tmp_path))
    assert result["strata"]["top"]["misses"] == 8
    assert result["strata"]["top"]["upper_95"] == pytest.approx(0.8)      # all of it was checked
    total = result["all_exclusions"]
    size = sum(s["size"] for s in model["strata"].values())
    assert total["size"] == size
    assert total["miss_rate"] == pytest.approx(8 / size)
    assert total["missed_records_upper_95"] == pytest.approx(8 + (size - 10) * A.upper_bound(0, 30))
    assert total["recall"] == pytest.approx(model["screened_in"] / (model["screened_in"] + 8))
    assert result["misses_by_screener_reason"]["C2"] == {"misses": 8, "checked": 8}
    assert np.isfinite(total["recall_lower_95"])


def test_a_filled_list_is_never_overwritten(project, tmp_path):
    build(project, tmp_path)
    fill(tmp_path, lambda uid, stratum: "exclude")
    before = (tmp_path / A.CHECK).read_bytes()
    assert A.main(["--root", str(project), "--out", str(tmp_path), "--top", "5"]) == 0
    assert (tmp_path / A.CHECK).read_bytes() == before


def test_an_unreadable_verdict_stops_the_estimate(project, tmp_path):
    build(project, tmp_path)
    fill(tmp_path, lambda uid, stratum: "perhaps")
    with pytest.raises(SystemExit):
        A.evaluate(str(tmp_path))
