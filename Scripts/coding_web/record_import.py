"""Import an abstract list: read the export of a database or reference manager.

Formats: CSV / TSV (Scopus, Web of Science tab-delimited, Zotero, any table),
Excel (.xlsx and the old .xls), RIS (EndNote, Zotero, Mendeley, ...), BibTeX,
PubMed / MEDLINE (.nbib), Web of Science plain text and EndNote XML.  The
format is decided by the **content**; the file name only breaks ties.

Every record comes out as the same dict (:data:`FIELDS` plus ``id``, the
source's own accession number, "" when it has none).  Tables need a column
mapping, which :func:`auto_mapping` proposes and the user may change.

:func:`append_records` writes the records into the project's record list the
supported way (see :func:`target`) after archiving the file it replaces.  Rows
are only ever **appended**, so the row-numbered ids of the existing records, and
with them every saved screening decision, stay valid.
"""

from __future__ import annotations

import csv
import hashlib
import html
import io
import os
import re
import shutil
import unicodedata
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime

import screening_lib as SL
from studio_lib import atomic_replace

FIELDS = ("title", "abstract", "authors", "year", "doi", "journal", "keywords")

FORMAT_LABELS = {
    "csv": "CSV table", "tsv": "Tab-separated table", "xlsx": "Excel workbook",
    "xls": "Excel 97-2003 workbook", "ris": "RIS", "bibtex": "BibTeX",
    "medline": "PubMed / MEDLINE", "wos": "Web of Science plain text",
    "endnote": "EndNote XML",
}
TABULAR = ("csv", "tsv", "xlsx", "xls")
ACCEPT = ".csv,.tsv,.txt,.xlsx,.xlsm,.xls,.ris,.bib,.nbib,.xml,.ciw"
EXCEL_CELL_MAX = 32767


class ImportError_(ValueError):
    """The file cannot be read as a record list; the message is for the user."""


# ------------------------------------------------------------------ reading
def decode(data: bytes) -> str:
    """Text of an export: UTF-8 (with or without BOM), UTF-16, else Windows-1252."""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def detect_format(data: bytes, filename: str = "") -> str:
    ext = os.path.splitext(filename or "")[1].lower()
    if data[:4] == b"PK\x03\x04":
        return "xlsx"
    if data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        return "xls"
    head = decode(data[:65536]).lstrip("\ufeff \t\r\n")
    if head.startswith("<"):
        if "<records" in head or "<record>" in head or head.startswith("<?xml"):
            return "endnote"
        raise ImportError_("This is a web page or an unknown XML file, not a record list. "
                           "Export the records again as RIS, CSV or Excel.")
    if re.match(r"FN .+\r?\nVR ", head) or re.match(r"PT [A-Z]\r?\n[A-Z][A-Z0-9] ", head):
        return "wos"
    if re.search(r"(?m)^PMID- ?\d", head):
        return "medline"
    if re.search(r"(?m)^TY {1,2}-", head):
        return "ris"
    if re.search(r"(?m)^\s*@[A-Za-z]+\s*[{(]", head) and ext not in (".csv", ".tsv"):
        return "bibtex"
    first = head.split("\n", 1)[0]
    if ext == ".tsv" or first.count("\t") > max(first.count(","), first.count(";")):
        return "tsv"
    if ext in (".ris", ".bib", ".nbib", ".xml", ".ciw"):
        raise ImportError_(f"The file is named {ext} but holds no records in that format.")
    return "csv"


def _text_table(data: bytes, fmt: str):
    text = decode(data).replace("\x00", "")
    first = text.split("\n", 1)[0]
    csv.field_size_limit(16 * 1024 * 1024)
    if fmt == "tsv":
        # Web of Science does not quote: a title that starts with " is a title
        quoting = csv.QUOTE_NONE if not first.startswith('"') else csv.QUOTE_MINIMAL
        reader = csv.reader(io.StringIO(text, newline=""), delimiter="\t", quoting=quoting)
    else:
        delimiter = max((",", ";"), key=first.count)
        reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    try:
        return [row for row in reader]
    except csv.Error as exc:
        raise ImportError_(f"The table cannot be read: {exc}") from exc


def _xlsx_table(data: bytes):
    import openpyxl

    try:
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except (zipfile.BadZipFile, KeyError, ValueError, OSError) as exc:
        raise ImportError_(f"The Excel file cannot be read: {exc}") from exc
    try:
        best = None
        for ws in wb.worksheets:
            rows = [list(r) for r in ws.iter_rows(values_only=True)]
            if best is None:
                best = rows
            if _header_index(rows) is not None:
                return rows
        return best or []
    finally:
        wb.close()


def _xls_table(data: bytes):
    try:
        import xlrd
    except ImportError as exc:
        raise ImportError_("This version cannot read old .xls files: save it as .xlsx "
                           "or .csv and import that.") from exc
    try:
        book = xlrd.open_workbook(file_contents=data)
    except Exception as exc:  # noqa: BLE001 - xlrd raises several types
        raise ImportError_(f"The Excel file cannot be read: {exc}") from exc
    sheets = [[book.sheet_by_index(i).row_values(r)
               for r in range(book.sheet_by_index(i).nrows)] for i in range(book.nsheets)]
    return next((rows for rows in sheets if _header_index(rows) is not None),
                sheets[0] if sheets else [])


# ------------------------------------------------------------------ mapping
#: Header names per field, best first.  Two-letter names are the tags of the
#: Web of Science tab-delimited export.
_ALIASES = {
    "title": ["title", "article title", "primary title", "document title",
              "ti", "t1", "name"],
    "abstract": ["abstract", "abstract note", "abstract text", "ab", "n2", "summary"],
    "authors": ["authors", "author full names", "author", "author names", "af", "au",
                "contributors", "creators"],
    "year": ["year", "publication year", "pub year", "py", "publicationdate",
             "publication date", "cover date", "date"],
    "doi": ["doi", "di", "article doi", "digital object identifier"],
    "journal": ["journal", "source title", "journal title", "publication title",
                "journal book", "secondary title", "publication name", "so", "t2",
                "source"],
    "keywords": ["keywords", "author keywords", "manual tags", "de", "kw", "subjects",
                 "keyword", "index keywords", "mesh terms", "tags", "id keywords"],
}
#: columns that carry the source's own record number
_ID_ALIASES = ["an", "accession number", "accession no", "pmid", "ut",
               "ut unique wos id", "eid", "record id", "covidence", "key"]


def _header_index(rows):
    """Index of the header row among the first ten (one that names a title)."""
    for n, row in enumerate(rows[:10]):
        names = {SL._norm(c) for c in row if c not in (None, "")}
        if names & {SL._norm(a) for a in _ALIASES["title"][:-1]}:
            return n
    return None


def auto_mapping(columns):
    """``{field: column index or None}`` from the header names."""
    normed = {}
    for i, name in enumerate(columns):
        normed.setdefault(SL._norm(name), i)
    mapping, used = {}, set()
    for field in FIELDS:
        mapping[field] = None
        for alias in _ALIASES[field]:
            i = normed.get(SL._norm(alias))
            if i is not None and i not in used:
                mapping[field] = i
                used.add(i)
                break
    return mapping


def _text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        if value != value:
            return ""
        if value.is_integer():
            value = int(value)
    if isinstance(value, datetime):
        return value.date().isoformat()
    return str(value).strip()


def clean_doi(value) -> str:
    """The bare DOI in *value* ("" when it holds none)."""
    m = re.search(r"10\.\d{4,9}/[^\s\"<>]+", str(value or ""))
    return m.group(0).rstrip(".,;)]}") if m else ""


def _year(value) -> str:
    m = re.search(r"(1[6-9]\d\d|20\d\d)", str(value or ""))
    return m.group(1) if m else ""


def _record(title="", abstract="", authors="", year="", doi="", journal="",
            keywords="", rid=""):
    def line(v):
        if isinstance(v, (list, tuple)):
            v = "; ".join(dict.fromkeys(x.strip() for x in v if x and x.strip()))
        return " ".join(str(v or "").split())

    return {"title": line(title), "abstract": str(abstract or "").strip(),
            "authors": line(authors), "year": _year(year),
            "doi": clean_doi(doi) or line(doi), "journal": line(journal),
            "keywords": line(keywords), "id": line(rid)}


def _table_records(rows, mapping):
    head = _header_index(rows)
    head = 0 if head is None else head
    columns = [_text(c) for c in (rows[head] if rows else [])]
    auto = auto_mapping(columns)
    if mapping is not None:
        for field in FIELDS:
            if field in mapping:
                i = mapping[field]
                auto[field] = i if isinstance(i, int) and 0 <= i < len(columns) else None
    normed = {SL._norm(c): i for i, c in reversed(list(enumerate(columns)))}
    id_col = next((normed[SL._norm(a)] for a in _ID_ALIASES if SL._norm(a) in normed), None)

    def cell(row, i):
        return _text(row[i]) if i is not None and i < len(row) else ""

    out = []
    for row in rows[head + 1:]:
        if not any(_text(c) for c in row):
            continue
        out.append(_record(rid=cell(row, id_col), **{f: cell(row, auto[f]) for f in FIELDS}))
    return out, columns, auto


# ------------------------------------------------------------------ tagged formats
def _tagged(text, line_re, end=None, start=None):
    """``[{tag: [values]}]`` for the line-per-tag formats; untagged lines continue."""
    records, current, tag = [], {}, None
    for line in text.splitlines():
        m = line_re.match(line)
        if m:
            tag, value = m.group(1), m.group(2).strip()
            if tag == end:
                if current:
                    records.append(current)
                current, tag = {}, None
                continue
            if tag == start and current:
                records.append(current)
                current = {}
            current.setdefault(tag, []).append(value)
        elif not line.strip():
            if end is None:                     # MEDLINE: a blank line ends a record
                if current:
                    records.append(current)
                current, tag = {}, None
        elif tag and current:
            current[tag].append("\x01" + line.strip())      # continuation
    if current:
        records.append(current)
    return records


def _values(rec, *tags):
    """The values of the first of *tags* present, continuations joined."""
    for tag in tags:
        out = []
        for value in rec.get(tag, []):
            if value.startswith("\x01") and out:
                out[-1] += " " + value[1:]
            else:
                out.append(value.lstrip("\x01"))
        out = [v for v in out if v]
        if out:
            return out
    return []


def _first(rec, *tags):
    return " ".join(_values(rec, *tags)[:1])


def parse_ris(text):
    records = _tagged(text, re.compile(r"^([A-Z][A-Z0-9]) {1,2}-(?: |$)(.*)$"),
                      end="ER", start="TY")
    out = []
    for r in records:
        if not any(t in r for t in ("TI", "T1", "CT", "BT", "AB", "AU", "A1")):
            continue
        doi = clean_doi(" ".join(_values(r, "DO") + _values(r, "M3") + _values(r, "UR")
                                 + _values(r, "L3")))
        out.append(_record(
            title=_first(r, "TI", "T1", "CT", "BT"),
            abstract="\n".join(_values(r, "AB") or _values(r, "N2")),
            authors=_values(r, "AU", "A1"), year=_first(r, "PY", "Y1", "DA"),
            doi=doi, journal=_first(r, "JO", "JF", "T2", "JA", "J2"),
            # EndNote puts one keyword per line under a single KW tag
            keywords=[k.lstrip("\x01") for k in r.get("KW", [])],
            rid=_first(r, "AN", "ID")))
    return out


def parse_medline(text):
    records = _tagged(text, re.compile(r"^([A-Z]{2,4}) *- (.*)$"), start="PMID")
    out = []
    for r in records:
        if "PMID" not in r and "TI" not in r:
            continue
        doi = next((clean_doi(v) for v in _values(r, "LID") + _values(r, "AID")
                    if "[doi]" in v), "")
        out.append(_record(
            title=_first(r, "TI", "BTI"), abstract="\n".join(_values(r, "AB")),
            authors=_values(r, "FAU", "AU"), year=_first(r, "DP"), doi=doi,
            journal=_first(r, "JT", "TA"),
            keywords=_values(r, "OT") + _values(r, "MH"), rid=_first(r, "PMID")))
    return out


def parse_wos(text):
    records, current, tag = [], {}, None
    for line in text.splitlines():
        if line[:3] == "   " and tag:
            current.setdefault(tag, []).append(line.strip())
            continue
        m = re.match(r"^([A-Z][A-Z0-9])(?: (.*))?$", line)
        if not m:
            continue
        tag = m.group(1)
        if tag == "ER":
            records.append(current)
            current, tag = {}, None
        elif tag in ("FN", "VR", "EF"):
            tag = None
        elif m.group(2):
            current.setdefault(tag, []).append(m.group(2).strip())
    if current:
        records.append(current)

    def joined(r, t):
        return " ".join(r.get(t, []))

    return [_record(
        title=joined(r, "TI"), abstract=joined(r, "AB"),
        authors=r.get("AF") or r.get("AU") or [], year=joined(r, "PY"),
        doi=joined(r, "DI"), journal=joined(r, "SO").title()
        if joined(r, "SO").isupper() else joined(r, "SO"),
        keywords=joined(r, "DE") or joined(r, "ID"), rid=joined(r, "UT"))
        for r in records if r.get("TI") or r.get("AB")]


# ------------------------------------------------------------------ BibTeX
_ACCENTS = {'"': "\u0308", "'": "\u0301", "`": "\u0300", "^": "\u0302", "~": "\u0303",
            "=": "\u0304", ".": "\u0307", "c": "\u0327", "v": "\u030c", "u": "\u0306",
            "H": "\u030b", "k": "\u0328", "r": "\u030a"}
_SYMBOLS = {"ss": "ß", "o": "ø", "O": "Ø", "ae": "æ", "AE": "Æ", "oe": "œ", "OE": "Œ",
            "aa": "å", "AA": "Å", "l": "ł", "L": "Ł", "i": "i", "textendash": "–",
            "textemdash": "—", "textquoteright": "’", "textquoteleft": "‘"}


def delatex(value):
    """Plain text of a BibTeX value: accents, escaped characters, braces."""
    def accent(m):
        return unicodedata.normalize("NFC", m.group(2) + _ACCENTS[m.group(1)])

    s = re.sub(r"\\([\"'`^~=.])\s*\{?\\?([A-Za-z])\}?", accent, value)
    s = re.sub(r"\\([cvuHkr])(?:\s*\{\\?([A-Za-z])\}|\s+([A-Za-z]))",
               lambda m: unicodedata.normalize(
                   "NFC", (m.group(2) or m.group(3)) + _ACCENTS[m.group(1)]), s)
    s = re.sub(r"\\([A-Za-z]+)(?:\{\})?\s?",
               lambda m: _SYMBOLS.get(m.group(1), m.group(0)), s)
    s = re.sub(r"\\(?:textit|textbf|emph|textsc|textrm|mbox|url)\s*", "", s)
    s = s.replace("---", "—").replace("--", "–").replace("~", " ")
    s = re.sub(r"\\([&%$#_{}])", lambda m: {"{": "\x02", "}": "\x03"}.get(m.group(1), m.group(1)), s)
    s = s.replace("{", "").replace("}", "").replace("$", "")
    return s.replace("\x02", "{").replace("\x03", "}")


def _balanced(text, i):
    """The end (index after the closer) of the group opening at ``text[i]``."""
    opener, depth, j = text[i], 0, i
    closer = {"{": "}", "(": ")", '"': '"'}[opener]
    braces = 0
    while j < len(text):
        ch = text[j]
        if ch == "\\":
            j += 2
            continue
        if opener == '"':
            if ch == "{":
                braces += 1
            elif ch == "}":
                braces -= 1
            elif ch == '"' and j > i and braces <= 0:
                return j + 1
        elif ch == opener:
            depth += 1
        elif ch == closer:
            depth -= 1
            if depth == 0:
                return j + 1
        j += 1
    return len(text) + 1            # unclosed: take the rest


def parse_bibtex(text):
    macros = {}
    entries = []
    for m in re.finditer(r"(?m)^[ \t]*@\s*([A-Za-z]+)\s*([{(])", text):
        kind = m.group(1).lower()
        start = m.end() - 1
        body = text[start + 1:_balanced(text, start) - 1]
        if kind in ("comment", "preamble"):
            continue
        pos, fields, key = 0, {}, ""
        if kind != "string":
            comma = body.find(",")
            if comma < 0:
                continue
            key, pos = body[:comma].strip(), comma + 1
        field_re = re.compile(r"[\s,]*([A-Za-z][\w\-:]*)\s*=\s*")
        while True:
            f = field_re.match(body, pos)
            if not f:
                break
            pos, parts = f.end(), []
            while pos < len(body):
                if body[pos] in '{"':
                    end = _balanced(body, pos)
                    parts.append(body[pos + 1:end - 1])
                    pos = end
                else:
                    word = re.match(r"[^,#\s]*", body[pos:]).group(0)
                    parts.append(macros.get(word.lower(), word))
                    pos += len(word)
                glue = re.match(r"\s*#\s*", body[pos:])
                if not glue:
                    break
                pos += glue.end()
            fields[f.group(1).lower()] = "".join(parts)
        if kind == "string":
            macros.update(fields)
        else:
            entries.append((key, fields))

    out = []
    for key, f in entries:
        def get(*names):
            return next((" ".join(delatex(f[n]).split()) for n in names if f.get(n)), "")

        authors = [" ".join(delatex(a).split())
                   for a in re.split(r"\s+and\s+", " ".join((f.get("author")
                                     or f.get("editor") or "").split()))]
        keywords = re.split(r"\s*[;,]\s*", get("keywords", "keyword"))
        out.append(_record(
            title=get("title"), abstract=get("abstract"),
            authors=[a for a in authors if a and a != "others"],
            year=get("year", "date"), doi=get("doi") or clean_doi(get("url")),
            journal=get("journal", "journaltitle", "booktitle"),
            keywords=keywords, rid=key))
    return out


# ------------------------------------------------------------------ EndNote XML
def parse_endnote(data: bytes):
    if re.search(rb"<!ENTITY", data[:4096]):
        raise ImportError_("This XML file declares entities and is not read.")
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise ImportError_(f"The XML file cannot be read: {exc}") from exc

    def text(node):
        return "".join(node.itertext()).strip() if node is not None else ""

    def first(rec, *paths):
        return next((text(rec.find(p)) for p in paths if text(rec.find(p))), "")

    return [_record(
        title=first(r, "titles/title"), abstract=first(r, "abstract"),
        authors=[text(a) for a in r.findall("contributors/authors/author")],
        year=first(r, "dates/year", "dates/pub-dates/date"),
        doi=first(r, "electronic-resource-num"),
        journal=first(r, "periodical/full-title", "titles/secondary-title",
                      "alt-periodical/full-title"),
        keywords=[text(k) for k in r.findall("keywords/keyword")],
        rid=first(r, "accession-num"))
        for r in root.iter("record")]


# ------------------------------------------------------------------ entry point
def parse(data: bytes, filename: str = "", mapping=None) -> dict:
    """``{format, label, records, columns, mapping, warnings}`` of one file.

    *mapping* (``{field: column index | None}``) overrides the proposed column
    mapping of a table.  Records without a title are dropped and counted.
    """
    if not data:
        raise ImportError_("The file is empty.")
    fmt = detect_format(data, filename)
    columns, used = [], {}
    if fmt in TABULAR:
        rows = (_xlsx_table(data) if fmt == "xlsx" else
                _xls_table(data) if fmt == "xls" else _text_table(data, fmt))
        records, columns, used = _table_records(rows, mapping)
    elif fmt == "endnote":
        records = parse_endnote(data)
    else:
        text = decode(data)
        records = {"ris": parse_ris, "bibtex": parse_bibtex,
                   "medline": parse_medline, "wos": parse_wos}[fmt](text)
    warnings = []
    if fmt in TABULAR and used.get("title") is None:
        warnings.append("Choose the column that holds the title.")
    titled = [r for r in records if r["title"]]
    if len(titled) < len(records) and not (fmt in TABULAR and used.get("title") is None):
        n = len(records) - len(titled)
        warnings.append(f"{n} record{'s' if n != 1 else ''} without a title "
                        f"{'are' if n != 1 else 'is'} left out.")
    if titled and not any(r["abstract"] for r in titled):
        warnings.append("No record has an abstract. Check that the export includes abstracts.")
    if not records:
        warnings.append("No records were found in this file.")
    return {"format": fmt, "label": FORMAT_LABELS[fmt], "records": titled,
            "columns": columns, "mapping": used, "warnings": warnings}


# ------------------------------------------------------------------ duplicates
def _title_key(title):
    s = unicodedata.normalize("NFKD", html.unescape(str(title or "")))
    s = "".join(c for c in s if not unicodedata.combining(c)).casefold()
    return "".join(c for c in s if c.isalnum())


class Seen:
    """Records already listed: same DOI, else same title and year.

    Two records with *different* DOIs are two records, whatever their titles say.
    """

    def __init__(self, records=()):
        self.dois = set()
        self.titles = {}            # (title, year) -> set of DOIs ("" = none)
        for r in records:
            self.add(r)

    @staticmethod
    def _keys(rec):
        return (clean_doi(rec.get("doi")).casefold(),
                (_title_key(rec.get("title")), _year(rec.get("year"))))

    def add(self, rec):
        doi, title = self._keys(rec)
        if doi:
            self.dois.add(doi)
        if title[0]:
            self.titles.setdefault(title, set()).add(doi)

    def __contains__(self, rec):
        doi, title = self._keys(rec)
        if doi and doi in self.dois:
            return True
        known = self.titles.get(title)
        if not known:
            return False
        return not doi or "" in known


def mark_duplicates(records, existing):
    """``["", "project" | "file", ...]``: why each record is a duplicate."""
    have, own, out = Seen(existing), Seen(), []
    for rec in records:
        out.append("project" if rec in have else "file" if rec in own else "")
        own.add(rec)
    return out


# ------------------------------------------------------------------ writing
def target(root):
    """``(kind, path)``: where this project's record list is written.

    ``base``     ``Project/master_base.xlsx``; the master is compiled from it
    ``master``   an older project whose workbook *is* the list
    ``new``      no list yet: a base is created
    ``locked``   only the verdict-free records table (a blinded coder's copy)
    """
    base = os.path.join(root, "Project", "master_base.xlsx")
    master = os.path.join(root, "master_dataset.xlsx")
    if os.path.isfile(base):
        return "base", base
    if os.path.isfile(master):
        return "master", master
    if os.path.isfile(os.path.join(root, "Project", "master_records.csv.gz")):
        return "locked", ""
    return "new", base


def _new_ids(records, taken):
    """The source's accession number when it is free, else an ``imp-`` id."""
    taken = set(taken)
    out = []
    for rec in records:
        rid = rec.get("id") or ""
        if not rid or rid in taken or rid.startswith("row-") or "#" in rid or len(rid) > 80:
            digest = hashlib.sha1("|".join(
                (rec["title"], rec["year"], rec["doi"], rec["authors"])).encode("utf-8")
            ).hexdigest()[:10]
            rid, n = f"imp-{digest}", 1
            while rid in taken:
                n += 1
                rid = f"imp-{digest}-{n}"
        taken.add(rid)
        out.append(rid)
    return out


#: record key -> (``screening_lib`` column field, header to add when missing)
_WRITE_COLUMNS = (("id", "id", "an"), ("title", "title", "title"),
                  ("abstract", "abstract", "abstract"), ("authors", "authors", "authors"),
                  ("year", "year", "year"), ("doi", "doi", "doi"),
                  ("journal", "source", "source"), ("keywords", None, "keywords"))
_ILLEGAL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _xlsx_value(value):
    text = _ILLEGAL.sub("", str(value or ""))[:EXCEL_CELL_MAX - 1]
    if text.startswith("="):
        text = " " + text           # text from a download is never a formula
    return text or None


def _plan_header(header):
    """Extend *header* in place with the columns an import writes."""
    cols, _crit = SL._locate_columns(header)
    normed = {SL._norm(h): i for i, h in reversed(list(enumerate(header))) if h}

    def column(name):
        i = normed.get(SL._norm(name))
        if i is None:
            i = len(header)
            header.append(name)
            normed[SL._norm(name)] = i
        return i

    where = {}
    for key, field, name in _WRITE_COLUMNS:
        found = cols.get(field) if field else None
        where[key] = found if found is not None else column(name)
    where["origin"] = column("Imported_From")
    return where


def _row_for(rec, rid, header, where, origin):
    row = [None] * len(header)
    for key, i in where.items():
        value = rid if key == "id" else origin if key == "origin" else rec.get(key)
        row[i] = _xlsx_value(value)
    if row[where["year"]] and str(row[where["year"]]).isdigit():
        row[where["year"]] = int(row[where["year"]])
    for i, name in enumerate(header):
        if SL._norm(name) == "effective_verdict":
            row[i] = "Unscreened"
    return row


def _existing_ids(path):
    title, header_row, head, rows, close = SL._table_source(path)
    try:
        cols, _ = SL._locate_columns(head)
        i = cols.get("id")
        return set() if i is None else {SL._id_text(SL._cell(r, i)) for r in rows}
    finally:
        close()


def archive(root, paths, stamp=None):
    """Copy *paths* to ``archive/record_imports/<stamp>/``; the folder, or ""."""
    present = [p for p in paths if os.path.isfile(p)]
    if not present:
        return ""
    stamp = stamp or datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    folder = os.path.join(root, "archive", "record_imports", stamp)
    os.makedirs(folder, exist_ok=True)
    for path in present:
        shutil.copy2(path, os.path.join(folder, os.path.basename(path)))
    return folder


def _create_base(path, records, ids, origin, criteria_keys):
    from openpyxl import Workbook

    header = [name for _k, _f, name in _WRITE_COLUMNS] + ["Imported_From", "Effective_Verdict"]
    for key in criteria_keys:
        header += [f"{key}_verdict", f"{key}_certainty", f"{key}_rationale"]
    wb = Workbook(write_only=True)
    ws = wb.create_sheet("records")
    where = _plan_header(header)
    ws.append(header)
    for rec, rid in zip(records, ids):
        ws.append(_row_for(rec, rid, header, where, origin))
    wb.save(path)


def _append_rows(path, out, records, ids, origin):
    """A copy of the workbook at *path* with the records appended to its list."""
    import openpyxl
    from openpyxl import Workbook

    wb_in = openpyxl.load_workbook(path, read_only=True, data_only=False)
    try:
        listing, header_row = SL._pick_sheet(wb_in)
        wb_out = Workbook(write_only=True)
        for ws in wb_in.worksheets:
            ws_out = wb_out.create_sheet(title=ws.title)
            it = ws.iter_rows(values_only=True)
            if ws.title != listing.title:
                for row in it:
                    ws_out.append(list(row))
                continue
            for _ in range(header_row):
                ws_out.append(list(next(it, None) or ()))
            header = [str(h).strip() if h is not None else "" for h in (next(it, None) or ())]
            where = _plan_header(header)
            ws_out.append(header)
            blank = []
            for row in it:
                if all(v in (None, "") for v in row):
                    blank.append(list(row))     # trailing blank rows are dropped
                    continue
                for spacer in blank:
                    ws_out.append(spacer)
                blank = []
                ws_out.append(list(row))
            for rec, rid in zip(records, ids):
                ws_out.append(_row_for(rec, rid, header, where, origin))
        wb_out.save(out)
    finally:
        wb_in.close()


def append_records(root, records, source_name, criteria_keys=()):
    """Add *records* to the project's record list.  Returns a summary dict.

    The previous list is copied to ``archive/record_imports/`` first.  A project
    that compiles its master (``base``, or ``new``) has it rebuilt afterwards.
    """
    import compile_master

    kind, path = target(root)
    if kind == "locked":
        raise ImportError_("The record list of this project is managed by its owner: "
                           "only the verdict-free copy is here.")
    if not records:
        return {"added": 0, "kind": kind, "archive": ""}
    origin = f"{os.path.basename(source_name)} ({datetime.now().date().isoformat()})"
    temp = os.path.join(root, "temp")
    os.makedirs(temp, exist_ok=True)
    master = os.path.join(root, "master_dataset.xlsx")
    backup = ""
    ids = _new_ids(records, _existing_ids(path) if kind != "new" else ())
    out = os.path.join(temp, "record_import.xlsx")
    with SL.MASTER_WRITE_LOCK:
        if kind == "new":
            _create_base(out, records, ids, origin, criteria_keys)
        else:
            backup = archive(root, [path, master] if kind == "base" else [path])
            _append_rows(path, out, records, ids, origin)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        atomic_replace(out, path)
        if kind != "master":
            compile_master.compile_master(root, master)
    return {"added": len(records), "kind": kind, "ids": ids,
            "archive": os.path.relpath(backup, root).replace("\\", "/") if backup else ""}
