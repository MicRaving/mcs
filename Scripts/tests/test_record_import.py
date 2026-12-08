"""Import records: every export format, duplicates, and what gets written.

The fixtures in ``fixtures/import/`` are small, made-up exports in the shape of
the programs named in their file names.
"""

from __future__ import annotations

import io
import json
import pathlib
import time

import openpyxl
import pytest

import compile_master
import record_import as RI
import screening_lib as SL
from studio_state import S, configure

FIXTURES = pathlib.Path(__file__).parent / "fixtures" / "import"


def _parse(name, mapping=None):
    return RI.parse((FIXTURES / name).read_bytes(), name, mapping)


# file, format, records, then the fields of the first record
CASES = [
    ("zotero.csv", "csv", 2, {
        "title": "Good news about bad news", "year": "2020", "doi": "10.5334/joc.91",
        "authors": "Basol, Melisa; van der Linden, Sander", "journal": "Journal of Cognition",
        "keywords": "inoculation; games", "id": "AB12CD34"}),
    ("scopus.csv", "csv", 1, {
        "title": "Prebunking at scale", "journal": "Science Advances", "year": "2023",
        "authors": "Roe J.; Doe A.", "keywords": "prebunking; video",
        "id": "2-s2.0-85000000001"}),
    ("semicolon.csv", "csv", 1, {
        "title": "A semicolon table", "abstract": "Text, with commas.", "year": "2019"}),
    ("table.tsv", "tsv", 1, {
        "title": "Tabbed record", "doi": "10.1000/ABC", "journal": "A Journal",
        "keywords": "one; two"}),
    ("wos-tab.txt", "tsv", 1, {
        "title": '"Fake" news and its "cures"', "authors": "Roe, Jane; Doe, Alex",
        "journal": "PLOS ONE", "year": "2022", "id": "WOS:000111",
        "abstract": "We test warnings."}),
    ("wos.txt", "wos", 2, {
        "title": "Accuracy prompts reduce the sharing of false headlines",
        "authors": "Roe, Jane; Doe, Alex", "keywords": "accuracy nudge; social media",
        "abstract": "Prompting accuracy reduced sharing. It did so in two studies.",
        "doi": "10.1038/s41562-021-01100-1", "journal": "Nature Human Behaviour",
        "id": "WOS:000222"}),
    ("endnote.ris", "ris", 2, {
        "title": "Lateral reading in the classroom", "authors": "Roe, Jane; Doe, Alex",
        "year": "2020", "journal": "Teachers College Record",
        "keywords": "media literacy; sourcing", "id": "140000001"}),
    ("mendeley.ris", "ris", 1, {
        "title": "Warning labels on posts", "keywords": "labels; platforms",
        "journal": "Harvard Misinformation Review", "year": "2022"}),
    ("library.bib", "bibtex", 2, {
        "title": "Good News about Bad News: Gamified inoculation",
        "authors": "Basol, Melisa; Roozenbeek, Jon; van der Linden, Sander",
        "journal": "Journal of Cognition", "year": "2020",
        "abstract": "Resistance against 50% of tactics – a game & more.",
        "keywords": "inoculation; games", "id": "basol_good_2020"}),
    ("pubmed.nbib", "medline", 2, {
        "title": "Psychological inoculation against misinformation about vaccines.",
        "abstract": "Inoculation protected attitudes.", "year": "2020",
        "authors": "Roe, Jane; Doe, Alex", "doi": "10.1016/j.vaccine.2019.01.001",
        "journal": "Vaccine", "keywords": "inoculation; Vaccines", "id": "32046019"}),
    ("endnote.xml", "endnote", 1, {
        "title": "Fact-checks and belief", "authors": "Roe, Jane; Doe, Alex",
        "journal": "Political Behavior", "year": "2017", "keywords": "fact-checking; belief",
        "doi": "10.1007/s11109-016-0001-1", "id": "99001"}),
    ("wos-excel.xls", "xls", 1, {
        "title": "An old Excel export", "year": "2016", "journal": "Cognition",
        "id": "WOS:000444"}),
]


@pytest.mark.parametrize("name,fmt,count,first", CASES, ids=[c[0] for c in CASES])
def test_every_format_is_read(name, fmt, count, first):
    if fmt == "xls":
        pytest.importorskip("xlrd")
    out = _parse(name)
    assert (out["format"], len(out["records"])) == (fmt, count)
    got = out["records"][0]
    assert {k: got[k] for k in first} == first


def test_details_of_the_second_records():
    assert _parse("zotero.csv")["records"][1]["authors"] == "Müller, Zoë"
    bib = _parse("library.bib")["records"][1]
    assert bib["title"] == "Rumours in Göttingen" and bib["authors"] == "Müller, Zoé"
    assert (bib["year"], bib["doi"]) == ("2019", "10.1145/3290605.3300000")
    thesis = _parse("endnote.ris")["records"][1]
    assert (thesis["title"], thesis["year"], thesis["doi"]) == (
        "A thesis about debunking", "2018", "10.9999/thesis.7")
    assert _parse("pubmed.nbib")["records"][1]["journal"] == "BMJ"


def test_the_format_is_decided_by_the_content_not_the_name():
    data = (FIXTURES / "endnote.ris").read_bytes()
    assert RI.parse(data, "savedrecs.txt")["format"] == "ris"
    assert RI.parse((FIXTURES / "pubmed.nbib").read_bytes(), "pubmed-set.txt")["format"] == "medline"
    with pytest.raises(RI.ImportError_):
        RI.parse(b"<!DOCTYPE html><html></html>", "export.xls")
    with pytest.raises(RI.ImportError_):
        RI.parse(b"", "empty.csv")


def test_an_excel_table_with_a_title_row_and_a_chosen_mapping():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["My search of 3 May"])
    ws.append(["Title", "Notes", "Year"])
    ws.append(["One", "the abstract lives here", 2020])
    ws.append([None, None, None])
    ws.append(["", "no title", 2021])
    buf = io.BytesIO()
    wb.save(buf)
    auto = RI.parse(buf.getvalue(), "x.xlsx")
    assert auto["format"] == "xlsx" and auto["columns"] == ["Title", "Notes", "Year"]
    assert auto["mapping"]["abstract"] is None and len(auto["records"]) == 1
    assert any("without a title" in w for w in auto["warnings"])
    chosen = RI.parse(buf.getvalue(), "x.xlsx", {"abstract": 1, "year": None})
    assert chosen["records"][0]["abstract"] == "the abstract lives here"
    assert chosen["records"][0]["year"] == ""


def test_duplicates_by_doi_else_title_and_year():
    have = [{"title": "Good News about Bad News", "year": 2020, "doi": "https://doi.org/10.5334/JOC.91"},
            {"title": "No DOI here", "year": "2018", "doi": ""}]
    new = [
        {"title": "renamed", "year": "1999", "doi": "10.5334/joc.91"},      # same DOI
        {"title": "No DOI, here!", "year": "2018", "doi": ""},              # same title + year
        {"title": "No DOI here", "year": "2018", "doi": "10.1000/new"},        # the old one has no DOI
        {"title": "No DOI here", "year": "2019", "doi": ""},                # another year
        {"title": "Good news about bad news", "year": "2020", "doi": "10.1000/other"},  # other DOI
        {"title": "Twice", "year": "2001", "doi": ""},
        {"title": "twice", "year": "2001", "doi": ""},
    ]
    assert RI.mark_duplicates(new, have) == ["project", "project", "project", "", "", "", "file"]


# ---------------------------------------------------------------- writing
def _project(tmp_path, name="proj"):
    root = tmp_path / name
    for folder in ("Papers", "Text", "Extraction", "Codings", "Screening", "temp", "Project"):
        (root / folder).mkdir(parents=True, exist_ok=True)
    return root


def _rows(path):
    wb = openpyxl.load_workbook(path, read_only=True)
    try:
        return {ws.title: [list(r) for r in ws.iter_rows(values_only=True)] for ws in wb.worksheets}
    finally:
        wb.close()


def _book(path, sheets):
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for title, rows in sheets.items():
        ws = wb.create_sheet(title)
        for row in rows:
            ws.append(row)
    wb.save(path)


HEADER = ["an", "title", "abstract", "year", "doi", "C1_verdict", "Effective_Verdict"]


def test_a_compiled_project_appends_to_the_base_and_rebuilds_the_master(tmp_path):
    root = _project(tmp_path)
    base = root / "Project" / "master_base.xlsx"
    _book(base, {"records": [HEADER, ["A1", "Old record", "x", 2001, "", None, "Include"],
                             [None, "Old without id", "", 2002, "", None, None]]})
    (root / "Screening" / "AB.json").write_text(json.dumps(
        {"row-3": {"criteria": {"C1": {"verdict": "No"}}, "saved_at": "2026-01-01"}}),
        encoding="utf-8")
    compile_master.compile_master(str(root))
    before = base.read_bytes()

    records = _parse("endnote.ris")["records"]
    out = RI.append_records(str(root), records, "endnote.ris")
    assert out["kind"] == "base" and out["added"] == 2
    archived = root / out["archive"]
    assert (archived / "master_base.xlsx").read_bytes() == before
    assert (archived / "master_dataset.xlsx").is_file()

    master = _rows(root / "master_dataset.xlsx")["records"]
    head = master[0]
    by_title = {r[1]: dict(zip(head, r)) for r in master[1:]}
    # the old rows and the positional decision of row 3 are where they were
    assert [r[1] for r in master[1:3]] == ["Old record", "Old without id"]
    assert by_title["Old without id"]["C1_verdict"] == "No"
    new = by_title["Lateral reading in the classroom"]
    assert new["an"] == "140000001" and new["year"] == 2020
    assert new["Effective_Verdict"] == "Unscreened" and new["C1_verdict"] is None
    assert new["Imported_From"].startswith("endnote.ris (")
    assert new["keywords"] == "media literacy; sourcing"
    assert (root / "Project" / "master_records.csv.gz").is_file()


def test_a_taken_or_missing_id_gets_its_own(tmp_path):
    root = _project(tmp_path)
    _book(root / "Project" / "master_base.xlsx",
          {"records": [HEADER, ["140000001", "Another paper", "", 1990, "", None, None]]})
    out = RI.append_records(str(root), _parse("endnote.ris")["records"], "endnote.ris")
    assert len(set(out["ids"])) == 2 and "140000001" not in out["ids"]
    assert all(i.startswith("imp-") for i in out["ids"])


def test_an_older_workbook_project_keeps_its_other_sheets(tmp_path):
    root = _project(tmp_path)
    master = root / "master_dataset.xlsx"
    _book(master, {"notes": [["keep me"]],
                   "records": [["Title", "Abstract"], ["Old", "x"]]})
    out = RI.append_records(str(root), _parse("mendeley.ris")["records"], "mendeley.ris")
    assert out["kind"] == "master" and not (root / "Project" / "master_base.xlsx").exists()
    sheets = _rows(master)
    assert sheets["notes"] == [["keep me"]]
    assert [r[0] for r in sheets["records"]] == ["Title", "Old", "Warning labels on posts"]
    assert (root / out["archive"] / "master_dataset.xlsx").is_file()


def test_text_from_a_download_never_becomes_a_formula(tmp_path):
    root = _project(tmp_path)
    RI.append_records(str(root), [RI._record(title='=HYPERLINK("http://x")', abstract="a\x07b")],
                      "x.csv", ["C1"])
    wb = openpyxl.load_workbook(root / "Project" / "master_base.xlsx")
    cell = wb["records"]["B2"]
    assert cell.data_type == "s" and cell.value.strip() == '=HYPERLINK("http://x")'
    assert wb["records"]["C2"].value == "ab"


def test_a_blinded_copy_is_not_written(tmp_path):
    root = _project(tmp_path)
    (root / "Project" / "master_records.csv.gz").write_bytes(b"")
    with pytest.raises(RI.ImportError_):
        RI.append_records(str(root), [RI._record(title="x")], "x.csv")


# ---------------------------------------------------------------- the routes
@pytest.fixture
def app_client(tmp_path):
    root = _project(tmp_path, "fresh")
    previous = S.ROOT
    configure(str(root))
    try:
        from app import app as flask_app

        yield flask_app.test_client(), root
    finally:
        configure(previous)


def _upload(client, name):
    return client.post("/api/records/preview", content_type="multipart/form-data",
                       data={"file": (io.BytesIO((FIXTURES / name).read_bytes()), name)})


def _import(client, token, **extra):
    resp = client.post("/api/records/import", json={"token": token, **extra})
    if resp.status_code == 200:
        for _ in range(200):
            status = client.get("/api/records/import/status").get_json()
            if not status["running"]:
                return resp, status
            time.sleep(0.05)
    return resp, None


def test_preview_then_import_into_a_new_project(app_client):
    client, root = app_client
    data = _upload(client, "zotero.csv").get_json()
    assert data["ok"] and data["total"] == 2 and data["target"] == "new"
    assert data["mapping"]["title"] == 4 and data["columns"][4] == "Title"
    assert not (root / "Project" / "master_base.xlsx").exists()          # a preview writes nothing

    _resp, status = _import(client, data["token"])
    assert status["ok"] and status["added"] == 2, status
    meta = client.get("/api/screening/meta?coder=UXR2").get_json()
    assert meta["available"] and meta["total"] == 2
    uid = client.get("/api/screening/list?coder=UXR2").get_json()["rows"][0]["i"]
    record = client.get(f"/api/screening/abstract/{uid}").get_json()["record"]
    assert record["abstract"].startswith("A game") and record["source"] == "Journal of Cognition"

    # a decision on an imported record survives the next import
    criteria = {c["label"]: {"verdict": "Yes"} for c in meta["criteria"]}
    saved = client.post("/api/screening/decision",
                        json={"coder": "UXR2", "id": uid, "criteria": criteria})
    assert saved.status_code == 200, saved.get_json()
    again = _upload(client, "library.bib").get_json()                    # one of two is known
    assert again["duplicates"] == {"project": 1, "file": 0} and again["target"] == "base"
    _resp, status = _import(client, again["token"])
    assert (status["added"], status["skipped"]) == (1, 1)
    assert client.get("/api/screening/meta?coder=UXR2").get_json()["total"] == 3
    assert client.get(f"/api/screening/abstract/{uid}?coder=UXR2").get_json()["human"]

    same = _upload(client, "zotero.csv").get_json()
    resp, _status = _import(client, same["token"])
    assert resp.status_code == 400                                       # nothing new
    _resp, status = _import(client, same["token"], duplicates="keep")
    assert status["added"] == 2
    assert client.get("/api/screening/meta").get_json()["total"] == 5


def test_a_bad_token_or_file_is_refused(app_client):
    client, _root = app_client
    assert client.post("/api/records/preview", json={"token": "../../x"}).status_code == 400
    resp = client.post("/api/records/preview", content_type="multipart/form-data",
                       data={"file": (io.BytesIO(b"<html></html>"), "a.html")})
    assert resp.status_code == 400 and "not a record list" in resp.get_json()["error"]
