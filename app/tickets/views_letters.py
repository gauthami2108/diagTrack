"""
HR letters under Employee records (appointment, confirmation, increment, experience, relieving).

  Manage (and administrators)   generate letters, void them, edit the templates and the letterhead and signatory
  Management with access        open and download issued letters (read only)
Every letter that is issued is kept as issued (text, figures, a PDF and a Word file) and listed on the employee's page.
Letters are never deleted: a wrong one is voided with a reason and a new one is issued.
"""
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from django.contrib import messages
from django.core.files.base import ContentFile
from django.db import IntegrityError, transaction
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import letters as L
from .models import (EmployeeLetter, EmployeeOption, EmployeeSettings, LetterSetup, LetterTemplate,
                     SiteSettings)
from .views import _safe, role_required
from .views_employees import _get, _log, check_files

manager = role_required(lambda u: u.can_manage_employees)
reader = role_required(lambda u: u.employee_sees_all)

SIGNATURE_SIGNATURES = {"png": b"\x89PNG", "jpg": b"\xff\xd8\xff", "jpeg": b"\xff\xd8\xff"}
KIND_LABEL = dict(LetterTemplate.KINDS)


# --------------------------------------------------------------------------
# Which templates an employee can have
# --------------------------------------------------------------------------
def matching(emp, kind):
    """Active templates of a kind that suit this employee's type and status, most specific first."""
    out = []
    for t in LetterTemplate.objects.filter(kind=kind, active=True).select_related("employee_type").prefetch_related("statuses"):
        if not emp.active and not t.include_inactive:
            continue
        if t.employee_type_id and t.employee_type_id != emp.employee_type_id:
            continue
        sts = {s.pk for s in t.statuses.all()}
        if sts and emp.status_id not in sts:
            continue
        out.append(t)
    out.sort(key=lambda t: (t.employee_type_id is None, t.name))
    return out


def available_kinds(emp):
    return [(k, KIND_LABEL[k], matching(emp, k)) for k in L.KINDS if matching(emp, k)]


def _setup_dict(setup, site, reference, letter_date, subject, emp):
    return {
        "org_name": site.org_name, "address": setup.address, "footer": setup.footer,
        "signatory_name": setup.signatory_name, "signatory_designation": setup.signatory_designation,
        "logo": L._image_path(site.logo_wide) or L._image_path(site.logo),
        "signature": L._image_path(setup.signature),
        "reference": reference, "letter_date": L.fmt_date(letter_date), "subject": subject,
        "employee_name": emp.full_name}


# --------------------------------------------------------------------------
# Reading the form
# --------------------------------------------------------------------------
def _read_form(post, emp, kind, tpl):
    """Returns (state dict, errors). state holds letter_date, fields, ctc and breakup as typed by the person."""
    errors = []
    state = {"fields": {}}
    try:
        state["letter_date"] = L.parse_date(post.get("letter_date", ""))
    except ValueError:
        state["letter_date"] = None
        errors.append("Enter the date of the letter.")
    for key, label, typ, _ in L.KINDS[kind][1]:
        v = post.get(f"f_{key}", "").strip()
        state["fields"][key] = v
        if typ == "money" and not v:
            continue                                   # the previous salary is optional
        if not v:
            errors.append(f"{label}: fill this in.")
        elif typ == "int" and not (v.isdigit() and int(v) > 0):
            errors.append(f"{label}: enter a whole number.")
        elif typ == "date":
            try:
                L.parse_date(v)
            except ValueError:
                errors.append(f"{label}: enter a valid date.")
        elif typ == "money":
            try:
                L.money(v)
            except ValueError as exc:
                errors.append(f"{label}: {exc}")
    state["update_salary"] = kind == "increment" and post.get("update_salary") == "on"
    state["update_record"] = kind == "confirmation" and post.get("update_record") == "on"
    state["new_status"] = post.get("new_status", "")
    if state["update_record"] and not EmployeeOption.objects.filter(
            kind=EmployeeOption.STATUS, active=True, pk=state["new_status"] or 0).exists():
        errors.append("Choose the status to set when the letter is issued, or untick the option.")
    state["ctc"] = None
    if kind in ("appointment", "increment"):
        try:
            state["ctc"] = L.money(post.get("ctc", ""))
            if state["ctc"] <= 0:
                raise ValueError("The annual salary must be more than zero.")
        except ValueError as exc:
            errors.append(f"Annual salary: {exc}")
    state["breakup"] = []
    names, amounts = post.getlist("bk_name"), post.getlist("bk_amt")
    for n, a in zip(names, amounts):
        if n.strip() or a.strip():
            state["breakup"].append([n.strip(), a.strip()])
    return state, errors


def _check_breakup(state, tpl, errors):
    """The breakup rows as [name, Decimal] when the template uses the table, else []."""
    if "{{breakup_table}}" not in tpl.body.replace(" ", ""):
        return []
    rows = []
    for n, a in state["breakup"]:
        if not n:
            errors.append("Every breakup line needs a name.")
            continue
        try:
            rows.append([n, L.money(a)])
        except ValueError:
            errors.append(f"Breakup, {n}: enter the amount as a number.")
    if not rows:
        errors.append("Add the salary breakup.")
    elif state["ctc"] is not None and not errors:
        total = sum((r[1] for r in rows), Decimal(0))
        if total != state["ctc"]:
            errors.append(f"The breakup adds up to Rs. {L.inr(total)} but the annual salary is Rs. {L.inr(state['ctc'])}. "
                          "Change an amount or use Recalculate.")
    return rows


def _compose(emp, tpl, kind, state, setup, site, reference):
    """Fill subject and body. Returns (subject, body, breakup rows, errors)."""
    errors = []
    breakup = _check_breakup(state, tpl, errors)
    ctx, allowed = L.build_context(emp, setup, site.org_name, kind, state["letter_date"] or date.today(),
                                   reference, state["fields"], state["ctc"])
    help_ = dict(L.PLACEHOLDER_HELP)
    results = {}
    for part, text in (("subject", tpl.subject), ("body", tpl.body)):
        filled, unknown, empty = L.fill(text, ctx, allowed)
        results[part] = filled
        for name in unknown:
            errors.append(f"The template uses {{{{{name}}}}}, which a {KIND_LABEL[kind].lower()} does not have. "
                          "Correct the template.")
        for name in empty:
            if name == "reference":
                continue
            errors.append(f"The letter needs \"{help_.get(name, name)}\" but it is empty. "
                          + ("Fill it in on the employee's record." if name in (
                              "address", "employee_type", "annual_ctc", "monthly_ctc") else "Fill it in here."))
    if not (setup.signatory_name and setup.signatory_designation):
        errors.append("Set the signatory's name and designation under Letter setup first.")
    return results["subject"], results["body"], breakup, sorted(set(errors), key=errors.index)


def _initial(emp, kind, tpl):
    today = date.today()
    fields = {k: d for k, _, _, d in L.KINDS[kind][1]}
    if kind == "confirmation":
        fields["confirmation_date"] = (emp.probation_end or today).isoformat()
    if kind == "increment":
        fields["effective_date"] = today.isoformat()
    if kind in ("experience", "relieving"):
        fields["last_working_day"] = (emp.inactive_on or today).isoformat()
    ctc = None
    try:
        ctc = L.money(emp.salary) if emp.salary else None
    except ValueError:
        pass
    cfg = EmployeeSettings.get()
    target = (cfg.auto_status if cfg.auto_status_id and not cfg.auto_status.is_probation else None) or \
        EmployeeOption.objects.filter(kind=EmployeeOption.STATUS, active=True, is_probation=False,
                                      name__iexact="Confirmed").first() or \
        EmployeeOption.objects.filter(kind=EmployeeOption.STATUS, active=True, is_probation=False).first()
    if kind == "increment":
        # the old salary comes from the record, the new one is for HR to enter
        fields["previous_ctc"] = str(int(ctc)) if ctc else ""
        ctc = None
    return {"letter_date": today, "fields": fields, "ctc": ctc, "update_salary": kind == "increment",
            "update_record": kind == "confirmation" and bool(emp.status_id and emp.status.is_probation),
            "new_status": str(target.pk) if target else "",
            "breakup": [[n, str(a)] for n, a in L.default_breakup(L.parse_components(tpl.breakup), ctc)] if ctc else []}


def _next_reference(emp, kind, letter_date):
    prefix = f"{emp.work_location.code}/{L.KINDS[kind][0]}/{letter_date.year}/"
    last = 0
    for ref in EmployeeLetter.objects.filter(reference__startswith=prefix).values_list("reference", flat=True):
        try:
            last = max(last, int(ref.rsplit("/", 1)[1]))
        except ValueError:
            pass
    return f"{prefix}{last + 1:04d}"


# --------------------------------------------------------------------------
# Generate and issue
# --------------------------------------------------------------------------
@manager
def letter_new(request, pk, kind):
    emp = _get(pk)
    if kind not in L.KINDS:
        raise Http404
    options = matching(emp, kind)
    if not options:
        messages.error(request, f"No {KIND_LABEL[kind].lower()} template suits this employee's type and status. "
                                "Check the templates under Letter templates.")
        return redirect("employee_detail", emp.pk)
    setup, site = LetterSetup.get(), SiteSettings.load()
    posted = request.method == "POST"
    src = request.POST if posted else request.GET
    tpl = next((t for t in options if str(t.pk) == src.get("template")), options[0])
    state = _initial(emp, kind, tpl)
    errors, preview, issued_blocks = [], None, None
    action = src.get("action", "") if posted else ""
    if posted and action in ("preview", "issue", "recalc"):
        state, errors = _read_form(request.POST, emp, kind, tpl)
        if action == "recalc":
            errors = []
            if state["ctc"]:
                state["breakup"] = [[n, str(a)] for n, a in L.default_breakup(L.parse_components(tpl.breakup), state["ctc"])]
            else:
                errors.append("Enter the annual salary first.")
        else:
            subject, body, breakup, more = _compose(emp, tpl, kind, state, setup, site, "(to be issued)")
            errors += more
            if not errors:
                blocks = L.parse_blocks(body)
                sd = _setup_dict(setup, site, "(to be issued)", state["letter_date"], subject, emp)
                preview = {"subject": subject, "html": L.to_html(blocks, breakup, sd)}
                if action == "issue":
                    try:
                        letter = _issue(request.user, emp, tpl, kind, state, setup, site)
                    except IntegrityError:
                        errors.append("Another letter was issued at the same moment. Press Issue again.")
                    else:
                        messages.success(request, f"{letter.get_kind_display()} {letter.reference} issued.")
                        return redirect("employee_detail", emp.pk)
    uses_table = "{{breakup_table}}" in tpl.body.replace(" ", "")
    return render(request, "letter_new.html", {
        "e": emp, "kind": kind, "kind_label": KIND_LABEL[kind], "options": options, "tpl": tpl, "state": state,
        "kind_fields": [{"key": k, "label": lb, "type": t, "value": state["fields"].get(k, "")}
                        for k, lb, t, _ in L.KINDS[kind][1]],
        "has_ctc": kind in ("appointment", "increment"), "uses_table": uses_table, "errors": errors,
        "statuses": EmployeeOption.objects.filter(kind=EmployeeOption.STATUS, active=True),
        "preview": preview, "setup": setup,
        "date_value": state["letter_date"].isoformat() if state.get("letter_date") else ""})


def _issue(user, emp, tpl, kind, state, setup, site):
    """Create the letter, its reference, PDF and Word file in one transaction."""
    with transaction.atomic():
        ref = _next_reference(emp, kind, state["letter_date"])
        subject, body, breakup, errors = _compose(emp, tpl, kind, state, setup, site, ref)
        if errors:                                    # cannot happen after a preview, but never issue a bad letter
            raise IntegrityError("letter changed")
        blocks = L.parse_blocks(body)
        sd = _setup_dict(setup, site, ref, state["letter_date"], subject, emp)
        letter = EmployeeLetter(
            employee=emp, template=tpl, kind=kind, reference=ref, letter_date=state["letter_date"], subject=subject,
            body=body, fields=state["fields"], annual_ctc=state["ctc"],
            breakup=[[n, str(a)] for n, a in breakup], issued_by=user)
        safe = ref.replace("/", "-")
        letter.pdf.save(f"{safe}.pdf", ContentFile(L.render_pdf(blocks, breakup, sd)), save=False)
        letter.docx.save(f"{safe}.docx", ContentFile(L.render_docx(blocks, breakup, sd)), save=False)
        letter.save()
        _log(emp, user, f"Issued {letter.get_kind_display().lower()} {ref}")
        if kind == "increment" and state.get("update_salary"):
            from . import employee_salary
            effective = L.parse_date(state["fields"]["effective_date"])
            emp.salary = str(Decimal(state["ctc"]).quantize(Decimal("0.01")))
            emp.updated_by = user
            emp.save(update_fields=["salary", "updated_by", "updated_at"])
            employee_salary.record_salary(emp, emp.salary, effective, f"Increment letter {ref}", user, letter=letter)
            _log(emp, user, f"Salary on the record updated and added to the salary history by increment letter {ref}")
        if kind == "confirmation" and state.get("update_record"):
            new = EmployeeOption.objects.get(pk=state["new_status"])
            old_name = emp.status.name
            emp.status = new
            emp.regularization_date = L.parse_date(state["fields"]["confirmation_date"])
            emp.updated_by = user
            emp.save()
            _log(emp, user, f"Status changed from {old_name} to {new.name} and regularization date set to "
                            f"{emp.regularization_date:%d %b %Y} by confirmation letter {ref}")
    return letter


# --------------------------------------------------------------------------
# Retrieve and void
# --------------------------------------------------------------------------
def _files(letter):
    """The stored PDF and Word files; made again from the saved text if a file has gone missing."""
    emp = letter.employee
    setup, site = LetterSetup.get(), SiteSettings.load()
    blocks = L.parse_blocks(letter.body)
    breakup = [[n, Decimal(a)] for n, a in letter.breakup]
    sd = _setup_dict(setup, site, letter.reference, letter.letter_date, letter.subject, emp)
    safe = letter.reference.replace("/", "-")
    for field, ext, render_ in (("pdf", "pdf", L.render_pdf), ("docx", "docx", L.render_docx)):
        f = getattr(letter, field)
        if not (f and f.storage.exists(f.name)):
            getattr(letter, field).save(f"{safe}.{ext}", ContentFile(render_(blocks, breakup, sd)))


@reader
def letter_download(request, pk, fmt):
    if fmt not in ("pdf", "docx"):
        raise Http404
    letter = get_object_or_404(EmployeeLetter.objects.select_related("employee__work_location"), pk=pk)
    _files(letter)
    f = getattr(letter, fmt)
    _log(letter.employee, request.user, f"Downloaded {letter.get_kind_display().lower()} {letter.reference} ({fmt.upper()})")
    ctype = "application/pdf" if fmt == "pdf" else \
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    resp = FileResponse(f.open("rb"), as_attachment=True, content_type=ctype,
                        filename=f"{letter.reference.replace('/', '-')}.{fmt}")
    return _safe(resp)


@manager
@require_POST
def letter_void(request, pk):
    letter = get_object_or_404(EmployeeLetter, pk=pk)
    reason = " ".join(request.POST.get("reason", "").split())[:250]
    if letter.voided:
        return redirect("employee_detail", letter.employee_id)
    if not reason:
        messages.error(request, "Give a reason before voiding a letter.")
        return redirect("employee_detail", letter.employee_id)
    letter.voided, letter.void_reason, letter.voided_on = True, reason, date.today()
    letter.save()
    _log(letter.employee, request.user, f"Voided {letter.get_kind_display().lower()} {letter.reference}: {reason}")
    messages.success(request, f"{letter.reference} voided. Issue a new letter if one is needed.")
    return redirect("employee_detail", letter.employee_id)


# --------------------------------------------------------------------------
# Templates
# --------------------------------------------------------------------------
def _sample_employee():
    return SimpleNamespace(
        full_name="Priya Sharma", first_name="Priya", gender="Female", employee_id="KKP-E0001",
        position=SimpleNamespace(name="Senior Technologist"), department=SimpleNamespace(name="Radiology"),
        work_location=SimpleNamespace(name="Kukatpally"), employee_type_id=1, employee_type=SimpleNamespace(name="Full-time"),
        complete_address="12-3, Main Road, Hyderabad 500072", date_hired=date.today())


def _sample_preview(tpl_kind, subject, body, breakup_text, setup, site):
    ctc = Decimal(600000)
    fields = {}
    for key, _, typ, default in L.KINDS[tpl_kind][1]:
        fields[key] = {"date": date.today().isoformat(), "money": "500000"}.get(typ, default or "Dr. A. Kumar")
    ctx, allowed = L.build_context(_sample_employee(), setup, site.org_name, tpl_kind, date.today(),
                                   "KKP/XXX/2026/0001", fields, ctc)
    errors = []
    f_sub, unk1, _ = L.fill(subject, ctx, allowed)
    f_body, unk2, _ = L.fill(body, ctx, allowed)
    for n in sorted(set(unk1 + unk2)):
        errors.append(f"{{{{{n}}}}} is not a known placeholder for a {KIND_LABEL[tpl_kind].lower()}.")
    breakup = L.default_breakup(L.parse_components(breakup_text), ctc)
    sd = _setup_dict(setup, site, "KKP/XXX/2026/0001", date.today(), f_sub, _sample_employee())
    return errors, f_sub, L.to_html(L.parse_blocks(f_body), breakup, sd)


@manager
def letter_templates(request):
    from collections import defaultdict
    groups = defaultdict(list)
    for t in LetterTemplate.objects.select_related("employee_type").prefetch_related("statuses"):
        groups[t.kind].append(t)
    return render(request, "letter_templates.html", {
        "groups": [(k, label, groups.get(k, [])) for k, label in LetterTemplate.KINDS]})


def placeholders_for(kind):
    """The placeholders a letter of this kind can use."""
    extra_all = {k for kk in L.KINDS.values() for k, *_ in kk[1]}
    own = {k for k, *_ in L.KINDS[kind][1]}
    return [(k, d) for k, d in L.PLACEHOLDER_HELP if k not in extra_all or k in own]


def _check_template(kind, subject, body, breakup_text):
    errors = []
    if not subject.strip():
        errors.append("Give the letter a subject line.")
    if not body.strip():
        errors.append("The letter has no wording.")
    try:
        comps = L.parse_components(breakup_text)
        empties = [n for n, pct in comps if pct is None]
        if len(empties) > 1:
            errors.append("Only one breakup line may leave the percent empty: it takes the balance.")
        if sum((pct for _, pct in comps if pct is not None), Decimal(0)) > 100:
            errors.append("The breakup percentages add up to more than 100.")
    except Exception:
        errors.append("Write each breakup line as 'Name | percent', for example 'Basic | 50'.")
    return errors


@manager
def letter_template_edit(request, pk=None):
    from .letter_samples import SAMPLES
    tpl = get_object_or_404(LetterTemplate.objects.prefetch_related("statuses"), pk=pk) if pk else None
    kind = tpl.kind if tpl else (request.POST.get("kind") or request.GET.get("kind"))
    if kind not in L.KINDS:
        raise Http404
    setup, site = LetterSetup.get(), SiteSettings.load()
    p = request.POST
    if request.method == "POST" and p.get("action") == "restore" and tpl and tpl.sample_key:
        sample = next((x for x in SAMPLES if x[0] == tpl.sample_key), None)
        if sample:
            tpl.subject, tpl.body, tpl.breakup = sample[6], sample[7], sample[8]
            tpl.save()
            messages.success(request, "The original sample wording is back.")
        return redirect("letter_template_edit", tpl.pk)
    if request.method == "POST":
        v = {"name": p.get("name", "").strip(), "subject": p.get("subject", "").strip(), "body": p.get("body", "").strip(),
             "breakup": p.get("breakup", "").strip(), "employee_type": p.get("employee_type", ""),
             "statuses": [int(x) for x in p.getlist("statuses") if x.isdigit()],
             "include_inactive": p.get("include_inactive") == "on", "active": p.get("active") == "on"}
    elif tpl:
        v = {"name": tpl.name, "subject": tpl.subject, "body": tpl.body, "breakup": tpl.breakup,
             "employee_type": str(tpl.employee_type_id or ""), "statuses": [s.pk for s in tpl.statuses.all()],
             "include_inactive": tpl.include_inactive, "active": tpl.active}
    else:
        v = {"name": "", "subject": "", "body": "Dear {{name_with_title}},\n\n", "breakup": "",
             "employee_type": "", "statuses": [], "include_inactive": kind in ("experience", "relieving"), "active": True}
    errors, preview = [], None
    if request.method == "POST":
        if not v["name"]:
            errors.append("Give the template a name.")
        errors += _check_template(kind, v["subject"], v["body"], v["breakup"])
        if not errors:
            perr, subj, html = _sample_preview(kind, v["subject"], v["body"], v["breakup"], setup, site)
            errors += perr
            preview = {"subject": subj, "html": html}
        if p.get("action") == "save" and not errors:
            t = tpl or LetterTemplate(kind=kind)
            t.name, t.subject, t.body, t.breakup = v["name"], v["subject"], v["body"], v["breakup"]
            t.employee_type = EmployeeOption.objects.filter(kind="type", pk=v["employee_type"] or 0).first()
            t.include_inactive, t.active = v["include_inactive"], v["active"]
            t.save()
            t.statuses.set(EmployeeOption.objects.filter(kind="status", pk__in=v["statuses"]))
            messages.success(request, f"{t.name} saved.")
            return redirect("letter_templates")
    return render(request, "letter_template_edit.html", {
        "tpl": tpl, "kind": kind, "kind_label": KIND_LABEL[kind], "v": v, "errors": errors, "preview": preview,
        "types": EmployeeOption.objects.filter(kind="type", active=True),
        "statuses": EmployeeOption.objects.filter(kind="status", active=True),
        "placeholders": placeholders_for(kind), "has_breakup": L.KINDS[kind][2]})


# --------------------------------------------------------------------------
# Letterhead and signatory
# --------------------------------------------------------------------------
@manager
def letter_setup(request):
    setup = LetterSetup.get()
    problems = []
    if request.method == "POST":
        p = request.POST
        sig = request.FILES.get("signature")
        if sig:
            problems += check_files([sig], SIGNATURE_SIGNATURES, 1)
        if not problems:
            setup.address = p.get("address", "").strip()[:600]
            setup.footer = p.get("footer", "").strip()[:250]
            setup.signatory_name = p.get("signatory_name", "").strip()[:120]
            setup.signatory_designation = p.get("signatory_designation", "").strip()[:120]
            if p.get("clear_signature") and setup.signature:
                setup.signature.delete(save=False)
                setup.signature = ""
            if sig:
                setup.signature.save(f"signature-{timezone.now():%Y%m%d%H%M%S}-{sig.name}", sig, save=False)
            setup.save()
            messages.success(request, "Letter setup saved.")
            return redirect("letter_setup")
    return render(request, "letter_setup.html", {"setup": setup, "site": SiteSettings.load(), "problems": problems})
