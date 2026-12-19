"""One forest-plot layout and one set of human labels for every figure the app shows.

The saved figures (``figures.py``, ``analysis_multiverse_meta.py``,
``analysis_multiverse_sdt.py``) and the app's own pictures used to draw their forests
by hand: raw keys (``domain:attitude_policy``, ``post_all``, ``warning_labels``) as row
names, ``k=`` text laid over the row names, a title that floated far above a tall plot.
This module is the single place that fixes those:

* **Labels** are paper-ready: :func:`domain_label`, :func:`spec_label`,
  :func:`intervention_label` and :func:`human` map a token to the same words the
  tables use ("Credibility", "Sharing intention", "Warning / fact-check labels").
  A token nobody mapped is still readable (underscores out, first letter up) and is
  never shown as ``domain:...`` or ``post_all``.
* **Layout** never overlaps: row names are wrapped to at most two lines and cut with an
  ellipsis after that; the estimates ("0.35 [0.31, 0.39]  k = 902") sit in a column of
  their own on the right, as tick labels of a secondary axis, so no text is drawn over
  another; the figure's height follows the number of rows; the title and a smaller
  subtitle are part of the constrained layout, so they never touch the axes.

``matplotlib`` is only imported inside the drawing functions: the label helpers work
without it.
"""
from __future__ import annotations

import math
import re
import textwrap

C_GREY = "#4d4d4d"
C_ACCENT = "#1f5fa8"
C_WARN = "#b2182b"

LAYER_LABEL = {"meta": "Reported effects",
               "sdt": "Signal detection (discrimination)",
               "both": ""}

DOMAIN_LABEL = {
    # 2026-09-19: ``belief_accuracy`` was merged into ``credibility`` (PI decision).
    "credibility": "Credibility",
    "belief_accuracy": "Credibility",
    "sharing_intention": "Sharing intention",
    "technique_recognition": "Technique recognition",
    "attitude_policy": "Attitude / policy",
    "search_behavior": "Search behavior",
    "trust": "Trust",
    "media_literacy_attitudes": "Media-literacy attitudes",
    "critical_thinking": "Critical thinking",
    "information_overload": "Information overload",
    "echo_chamber": "Echo chamber",
    "general_transfer": "General transfer",
    "confidence": "Confidence",
    "other": "Other",
}

SPEC_LABEL = {
    "did_all": "Pretest-corrected difference (DiD), all outcomes",
    "did_cred": "Pretest-corrected difference (DiD), credibility",
    "post_all": "Posttest, all outcomes",
    "post_cred": "Posttest, credibility",
    "persistence_all": "Follow-up (persistence), all outcomes",
    "persistence_cred": "Follow-up (persistence), credibility",
    "didpost_all": "Pretest-corrected where possible, all outcomes",
    "didpost_cred": "Pretest-corrected where possible, credibility",
    "fupost_all": "Follow-up where available, all outcomes",
    "fupost_cred": "Follow-up where available, credibility",
    "fudidpost_all": "Follow-up, else pretest-corrected, all outcomes",
    "fudidpost_cred": "Follow-up, else pretest-corrected, credibility",
}

SPEC_SHORT = {
    "did_all": "DiD - all outcomes",
    "did_cred": "DiD - credibility",
    "post_all": "Posttest - all outcomes",
    "post_cred": "Posttest - credibility",
    "persistence_all": "Follow-up - all outcomes",
    "persistence_cred": "Follow-up - credibility",
    "didpost_all": "DiD where possible - all outcomes",
    "didpost_cred": "DiD where possible - credibility",
    "fupost_all": "Follow-up where available - all outcomes",
    "fupost_cred": "Follow-up where available - credibility",
    "fudidpost_all": "Follow-up else DiD - all outcomes",
    "fudidpost_cred": "Follow-up else DiD - credibility",
}

INTERVENTION_LABEL = {
    "accuracy_nudge": "Accuracy prompt",
    "accuracy_prompts": "Accuracy prompt",
    "community_correction": "Community correction",
    "correction": "Correction",
    "credibility_labels": "Credibility labels",
    "debunking": "Debunking",
    "debunking_and_rebuttals": "Debunking / rebuttals",
    "fact_checking_training": "Fact-checking training",
    "friction": "Friction",
    "generic": "Generic / umbrella",
    "inoculation": "Inoculation / prebunking",
    "lateral_reading": "Lateral reading",
    "media_literacy": "Media literacy",
    "media_literacy_tips": "Media-literacy tips",
    "mix": "Multi-component",
    "none": "No intervention",
    "openmindedness_intervention": "Open-mindedness",
    "other": "Other",
    "platform_exposure_reduction": "Platform exposure reduction",
    "prebunking_warning": "Prebunking warning",
    "social_norms": "Social norms",
    "source_credibility_labels": "Source-credibility labels",
    "sourcing": "Sourcing",
    "verification": "Verification",
    "warning_and_fact_checking_labels": "Warning / fact-check labels",
    "warning_labels": "Warning labels",
}

EXCLUSIONS_LABEL = {"on": "Author exclusions applied", "off": "Author exclusions ignored",
                    "ON": "Author exclusions applied", "OFF": "Author exclusions ignored"}

DATA_LABEL = {"data_available": "Primary data available", "paper_only": "Paper only"}

_WORDS = {"sd": "SD", "weird": "WEIRD", "n": "N", "icap": "ICAP", "dv": "outcome",
          "sdt": "SDT", "did": "DiD", "rve": "RVE", "dl": "DL", "ci": "CI"}


def human(token) -> str:
    """``warning_labels`` -> ``Warning labels``; a mapped token gets its table label."""
    s = str(token if token is not None else "").strip()
    if not s:
        return ""
    for table in (DOMAIN_LABEL, SPEC_SHORT, INTERVENTION_LABEL, DATA_LABEL, EXCLUSIONS_LABEL):
        if s in table:
            return table[s]
    if ":" in s and re.match(r"^[a-z]+:[a-z0-9_]+$", s):      # ``domain:trust``
        s = s.split(":", 1)[1]
        return human(s)
    s = re.sub(r"[_\s]+", " ", s).strip()
    s = " ".join(_WORDS.get(w.lower(), w) for w in s.split(" "))
    return s[:1].upper() + s[1:]


def group_label(token) -> str:
    """Row names of the pipeline's pooled tables: ``overall``, ``domain:trust``,
    ``ON | domain:trust`` (read as "Author exclusions applied · Trust")."""
    s = str(token if token is not None else "").strip()
    if " | " in s:
        return " · ".join(group_label(p) for p in s.split(" | "))
    if s.lower() in ("overall", "all"):
        return "All contrasts"
    return human(s)


def domain_label(domain) -> str:
    return human(str(domain).split(":", 1)[-1]) if domain is not None else ""


def spec_label(spec, short: bool = False) -> str:
    table = SPEC_SHORT if short else SPEC_LABEL
    s = str(spec or "")
    return table.get(s) or SPEC_LABEL.get(s) or human(s)


def intervention_label(value) -> str:
    """One type, a list of types or a ``", "``-joined combination, as the tables spell it."""
    if isinstance(value, (list, tuple, set)):
        out = []
        for v in value:
            lab = intervention_label(v)
            if lab and lab not in out:
                out.append(lab)
        return ", ".join(out)
    s = str(value if value is not None else "").strip()
    if not s:
        return "Unclassified"
    if s in INTERVENTION_LABEL:
        return INTERVENTION_LABEL[s]
    if "," in s:
        return intervention_label([p.strip() for p in s.split(",") if p.strip()])
    return human(s)


def layer_label(layer) -> str:
    return LAYER_LABEL.get(str(layer or ""), human(layer))


def wrap_label(text, width: int = 34, max_lines: int = 2) -> str:
    """Wrap a row name to ``max_lines`` lines of about ``width`` characters, then cut with ``…``."""
    s = " ".join(str(text if text is not None else "").split())
    if len(s) <= width:
        return s
    lines = textwrap.wrap(s, width=width, break_long_words=True, break_on_hyphens=False)
    if len(lines) <= max_lines:
        return "\n".join(lines)
    kept = lines[:max_lines]
    last = kept[-1]
    kept[-1] = (last[: max(1, width - 1)].rstrip() + "…")
    return "\n".join(kept)


def wrap_title(text, width: int = 78) -> str:
    """Wrap each line of ``text`` to ``width`` characters; existing line breaks are kept."""
    out = []
    for line in str(text or "").split("\n"):
        out += textwrap.wrap(" ".join(line.split()), width=width) or [""]
    return "\n".join(out).strip("\n")


def _finite(x) -> bool:
    try:
        return math.isfinite(float(x))
    except (TypeError, ValueError):
        return False


def _num(x, d: int = 2) -> str:
    out = f"{float(x):.{d}f}"
    return out.replace("-0.00", "0.00") if float(out) == 0 else out


def value_text(est, lo, hi, k=None, n=None, d: int = 2) -> str:
    """``0.35 [0.31, 0.39]  k = 902`` (the column right of the plot)."""
    if not _finite(est):
        return ""
    text = f"{_num(est, d)} [{_num(lo, d)}, {_num(hi, d)}]" if _finite(lo) and _finite(hi) \
        else _num(est, d)
    if k not in (None, ""):
        try:
            text += f"   k = {int(float(k)):,}"
        except (TypeError, ValueError):
            pass
    return text


# --------------------------------------------------------------------------- drawing
def _pyplot():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    return plt


def row_lines(items, wrap_width: int = 34, max_lines: int = 2) -> int:
    """Total text lines of the (wrapped) row names: the figure height follows it."""
    return sum(wrap_label(it[0], wrap_width, max_lines).count("\n") + 1 for it in items)


def figure_size(items, overall=None, width: float = 7.4, wrap_width: int = 34,
                max_lines: int = 2, title_lines: int = 1):
    """``(width, height)`` in inches for a forest of ``items`` rows."""
    lines = row_lines(items, wrap_width, max_lines)
    rows = len(items)
    height = 1.15 + 0.17 * lines + 0.19 * rows + (0.5 if overall else 0.0) + 0.2 * (title_lines - 1)
    return width, max(2.2, height)


def draw_forest(ax, items, overall=None, xlabel="Effect (95% CI)", title="", ref=0.0,
                wrap_width: int = 34, max_lines: int = 2, values: bool = True,
                label_size: float = 8, value_size: float = 7.5, colors=None,
                title_size: float = 9):
    """Draw ``items`` on ``ax``.

    ``items`` are ``(label, est, lo, hi, k)`` tuples (``k`` may be ``None``); a row whose
    estimate is not finite is skipped.  ``overall`` is a dict with ``est lo hi k`` and
    ``label`` (default "All contrasts"): a diamond below the rows.  ``colors`` maps a row
    index to a colour.  The estimates are written as the tick labels of a secondary axis
    on the right, so nothing is laid over the row names.
    """
    rows = [it for it in items if _finite(it[1])]
    n = len(rows)
    ys = list(range(n))[::-1]
    xs = []
    for idx, ((label, est, lo, hi, *_rest), y) in enumerate(zip(rows, ys)):
        lo_ = float(lo) if _finite(lo) else float(est)
        hi_ = float(hi) if _finite(hi) else float(est)
        xs += [lo_, hi_]
        color = (colors or {}).get(idx, C_ACCENT)
        ax.plot([lo_, hi_], [y, y], color=C_GREY, lw=1.3, solid_capstyle="butt", zorder=2)
        for cap in (lo_, hi_):
            ax.plot([cap, cap], [y - 0.16, y + 0.16], color=C_GREY, lw=1.1, zorder=2)
        ax.plot([float(est)], [y], "o", color=color, ms=5.2, zorder=3)
    tick_y = list(ys)
    tick_names = [wrap_label(r[0], wrap_width, max_lines) for r in rows]
    right = [value_text(r[1], r[2], r[3], r[4] if len(r) > 4 else None) for r in rows]
    y0 = None
    if overall is not None and _finite(overall.get("est")):
        y0 = -1.5
        lo_ = float(overall["lo"]) if _finite(overall.get("lo")) else float(overall["est"])
        hi_ = float(overall["hi"]) if _finite(overall.get("hi")) else float(overall["est"])
        xs += [lo_, hi_]
        ax.plot([lo_, hi_], [y0, y0], color=C_WARN, lw=1.6, solid_capstyle="butt", zorder=2)
        ax.plot([float(overall["est"])], [y0], "D", color=C_WARN, ms=7, zorder=3)
        ax.axhline(-0.75, color="#cfcfcf", lw=0.7, zorder=1)
        tick_y.append(y0)
        tick_names.append(wrap_label(overall.get("label") or "All contrasts", wrap_width, max_lines))
        right.append(value_text(overall["est"], overall.get("lo"), overall.get("hi"), overall.get("k")))
    ax.set_yticks(tick_y)
    ax.set_yticklabels(tick_names, fontsize=label_size)
    ax.tick_params(axis="y", length=0)
    ax.tick_params(axis="x", labelsize=7.5)
    ax.axvline(ref, color="black", lw=0.8, ls="--", zorder=1)
    ax.grid(axis="x", alpha=0.25, zorder=0)
    ax.set_ylim((y0 - 0.9) if y0 is not None else -0.9, max(n - 0.1, 0.9))
    if xs:
        lo_x, hi_x = min(xs + [ref]), max(xs + [ref])
        pad = 0.06 * (hi_x - lo_x or 1.0)
        ax.set_xlim(lo_x - pad, hi_x + pad)
    if values and tick_y:
        sec = ax.secondary_yaxis("right")
        sec.set_yticks(tick_y)
        sec.set_yticklabels(right, fontsize=value_size, color="#333333")
        sec.tick_params(length=0)
        for spine in sec.spines.values():
            spine.set_visible(False)
    ax.set_xlabel(xlabel, fontsize=8.5)
    if title:
        ax.set_title(wrap_title(title, 60), fontsize=title_size, loc="left")
    return rows


def forest_figure(items, overall=None, title="", subtitle="", xlabel="Effect (95% CI)",
                  ref=0.0, width: float = 7.4, wrap_width: int = 34, max_lines: int = 2,
                  panel_title="", values: bool = True, colors=None):
    """A figure with one forest panel, a title and a smaller subtitle (never over the axes)."""
    plt = _pyplot()
    title_lines = (str(title).count("\n") + 1) if title else 1
    w, h = figure_size([it for it in items if _finite(it[1])], overall, width, wrap_width,
                       max_lines, title_lines + (1 if subtitle else 0))
    fig, ax = plt.subplots(figsize=(w, h), constrained_layout=True)
    draw_forest(ax, items, overall, xlabel=xlabel, title=panel_title, ref=ref,
                wrap_width=wrap_width, max_lines=max_lines, values=values, colors=colors)
    if title:
        fig.suptitle(wrap_title(title, 80), fontsize=11, fontweight="bold", x=0.01, ha="left")
    if subtitle:
        # smaller grey line directly under the title, inside the layout
        ax.set_title(wrap_title(subtitle, 96) + (("\n" + ax.get_title()) if ax.get_title() else ""),
                     fontsize=8, color="#555555", loc="left", pad=6)
    return fig


def title_line(layer, spec, k=None, est=None, lo=None, hi=None, extra="", n_studies=None,
               estimator=""):
    """``(title, subtitle)`` of a forest in words: question and layer, then the numbers."""
    lay = layer_label(layer)
    title = spec_label(spec) + (f" · {lay}" if lay else "")
    parts = []
    if k not in (None, ""):
        try:
            parts.append(f"{int(float(k)):,} contrasts")
        except (TypeError, ValueError):
            pass
    if n_studies not in (None, ""):
        try:
            parts.append(f"{int(float(n_studies)):,} studies")
        except (TypeError, ValueError):
            pass
    if _finite(est):
        ci = f" [{_num(lo, 2)}, {_num(hi, 2)}]" if _finite(lo) and _finite(hi) else ""
        parts.append(f"{estimator + ' ' if estimator else 'pooled '}{_num(est, 2)}{ci}")
    if extra:
        parts.append(extra)
    return title, " · ".join(parts)


def save_figure(fig, outdir, name, formats=("png", "pdf"), dpi: int = 300):
    import os
    plt = _pyplot()
    os.makedirs(outdir, exist_ok=True)
    paths = []
    for ext in formats:
        path = os.path.join(outdir, f"{name}.{ext}")
        fig.savefig(path, dpi=dpi, bbox_inches="tight")
        paths.append(path)
    plt.close(fig)
    return paths
