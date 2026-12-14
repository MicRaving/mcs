"""Identification, matching and open-access fetch helpers of the inbox lane.

Everything here is pure or read-only except :func:`fetch_open_access` (network) and
the caches under ``temp/inbox_route/``.  Requests carry a generic User-Agent and only
the DOI / title of the paper in hand - no e-mail, no project data.

See ``Scripts/INBOX_LANE.md``.
"""
from __future__ import annotations

import csv
import difflib
import gzip
import hashlib
import io
import json
import os
import re
import sys
import time
import unicodedata
import urllib.parse

CODE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
USER_AGENT = "oa-fulltext-check/1.0 (research tool)"      # generic: no person, no e-mail
FETCH_TIMEOUT = 30
MAX_BYTES = 40 * 1024 * 1024
LOWER_PARTICLES = {"van", "von", "de", "der", "den", "di", "da", "del", "della", "du", "la",
                   "le", "ten", "ter", "bin", "al", "el", "dos", "das", "do"}
EIGHT = ("C1", "C2", "C3", "C4", "irretrievable", "no_contrast", "duplicate", "domain_mismatch")


def resolve_root():
    """The project root: ``INBOX_ROOT`` / ``CODING_STUDIO_ROOT`` else the code's own folder."""
    for var in ("INBOX_ROOT", "CODING_STUDIO_ROOT"):
        if os.environ.get(var):
            return os.path.abspath(os.environ[var])
    return CODE


# ------------------------------------------------------------------ text helpers
def norm(text):
    text = unicodedata.normalize("NFKD", str(text or ""))
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def title_similarity(a, b):
    na, nb = norm(a), norm(b)
    if not na or not nb:
        return 0.0
    return difflib.SequenceMatcher(None, na, nb).ratio()


def clean_doi(value):
    doi = str(value or "").strip().lower()
    doi = re.sub(r"^https?://(dx\.)?doi\.org/", "", doi)
    doi = re.sub(r"^doi:\s*", "", doi).strip().strip(".,;)")
    return doi if doi.startswith("10.") else ""


def ascii_name(text):
    text = unicodedata.normalize("NFKD", str(text or ""))
    return "".join(c for c in text if not unicodedata.combining(c))


def write_json(path, obj, indent=1):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp%d" % os.getpid()
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, indent=indent, ensure_ascii=False)
    os.replace(tmp, path)


def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ------------------------------------------------------------------ PDF reading
def _pymupdf():
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            import pymupdf
            return pymupdf
        except ImportError:                                  # pragma: no cover
            import fitz
            return fitz


def pdf_pages(path):
    """``(pages, metadata, title_guess)``: page texts, the PDF's metadata, and the
    text set in the largest type on page 1 (the usual title)."""
    mu = _pymupdf()
    doc = mu.open(path)
    try:
        pages = [p.get_text() for p in doc]
        meta = dict(doc.metadata or {})
        guess = ""
        if len(doc):
            try:
                spans = []
                for block in doc[0].get_text("dict").get("blocks", []):
                    for line in block.get("lines", []):
                        txt = "".join(s["text"] for s in line["spans"]).strip()
                        if txt:
                            size = max(s["size"] for s in line["spans"])
                            spans.append((size, line["bbox"][1], txt))
                if spans:
                    top = max(s[0] for s in spans)
                    chosen = [s for s in spans if s[0] >= top * 0.92]
                    chosen.sort(key=lambda s: s[1])
                    guess = " ".join(s[2] for s in chosen)
            except Exception:                                # noqa: BLE001
                guess = ""
    finally:
        doc.close()
    return pages, meta, re.sub(r"\s+", " ", guess).strip()


DOI_RE = re.compile(r"10\.\d{4,9}/[^\s\"<>\]]+", re.I)


def find_dois(pages, limit_pages=3):
    """DOIs printed in the first pages, in order of appearance, de-duplicated."""
    seen, out = set(), []
    for text in pages[:limit_pages]:
        flat = text.replace("­", "").replace("‐", "-").replace("‑", "-")
        for m in DOI_RE.finditer(flat):
            doi = clean_doi(m.group(0).rstrip(".,;:)"))
            if doi and doi not in seen:
                seen.add(doi)
                out.append(doi)
    return out


def doi_from_filename(name):
    """Springer / Nature style file names carry the DOI suffix (``s41598-021-94796-z``)."""
    stem = os.path.splitext(os.path.basename(name))[0]
    m = re.match(r"^(s41\d{3}-\d{3}-\d{5}-[\w])$", stem)
    if m:
        return "10.1038/" + m.group(1)
    return ""


# ------------------------------------------------------------------ OpenAlex
OA_FIELDS = ("id,doi,title,publication_year,language,type,authorships,open_access,"
             "best_oa_location,locations")


def _get(url, params=None, accept="application/json"):
    import requests
    return requests.get(url, params=params, headers={"User-Agent": USER_AGENT, "Accept": accept},
                        timeout=FETCH_TIMEOUT, allow_redirects=True)


def openalex_by_doi(doi):
    r = _get("https://api.openalex.org/works/doi:" + urllib.parse.quote(doi, safe="/"),
             {"select": OA_FIELDS})
    return r.json() if r.status_code == 200 else None


def openalex_by_title(title, year=None, min_sim=0.92):
    words = norm(title)
    if len(words) < 15:
        return None
    r = _get("https://api.openalex.org/works",
             {"filter": "title.search:" + words, "per-page": 5, "select": OA_FIELDS})
    if r.status_code != 200:
        return None
    best, best_sim = None, 0.0
    for work in r.json().get("results", []):
        sim = title_similarity(title, work.get("title"))
        year_ok = (not year or not work.get("publication_year")
                   or abs(int(float(year)) - int(work["publication_year"])) <= 1)
        if sim > best_sim and year_ok:
            best, best_sim = work, sim
    return best if best and best_sim >= min_sim else None


def surname_of(display_name):
    """Family name of ``Sander van der Linden`` -> ``van der Linden`` (particles stay
    lowercase, as in the existing keys); ``J. Smith`` -> ``Smith``."""
    name = ascii_name(display_name).strip()
    if "," in name:                                          # "Smith, John"
        return name.split(",")[0].strip()
    toks = [t for t in re.split(r"\s+", name) if t]
    if not toks:
        return ""
    i = len(toks) - 1
    while i > 1 and toks[i - 1].lower() in LOWER_PARTICLES:
        i -= 1
    if i == 1 and len(toks) > 1 and toks[0].lower() in LOWER_PARTICLES:
        i = 0
    return " ".join(toks[i:])


def authors_of(work):
    out = []
    for a in (work or {}).get("authorships") or []:
        nm = (a.get("author") or {}).get("display_name") or a.get("raw_author_name")
        if nm:
            out.append(nm)
    return out


# ------------------------------------------------------------------ study keys
def build_key_base(authors, year):
    """``Surname et al. (Year)`` / ``A & B (Year)`` / ``A (Year)`` or ``""``."""
    fam = [surname_of(a) for a in authors if surname_of(a)]
    if not fam or not year:
        return ""
    if len(fam) == 1:
        return "%s (%s)" % (fam[0], year)
    if len(fam) == 2:
        return "%s & %s (%s)" % (fam[0], fam[1], year)
    return "%s et al. (%s)" % (fam[0], year)


def existing_keys(root):
    """Every study key in the project (Papers / Extraction / Text / Codings / Datasets)."""
    keys = set()
    for sub, ext in (("Papers", ".pdf"), ("Extraction", ".json"), ("Text", ".txt"),
                     ("Reproduction", ".md")):
        d = os.path.join(root, sub)
        if os.path.isdir(d):
            for n in os.listdir(d):
                if n.lower().endswith(ext):
                    keys.add(n[:-len(ext)])
    d = os.path.join(root, "Codings")
    if os.path.isdir(d):
        for n in os.listdir(d):
            m = re.match(r"^(.*) - (?:DS|MM|SB)\.(?:json|md)$", n)
            if m:
                keys.add(m.group(1))
    d = os.path.join(root, "Datasets")
    if os.path.isdir(d):
        keys.update(n for n in os.listdir(d) if os.path.isdir(os.path.join(d, n)))
    return keys


def assign_key(base, taken):
    """Collision-safe key for ``base`` (``Surname et al. (2026)``): the base itself when it
    and every lettered variant are free, else the first free ``(Year a)`` ... letter.
    Existing keys are never renamed.  Returns ``(key, collided)``."""
    if not base:
        return "", False
    m = re.match(r"^(.*) \((\d{4})\)$", base)
    stem, year = m.group(1), m.group(2)
    variants = {k for k in taken if re.match(r"^%s \(%s(?: [a-z])?\)$" % (re.escape(stem), year), k)}
    if not variants:
        return base, False
    for letter in "abcdefghijklmnopqrstuvwxyz":
        cand = "%s (%s %s)" % (stem, year, letter)
        if cand not in taken:
            return cand, True
    raise ValueError("no free collision suffix for " + base)


# ------------------------------------------------------------------ the project indexes
def load_records(root):
    """``{an: record}`` from ``Project/master_records.csv.gz`` (decision-free list)."""
    path = os.path.join(root, "Project", "master_records.csv.gz")
    if not os.path.isfile(path):
        return {}
    with gzip.open(path, "rt", encoding="utf-8", newline="") as fh:
        return {r["an"]: r for r in csv.DictReader(fh)}


def load_og(root):
    return read_json(os.path.join(root, "Screening", "OG.json"), {}) or {}


def c3_only(entry):
    """OG excluded the record on C3 alone (C3 = No, no other criterion No)."""
    if not entry or entry.get("decision") != "Exclude":
        return False
    crit = entry.get("criteria") or {}
    v = lambda k: (crit.get(k) or {}).get("verdict")      # noqa: E731
    return v("C3") == "No" and all(v(k) != "No" for k in ("C1", "C2", "C4"))


def c3_only_ans(root):
    og = load_og(root)
    return sorted(a for a, e in og.items() if c3_only(e))


def corpus_titles(root):
    """``{key: (title, doi, year)}`` of every coded study (Extraction, first record)."""
    out = {}
    d = os.path.join(root, "Extraction")
    if not os.path.isdir(d):
        return out
    for n in os.listdir(d):
        if not n.endswith(".json"):
            continue
        data = read_json(os.path.join(d, n))
        rec = data[0] if isinstance(data, list) and data and isinstance(data[0], dict) else {}
        doi = clean_doi(rec.get("DOI")) if str(rec.get("DOI")).lower() != "none" else ""
        out[n[:-5]] = (str(rec.get("Title") or ""), doi, str(rec.get("Year") or ""))
    return out


def pdf_index(root, cache_dir=None):
    """``{sha256: key}`` of Papers/*.pdf, cached on (size, mtime) so the 800 PDFs are
    hashed once."""
    papers = os.path.join(root, "Papers")
    cache_path = os.path.join(cache_dir or os.path.join(root, "temp", "inbox_route"),
                              "pdf_hashes.json")
    cache = read_json(cache_path, {}) or {}
    out, changed = {}, False
    if os.path.isdir(papers):
        for n in os.listdir(papers):
            if not n.lower().endswith(".pdf"):
                continue
            p = os.path.join(papers, n)
            st = os.stat(p)
            sig = [st.st_size, int(st.st_mtime)]
            c = cache.get(n)
            if not c or c[0] != sig:
                c = [sig, sha256_file(p)]
                cache[n] = c
                changed = True
            out[c[1]] = n[:-4]
    if changed:
        write_json(cache_path, cache)
    return out


# ------------------------------------------------------------------ identification
def identify_pdf(path, offline=False):
    """What the PDF is: DOI, title, year, authors (from OpenAlex when reachable).

    Returns a dict with ``doi``, ``title``, ``year``, ``authors``, ``source`` (how it was
    resolved), ``pdf_title_guess``, ``pdf_dois``, ``pages``, ``chars``, ``issues``.
    """
    pages, meta, guess = pdf_pages(path)
    info = {"file": os.path.basename(path), "pages": len(pages),
            "chars": sum(len(p) for p in pages), "pdf_title_guess": guess,
            "pdf_dois": find_dois(pages), "doi": "", "title": "", "year": "",
            "authors": [], "source": "none", "issues": []}
    fn_doi = doi_from_filename(path)
    cands = ([fn_doi] if fn_doi else []) + [d for d in info["pdf_dois"] if d != fn_doi]
    work = None
    if not offline:
        for doi in cands[:4]:
            try:
                w = openalex_by_doi(doi)
            except Exception as exc:                          # noqa: BLE001
                info["issues"].append("openalex: %s" % type(exc).__name__)
                break
            if not w:
                continue
            # the DOI must belong to THIS paper, not to a reference printed on page 1
            if title_similarity(w.get("title"), guess) >= 0.6 or (
                    norm(w.get("title"))[:60] and norm(w.get("title"))[:60] in norm(" ".join(pages[:2]))):
                work = w
                info["source"] = "openalex:doi"
                break
        if not work and len(norm(guess)) >= 15:
            try:
                work = openalex_by_title(guess)
                if work:
                    info["source"] = "openalex:title"
            except Exception as exc:                          # noqa: BLE001
                info["issues"].append("openalex: %s" % type(exc).__name__)
    if work:
        info.update(doi=clean_doi(work.get("doi")) or (cands[0] if cands else ""),
                    title=work.get("title") or guess, year=str(work.get("publication_year") or ""),
                    authors=authors_of(work))
    else:
        info.update(doi=cands[0] if cands else "", title=guess)
        m = re.search(r"\b(19[89]\d|20[0-3]\d)\b", " ".join(pages[:1]))
        info["year"] = m.group(1) if m else ""
        info["issues"].append("not resolved at OpenAlex: authors unknown")
    return info


def match_records(info, records, og=None):
    """Screening records that are this paper: by DOI, else by title (>= .93)."""
    doi = clean_doi(info.get("doi"))
    hits = []
    for an, r in records.items():
        rdoi = clean_doi(r.get("doi"))
        if doi and rdoi and rdoi == doi:
            hits.append((an, "doi", 1.0))
    if not hits and info.get("title"):
        for an, r in records.items():
            sim = title_similarity(info["title"], r.get("title"))
            if sim >= 0.93:
                hits.append((an, "title", round(sim, 3)))
    out = []
    for an, how, sim in hits:
        e = (og or {}).get(an) or {}
        out.append({"an": an, "match": how, "similarity": sim, "title": records[an].get("title"),
                    "og_decision": e.get("decision", ""), "c3_only": c3_only(e)})
    return out


def find_duplicates(info, sha, root, corpus=None, hashes=None):
    """Coded studies that are this paper: same bytes, same DOI, same (near) title."""
    corpus = corpus if corpus is not None else corpus_titles(root)
    hashes = hashes if hashes is not None else pdf_index(root)
    out = []
    if sha in hashes:
        out.append({"key": hashes[sha], "how": "same PDF bytes", "score": 1.0})
    doi = clean_doi(info.get("doi"))
    for key, (title, kdoi, year) in corpus.items():
        if doi and kdoi and kdoi == doi:
            out.append({"key": key, "how": "same DOI", "score": 1.0})
            continue
        sim = title_similarity(info.get("title"), title)
        if sim >= 0.9:
            out.append({"key": key, "how": "title similarity", "score": round(sim, 3)})
        elif sim >= 0.75 and year and info.get("year") and year == str(info["year"]):
            out.append({"key": key, "how": "similar title, same year", "score": round(sim, 3)})
    seen, res = set(), []
    for d in sorted(out, key=lambda d: -d["score"]):
        if d["key"] not in seen:
            seen.add(d["key"])
            res.append(d)
    return res


# ------------------------------------------------------------------ open-access fetch (C3 list)
def candidate_pdf_urls(work, doi):
    urls, seen = [], set()

    def add(u):
        if u and u not in seen and u.startswith(("http://", "https://")):
            seen.add(u)
            urls.append(u)

    if work:
        best = work.get("best_oa_location") or {}
        add(best.get("pdf_url"))
        for loc in work.get("locations") or []:
            if loc.get("is_oa"):
                add(loc.get("pdf_url"))
        add((work.get("open_access") or {}).get("oa_url"))
    return urls


def fetch_open_access(title, doi, year, dest_dir, stem, pause=0.3):
    """Try to download the open full text PDF of one paper into ``dest_dir/<stem>.pdf``.

    The ladder: OpenAlex by DOI (else a verified title search) -> best OA pdf, other OA
    locations.  Never logs in, never follows a paywall; a download is kept only when it is
    a PDF whose first pages contain the title.  Returns ``{status, file, url, attempts}``
    with status ``fetched`` | ``not_open_access`` | ``no_match`` | ``error``.
    """
    res = {"status": "no_match", "file": "", "url": "", "attempts": []}
    try:
        work = None
        d = clean_doi(doi)
        if d:
            work = openalex_by_doi(d)
        if not work:
            work = openalex_by_title(title, year)
    except Exception as exc:                                  # noqa: BLE001
        res.update(status="error")
        res["attempts"].append("openalex: %s" % type(exc).__name__)
        return res
    if not work:
        return res
    res["status"] = "not_open_access"
    for url in candidate_pdf_urls(work, d):
        time.sleep(pause)
        try:
            r = _get(url, accept="application/pdf,*/*")
            body = r.content[:MAX_BYTES]
        except Exception as exc:                              # noqa: BLE001
            res["attempts"].append("%s -> %s" % (url, type(exc).__name__))
            continue
        if r.status_code != 200 or body[:5] != b"%PDF-":
            res["attempts"].append("%s -> HTTP %s%s" % (url, r.status_code,
                                                         "" if body[:5] == b"%PDF-" else " not a PDF"))
            continue
        try:
            mu = _pymupdf()
            doc = mu.open(stream=body, filetype="pdf")
            head = " ".join(p.get_text() for p in list(doc)[:3])
            doc.close()
        except Exception as exc:                              # noqa: BLE001
            res["attempts"].append("%s -> unreadable PDF (%s)" % (url, type(exc).__name__))
            continue
        want = set(norm(title).split())
        have = set(norm(head).split())
        if want and len(want & have) / len(want) < 0.7:
            res["attempts"].append("%s -> PDF does not contain the title" % url)
            continue
        os.makedirs(dest_dir, exist_ok=True)
        path = os.path.join(dest_dir, stem + ".pdf")
        if os.path.exists(path):
            res["attempts"].append("destination exists, not overwritten")
            res["status"] = "fetched"
            res.update(file=os.path.basename(path), url=url)
            return res
        with open(path, "wb") as fh:
            fh.write(body)
        res.update(status="fetched", file=os.path.basename(path), url=url)
        return res
    return res


def extract_text_file(pdf_path, out_path):
    """Write the page texts of the PDF to ``out_path`` (never overwrites)."""
    if os.path.exists(out_path):
        return False
    pages, _, _ = pdf_pages(pdf_path)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(pages))
    return True


def log(*a):
    print(*a, file=sys.stderr)
