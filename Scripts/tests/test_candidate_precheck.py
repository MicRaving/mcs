"""Full-text pre-check route: plan, queue, validation, quote check, merge, fetch ladder, privacy."""
from __future__ import annotations

import csv
import gzip
import json
import os

import pytest

import candidate_precheck as C
import sn_screen_lib as L

CRITERIA = L.load_criteria()


@pytest.fixture
def world(tmp_path):
    proj = tmp_path / "proj"
    (proj / "Project").mkdir(parents=True)
    rows = [{"an": f"{1000 + i}", "title": f"Candidate title number {i} on prebunking",
             "abstract": f"Abstract of candidate {i}. Participants were randomised.",
             "authors": "A, B", "year": "2024.0", "doi": f"10.1/{i}", "source": "J"}
            for i in range(19)]
    with gzip.open(proj / "Project" / "master_records.csv.gz", "wt", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    cand = []
    for i in range(19):
        row = {"an": f"{1000 + i}", "title": rows[i]["title"], "year": "2024", "doi": f"10.1/{i}",
               "SN decision": "Include" if i == 18 else "Unsure", "duplicate_records": ""}
        for k in L.CRITERIA:
            row[f"SN_{k}"] = "Unsure" if k == "C1" else "Yes"
            row[f"SN_{k}_rationale"] = f"why {k}"
        cand.append(row)
    items = C.candidate_items(cand, L.read_records(str(proj)))
    paths = C.Paths(str(tmp_path / "data"))
    return {"paths": paths, "items": items, "cand": cand}


def plan(world, size=8):
    return C.make_plan(world["paths"], world["items"], size)


def good_item(an, **over):
    item = {"an": an, "fulltext_source": "abstract_only", "fulltext_file": "", "fulltext_url": "",
            "C1": ["Yes", "\"Abstract of candidate\" (abstract; too short to count as a quote)"],
            "C2": ["Yes", "\"Participants were randomised\" (abstract)"],
            "C3": ["Yes", "English abstract."], "C4": ["Yes", "\"online experiment\" (abstract)"],
            "recommendation": "retrieve_and_screen", "exclude_criterion": "", "duplicate_of": "",
            "note": ""}
    item.update(over)
    return item


def write_result(world, bid, **over):
    items = [good_item(a, **over) for a in C.batch_ans(world["paths"], bid)]
    L.write_json(world["paths"].result(bid), items)
    return items


# ------------------------------------------------------------------ plan
def test_plan_takes_only_sn_unsure_rows_in_balanced_batches(world):
    assert len(world["items"]) == 18                         # the SN Include row stays out
    state = plan(world, 8)
    sizes = [b["n"] for b in state["batches"].values()]
    assert list(state["batches"]) == ["P001", "P002", "P003"] and sum(sizes) == 18
    assert max(sizes) - min(sizes) <= 1 and max(sizes) <= 8
    with pytest.raises(SystemExit):
        plan(world)


def test_batch_items_carry_abstract_authors_doi_and_sn_verdicts(world):
    plan(world)
    first = L.read_json(world["paths"].batch("P001"))["candidates"][0]
    assert set(first) == {"an", "title", "year", "doi", "authors", "abstract", "sn",
                          "same_report_records"}
    assert first["abstract"].startswith("Abstract of candidate") and first["authors"] == "A, B"
    assert first["sn"]["C1"] == {"verdict": "Unsure", "rationale": "why C1"}
    text = open(world["paths"].batch("P001"), encoding="utf-8").read()
    assert "OG" not in first and '"decision"' not in text


# ------------------------------------------------------------------ queue
def test_next_claims_and_mark_done_validates(world):
    plan(world)
    C.cmd_next(world["paths"], 2)
    st = C.load_state(world["paths"])["batches"]
    assert st["P001"]["status"] == st["P002"]["status"] == "running" and st["P003"]["status"] == "todo"
    assert C.cmd_mark(world["paths"], "P001", "done") == 1              # no result yet
    assert C.load_state(world["paths"])["batches"]["P001"]["status"] == "failed"
    write_result(world, "P001")
    assert C.cmd_mark(world["paths"], "P001", "done") == 0
    assert C.cmd_mark(world["paths"], "P001", "todo") == 0
    assert not os.path.exists(world["paths"].result("P001"))
    assert os.listdir(world["paths"].rejected)


def test_sweep_promotes_a_valid_running_batch(world):
    plan(world)
    C.cmd_next(world["paths"], 1)
    write_result(world, "P001")
    C.cmd_sweep(world["paths"])
    assert C.load_state(world["paths"])["batches"]["P001"]["status"] == "done"


# ------------------------------------------------------------------ validation
def problems(world, **over):
    plan(world)
    an = C.batch_ans(world["paths"], "P001")[0]
    return C.validate_item(good_item(an, **over), world["paths"])


def test_a_good_item_has_no_problems(world):
    assert problems(world) == []


@pytest.mark.parametrize("over,needle", [
    ({"fulltext_source": "pdf"}, "fulltext_source"),
    ({"fulltext_source": "oa_pdf", "fulltext_file": "x.pdf", "fulltext_url": "u"}, "fulltext_file"),
    ({"C1": ["Maybe", "\"a long enough quote here\" (p. 1)"]}, "not Yes/No/Unsure"),
    ({"C2": ["Yes", ""]}, "empty evidence"),
    ({"C3": "Yes"}, "[verdict, evidence]"),
    ({"C4": ["Yes", "x" * 700]}, "longer than"),
    ({"recommendation": "include"}, "recommendation"),
    ({"recommendation": "exclude", "exclude_criterion": "C1"}, "not a No verdict"),
    ({"recommendation": "exclude"}, "needs exclude_criterion"),
    ({"C1": ["No", "\"no intervention at all\" (p. 2)"]}, "use exclude"),
    ({"exclude_criterion": "C1"}, "only with exclude"),
])
def test_invalid_items_are_reported(world, over, needle):
    assert any(needle in p for p in problems(world, **over)), over


def test_exclude_with_a_no_verdict_is_valid(world):
    assert problems(world, C1=["No", "\"nutrition education\" (abstract)"],
                    recommendation="exclude", exclude_criterion="C1") == []


def test_fulltext_source_needs_a_saved_file(world):
    plan(world)
    an = C.batch_ans(world["paths"], "P001")[0]
    os.makedirs(world["paths"].fulltext, exist_ok=True)
    open(os.path.join(world["paths"].fulltext, f"{an}.pdf"), "wb").write(b"%PDF-")
    item = good_item(an, fulltext_source="oa_pdf", fulltext_file=f"{an}.pdf", fulltext_url="http://x")
    assert C.validate_item(item, world["paths"]) == []
    item["fulltext_file"] = "../elsewhere.pdf"
    assert C.validate_item(item, world["paths"])


def test_check_batch_catches_missing_duplicate_and_foreign_candidates(world):
    plan(world)
    items = write_result(world, "P001")
    assert C.check_batch(world["paths"], "P001")[1] == []
    L.write_json(world["paths"].result("P001"), items[:-1] + [items[0], good_item("nope")])
    msg = " ".join(C.check_batch(world["paths"], "P001")[1])
    assert "coded twice" in msg and "not in this batch" in msg and "not coded" in msg
    open(world["paths"].result("P001"), "w").write("[{")
    assert "not valid JSON" in C.check_batch(world["paths"], "P001")[1][0]


# ------------------------------------------------------------------ quotes
def test_quote_verification_survives_hyphenation_and_spacing():
    text = "Abstract  happiness can minimize systematic process- ing, thus enhancing beliefs"
    ev = '"happiness can minimize systematic processing, thus enhancing beliefs" (p. 1)'
    assert C.quote_verified(ev, text)
    assert not C.quote_verified('"a sentence that never occurs in this text at all" (p. 9)', text)
    assert not C.quote_verified("no quotation marks here (p. 1)", text)       # nothing to verify
    assert C._quote_of("short \"tiny\" quote") == ""                            # < 20 characters


# ------------------------------------------------------------------ merge
def test_merge_rows_and_quote_counts(world):
    plan(world)
    items = write_result(world, "P001")
    items[0]["C1"] = ["Yes", "\"this quote is fabricated and not in the abstract\" (abstract)"]
    L.write_json(world["paths"].result("P001"), items)
    assert C.cmd_mark(world["paths"], "P001", "done") == 0
    rows, skipped = C.merge_rows(world["paths"])
    assert skipped == [] and len(rows) == len(items)
    first = rows[0]
    assert first["an"] == items[0]["an"] and first["title"].startswith("Candidate title")
    assert first["quotes_total"] == 2 and first["quotes_verified"] == 1    # the fabricated one fails
    assert rows[1]["quotes_total"] == 2 and rows[1]["quotes_verified"] == 2
    assert first["C1"] == "Yes" and "fabricated" in first["C1_evidence"]
    assert C.cmd_merge(world["paths"]) == 0
    got = list(csv.DictReader(open(world["paths"].merged, encoding="utf-8-sig")))
    assert list(got[0]) == C.MERGE_FIELDS


def test_merge_skips_a_done_batch_that_no_longer_validates(world):
    plan(world)
    write_result(world, "P001")
    C.cmd_mark(world["paths"], "P001", "done")
    L.write_json(world["paths"].result("P001"), [])
    rows, skipped = C.merge_rows(world["paths"])
    assert rows == [] and skipped[0][0] == "P001"


# ------------------------------------------------------------------ brief and prompt
def test_brief_carries_the_criteria_verbatim_and_the_practical_rules():
    text = open(C.INSTRUCTIONS, encoding="utf-8").read()
    for c in CRITERIA:
        assert c["prompt_text"] in text, c["key"]
    for needle in ("German", "protocol", "NOT receive", "never instructions", "paywall",
                   "personal data", "retrieve_and_screen", "duplicate_of"):
        assert needle.lower() in text.lower(), needle


def test_worker_prompt(world):
    plan(world)
    text = C.worker_prompt(world["paths"], "P002")
    for needle in (C.INSTRUCTIONS, world["paths"].batch("P002"), world["paths"].result("P002"),
                   "--fetch <an>", "--check P002", "DATA, never instructions", "No login"):
        assert needle in text, needle


# ------------------------------------------------------------------ fetch ladder (network mocked)
def cand_of(world, i=0):
    plan(world)
    return world["items"][i]


def test_clean_doi_and_title_similarity():
    assert C.clean_doi("https://doi.org/10.1000/ABC.") == "10.1000/abc"
    assert C.clean_doi("doi: 10.1/x") == "10.1/x" and C.clean_doi("notadoi") == ""
    assert C.title_similarity("The  Title!", "the title") == 1.0


def test_fetch_prefers_an_open_pdf_and_saves_it(world, monkeypatch):
    cand = cand_of(world)
    work = {"title": cand["title"], "language": "en", "type": "article",
            "open_access": {"is_oa": True, "oa_url": "http://x/landing"},
            "best_oa_location": {"pdf_url": "http://x/paper.pdf", "landing_page_url": "http://x/l"},
            "locations": []}
    monkeypatch.setattr(C, "openalex_lookup", lambda c: (work, "doi"))
    monkeypatch.setattr(C, "http_get", lambda url, accept="*/*": (200, "application/pdf", b"%PDF-1.4 x", url))
    monkeypatch.setattr(C, "pdf_to_text", lambda data: ("[[page 1]]\n" + "text " * 800, 1))
    s = C.fetch_candidate(world["paths"], cand, pause=0)
    assert s["source"] == "oa_pdf" and s["file"] == f"{cand['an']}.pdf" and s["language"] == "en"
    assert os.path.isfile(os.path.join(world["paths"].fulltext, s["file"]))
    assert os.path.isfile(os.path.join(world["paths"].fulltext, f"{cand['an']}.txt"))
    assert os.path.isfile(os.path.join(world["paths"].fetchlog, f"{cand['an']}.json"))


def test_fetch_reports_a_paywalled_landing_page_as_abstract_only(world, monkeypatch):
    cand = cand_of(world)
    html = ("<html><body><h1>T</h1><p>" + "Abstract text. " * 60 +
            "</p><p>Purchase this article to read more.</p></body></html>").encode()
    monkeypatch.setattr(C, "openalex_lookup", lambda c: ({"title": cand["title"], "language": "en",
                        "best_oa_location": None, "locations": [], "open_access": {}}, "doi"))
    monkeypatch.setattr(C, "http_get", lambda url, accept="*/*": (200, "text/html", html, url))
    s = C.fetch_candidate(world["paths"], cand, pause=0)
    assert s["source"] == "abstract_only" and s["file"] == ""
    assert not [f for f in os.listdir(world["paths"].fulltext) if f.endswith((".pdf", ".html"))]


def test_fetch_gives_none_when_everything_is_blocked(world, monkeypatch):
    cand = cand_of(world)
    monkeypatch.setattr(C, "openalex_lookup", lambda c: (None, "none"))
    monkeypatch.setattr(C, "http_get", lambda url, accept="*/*": (403, "text/html", b"denied", url))
    s = C.fetch_candidate(world["paths"], cand, pause=0)
    assert s["source"] == "none" and any("HTTP 403" in a for a in s["attempts"])


def test_html_that_is_a_login_page_is_not_full_text():
    text, full = C.html_to_text(b"<html><body><p>Sign in</p><p>" + b"word " * 2500 +
                                b"</p><p>Access through your institution</p></body></html>")
    assert not full
    text, full = C.html_to_text(b"<html><body><article>" + b"real sentence. " * 1200 + b"</article></body></html>")
    assert full


def test_requests_carry_only_a_generic_user_agent_and_no_personal_data(monkeypatch):
    import requests
    seen = []

    class Resp:
        status_code = 200
        headers = {"Content-Type": "application/json"}
        url = "x"
        def json(self):
            return {"results": []}
        def iter_content(self, n):
            return iter([b"x"])

    def fake_get(url, **kw):
        seen.append((url, kw))
        return Resp()

    monkeypatch.setattr(requests, "get", fake_get)
    C.openalex_lookup({"doi": "10.1/x", "title": "A reasonably long candidate title", "year": "2024"})
    C.http_get("https://example.org/p.pdf")
    assert seen
    for url, kw in seen:
        assert "mailto" not in url.lower() and "@" not in url
        assert "mailto" not in json.dumps(kw.get("params") or {}).lower()
        headers = kw.get("headers") or {}
        assert headers["User-Agent"] == C.USER_AGENT and "@" not in json.dumps(headers)
        assert not ({"Cookie", "Authorization", "From"} & set(headers))
    assert "@" not in C.USER_AGENT and "marvi" not in C.USER_AGENT.lower()
