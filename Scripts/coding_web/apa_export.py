"""APA 7th-edition (PRISMA-based) report assembly for the Coding Studio
analysis export.

The Flask app collects the data (``ctx``) with its own helpers and calls
``build_docx`` / ``build_markdown`` / ``prisma_png`` here.  This module has no
Flask or project imports, so it is safe to bundle in the packaged app; it only
needs ``python-docx`` (optional) and ``Pillow`` (for the PRISMA chart).
"""
import os
import re


# ---------------------------------------------------------------- PRISMA chart
def _font(size):
    from PIL import ImageFont
    for name in ("DejaVuSans.ttf", "arial.ttf", "segoeui.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except Exception:
            continue
    return ImageFont.load_default()


def prisma_png(counts, path):
    """Draw the PRISMA 2020 flow diagram (two-column layout, black and white).

    Left track: database/register searches.  Right track: records identified via
    other sources, with their own duplicate and title/abstract exclusions when
    there are any.  Full-text exclusion
    reasons are the named review criteria (criteria with n = 0 are omitted).
    The flow's excluded branch ("reports not included", PRISMA convention) is
    the coded-but-excluded-at-full-text box: coded papers carrying a
    full-text exclusion (``counts["coded_excluded"]``, with the criterion
    breakdown in ``counts["coded_excluded_reasons"]``) — a population the
    plain excluded-report panels do not list, because studies excluded at
    full text are still fully coded by design.
    """
    import math
    from PIL import Image, ImageDraw
    W = 1490
    img = Image.new("RGB", (W, 2400), "white")
    d = ImageDraw.Draw(img)
    f_title = _font(24)
    f_head = _font(19)
    f_box = _font(20)      # box headlines
    f_small = _font(18)    # other text (one size smaller)
    f_phase = _font(18)

    def wrap(text, font, maxw):
        out = []
        for para in str(text).split("\n"):
            words = [w for w in para.split(" ") if w]     # keeps "n\xa0=\xa05" together
            if not words:
                out.append("")
                continue
            cur = ""
            for w in words:
                t = (cur + " " + w).strip()
                if d.textlength(t, font=font) <= maxw:
                    cur = t
                else:
                    if cur:
                        out.append(cur)
                    cur = w
            if cur:
                out.append(cur)
        return out

    def box(x, y, w, h, text, font=f_box, thick=False):
        d.rectangle([x, y, x + w, y + h], outline="black", width=3 if thick else 2, fill="white")
        lines = wrap(text, font, w - 18)
        lh = font.size + 6
        cy = y + (h - len(lines) * lh) / 2
        for ln in lines:
            tw = d.textlength(ln, font=font)
            d.text((x + (w - tw) / 2, cy), ln, font=font, fill="black")
            cy += lh

    def panel_lines(w, items):
        return [wrap(f"{label} (n\xa0=\xa0{n:,})", f_small, w - 30)
                for label, n in items if n]

    def panel_h(ilines):
        return 18 + (f_box.size + 6) + sum(len(g) for g in ilines) * (f_small.size + 6)

    def draw_panel(x, y, w, title, ilines):
        h = panel_h(ilines)
        d.rectangle([x, y, x + w, y + h], outline="black", width=2, fill="white")
        d.text((x + 14, y + 9), title, font=f_box, fill="black")
        cy = y + 9 + f_box.size + 6
        for g in ilines:
            for ln in g:
                d.text((x + 24, cy), ln, font=f_small, fill="black")
                cy += f_small.size + 6
        return h

    def arrow(x1, y1, x2, y2):
        d.line([x1, y1, x2, y2], fill="black", width=2)
        ang = math.atan2(y2 - y1, x2 - x1)
        L, Wd = 14, 6
        p2 = (x2 - L * math.cos(ang) + Wd * math.sin(ang),
              y2 - L * math.sin(ang) - Wd * math.cos(ang))
        p3 = (x2 - L * math.cos(ang) - Wd * math.sin(ang),
              y2 - L * math.sin(ang) + Wd * math.cos(ang))
        d.polygon([(x2, y2), p2, p3], fill="black")

    def vtext(cx, cy, text, font):
        tmp = Image.new("RGBA", (1, 1))
        w = int(ImageDraw.Draw(tmp).textlength(text, font=font)) + 8
        h = font.size + 8
        timg = Image.new("RGBA", (w, h), (255, 255, 255, 0))
        ImageDraw.Draw(timg).text((4, 4), text, font=font, fill="black")
        timg = timg.rotate(90, expand=True)
        img.paste(timg, (int(cx - timg.width / 2), int(cy - timg.height / 2)), timg)

    def group_items(T):
        gg = T.get("excluded_groups") or {}
        return [(g, gg.get(g, 0)) for g in (counts.get("ft_groups") or [])]

    t = counts.get("tracks") or {}
    db = t.get("database") or {}
    oth = t.get("other") or {}
    included = counts.get("included", 0)

    d.text((28, 14), "PRISMA 2020 flow diagram", font=f_title, fill="black")

    # columns
    lx, bw = 40, 250
    px, pw = 300, 430
    ox, ow = 742, 360
    opx, opw = 1114, 370
    bh = 96
    cx = lx + bw // 2
    ocx = ox + ow // 2

    # ---- column headers ----
    hy, hh = 54, 48
    d.rectangle([lx, hy, px + pw, hy + hh], outline="black", width=2, fill="white")
    d.text((lx + 12, hy + 13), "Identification of studies via databases and registers",
           font=f_head, fill="black")
    d.rectangle([ox, hy, opx + opw, hy + hh], outline="black", width=2, fill="white")
    d.text((ox + 12, hy + 13), "Identification of studies via other methods",
           font=f_head, fill="black")

    # ---- panel text (measured before layout) ----
    ar_i = panel_lines(pw, [(k, v) for k, v in (db.get("abstract_reasons") or {}).items()])
    ft_i = panel_lines(pw, group_items(db))
    oft_i = panel_lines(opw, group_items(oth))
    # PRISMA 2020: duplicate RECORDS removed before screening (the count is
    # canonical, across both tracks).
    # duplicates and title/abstract exclusions are shown per track, so each
    # column's boxes add up
    dup_i = panel_lines(pw, [("Duplicate records removed",
                              db.get("records", 0) - db.get("identified", 0))])
    odup_i = panel_lines(opw, [("Duplicate records removed",
                                oth.get("records", 0) - oth.get("identified", 0))])
    oar_i = panel_lines(opw, list((oth.get("abstract_reasons") or {}).items()))
    other_screened = bool(oth.get("abstract_excluded"))

    src_lines = []
    for k, v in (oth.get("sources") or {}).items():
        src_lines += wrap(f"{k} (n\xa0=\xa0{v:,})", f_small, ow - 24)
    src_h = 16 + (f_box.size + 6) + len(src_lines) * (f_small.size + 6)

    y_id = 118
    y_scr = max(286, y_id + src_h + 30)
    y_assess = y_scr + max(bh, panel_h(ar_i), panel_h(oar_i) if other_screened else 0) + 36
    y_inc = y_assess + max(bh, panel_h(ft_i), panel_h(oft_i)) + 36

    # ---- left track ----
    # Records identified: master ROWS from database exports (the true record
    # count), not the deduplicated report count.
    box(lx, y_id, bw, bh, f"Records identified from databases\n(n = {db.get('records', 0):,})")
    box(lx, y_scr, bw, bh, f"Records screened\n(n = {db.get('screened', 0):,})")
    box(lx, y_assess, bw, bh, f"Reports assessed for eligibility\n(n = {db.get('assessed', 0):,})")
    arrow(cx, y_id + bh, cx, y_scr)
    arrow(cx, y_scr + bh, cx, y_assess)
    draw_panel(px, y_id, pw, "Records removed before screening", dup_i)
    arrow(lx + bw, y_id + bh // 2, px, y_id + bh // 2)
    draw_panel(px, y_scr, pw, "Records excluded", ar_i)
    arrow(lx + bw, y_scr + bh // 2, px, y_scr + bh // 2)
    draw_panel(px, y_assess, pw, "Reports excluded", ft_i)
    arrow(lx + bw, y_assess + bh // 2, px, y_assess + bh // 2)

    # ---- right track ----
    d.rectangle([ox, y_id, ox + ow, y_id + src_h], outline="black", width=2, fill="white")
    cy = y_id + 10
    head = "Records identified from"
    tw = d.textlength(head, font=f_box)
    d.text((ox + (ow - tw) / 2, cy), head, font=f_box, fill="black")
    cy += f_box.size + 6
    for ln in src_lines:
        tw = d.textlength(ln, font=f_small)
        d.text((ox + (ow - tw) / 2, cy), ln, font=f_small, fill="black")
        cy += f_small.size + 6
    if odup_i:
        draw_panel(opx, y_id, opw, "Records removed before screening", odup_i)
        arrow(ox + ow, y_id + 40, opx, y_id + 40)
    if other_screened:
        arrow(ocx, y_id + src_h, ocx, y_scr)
        box(ox, y_scr, ow, bh, f"Records screened\n(n = {oth.get('identified', 0):,})")
        draw_panel(opx, y_scr, opw, "Records excluded", oar_i)
        arrow(ox + ow, y_scr + bh // 2, opx, y_scr + bh // 2)
        arrow(ocx, y_scr + bh, ocx, y_assess)
    else:
        arrow(ocx, y_id + src_h, ocx, y_assess)
    box(ox, y_assess, ow, bh, f"Reports assessed for eligibility\n(n = {oth.get('assessed', 0):,})")
    draw_panel(opx, y_assess, opw, "Reports excluded", oft_i)
    arrow(ox + ow, y_assess + bh // 2, opx, y_assess + bh // 2)

    # ---- included (receives both tracks) ----
    arrow(cx, y_assess + bh, cx, y_inc)
    # PRISMA's "studies included in review" = screening-included REPORTS.
    # Coded papers beyond the included set are NOT a PRISMA population: the
    # excluded ones appear only as the flow's excluded branch below, and
    # nothing else is reported on the diagram (owner decision 2026-11-19:
    # the former "Also reported" note panel is not part of any PRISMA
    # specification and was removed).
    box(lx, y_inc, bw, bh, f"Studies included in review\n(n = {included:,})", thick=True)

    # ---- the flow's excluded branch: coded but excluded at full text ------
    # PRISMA convention ("reports not included", with reason): coded papers
    # carrying a full-text exclusion, with the criterion breakdown line.
    coded_excl = int(counts.get("coded_excluded", 0) or 0)
    excl_items = [(str(k), int(v)) for k, v in
                  (counts.get("coded_excluded_reasons") or {}).items() if int(v)]
    h_exc = 0
    if coded_excl or excl_items:
        title_lines = ["Coded but excluded at full text",
                       f"(n = {coded_excl:,})"]
        body_txt = " · ".join(f"{k} (n = {v:,})" for k, v in excl_items)
        body_lines = wrap(body_txt, f_small, pw - 30) if body_txt else []
        foot = ("(a paper can fail several criteria; "
                "the breakdown counts papers per criterion)")
        overlap = int((counts.get("coded_excluded_detail") or {})
                      .get("in_master_excluded_reports", 0) or 0)
        if overlap:
            foot += (f"\nOf these papers, {overlap:,} are among the reports excluded "
                     "above.")
        foot_lines = wrap(foot, f_small, pw - 30)
        h_exc = (14 + len(title_lines) * (f_box.size + 6)
                 + (len(body_lines) + len(foot_lines)) * (f_small.size + 6) + 12)
        d.rectangle([px, y_inc, px + pw, y_inc + h_exc],
                   outline="black", width=3, fill="white")
        cy = y_inc + 10
        for ln in title_lines:
            tw = d.textlength(ln, font=f_box)
            d.text((px + (pw - tw) / 2, cy), ln, font=f_box, fill="black")
            cy += f_box.size + 6
        for ln in body_lines + foot_lines:
            tw = d.textlength(ln, font=f_small)
            d.text((px + (pw - tw) / 2, cy), ln, font=f_small, fill="black")
            cy += f_small.size + 6
        # the branch off the assessment stage, beside the included box
        y_split = y_inc - 18          # below the tallest exclusion panel
        d.line([cx, y_split, px + pw // 2, y_split], fill="black", width=2)
        arrow(px + pw // 2, y_split, px + pw // 2, y_inc)

    # the other-methods track joins the included box; below the excluded branch
    # when there is one, so no connector runs through a box
    if h_exc:
        y_under = y_inc + max(bh, h_exc) + 22
        d.line([ocx, y_assess + bh, ocx, y_under], fill="black", width=2)
        d.line([ocx, y_under, cx, y_under], fill="black", width=2)
        arrow(cx, y_under, cx, y_inc + bh)
    else:
        d.line([ocx, y_assess + bh, ocx, y_inc + bh // 2], fill="black", width=2)
        arrow(ocx, y_inc + bh // 2, lx + bw, y_inc + bh // 2)

    # ---- note panels end here: no "Also reported" box ----
    # (removed 2026-11-19, owner decision: not part of any PRISMA
    #  specification.  Coded-but-excluded papers live in the excluded branch
    #  above and nowhere else on the diagram.)

    # ---- phase labels ----
    vtext(28, (hy + y_id + bh) // 2, "Identification", f_phase)
    vtext(28, (y_scr + y_assess + bh) // 2, "Screening", f_phase)
    vtext(28, y_inc + bh // 2, "Included", f_phase)

    used = y_inc + max(bh, h_exc) + 48
    img.crop((0, 0, W, min(2400, used))).save(path, "PNG")
    return path


# ---------------------------------------------------------------- APA typography
# Latin letters that stand for a statistic are italic (APA 7); Greek letters are
# not.  A letter counts as a statistic when an operator follows it.
_STAT = re.compile(
    r"(?<![A-Za-z0-9_])(?:"
    r"(?:p|k|t|Q|z|n|N|r|b|G|df|SE|SD|M)(?=(?:\([0-9,.]+\))?\s?(?:=|<|>)\s)"
    r"|t(?=\([Gk])|G(?= − 1)|k(?= − 2)|k(?=₀)"
    r"|p(?=-curve| values?\b)"
    r"|[IR](?=²))"
    r"|(?<=Cochran's )Q\b|(?<=derived from )t(?= or)|(?<=from t or )r\b"
    r"|z(?=\((?:HR|FAR)\))|(?<=nalysed )N\b"
    r"|(?<![A-Za-z])d(?=′)|(?<=\|)d(?=\|)"
    r"|(?<=Hedges' )g\b|(?<=Cohen's )d\b|(?<=Fisher )z\b")
_SYMBOL_HEADS = {"k", "p", "n", "t", "Q", "r", "SE", "df"}
_MINUS = re.compile(r"(?<![\w.–\-/])-(?=\.?\d)")


def runs(text, header=False):
    """``[(segment, italic)]`` of one string, with true minus signs."""
    text = _MINUS.sub("−", str(text))
    if header and text in _SYMBOL_HEADS:
        return [(text, True)]
    if header and text.startswith("k ("):
        return [("k", True), (text[1:], False)]
    out, last = [], 0
    for m in _STAT.finditer(text):
        if m.start() > last:
            out.append((text[last:m.start()], False))
        out.append((m.group(0), True))
        last = m.end()
    if last < len(text) or not out:
        out.append((text[last:], False))
    return out


def _marked(text):
    """``[(segment, italic)]`` of a string with ``*italic*`` spans (references)."""
    return [(seg, i % 2 == 1) for i, seg in enumerate(str(text).split("*")) if seg]


def _span(kind, numbers):
    if len(numbers) == 1:
        return f"{kind} {numbers[0]}"
    if len(numbers) == 2:
        return f"{kind}s {numbers[0]} and {numbers[1]}"
    return f"{kind}s {numbers[0]}–{numbers[-1]}"


def numbered(ctx):
    """``[(part, sections)]`` with table/figure numbers and their text callouts.

    APA 7 asks for every table and figure to be mentioned in the text.  ``ctx``
    is not changed, so both writers number alike.
    """
    table_no, figure_no = ctx.get("_table_no", 1), ctx.get("_figure_no", 1)
    parts = []
    for name, part in (("Method", ctx.get("methods", [])), ("Results", ctx.get("results", []))):
        sections = []
        for sec in part:
            tables = [dict(t, number=table_no + i) for i, t in enumerate(sec.get("tables", []))]
            table_no += len(tables)
            figures = [dict(f, number=figure_no + i)
                       for i, f in enumerate(sec.get("figures", []))]
            figure_no += len(figures)
            paragraphs = list(sec.get("paragraphs", []))
            refs = []
            if tables:
                refs.append(_span("Table", [t["number"] for t in tables]))
            if figures:
                refs.append(_span("Figure", [f["number"] for f in figures]))
            if refs:
                callout = f"See {' and '.join(refs)}."
                if paragraphs:
                    paragraphs[-1] = f"{paragraphs[-1]} {callout}"
                else:
                    paragraphs = [callout]
            sections.append({"heading": sec["heading"], "paragraphs": paragraphs,
                             "tables": tables, "figures": figures})
        parts.append((name, sections))
    return parts


# ---------------------------------------------------------------- docx helpers
def _docx():
    try:
        import docx
        from docx.shared import Pt, Inches
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        from docx.oxml.ns import qn
        from docx.oxml import OxmlElement
        return docx, Pt, Inches, WD_ALIGN_PARAGRAPH, qn, OxmlElement
    except Exception:
        return None


def _style_table(table):
    """APA-style table: rules above and below the header and at the end only."""
    from docx.oxml.ns import qn
    from docx.oxml import OxmlElement

    def set_border(el, edge, sz=8, color="000000"):
        tcPr = el.get_or_add_tcPr()
        borders = tcPr.find(qn("w:tcBorders"))
        if borders is None:
            borders = OxmlElement("w:tcBorders")
            tcPr.append(borders)
        b = borders.find(qn("w:" + edge))
        if b is None:
            b = OxmlElement("w:" + edge)
            borders.append(b)
        b.set(qn("w:val"), "single")
        b.set(qn("w:sz"), str(sz))
        b.set(qn("w:color"), color)

    for r_i, row in enumerate(table.rows):
        for cell in row.cells:
            if r_i == 0:
                set_border(cell._tc, "top")
                set_border(cell._tc, "bottom")
            if r_i == len(table.rows) - 1:
                set_border(cell._tc, "bottom")


def build_docx(ctx, path):
    d = _docx()
    if d is None:
        return None
    docx, Pt, Inches, WD_ALIGN_PARAGRAPH, qn, OxmlElement = d
    doc = docx.Document()
    style = doc.styles["Normal"]
    style.font.name = "Times New Roman"
    style.font.size = Pt(12)
    style.paragraph_format.line_spacing = 2.0          # APA 7: double-spaced,
    style.paragraph_format.space_after = Pt(0)         # flush left, ragged right
    style.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.LEFT
    try:
        rpr = style.element.get_or_add_rPr()
        rf = rpr.find(qn("w:rFonts"))
        if rf is None:
            rf = OxmlElement("w:rFonts")
            rpr.append(rf)
        rf.set(qn("w:ascii"), "Times New Roman")
        rf.set(qn("w:hAnsi"), "Times New Roman")
    except Exception:
        pass

    # APA 7: page number flush right in the header
    head_p = doc.sections[0].header.paragraphs[0]
    head_p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    page = OxmlElement("w:fldSimple")
    page.set(qn("w:instr"), "PAGE")
    head_p._p.append(page)

    def add(p, pieces, italic=False, bold=False, size=None):
        for text, ital in pieces:
            r = p.add_run(text)
            r.italic = italic != ital if italic else ital
            r.bold = bold
            if size:
                r.font.size = Pt(size)
        return p

    def keep_next(p):
        """Word 'keep with next': do not break before the following paragraph/table."""
        p.paragraph_format.keep_with_next = True

    def no_split(table):
        """Prevent a table row from splitting across a page boundary."""
        for row in table.rows:
            trPr = row._tr.get_or_add_trPr()
            if trPr.find(qn("w:cantSplit")) is None:
                trPr.append(OxmlElement("w:cantSplit"))

    def h(level, text):
        p = add(doc.add_paragraph(), runs(text), bold=True)
        p.alignment = (WD_ALIGN_PARAGRAPH.CENTER if level == 1
                       else WD_ALIGN_PARAGRAPH.LEFT)
        keep_next(p)
        return p

    def para(text):
        p = add(doc.add_paragraph(), runs(text))
        p.paragraph_format.first_line_indent = Inches(0.5)
        return p

    def note_block(note):
        p = doc.add_paragraph()
        p.add_run("Note. ").italic = True
        add(p, runs(note))

    def caption(kind, number, title):
        p = doc.add_paragraph()
        p.add_run(f"{kind} {number}").bold = True
        p2 = add(doc.add_paragraph(), runs(title), italic=True)
        keep_next(p)
        keep_next(p2)

    def table_block(tb):
        caption("Table", tb["number"], tb["title"])
        cols = [str(c) for c in tb["columns"]]
        t = doc.add_table(rows=1 + len(tb["rows"]), cols=len(cols))
        grid = [[(c, True) for c in cols]] + [
            [("" if row.get(c) is None else row.get(c), False) for c in cols]
            for row in tb["rows"]]
        for row, values in zip(t.rows, grid):
            for cell, (value, header) in zip(row.cells, values):
                pp = cell.paragraphs[0]
                pp.paragraph_format.line_spacing = 1.0
                add(pp, runs(value, header=header), size=10)
        _style_table(t)
        no_split(t)
        # column widths follow the longest cell: short (numeric) columns keep what
        # they need at 10 pt, the long ones share the rest of the 6.5 in column
        longest = [max(len(str(row[j][0])) for row in grid) for j in range(len(cols))]
        need = [min(n, 40) * 0.075 + 0.17 for n in longest]
        wide = sum(w for n, w in zip(longest, need) if n > 16)
        narrow = sum(need) - wide
        if sum(need) <= 6.5 or not wide:
            widths = [w * 6.5 / sum(need) for w in need]
        else:
            share = max(6.5 - narrow, 1.0) / wide
            widths = [w * share if n > 16 else w for n, w in zip(longest, need)]
            widths = [w * 6.5 / sum(widths) for w in widths]
        t.autofit = False
        for j, (column, inches) in enumerate(zip(t.columns, widths)):
            width = int(Inches(1) * inches)
            column.width = width
            for cell in t.columns[j].cells:
                cell.width = width
        if tb.get("note"):
            for cell in t.rows[-1].cells:
                for pp in cell.paragraphs:
                    keep_next(pp)
            note_block(tb["note"])
        else:
            doc.add_paragraph()          # a blank line before what follows

    def figure_block(fig):
        """APA figure: bold number, italic title above the image, note below.

        The picture is set to the text-column width and then clamped to the
        usable page height, so a tall per-moderator forest is scaled down instead
        of running past the bottom margin.  A picture that cannot be read is
        skipped (the caption stays); one broken image must not take the whole
        export down.
        """
        caption("Figure", fig["number"], fig.get("title", ""))
        if fig.get("path") and os.path.exists(fig["path"]):
            try:
                pic = doc.add_picture(fig["path"], width=Inches(6.4))
                doc.paragraphs[-1].paragraph_format.line_spacing = 1.0
                max_h = Inches(7.8)
                if pic.height and pic.height > max_h:
                    ratio = max_h / pic.height
                    pic.width = int(pic.width * ratio)
                    pic.height = int(pic.height * ratio)
            except Exception:
                pass
        if fig.get("note"):
            note_block(fig["note"])

    title = add(doc.add_paragraph(), runs(ctx.get("title", "Methods and Results")), bold=True)
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    for name, sections in numbered(ctx):
        h(1, name)
        for sec in sections:
            h(2, sec["heading"])
            for text in sec["paragraphs"]:
                para(text)
            for tb in sec["tables"]:
                table_block(tb)
            for fig in sec["figures"]:
                figure_block(fig)
    if ctx.get("references"):
        doc.add_page_break()
        h(1, "References")
        for ref in ctx["references"]:
            p = add(doc.add_paragraph(), _marked(ref))
            p.paragraph_format.left_indent = Inches(0.5)
            p.paragraph_format.first_line_indent = Inches(-0.5)

    doc.save(path)
    return path


# ---------------------------------------------------------------- markdown
def _md(text, header=False):
    return "".join(f"*{seg}*" if italic else seg for seg, italic in runs(text, header=header))


def _md_row(values, header=False):
    return "| " + " | ".join(
        _md("" if v is None else v, header=header).replace("|", "\\|") for v in values) + " |"


def build_markdown(ctx):
    lines = [f"# {ctx.get('title', 'Methods and Results')}", "",
             f"*Generated {ctx.get('generated', '')}.*", ""]
    for name, sections in numbered(ctx):
        lines += [f"## {name}", ""]
        for sec in sections:
            lines += [f"### {sec['heading']}", ""]
            for text in sec["paragraphs"]:
                lines += [_md(text), ""]
            for tb in sec["tables"]:
                cols = [str(c) for c in tb["columns"]]
                lines += [f"**Table {tb['number']}**", "", f"*{tb['title']}*", "",
                          _md_row(cols, header=True),
                          "| " + " | ".join("---" for _ in cols) + " |"]
                lines += [_md_row([row.get(c) for c in cols]) for row in tb["rows"]]
                lines.append("")
                if tb.get("note"):
                    lines += [f"*Note.* {_md(tb['note'])}", ""]
            for fig in sec["figures"]:
                # the file name only: a report must not carry local folder paths
                lines += [f"**Figure {fig['number']}**", "",
                          f"*{fig.get('title', 'Figure')}*", "",
                          f"[Image: {os.path.basename(fig.get('path') or '')} "
                          "(included in the Word version)]", ""]
                if fig.get("note"):
                    lines += [f"*Note.* {_md(fig['note'])}", ""]
    if ctx.get("references"):
        lines += ["## References", ""]
        for ref in ctx["references"]:
            lines += [ref, ""]
    return "\n".join(lines)
