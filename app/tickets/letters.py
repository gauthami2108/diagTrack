"""
HR letters: fill a template with an employee's details and produce the same letter as HTML (preview), PDF and Word.

Template wording is plain text with a few conventions (shown to the person editing it):
    blank line         new paragraph             # Heading         a heading line
    - item             bullet                    1. item           numbered line
    **bold**           bold text                 {{name}}          a value from the record or the form
    {{breakup_table}}  the salary breakup table  {{acceptance}}    the employee's acceptance block
    {{page_break}}     start a new page         {{signature}}     the signatory block
If the wording has no {{signature}}, the signatory block is added before the acceptance block (or at the end).
"""
import io
import re
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from html import escape

from django.utils.safestring import mark_safe

MARKERS = {"breakup_table", "acceptance", "page_break", "signature"}
PLACEHOLDER = re.compile(r"\{\{\s*([a-z_]+)\s*\}\}")

# letter kind -> (reference code, extra fields (key, label, type, default), has a salary breakup)
KINDS = {
    "appointment": ("APT", [
        ("reporting_to", "Reporting to", "text", ""),
        ("probation_months", "Probation period (months)", "int", "6"),
        ("notice_days", "Notice period (days)", "int", "30"),
        ("working_hours", "Working hours", "text", "9:00 am to 6:00 pm, Monday to Saturday")], True),
    "confirmation": ("CNF", [("confirmation_date", "Confirmed with effect from", "date", "")], False),
    "increment": ("INC", [("effective_date", "Increment effective from", "date", ""),
                          ("previous_ctc", "Previous annual salary (INR)", "money", "")], True),
    "experience": ("EXP", [("last_working_day", "Last working day", "date", "")], False),
    "relieving": ("REL", [("last_working_day", "Last working day", "date", ""),
                          ("resignation_date", "Date of resignation", "date", "")], False),
}

PLACEHOLDER_HELP = [
    ("name", "Full name"), ("name_with_title", "Mr. or Ms. and the full name"), ("title", "Mr. or Ms."),
    ("first_name", "First name"), ("employee_id", "Employee ID"), ("position", "Position or title"),
    ("department", "Department"), ("work_location", "Work location (centre)"), ("employee_type", "Employee type"),
    ("address", "Home address"), ("date_of_joining", "Date hired"), ("annual_ctc", "Annual salary, for example Rs. 6,00,000/-"),
    ("annual_ctc_words", "Annual salary in words"), ("monthly_ctc", "Monthly salary"),
    ("previous_ctc", "Previous annual salary (increment letters)"), ("letter_date", "Date of the letter"),
    ("reference", "Reference number"), ("org_name", "Organisation name"), ("signatory_name", "Signatory's name"),
    ("signatory_designation", "Signatory's designation"), ("reporting_to", "Reporting to (appointment)"),
    ("probation_months", "Probation in months (appointment)"), ("notice_days", "Notice period in days (appointment)"),
    ("working_hours", "Working hours (appointment)"), ("confirmation_date", "Confirmation date (confirmation)"),
    ("effective_date", "Effective date (increment)"), ("last_working_day", "Last working day (experience, relieving)"),
    ("resignation_date", "Date of resignation (relieving)"),
]


# --------------------------------------------------------------------------
# Money and dates
# --------------------------------------------------------------------------
def money(v):
    """Decimal from text such as '6,00,000' or 'Rs. 600000'. Raises ValueError."""
    t = re.sub(r"(?i)rs\.?|inr|₹|,|/-|\s", "", str(v))
    try:
        d = Decimal(t)
    except InvalidOperation:
        raise ValueError("Enter an amount as a number.")
    if d < 0:
        raise ValueError("An amount cannot be negative.")
    return d.quantize(Decimal("1"), rounding=ROUND_HALF_UP)


def inr(v):
    """Indian digit grouping: 600000 becomes 6,00,000."""
    n = int(Decimal(v).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    s = str(abs(n))
    head, tail = s[:-3], s[-3:]
    if head:
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        s = ",".join(parts) + "," + tail
    return ("-" if n < 0 else "") + s


ONES = ("Zero One Two Three Four Five Six Seven Eight Nine Ten Eleven Twelve Thirteen Fourteen Fifteen Sixteen "
        "Seventeen Eighteen Nineteen").split()
TENS = "Twenty Thirty Forty Fifty Sixty Seventy Eighty Ninety".split()


def _below_100(n):
    return ONES[n] if n < 20 else TENS[n // 10 - 2] + (" " + ONES[n % 10] if n % 10 else "")


def _below_1000(n):
    out = []
    if n >= 100:
        out.append(ONES[n // 100] + " Hundred")
        n %= 100
    if n:
        out.append(_below_100(n))
    return " ".join(out)


def words(v):
    """Rupees in words, Indian system: 650000 becomes 'Rupees Six Lakh Fifty Thousand Only'."""
    n = int(Decimal(v).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    if n == 0:
        return "Rupees Zero Only"
    out = []
    for size, name in ((10 ** 7, "Crore"), (10 ** 5, "Lakh"), (1000, "Thousand")):
        if n >= size:
            out.append(_below_1000(n // size) + " " + name)
            n %= size
    if n:
        out.append(_below_1000(n))
    return "Rupees " + " ".join(out) + " Only"


def fmt_date(d):
    return d.strftime("%d %B %Y").lstrip("0") if isinstance(d, date) else ""


def parse_date(text):
    from datetime import datetime
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(str(text).strip(), fmt).date()
        except ValueError:
            pass
    raise ValueError("Enter a valid date.")


# --------------------------------------------------------------------------
# Salary breakup
# --------------------------------------------------------------------------
def parse_components(text):
    """[(name, percent or None)] from lines 'Basic | 50'. At most one line may leave the percent empty."""
    out = []
    for line in (text or "").splitlines():
        if not line.strip():
            continue
        name, _, pct = line.partition("|")
        pct = pct.strip().rstrip("%")
        out.append((name.strip(), Decimal(pct) if pct else None))
    return [(n, p) for n, p in out if n]


def default_breakup(components, ctc):
    """Annual amounts for each component: percentages of the annual salary, the balance on the empty one."""
    rows, used = [], Decimal(0)
    for name, pct in components:
        if pct is not None:
            amt = (ctc * pct / 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
            used += amt
            rows.append([name, amt])
        else:
            rows.append([name, None])
    balance = ctc - used
    for r in rows:
        if r[1] is None:
            r[1] = balance
            balance = Decimal(0)
    return [[n, a] for n, a in rows]


# --------------------------------------------------------------------------
# Filling the template
# --------------------------------------------------------------------------
def build_context(emp, setup, org_name, kind, letter_date, reference, fields, ctc):
    ctc = Decimal(ctc) if ctc is not None else None
    title = {"Female": "Ms.", "Male": "Mr."}.get(emp.gender, "")
    ctx = {
        "name": emp.full_name, "title": title, "name_with_title": f"{title} {emp.full_name}".strip(),
        "first_name": emp.first_name, "employee_id": emp.employee_id, "position": emp.position.name,
        "department": emp.department.name, "work_location": emp.work_location.name,
        "employee_type": emp.employee_type.name if emp.employee_type_id else "",
        "address": emp.complete_address, "date_of_joining": fmt_date(emp.date_hired),
        "letter_date": fmt_date(letter_date), "reference": reference or "",
        "org_name": org_name, "signatory_name": setup.signatory_name,
        "signatory_designation": setup.signatory_designation,
        "annual_ctc": f"Rs. {inr(ctc)}/-" if ctc is not None else "",
        "annual_ctc_words": words(ctc) if ctc is not None else "",
        "monthly_ctc": f"Rs. {inr(ctc / 12)}/-" if ctc is not None else "",
    }
    allowed = {k for k, _, _, _ in KINDS[kind][1]}
    for key, _, typ, _ in KINDS[kind][1]:
        v = fields.get(key, "")
        if typ == "date" and v:
            v = fmt_date(parse_date(v))
        elif typ == "money" and v:
            v = f"Rs. {inr(money(v))}/-"
        ctx[key] = str(v)
    return ctx, allowed


def fill(text, ctx, allowed_kind_fields):
    """Returns (filled text, unknown placeholder names, names that are empty)."""
    unknown, empty = [], []
    known_extra = {k for k, _ in PLACEHOLDER_HELP}

    def sub(m):
        name = m.group(1)
        if name in MARKERS:
            return m.group(0)
        if name not in ctx:
            if name in known_extra and name not in ctx:
                unknown.append(name)  # a field that belongs to a different kind of letter
            else:
                unknown.append(name)
            return m.group(0)
        if ctx[name] == "":
            empty.append(name)
        return ctx[name]

    return PLACEHOLDER.sub(sub, text or ""), sorted(set(unknown)), sorted(set(empty))


# --------------------------------------------------------------------------
# Blocks
# --------------------------------------------------------------------------
def parse_blocks(text):
    """[("h", text) | ("p", text) | ("li", text) | ("ol", text) | ("marker", name)]"""
    blocks = []
    for chunk in re.split(r"\n\s*\n", text.strip()):
        lines = [ln.rstrip() for ln in chunk.strip("\n").split("\n") if ln.strip()]
        para = []

        def flush():
            if para:
                blocks.append(("p", "\n".join(para)))
                para.clear()

        for ln in lines:
            s = ln.strip()
            m = PLACEHOLDER.fullmatch(s)
            if m and m.group(1) in MARKERS:
                flush()
                blocks.append(("marker", m.group(1)))
            elif s.startswith("# "):
                flush()
                blocks.append(("h", s[2:].strip()))
            elif s.startswith("- "):
                flush()
                blocks.append(("li", s[2:].strip()))
            elif re.match(r"^\d+[.)]\s", s):
                flush()
                blocks.append(("ol", s))
            else:
                para.append(s)
        flush()
    return blocks


def runs(text):
    """[(text, bold)] from **bold** markup."""
    out = []
    for i, part in enumerate(text.split("**")):
        if part:
            out.append((part, i % 2 == 1))
    return out


def with_signature(blocks):
    """Put the signatory block before the acceptance block, or at the end."""
    sign = ("marker", "signature")
    if sign in blocks:
        return blocks
    for i, b in enumerate(blocks):
        if b == ("marker", "acceptance"):
            return blocks[:i] + [sign] + blocks[i:]
    return blocks + [sign]


# --------------------------------------------------------------------------
# Letterhead helpers
# --------------------------------------------------------------------------
def _image_path(field):
    """Path of an uploaded PNG or JPG, or None."""
    try:
        if field and field.name and field.name.lower().rsplit(".", 1)[-1] in ("png", "jpg", "jpeg"):
            return field.path
    except (ValueError, NotImplementedError):
        pass
    return None


def _latin(text):
    """The built-in PDF fonts cover Latin text only; anything else would print as a box."""
    return text.encode("cp1252", "replace").decode("cp1252")


# --------------------------------------------------------------------------
# HTML preview
# --------------------------------------------------------------------------
def _html_runs(text):
    return "".join(f"<b>{escape(t)}</b>" if b else escape(t) for t, b in runs(text)).replace("\n", "<br>")


def to_html(blocks, breakup, setup):
    out = []
    for kind, val in with_signature(blocks):
        if kind == "h":
            out.append(f"<h4>{_html_runs(val)}</h4>")
        elif kind == "p":
            out.append(f"<p>{_html_runs(val)}</p>")
        elif kind in ("li", "ol"):
            out.append(f"<p style='margin-left:1.2em'>{'&bull; ' if kind == 'li' else ''}{_html_runs(val)}</p>")
        elif val == "page_break":
            out.append("<hr>")
        elif val == "breakup_table" and breakup:
            total = sum((Decimal(a) for _, a in breakup), Decimal(0))
            rows = "".join(f"<tr><td>{escape(n)}</td><td style='text-align:right'>{inr(a)}</td>"
                           f"<td style='text-align:right'>{inr(Decimal(a) / 12)}</td></tr>" for n, a in breakup)
            out.append("<table class='cons-table'><thead><tr><th>Component</th><th>Per annum (Rs.)</th>"
                       f"<th>Per month (Rs.)</th></tr></thead><tbody>{rows}</tbody><tfoot><tr><td>Total</td>"
                       f"<td>{inr(total)}</td><td>{inr(total / 12)}</td></tr></tfoot></table>")
        elif val == "signature":
            out.append(f"<p><br>For <b>{escape(setup['org_name'])}</b><br><br><br>{escape(setup['signatory_name'])}<br>"
                       f"{escape(setup['signatory_designation'])}</p>")
        elif val == "acceptance":
            out.append("<p><i>Acceptance block: the employee's name, signature and date are printed here.</i></p>")
    return mark_safe("".join(out))


# --------------------------------------------------------------------------
# PDF
# --------------------------------------------------------------------------
def render_pdf(blocks, breakup, setup):
    """setup: dict with org_name, address, footer, signatory_*, logo (path or None), signature (path or None),
    reference, letter_date, subject, employee_name."""
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_JUSTIFY, TA_RIGHT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import cm
    from reportlab.platypus import (HRFlowable, Image, KeepTogether, PageBreak, Paragraph, SimpleDocTemplate,
                                    Spacer, Table, TableStyle)

    def esc(t):
        return escape(_latin(t))

    def para_text(t):
        return "".join(f"<b>{esc(x)}</b>" if b else esc(x) for x, b in runs(t)).replace("\n", "<br/>")

    base = ParagraphStyle("b", fontName="Helvetica", fontSize=10.5, leading=15, alignment=TA_JUSTIFY, spaceAfter=7)
    head = ParagraphStyle("h", parent=base, fontName="Helvetica-Bold", fontSize=11, spaceBefore=6, spaceAfter=4,
                          alignment=0, keepWithNext=1)
    item = ParagraphStyle("li", parent=base, leftIndent=18, firstLineIndent=-10, spaceAfter=3)
    ref = ParagraphStyle("r", parent=base, alignment=0, spaceAfter=2)
    right = ParagraphStyle("rr", parent=base, alignment=TA_RIGHT, spaceAfter=2)
    org = ParagraphStyle("o", parent=base, fontName="Helvetica-Bold", fontSize=15, leading=18, alignment=0, spaceAfter=2,
                         textColor=colors.HexColor("#274a99"))
    small = ParagraphStyle("s", parent=base, fontSize=9, leading=12, alignment=0, spaceAfter=0,
                           textColor=colors.HexColor("#444444"))
    story = []

    # letterhead
    left = [Paragraph(esc(setup["org_name"]), org)]
    for ln in (setup["address"] or "").splitlines():
        if ln.strip():
            left.append(Paragraph(esc(ln.strip()), small))
    cells = []
    if setup.get("logo"):
        try:
            img = Image(setup["logo"])
            ratio = img.imageWidth / float(img.imageHeight)
            img.drawHeight, img.drawWidth = 1.7 * cm, 1.7 * cm * ratio
            cells.append(img)
        except Exception:
            cells.append("")
    head_row = [cells[0] if cells else "", left]
    tbl = Table([head_row], colWidths=[(setup.get("logo_w") or 2.2 * cm) if cells else 0.1 * cm, None])
    tbl.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 0)]))
    story += [tbl, HRFlowable(width="100%", thickness=1.2, color=colors.HexColor("#274a99"), spaceBefore=4, spaceAfter=10)]
    meta = Table([[Paragraph("Ref: <b>%s</b>" % esc(setup["reference"]), ref),
                   Paragraph("Date: <b>%s</b>" % esc(setup["letter_date"]), right)]], colWidths=[None, 6 * cm])
    meta.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0)]))
    story += [meta, Spacer(1, 8), Paragraph(f"<b>Subject: {esc(setup['subject'])}</b>", ParagraphStyle(
        "subj", parent=base, alignment=0, spaceAfter=10))]

    def sign_block():
        parts = [Paragraph("For <b>%s</b>" % esc(setup["org_name"]), ParagraphStyle("f", parent=base, alignment=0,
                                                                                    spaceBefore=6))]
        if setup.get("signature"):
            try:
                img = Image(setup["signature"])
                ratio = img.imageWidth / float(img.imageHeight)
                img.drawHeight, img.drawWidth, img.hAlign = 1.6 * cm, 1.6 * cm * ratio, "LEFT"
                parts.append(img)
            except Exception:
                parts.append(Spacer(1, 1.4 * cm))
        else:
            parts.append(Spacer(1, 1.4 * cm))
        parts.append(Paragraph("<b>%s</b>" % esc(setup["signatory_name"]), ParagraphStyle("n", parent=base, alignment=0, spaceAfter=0)))
        parts.append(Paragraph(esc(setup["signatory_designation"]), ParagraphStyle("d", parent=base, alignment=0)))
        return KeepTogether(parts)

    def breakup_table():
        total = sum((Decimal(a) for _, a in breakup), Decimal(0))
        data = [["Component", "Per annum (Rs.)", "Per month (Rs.)"]]
        data += [[_latin(n), inr(a), inr(Decimal(a) / 12)] for n, a in breakup]
        data.append(["Total", inr(total), inr(total / 12)])
        t = Table(data, colWidths=[None, 4 * cm, 4 * cm], repeatRows=1)
        t.setStyle(TableStyle([
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"), ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), 10), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e8eefb")),
            ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#9aa7c7")), ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
            ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
        return KeepTogether([t, Spacer(1, 8)])

    def acceptance():
        line = ParagraphStyle("a", parent=base, alignment=0, spaceAfter=14)
        return KeepTogether([
            HRFlowable(width="100%", thickness=0.5, color=colors.grey, spaceBefore=6, spaceAfter=8),
            Paragraph("<b>Acceptance</b>", line),
            Paragraph("I have read and understood this letter and I accept its terms.", line),
            Paragraph("Name: %s" % esc(setup["employee_name"]), line),
            Paragraph("Signature: ______________________________ &nbsp;&nbsp;&nbsp; Date: ________________", line)])

    base_keep = ParagraphStyle("bk", parent=base, keepWithNext=1)
    ordered = with_signature(blocks)
    for i, (kind, val) in enumerate(ordered):
        before_signature = i + 1 < len(ordered) and ordered[i + 1] == ("marker", "signature")
        if kind == "h":
            story.append(Paragraph(para_text(val), head))
        elif kind == "p":
            story.append(Paragraph(para_text(val), base_keep if before_signature else base))
        elif kind == "li":
            story.append(Paragraph("&bull;&nbsp; " + para_text(val), item))
        elif kind == "ol":
            story.append(Paragraph(para_text(val), item))
        elif val == "page_break":
            story.append(PageBreak())
        elif val == "breakup_table" and breakup:
            story.append(breakup_table())
        elif val == "signature":
            story.append(sign_block())
        elif val == "acceptance":
            story.append(acceptance())

    footer = _latin(setup.get("footer") or "")

    def draw_footer(canvas, doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 8)
        canvas.setFillColor(colors.HexColor("#555555"))
        if footer:
            canvas.drawString(2 * cm, 1.2 * cm, footer)
        canvas.drawRightString(A4[0] - 2 * cm, 1.2 * cm, f"Page {doc.page}")
        canvas.restoreState()

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=2 * cm, rightMargin=2 * cm, topMargin=1.8 * cm,
                            bottomMargin=2.2 * cm, title=_latin(setup["subject"]), author=_latin(setup["org_name"]))
    doc.build(story, onFirstPage=draw_footer, onLaterPages=draw_footer)
    return buf.getvalue()


# --------------------------------------------------------------------------
# Word
# --------------------------------------------------------------------------
def render_docx(blocks, breakup, setup):
    from docx import Document
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK, WD_TAB_ALIGNMENT
    from docx.shared import Cm, Pt, RGBColor

    d = Document()
    sec = d.sections[0]
    sec.page_width, sec.page_height = Cm(21), Cm(29.7)
    sec.left_margin = sec.right_margin = Cm(2)
    sec.top_margin, sec.bottom_margin = Cm(1.8), Cm(2.2)
    st = d.styles["Normal"]
    st.font.name, st.font.size = "Calibri", Pt(11)
    st.paragraph_format.space_after = Pt(6)

    def add_runs(p, text):
        for t, bold in runs(text):
            parts = t.split("\n")
            for i, part in enumerate(parts):
                r = p.add_run(part)
                r.bold = bold
                if i < len(parts) - 1:
                    r.add_break(WD_BREAK.LINE)

    # letterhead in the first-page header, footer on every page
    sec.different_first_page_header_footer = True
    hp = sec.first_page_header.paragraphs[0]
    if setup.get("logo"):
        try:
            hp.add_run().add_picture(setup["logo"], height=Cm(1.6))
            hp.add_run("   ")
        except Exception:
            pass
    r = hp.add_run(setup["org_name"])
    r.bold, r.font.size, r.font.color.rgb = True, Pt(15), RGBColor(0x27, 0x4A, 0x99)
    for ln in (setup["address"] or "").splitlines():
        if ln.strip():
            p = sec.first_page_header.add_paragraph(ln.strip())
            p.paragraph_format.space_after = Pt(0)
            for run in p.runs:
                run.font.size = Pt(9)
    for footer in (sec.footer, sec.first_page_footer):
        fp = footer.paragraphs[0]
        fp.text = setup.get("footer") or ""
        for run in fp.runs:
            run.font.size = Pt(8)

    p = d.add_paragraph()
    p.paragraph_format.tab_stops.add_tab_stop(Cm(17), WD_TAB_ALIGNMENT.RIGHT)
    add_runs(p, f"Ref: **{setup['reference']}**\tDate: **{setup['letter_date']}**")
    sp = d.add_paragraph()
    add_runs(sp, f"**Subject: {setup['subject']}**")

    ordered = with_signature(blocks)
    for i, (kind, val) in enumerate(ordered):
        before_signature = i + 1 < len(ordered) and ordered[i + 1] == ("marker", "signature")
        if kind == "h":
            para = d.add_paragraph()
            run = para.add_run(val.replace("**", ""))
            run.bold, run.font.size = True, Pt(11.5)
            para.paragraph_format.space_before = Pt(6)
            para.paragraph_format.keep_with_next = True
        elif kind == "p":
            para = d.add_paragraph()
            para.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
            para.paragraph_format.keep_with_next = before_signature
            add_runs(para, val)
        elif kind in ("li", "ol"):
            para = d.add_paragraph(style="List Bullet") if kind == "li" else d.add_paragraph()
            if kind == "ol":
                para.paragraph_format.left_indent = Cm(0.6)
            add_runs(para, val)
        elif val == "page_break":
            d.add_page_break()
        elif val == "breakup_table" and breakup:
            total = sum((Decimal(a) for _, a in breakup), Decimal(0))
            t = d.add_table(rows=1, cols=3)
            t.style = "Table Grid"
            t.alignment = WD_TABLE_ALIGNMENT.CENTER
            for c, label in zip(t.rows[0].cells, ("Component", "Per annum (Rs.)", "Per month (Rs.)")):
                c.text = ""
                c.paragraphs[0].add_run(label).bold = True
            for n, a in breakup:
                cells = t.add_row().cells
                cells[0].text, cells[1].text, cells[2].text = n, inr(a), inr(Decimal(a) / 12)
            cells = t.add_row().cells
            for c, txt in zip(cells, ("Total", inr(total), inr(total / 12))):
                c.text = ""
                c.paragraphs[0].add_run(txt).bold = True
            for row in t.rows:
                for c in row.cells[1:]:
                    c.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.RIGHT
            d.add_paragraph()
        elif val == "signature":
            para = d.add_paragraph()
            para.paragraph_format.keep_with_next = True
            add_runs(para, f"For **{setup['org_name']}**")
            if setup.get("signature"):
                try:
                    sp_ = d.add_paragraph()
                    sp_.paragraph_format.keep_with_next = True
                    sp_.add_run().add_picture(setup["signature"], height=Cm(1.5))
                except Exception:
                    d.add_paragraph("\n")
            else:
                d.add_paragraph("\n")
            para = d.add_paragraph()
            para.paragraph_format.keep_with_next = True
            para.paragraph_format.space_after = Pt(0)
            para.add_run(setup["signatory_name"]).bold = True
            d.add_paragraph(setup["signatory_designation"])
        elif val == "acceptance":
            d.add_paragraph()
            d.add_paragraph().add_run("Acceptance").bold = True
            d.add_paragraph("I have read and understood this letter and I accept its terms.")
            d.add_paragraph(f"Name: {setup['employee_name']}")
            d.add_paragraph("Signature: ______________________________      Date: ________________")
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()
