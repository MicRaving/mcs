"""The screening metadata a new coding is pre-filled with belongs to that study."""

import json
import os
import sys

import openpyxl

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "coding_web"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import routes_core  # noqa: E402


def _workbook(path):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["an", "title", "abstract", "authors", "year", "doi", "PDF_Filename"])
    ws.append(["1", "超越自利选择：社会规范.", "", "任梦梦", 2026, "10.1/other", "proxy_1.pdf"])
    ws.append(["2", "Sourcing in history", "", "Reisman, Abby", 2012, "", "Reisman (2012).pdf"])
    ws.append(["3", "Coded study", "", "Roe, Jane", 2020, "10.1/coded", "proxy_3.pdf"])
    wb.save(path)


def test_uncoded_study_is_matched_by_pdf_name_only(tmp_path):
    source = tmp_path / "master_dataset.xlsx"
    _workbook(source)
    extraction = tmp_path / "Extraction"
    extraction.mkdir()
    (extraction / "Roe (2020).json").write_text(
        json.dumps([{"DOI": "10.1/coded", "Title": "Coded study"}]), encoding="utf-8")
    table = routes_core._read_study_meta(
        str(source), ["Reisman (2012)", "Nobody (2023)", "Roe (2020)"], str(extraction))
    assert table["Reisman (2012)"]["title"] == "Sourcing in history"
    assert table["Roe (2020)"]["authors"] == "Roe, Jane"
    # no PDF name, no DOI, no title: never "the first record with an empty title"
    assert "Nobody (2023)" not in table
