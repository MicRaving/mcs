"""The screening metadata a new coding is pre-filled with belongs to that study."""

import csv
import gzip
import json
import os
import sys
import zipfile

import openpyxl
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "coding_web"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import routes_core  # noqa: E402


HEAD = ["an", "title", "abstract", "authors", "year", "doi", "PDF_Filename"]
ROWS = [
    ["1", "超越自利选择：社会规范.", "", "任梦梦", 2026, "10.1/other", "proxy_1.pdf"],
    ["2", "Sourcing in <history> & more", "", "Reisman, Abby", 2012, "", "Reisman (2012).pdf"],
    ["3", "Coded study", "", "Roe, Jane", 2020, "https://doi.org/10.1/coded", None],
]
KEYS = ["Reisman (2012)", "Nobody (2023)", "Roe (2020)"]


def _workbook(path):
    wb = openpyxl.Workbook(write_only=True)      # as compile_master writes it
    ws = wb.create_sheet()
    for row in [HEAD] + ROWS:
        ws.append(row)
    wb.save(path)


def _records(path):
    with gzip.open(path, "wt", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(HEAD[:-1])
        writer.writerows([row[:-1] for row in ROWS])


def _extraction(tmp_path):
    folder = tmp_path / "Extraction"
    folder.mkdir()
    (folder / "Roe (2020).json").write_text(
        json.dumps([{"DOI": "10.1/coded", "Title": "Coded study"}]), encoding="utf-8")
    return str(folder)


def _check(table):
    assert table["Reisman (2012)"]["title"] == "Sourcing in <history> & more"
    assert table["Reisman (2012)"]["year"] == 2012
    assert table["Roe (2020)"]["authors"] == "Roe, Jane"
    assert table["Roe (2020)"]["doi"] == "10.1/coded"
    # no PDF name, no DOI, no title: never "the first record with an empty title"
    assert "Nobody (2023)" not in table


@pytest.mark.parametrize("direct", [True, False])
def test_uncoded_study_is_matched_by_pdf_name_only(tmp_path, monkeypatch, direct):
    workbook, records = tmp_path / "master_dataset.xlsx", tmp_path / "records.csv.gz"
    _workbook(workbook)
    _records(records)
    if direct:
        # the compiled layout is read straight from the sheet
        assert set(routes_core._workbook_pdf_rows(str(workbook))) == {"proxy_1", "Reisman (2012)"}
    else:
        # any other layout is read in full, with the same answer
        monkeypatch.setattr(routes_core, "_workbook_pdf_rows", lambda path: None)
    _check(routes_core._read_study_meta(str(workbook), str(records), KEYS, _extraction(tmp_path)))


def test_a_workbook_with_shared_strings_is_left_to_the_full_reader(tmp_path):
    path = tmp_path / "master_dataset.xlsx"
    with zipfile.ZipFile(path, "w") as book:
        book.writestr("xl/worksheets/sheet1.xml",
                      '<worksheet><sheetData><row r="1"><c r="A1" t="s"><v>0</v></c></row>'
                      '</sheetData></worksheet>')
    assert routes_core._workbook_pdf_rows(str(path)) is None


def test_without_the_workbook_only_coded_studies_are_matched(tmp_path):
    records = tmp_path / "records.csv.gz"
    _records(records)
    table = routes_core._read_study_meta(None, str(records), KEYS, _extraction(tmp_path))
    assert list(table) == ["Roe (2020)"]
