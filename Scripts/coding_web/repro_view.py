"""What the Reproduction tab says about one study.

Pure functions (no Flask, no project state) so the study list and the study
detail are built from the same rules and cannot disagree:

* :func:`plain_status` - the ONE mapping from every historical status word
  (runner statuses, documented verdicts, contrast verdicts, the report's
  "Match?" cells) onto the five words the tab shows;
* :func:`needs_review` - the automatic check and the written report disagree;
* :func:`build_results` - the per-result rows of a study that has no built
  dossier, from its coding, its ``repro_facts.json`` and its exclusion rules.
"""

import json
import re

LABELS = {
    "reproduced": "Reproduced",
    "partial": "Partial",
    "not_reproduced": "Not reproduced",
    "reported_only": "Reported only",
    "no_data": "No usable data",
}
STATUSES = tuple(LABELS)

_REPORTED_ONLY = ("", "unknown", "not run", "reported only", "crashed", "not checkable",
                  "not comparable", "n/a", "na", "-", "–", "—")


def _text(v):
    if v is None:
        return ""
    s = str(v).strip()
    return "" if s.lower() in ("nan", "none", "nat", "<na>") else s


def plain_status(value, default="reported_only"):
    """Any status / verdict / "Match?" wording -> one of :data:`STATUSES`."""
    s = re.sub(r"\s+", " ", _text(value).strip("*").replace("_", " ").replace("?", " "))
    s = s.strip().rstrip(".").strip().lower()
    if s.startswith("~"):
        s = s.lstrip("~ ")
    if s.startswith(("✓", "✔", "✅")):
        return "reproduced"
    if s.startswith(("✗", "✘", "❌", "≠")):
        return "not_reproduced"
    if s.startswith("≈"):
        return "partial"
    if s in _REPORTED_ONLY:
        return "reported_only"
    if s == "no data" or s.startswith(("not reproducible", "no usable data")):
        return "no_data"
    if "(no)" in s:
        return "not_reproduced"
    if s.startswith(("reproduced in direction", "partial", "partly", "close", "approx",
                     "near", "similar")):
        return "partial"
    if (s in ("no", "n", "false", "0")
            or s.startswith(("not reproduced", "not matched", "no ", "no(", "no,", "no;",
                             "mismatch", "dissimilar", "mean off"))):
        return "not_reproduced"
    if "direction" in s and not s.startswith("yes"):
        return "partial"
    if "exact" in s or s in ("y", "=", "true", "1", "consistent", "match") \
            or s.startswith(("yes", "b yes", "reproduced")):
        return "reproduced"
    if "partial" in s:
        return "partial"
    return default


def verdict_note(raw):
    """The qualifier the five words drop, kept next to a result."""
    s = _text(raw).lower()
    if "direction" in s:
        return "same direction, size on a different scale"
    if "sign-convention" in s:
        return "same size, opposite sign convention"
    if s == "not checkable":
        return "could not be checked automatically"
    if s == "not comparable":
        return "the coded value has no sign to compare"
    return ""


def needs_review(machine, documented, crashed=False):
    """``(flag, sentence)``: do the automatic check and the written report disagree?

    A check that could not compare anything ("reported only") makes no claim, and
    "no data" agrees with a report that says "not reproduced"."""
    if crashed or _text(machine).lower() == "crashed":
        return True, "The reproduction script stopped with an error."
    if not _text(machine) or not _text(documented):
        return False, ""
    m, d = plain_status(machine), plain_status(documented)
    if m == d or m == "reported_only" or (m == "no_data" and d == "not_reproduced"):
        return False, ""
    return True, (f"The automatic check says “{LABELS[m]}”, the written report says "
                  f"“{LABELS[d]}”.")


def plain_reason(text):
    """The report's own reason as one readable paragraph (no headings/paths)."""
    s = _text(text)
    s = re.split(r"(?:^|\s)#{1,6}\s", s)[0]
    s = re.sub(r"`(?:sandbox|Datasets|Results|Reproduction|Extraction|temp)[/\\][^`]*`",
               "the study folder", s, flags=re.IGNORECASE)
    s = s.replace("**", "").replace("`", "")
    s = re.sub(r"\s+", " ", s).strip().lstrip("-–—:;,. ").strip()
    if not s:
        return ""
    if s[-1] not in ".!?)\"'”":
        s += "…"
    return s[0].upper() + s[1:]


def why(status, documented_reason, has_report):
    reason = plain_reason(documented_reason)
    if reason:
        return reason
    if status == "no_data":
        return ("No participant-level data are available, so the paper's results cannot "
                "be recomputed.")
    if status == "reported_only":
        if has_report:
            return ("No recomputation is on record; only the values reported in the paper "
                    "are available. See the written report below.")
        return ("No reproduction has been recorded yet; only the values reported in the "
                "paper are available.")
    if has_report:
        return "The verdict has no short reason on record. See the written report below."
    return "Verdict of the automatic check; there is no written report for this study."


def study_verdict(row, has_report, dossier=None):
    """The headline of one study.

    ``row`` is the workbook row or the ``repro_facts.json`` row (same column
    names); the dossier is the fallback, then the mere existence of a report."""
    row = row or {}
    raw = _text(row.get("status"))
    machine = _text(row.get("machine_status"))
    documented = _text(row.get("documented_status"))
    if not raw and dossier:
        raw = _text(dossier.get("status"))
        machine = machine or _text(dossier.get("machine_status"))
        documented = documented or _text(dossier.get("documented_status"))
    status = plain_status(raw)
    flag, note = needs_review(machine, documented, crashed=raw.lower() == "crashed")
    reason = _text(row.get("documented_reason"))
    return {
        "status": status,
        "label": LABELS[status],
        "raw_status": raw,
        "machine": plain_status(machine) if machine else "",
        "documented": plain_status(documented) if documented else "",
        "needs_review": flag,
        "review_note": note,
        "why": why(status, reason, has_report),
        "from": "report" if documented else ("check" if machine else ""),
    }


# ---------------------------------------------------------------------------
# results of a study without a built dossier
# ---------------------------------------------------------------------------
_ORIG_METRICS = ("d_val", "g_val", "t_val", "F_val", "r_val", "z_val", "fisher_z", "beta_val",
                 "log_odds", "odds_ratio", "eta2_p")


def _num(v):
    if isinstance(v, bool):
        return None
    try:
        f = float(str(v).strip()) if isinstance(v, str) else float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f and f not in (float("inf"), float("-inf")) else None


def _domain(v):
    if isinstance(v, (list, tuple)):
        return ";".join(str(x) for x in v if str(x).strip())
    return _text(v)


def _original(dv):
    """(value, metric, ci_low, ci_high) as coded from the paper."""
    yi, vi = _num(dv.get("yi")), _num(dv.get("vi"))
    if yi is not None:
        if vi is not None and vi > 0:
            half = 1.96 * vi ** 0.5
            return yi, "yi", yi - half, yi + half
        return yi, "yi", None, None
    for m in _ORIG_METRICS:
        v = _num(dv.get(m))
        if v is not None:
            return v, m, None, None
    m1, m2 = _num(dv.get("m1i")), _num(dv.get("m2i"))
    if m1 is not None and m2 is not None:
        return m1 - m2, "mean difference", None, None
    return None, "", None, None


def coded_results(key, records):
    """One row per coded primary contrast (``eligible_primary == 1``)."""
    out = []
    for e in records or []:
        if not isinstance(e, dict):
            continue
        sid = _text(e.get("Study_ID"))
        for i, dv in enumerate(e.get("DV_Metrics") or []):
            if not isinstance(dv, dict) or int(_num(dv.get("eligible_primary")) or 0) != 1:
                continue
            value, metric, lo, hi = _original(dv)
            name = _text(dv.get("dv_name"))
            label = _text(dv.get("comparison_label"))
            gaps = []
            if value is None:
                gaps.append("original_metric_missing")
            if not _text(dv.get("source_location")):
                gaps.append("missing_source_location")
            if not _text(dv.get("source_quote")):
                gaps.append("missing_source_quote")
            p = next((_num(dv.get(k)) for k in ("p_val", "p_value", "pval", "p")
                      if _num(dv.get(k)) is not None), None)
            out.append({
                "contrast_id": f"{key}|{sid}|{name}|{label}",
                "study_id": sid, "dv_name": name, "comparison_label": label,
                "dv_domain": _domain(dv.get("dv_domain")),
                "contrast_type": dv.get("contrast_type"), "eligible_primary": 1,
                "original_value": value, "original_metric": metric,
                "original_ci_low": lo, "original_ci_high": hi, "original_p": p,
                "original_n1": _num(dv.get("n1i")), "original_n2": _num(dv.get("n2i")),
                "source_location": _text(dv.get("source_location")),
                "source_quote": _text(dv.get("source_quote")),
                "extraction_ref": f"Extraction/{key}.json#{sid}/DV_Metrics[{i}]",
                "_gaps": gaps,
            })
    seen = {}
    for r in out:
        base = r["contrast_id"]
        seen[base] = seen.get(base, 0) + 1
        if seen[base] > 1:
            r["contrast_id"] = f"{base}#{seen[base]}"
    return out


def _norm(s):
    return re.sub(r"\s+", " ", _text(s)).lower()


def _fact_value(s):
    """``"yi=0.1357"`` / ``"0.31"`` -> (number or None, decimals given)."""
    m = re.fullmatch(r"(?:[A-Za-z_' ]+=\s*)?([-+−]?\d+(?:\.(\d+))?)", _text(s))
    if not m:
        return None, 0
    return float(m.group(1).replace("−", "-")), len(m.group(2) or "")


def _match(result, facts, used):
    """The recorded check of one coded result: same outcome name, domain and value."""
    name = _norm(result["dv_name"])
    domain = result["dv_domain"].split(";")[0].strip().lower()
    for i, f in enumerate(facts):
        if i in used:
            continue
        label = _norm(f.get("contrast"))
        if label.endswith("..."):
            if not name.startswith(label[:-3].rstrip()):
                continue
        elif label != name:
            continue
        fdom = _norm(f.get("domain"))
        if fdom and domain and fdom not in (domain, "other"):
            continue
        value, places = _fact_value(f.get("coded_effect"))
        if value is not None and result["original_value"] is not None \
                and abs(value - result["original_value"]) > 0.51 * 10 ** -places:
            continue
        return i
    return None


def _gates(rule, domain):
    """Mirrors ``repro_dossier_lib._gates``."""
    apps = rule.get("applies_to") or []
    if not apps or "*" in apps:
        return True
    domain = (domain or "").split(";")[0].strip().lower()
    if any(p.startswith("domain:") and p.split(":", 1)[1].strip().lower() == domain
           for p in apps):
        return True
    return any(not p.startswith("domain:") for p in apps)


def exclusion_rules(rows):
    """``<Key> - exclusions.csv`` rows -> the dossier's rule shape."""
    out = []
    for r in rows or []:
        flag = _text(r.get("flag"))
        if not flag:
            continue
        applies = r.get("applies_to")
        if not isinstance(applies, list):
            applies = [p.strip() for p in re.split(r"[;|]", _text(applies)) if p.strip()]
        out.append({"flag": flag, "keep": _text(r.get("keep")), "applies_to": applies,
                    "reason": _text(r.get("reason"))})
    return out


def build_results(key, records, facts, rules):
    """The result rows of a study with no dossier.

    ``facts`` is the parsed ``repro_facts.json`` (or None).  Recorded checks that
    match no coded result are appended as ``orphan_reproduced_row``; no
    difference is computed, because the two sides need not share a scale."""
    facts = facts or {}
    checks = [f for f in (facts.get("domains") or []) if isinstance(f, dict)]
    used = set()
    rows = coded_results(key, records)

    def excl(domain):
        if not rules:
            return json.dumps({"rules": [], "note": "no author exclusion rules for this study"})
        return json.dumps({"rules": [dict(r, gates_this_domain=_gates(r, domain))
                                     for r in rules]}, ensure_ascii=False)

    def recomputed(f):
        twin = _text(f.get("recalc_twin"))
        value, _places = _fact_value(twin)
        shown = "" if value is not None or twin.upper() in ("", "NA", "N/A") else twin
        return value, shown

    for r in rows:
        i = _match(r, checks, used)
        f = checks[i] if i is not None else {}
        if i is not None:
            used.add(i)
        value, shown = recomputed(f)
        gaps = r.pop("_gaps")
        if i is None:
            gaps.append("no_reproduced_contrast_matched")
        r.update(reproduced_value=value, reproduced_text=shown, reproduced_metric="",
                 delta_abs=None, delta_rel=None, verdict=_text(f.get("verdict")),
                 verdict_basis="", check_note=_text(f.get("note")),
                 reproduced_source=_text(f.get("source")),
                 exclusions_applied_json=excl(r["dv_domain"]),
                 gaps_json=json.dumps(sorted(set(gaps))), how="{}")

    seen = {}
    for i, f in enumerate(checks):
        if i in used:
            continue
        value, shown = recomputed(f)
        verdict = _text(f.get("verdict"))
        if value is None and not shown and not verdict:
            continue
        name, domain = _text(f.get("contrast")), _text(f.get("domain"))
        base = f"{key}||{name}|{domain}"
        seen[base] = seen.get(base, 0) + 1
        original, _places = _fact_value(f.get("coded_effect"))
        rows.append({
            "contrast_id": base if seen[base] == 1 else f"{base}#{seen[base]}",
            "study_id": "", "dv_name": name, "dv_domain": domain,
            "original_value": original, "original_metric": "",
            "reproduced_value": value, "reproduced_text": shown, "verdict": verdict,
            "verdict_basis": "orphan_reproduced_row", "check_note": _text(f.get("note")),
            "reproduced_source": _text(f.get("source")),
            "exclusions_applied_json": excl(domain),
            "gaps_json": json.dumps(["no_original_coded"]), "how": "{}",
        })
    return rows


def annotate_results(rows, study_status):
    """Add ``plain`` / ``plain_note`` / ``extra`` to result rows (in place)."""
    for r in rows:
        override = _text(r.get("verdict_override"))
        raw = override or _text(r.get("verdict"))
        r["extra"] = _text(r.get("verdict_basis")) == "orphan_reproduced_row"
        if not override and study_status == "no_data" and plain_status(raw) == "reported_only":
            r["plain"], r["plain_note"] = "no_data", ""
        else:
            r["plain"], r["plain_note"] = plain_status(raw), verdict_note(raw)
    return rows


def count_results(rows):
    """Counts over annotated rows; "extra" rows are not coded results."""
    coded = [r for r in rows if not r.get("extra")]
    out = {s: sum(1 for r in coded if r.get("plain") == s) for s in STATUSES}
    out["total"] = len(coded)
    out["extra"] = len(rows) - len(coded)
    out["open"] = sum(1 for r in coded
                      if _text(r.get("gaps_json")) not in ("", "[]"))
    return out


def match_cells(markdown):
    """``{cell text: status}`` for the "Match?" columns of a report's tables."""
    out = {}
    col = None
    for line in (markdown or "").splitlines():
        t = line.strip()
        if not t.startswith("|"):
            col = None
            continue
        cells = [c.strip() for c in t.strip("|").split("|")]
        if col is None:
            col = next((i for i, c in enumerate(cells)
                        if c.strip("* ").lower().startswith("match")), -1)
            continue
        if 0 <= col < len(cells):
            raw = cells[col].replace("*", "").replace("`", "").strip()
            if raw and not set(raw) <= set(":- ") and \
                    raw.lower() not in ("n/a", "na", "-", "–", "—"):
                out[raw] = plain_status(raw, default="partial")
    return out
