"""
Employee records (a separate module, like Insurance).

Who sees what (set per user under "Employee records access"; administrators always have full access):
  View        name, ID, photo, department, position, work location, status, type, mobile, email, date hired.
              No salary, Aadhaar, PAN, birth date, religion, family, address, probation dates or documents.
  Manage      everything, and add, edit, mark inactive, upload documents, keep the drop-down lists.
  Management  with View or Manage set: every detail, read only.

Records are never deleted, only marked inactive. Every open, change, reveal, export and document download is logged
(the log never holds salary or ID numbers).
"""
import io
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from django import forms
from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.safestring import mark_safe
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import employee_retention as retention
from . import employee_salary as salary_history
from . import letters as L
from .crypto import lookup_hash
from .models import Centre, Employee, EmployeeDocument, EmployeeLog, EmployeeOption, EmployeeSettings
from .views import _safe, admin_only, role_required
from .views_insurance import serve_document

viewer = role_required(lambda u: u.can_view_employees)
manager = role_required(lambda u: u.can_manage_employees)

DOC_MB, PHOTO_MB = 5, 2
DOC_SIGNATURES = {"pdf": b"%PDF", "jpg": b"\xff\xd8\xff", "jpeg": b"\xff\xd8\xff", "png": b"\x89PNG"}
PHOTO_SIGNATURES = {"jpg": b"\xff\xd8\xff", "jpeg": b"\xff\xd8\xff", "png": b"\x89PNG"}
PAN_RE = re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]$")


def _log(emp, actor, text):
    EmployeeLog.objects.create(employee=emp, label=f"{emp.full_name} ({emp.employee_id})"[:250], actor=actor, text=text[:500])


def check_files(files, signatures, max_mb):
    problems = []
    for f in files:
        ext = f.name.lower().rsplit(".", 1)[-1] if "." in f.name else ""
        if ext not in signatures:
            problems.append(f"{f.name}: only {', '.join(sorted({e.upper() for e in signatures}))} files are allowed.")
            continue
        if f.size > max_mb * 1024 * 1024:
            problems.append(f"{f.name}: larger than {max_mb} MB.")
            continue
        head = f.read(12)
        f.seek(0)
        if not head.startswith(signatures[ext]):
            problems.append(f"{f.name}: this does not look like a real {ext.upper()} file.")
    return problems


# --------------------------------------------------------------------------
# Form
# --------------------------------------------------------------------------
class EmployeeForm(forms.ModelForm):
    aadhaar = forms.CharField(label="Aadhaar number", max_length=14, help_text="12 digits.",
                              widget=forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "off"}))
    pan = forms.CharField(label="PAN card number", max_length=10, required=False, help_text="For example ABCDE1234F.",
                          widget=forms.TextInput(attrs={"autocomplete": "off"}))
    salary_effective = forms.DateField(
        label="Salary effective from", required=False, widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        help_text="Only when you change the salary. Empty means today. It is kept in the salary history.")
    salary = forms.CharField(label="Annual salary (INR)", required=False,
                             help_text="The yearly amount.",
                             widget=forms.TextInput(attrs={"inputmode": "decimal", "autocomplete": "off"}))

    class Meta:
        model = Employee
        fields = ["first_name", "last_name", "gender", "date_of_birth", "marital_status", "nationality", "religion",
                  "mobile", "email", "landline", "emergency_contact", "emergency_number", "aadhaar", "pan",
                  "department", "position", "date_hired", "status", "employee_type", "work_location", "salary",
                  "probation_end", "regularization_date",
                  "house", "street", "locality", "city", "state", "pin_code"]
        widgets = {k: forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")
                   for k in ("date_of_birth", "date_hired", "probation_end", "regularization_date")}

    def __init__(self, *args, known=None, **kwargs):
        # known: {"aadhaar": {number: employee}, "pan": {...}} lets a bulk import check duplicates without
        # decrypting every record once per row
        self.known = known
        super().__init__(*args, **kwargs)
        inst = self.instance
        for field in self.fields.values():  # a red * after the label of every required field
            if field.required:
                field.label = mark_safe(f'{field.label or ""} <span class="bad-text" aria-hidden="true">*</span>')
        for name, kind in (("department", "department"), ("position", "position"),
                           ("status", "status"), ("employee_type", "type")):
            qs = EmployeeOption.objects.filter(kind=kind).filter(
                Q(active=True) | Q(pk=getattr(inst, f"{name}_id", None) or 0))
            self.fields[name].queryset = qs
            self.fields[name].empty_label = f"Select {name.replace('_', ' ')}"
        self.fields["work_location"].queryset = Centre.objects.filter(
            Q(active=True) | Q(pk=inst.work_location_id or 0))
        self.fields["work_location"].empty_label = "Select work location"
        self.fields["work_location"].help_text = "The employee ID is made from this location's short code."
        for n in ("gender", "marital_status", "religion"):
            self.fields[n].choices = [("", f"Select {n.replace('_', ' ')}")] + list(self.fields[n].choices)[1:]
        if inst.pk:
            self.initial["aadhaar"] = inst.aadhaar
            self.initial["pan"] = inst.pan
            self.initial["salary"] = inst.salary

    def _clash(self, kind, value):
        """Another employee with this Aadhaar or PAN, found through its lookup value (nobody is decrypted)."""
        key = lookup_hash(value)
        if self.known is not None:                       # a bulk import looked every key up once, up front
            pk = self.known[kind].get(key)
            return Employee.objects.filter(pk=pk).exclude(pk=self.instance.pk).first() if pk else None
        return Employee.objects.exclude(pk=self.instance.pk).filter(**{f"{kind}_key": key}).first()

    def clean_aadhaar(self):
        v = re.sub(r"[\s-]", "", self.cleaned_data["aadhaar"])
        if not re.fullmatch(r"\d{12}", v):
            raise forms.ValidationError("Enter the 12-digit Aadhaar number.")
        other = self._clash("aadhaar", v)
        if other:
            raise forms.ValidationError(f"This Aadhaar number is already on record ({other.employee_id}).")
        return v

    def clean_pan(self):
        v = self.cleaned_data["pan"].strip().upper()
        if v and not PAN_RE.match(v):
            raise forms.ValidationError("A PAN looks like ABCDE1234F.")
        other = self._clash("pan", v) if v else None
        if other:
            raise forms.ValidationError(f"This PAN is already on record ({other.employee_id}).")
        return v

    def clean_salary(self):
        v = self.cleaned_data["salary"].replace(",", "").replace("₹", "").strip()
        if not v:
            return ""
        try:
            d = Decimal(v)
        except InvalidOperation:
            raise forms.ValidationError("Enter the salary as a number.")
        if d < 0:
            raise forms.ValidationError("The salary cannot be negative.")
        return str(d.quantize(Decimal("0.01")))

    def clean(self):
        c = super().clean()
        hired, probation = c.get("date_hired"), c.get("probation_end")
        if hired and probation and probation < hired:
            self.add_error("probation_end", "The probation cannot end before the hire date.")
        reg = c.get("regularization_date")
        if hired and reg and reg < hired:
            self.add_error("regularization_date", "The regularization date cannot be before the hire date.")
        dob = c.get("date_of_birth")
        if dob and dob >= date.today():
            self.add_error("date_of_birth", "The date of birth must be in the past.")
        return c


# --------------------------------------------------------------------------
# List and search
# --------------------------------------------------------------------------
def _filtered(request):
    q = request.GET.get("q", "").strip()
    show = request.GET.get("show", "active")
    qs = Employee.objects.select_related("department", "position", "status", "employee_type", "work_location")
    if show == "probation" and request.user.employee_sees_all:   # the probation dates are not for View access
        qs = qs.filter(active=True, status__is_probation=True, probation_end__lt=timezone.localdate())
    elif show == "active" or show == "probation":
        qs = qs.filter(active=True)
    elif show == "inactive":
        qs = qs.filter(active=False)
    if q:
        qs = qs.filter(Q(employee_id__icontains=q) | Q(first_name__icontains=q) | Q(last_name__icontains=q))
    return qs, q, show


@viewer
def employee_list(request):
    qs, q, show = _filtered(request)
    page = Paginator(qs, 25).get_page(request.GET.get("page"))
    sees_all = request.user.employee_sees_all
    shows = [("active", "Active"), ("inactive", "Inactive"), ("all", "Everyone")]
    if sees_all:
        shows.insert(1, ("probation", "Probation overdue"))
    years = EmployeeSettings.get().retention_years if request.user.is_admin else None
    return render(request, "employees.html", {
        "page": page, "q": q, "show": show if (sees_all or show != "probation") else "active", "shows": shows,
        "can_manage": request.user.can_manage_employees, "sees_all": sees_all,
        "is_admin": request.user.is_admin, "retention_due": retention.due(years).count() if years else None,
    })


# --------------------------------------------------------------------------
# One employee
# --------------------------------------------------------------------------
def _get(pk):
    return get_object_or_404(Employee.objects.select_related(
        "department", "position", "status", "employee_type", "work_location"), pk=pk)


@viewer
def employee_detail(request, pk):
    emp = _get(pk)
    full = request.user.employee_sees_all
    reveal = full and request.GET.get("reveal") == "1"
    _log(emp, request.user, "Revealed salary and ID numbers" if reveal else "Opened the record")
    history = []
    if full:
        for row in reversed(salary_history.history(emp)):               # newest first
            amount = row["amount"]
            row["shown"] = (L.inr(amount) if reveal else "Hidden") if amount is not None else "Not set"
            row["pct"] = row["change"] if reveal else None
            history.append(row)
    left = emp.probation_days_left if request.user.can_manage_employees else None
    ctx = {"e": emp, "full": full, "reveal": reveal, "can_manage": request.user.can_manage_employees,
           "is_admin": request.user.is_admin, "salary_history": history,
           "probation_left": left,
           "probation_note": (left is not None and left <= EmployeeSettings.get().remind_days),
           "probation_abs": abs(left) if left is not None else None,
           "documents": emp.documents.all() if full else [],
           "log": emp.log.select_related("actor")[:30] if request.user.can_manage_employees else []}
    if full:
        from .views_letters import available_kinds
        ctx["letters"] = emp.letters.select_related("issued_by")
        ctx["letter_kinds"] = available_kinds(emp) if request.user.can_manage_employees else []
    return render(request, "employee_detail.html", ctx)


def _save_photo(emp, f):
    emp.photo.save(f.name, f, save=False)


def _save_files(emp, files, user):
    for f in files:
        EmployeeDocument.objects.create(employee=emp, file=f, name=f.name[:200], size=f.size, uploaded_by=user)


def _changes(before, after):
    out = []
    for label, old in before.items():
        if old != after[label]:
            out.append(f"{label} changed" if label in SECRET else f"{label}: {old or 'none'} → {after[label] or 'none'}")
    return out


SECRET = {"Salary", "Aadhaar", "PAN", "Date of birth", "Religion", "Emergency contact", "Emergency number", "Address"}


def _snapshot(e):
    return {
        "Name": e.full_name, "Gender": e.gender, "Date of birth": str(e.date_of_birth or ""),
        "Marital status": e.marital_status, "Nationality": e.nationality, "Religion": e.religion,
        "Mobile": e.mobile, "Email": e.email, "Landline": e.landline,
        "Emergency contact": e.emergency_contact, "Emergency number": e.emergency_number,
        "Aadhaar": e.aadhaar, "PAN": e.pan, "Salary": e.salary,
        "Department": e.department.name, "Position": e.position.name, "Date hired": str(e.date_hired),
        "Status": e.status.name, "Type": e.employee_type.name if e.employee_type_id else "",
        "Work location": e.work_location.name, "Probation end": str(e.probation_end or ""),
        "Regularization date": str(e.regularization_date or ""), "Address": e.complete_address,
    }


def _form_page(request, form, emp, problems):
    return render(request, "employee_form.html", {
        "form": form, "e": emp, "new": emp is None or not emp.pk, "problems": problems,
        "doc_mb": DOC_MB, "photo_mb": PHOTO_MB,
        "documents": emp.documents.all() if emp and emp.pk else [],
    })


def _handle(request, emp):
    new = emp is None
    if emp is not None and emp.erased_on:
        messages.error(request, "This record's personal details were erased, so it cannot be edited. "
                                "If the person returns, add them as a new employee.")
        return redirect("employee_detail", emp.pk)
    form = EmployeeForm(request.POST or None, instance=emp)
    problems = []
    if request.method == "POST":
        files = request.FILES.getlist("files")
        photo = request.FILES.get("photo")
        problems += check_files(files, DOC_SIGNATURES, DOC_MB)
        if photo:
            problems += check_files([photo], PHOTO_SIGNATURES, PHOTO_MB)
        if form.is_valid() and not problems:
            before = None if new else _snapshot(Employee.objects.select_related(
                "department", "position", "status", "employee_type", "work_location").get(pk=emp.pk))
            e = form.save(commit=False)
            if new:
                e.employee_id = Employee.next_id(e.work_location)
                e.created_by = request.user
            e.updated_by = request.user
            e.aadhaar, e.pan, e.salary = (form.cleaned_data["aadhaar"], form.cleaned_data["pan"],
                                          form.cleaned_data["salary"])
            e.save()
            if photo:
                _save_photo(e, photo)
                e.save()
            _save_files(e, files, request.user)
            if new:
                salary_history.record_salary(e, e.salary, e.date_hired, "Joining salary", request.user)
            elif salary_history._clean(before["Salary"]) != salary_history._clean(e.salary):
                salary_history.record_salary(e, e.salary, form.cleaned_data.get("salary_effective"),
                                             "Changed on the record", request.user)
            if new:
                _log(e, request.user, "Added the record")
                messages.success(request, f"{e.full_name} added as {e.employee_id}.")
            else:
                e = _get(e.pk)
                for line in _changes(before, _snapshot(e)) or ["Saved with no field changes"]:
                    _log(e, request.user, line)
                if photo:
                    _log(e, request.user, "Changed the photo")
                if files:
                    _log(e, request.user, "Added documents: " + ", ".join(f.name for f in files))
                messages.success(request, f"{e.full_name}'s record saved.")
            return redirect("employee_detail", e.pk)
    return _form_page(request, form, emp, problems)


@manager
def employee_new(request):
    return _handle(request, None)


@manager
def employee_edit(request, pk):
    return _handle(request, _get(pk))


@manager
@require_POST
def employee_active(request, pk):
    emp = _get(pk)
    if emp.erased_on and not emp.active:
        messages.error(request, "This record's personal details were erased, so it cannot be made active again. "
                                "If the person returns, add them as a new employee.")
        return redirect("employee_detail", emp.pk)
    if emp.active:
        reason = " ".join(request.POST.get("reason", "").split())[:250]
        if not reason:
            messages.error(request, "Give a reason before marking an employee inactive.")
            return redirect("employee_detail", emp.pk)
        emp.active, emp.inactive_on, emp.inactive_reason = False, date.today(), reason
        _log(emp, request.user, f"Marked inactive: {reason}")
    else:
        emp.active, emp.inactive_on, emp.inactive_reason = True, None, ""
        _log(emp, request.user, "Marked active again")
    emp.updated_by = request.user
    emp.save()
    messages.success(request, f"{emp.full_name} is now {'active' if emp.active else 'inactive'}.")
    return redirect("employee_detail", emp.pk)


# --------------------------------------------------------------------------
# Files
# --------------------------------------------------------------------------
@viewer
def employee_photo(request, pk):
    emp = get_object_or_404(Employee, pk=pk)
    if not emp.photo:
        raise Http404
    try:
        resp = FileResponse(emp.photo.open("rb"), filename=emp.photo.name.rsplit("/", 1)[-1])
    except FileNotFoundError:
        raise Http404
    return _safe(resp)


@viewer
def employee_doc(request, pk):
    if not request.user.employee_sees_all:
        raise Http404
    d = get_object_or_404(EmployeeDocument.objects.select_related("employee"), pk=pk)
    _log(d.employee, request.user, f"Opened document {d.name}")
    return serve_document(request, d)


@manager
@require_POST
def employee_doc_delete(request, pk):
    d = get_object_or_404(EmployeeDocument.objects.select_related("employee"), pk=pk)
    _log(d.employee, request.user, f"Removed document {d.name}")
    emp_pk = d.employee_id
    d.file.delete(save=False)
    d.delete()
    messages.success(request, "Document removed.")
    return redirect("employee_edit", emp_pk)


# --------------------------------------------------------------------------
# Excel export
# --------------------------------------------------------------------------
@viewer
def employee_export(request):
    from openpyxl import Workbook
    from openpyxl.styles import Font
    rows, q, show = _filtered(request)
    rows = list(rows)
    full = request.user.employee_sees_all
    head = ["Employee ID", "First name", "Last name", "Department", "Position", "Date hired", "Status", "Type",
            "Work location", "Mobile", "Email", "Active"]
    if full:
        head += ["Gender", "Date of birth", "Marital status", "Nationality", "Religion", "Landline",
                 "Emergency contact", "Emergency number", "Aadhaar", "PAN", "Annual salary (INR)", "Probation end",
                 "Regularization date", "Address", "Inactive on"]
    wb = Workbook()
    ws = wb.active
    ws.title = "Employees"
    ws.append(head)
    for c in ws[1]:
        c.font = Font(bold=True)
    for e in rows:
        line = [e.employee_id, e.first_name, e.last_name, e.department.name, e.position.name, e.date_hired,
                e.status.name, e.employee_type.name if e.employee_type_id else "", e.work_location.name,
                e.mobile, e.email, "Yes" if e.active else "No"]
        if full:
            line += [e.gender, e.date_of_birth, e.marital_status, e.nationality, e.religion, e.landline,
                     e.emergency_contact, e.emergency_number, e.aadhaar, e.pan,
                     float(e.salary) if e.salary else None, e.probation_end, e.regularization_date,
                     e.complete_address, e.inactive_on]
        ws.append(line)
    dates = {"Date hired", "Date of birth", "Probation end", "Regularization date", "Inactive on"}
    texts = {"Aadhaar", "PAN", "Mobile", "Landline", "Emergency number"}  # text, so Excel keeps leading zeros
    for i, h in enumerate(head, start=1):
        letter = ws.cell(1, i).column_letter
        ws.column_dimensions[letter].width = 18
        for cell in ws[letter][1:]:
            if h in dates:
                cell.number_format = "dd mmm yyyy"
            elif h in texts:
                cell.number_format = "@"
    buf = io.BytesIO()
    wb.save(buf)
    EmployeeLog.objects.create(actor=request.user, label="Export",
                               text=f"Exported {len(rows)} employee record{'s' if len(rows) != 1 else ''}"
                                    f"{' with all details' if full else ' (limited details)'}")
    resp = HttpResponse(buf.getvalue(),
                        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    resp["Content-Disposition"] = f'attachment; filename="employees-{date.today():%Y-%m-%d}.xlsx"'
    return resp


# --------------------------------------------------------------------------
# Drop-down lists
# --------------------------------------------------------------------------
@manager
def employee_options(request):
    if request.method == "POST":
        kind = request.POST.get("kind", "")
        if kind not in dict(EmployeeOption.KINDS):
            raise Http404
        if request.POST.get("do") == "add":
            name = " ".join(request.POST.get("name", "").split())[:80]
            if not name:
                messages.error(request, "Type a name to add.")
            else:
                opt, made = EmployeeOption.objects.get_or_create(kind=kind, name=name)
                if not made and not opt.active:
                    opt.active = True
                    opt.save()
                    messages.success(request, f"{name} is back on the list.")
                elif made:
                    messages.success(request, f"{name} added.")
                else:
                    messages.info(request, f"{name} is already on the list.")
        elif request.POST.get("do") == "probation" and kind == EmployeeOption.STATUS:
            opt = get_object_or_404(EmployeeOption, pk=request.POST.get("id") or 0, kind=kind)
            opt.is_probation = not opt.is_probation
            opt.save()
            messages.success(request, f"{opt.name} is {'now' if opt.is_probation else 'no longer'} a probation status.")
        elif request.POST.get("do") == "toggle":
            opt = get_object_or_404(EmployeeOption, pk=request.POST.get("id") or 0, kind=kind)
            opt.active = not opt.active
            opt.save()
            messages.success(request, f"{opt.name} {'is back on the list' if opt.active else 'hidden from new records'}.")
        return redirect("employee_options")
    groups = [(k, label, EmployeeOption.objects.filter(kind=k)) for k, label in EmployeeOption.KINDS]
    return render(request, "employee_options.html", {"groups": groups})


# --------------------------------------------------------------------------
# Import from Excel
# --------------------------------------------------------------------------
IMPORT_MAX_BYTES = 5 * 1024 * 1024
IMPORT_KEEP_SECONDS = 3600  # an upload holds Aadhaar numbers and salaries, so it does not stay long


def _import_folder():
    import time
    from . import state
    folder = state.status_dir() / "employee_imports"
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.glob("*.xlsx"):
        if time.time() - old.stat().st_mtime > IMPORT_KEEP_SECONDS:
            old.unlink(missing_ok=True)
    return folder


def _import_path(token):
    if not re.fullmatch(r"[A-Za-z0-9_-]{20,64}", token or ""):
        return None
    path = _import_folder() / f"{token}.xlsx"
    return path if path.exists() else None


@manager
def employee_import(request):
    import secrets
    from . import employee_import as imp
    step = request.POST.get("step") if request.method == "POST" else ""
    if step == "check":
        upload = request.FILES.get("file")
        if not upload:
            messages.error(request, "Choose the Excel file first.")
            return redirect("employee_import")
        if upload.size > IMPORT_MAX_BYTES:
            messages.error(request, "That file is larger than 5 MB.")
            return redirect("employee_import")
        data = upload.read()
        try:
            plan = imp.read(data)
        except imp.ImportFileError as exc:
            messages.error(request, str(exc))
            return redirect("employee_import")
        token = secrets.token_urlsafe(24)
        (_import_folder() / f"{token}.xlsx").write_bytes(data)
        return render(request, "employee_import.html", {"plan": plan, "token": token, "file_name": upload.name})
    if step == "import":
        path = _import_path(request.POST.get("token"))
        if not path:
            messages.error(request, "That upload has expired. Upload the file again.")
            return redirect("employee_import")
        try:
            plan = imp.read(path.read_bytes())  # checked again: the records may have changed meanwhile
        except imp.ImportFileError as exc:
            messages.error(request, str(exc))
            return redirect("employee_import")
        if plan.errors:
            return render(request, "employee_import.html", {"plan": plan, "token": path.stem, "file_name": "the file"})
        counts = imp.apply(plan, request.user)
        path.unlink(missing_ok=True)
        return render(request, "employee_import.html", {"done": counts})
    return render(request, "employee_import.html", {})


@manager
def employee_import_template(request):
    from . import employee_import as imp
    resp = HttpResponse(imp.template(),
                        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    resp["Content-Disposition"] = 'attachment; filename="employee-import-template.xlsx"'
    return resp



@manager
def employee_probation_settings(request):
    cfg = EmployeeSettings.get()
    statuses = EmployeeOption.objects.filter(kind=EmployeeOption.STATUS, active=True, is_probation=False)
    errors = []
    if request.method == "POST":
        p = request.POST
        try:
            days = int(p.get("remind_days", ""))
            if not 1 <= days <= 90:
                raise ValueError
        except ValueError:
            errors.append("Enter the reminder days as a number from 1 to 90.")
            days = cfg.remind_days
        target = statuses.filter(pk=p.get("auto_status") or 0).first()
        auto = p.get("auto_enabled") == "on"
        if auto and not target:
            errors.append("Choose the status to switch to, or turn the automatic switch off.")
        if not errors:
            cfg.remind_days, cfg.auto_enabled, cfg.auto_status = days, auto, target
            cfg.save()
            _log_setting(request.user, cfg)
            messages.success(request, "Probation settings saved.")
            return redirect("employee_probation_settings")
        cfg.remind_days, cfg.auto_enabled = days, auto
    return render(request, "employee_probation.html", {
        "cfg": cfg, "statuses": statuses, "errors": errors,
        "probation_statuses": EmployeeOption.objects.filter(kind=EmployeeOption.STATUS, is_probation=True)})


def _log_setting(user, cfg):
    EmployeeLog.objects.create(
        actor=user, label="Probation settings",
        text=f"Reminders {cfg.remind_days} days before; automatic switch "
             f"{'on, to ' + cfg.auto_status.name if cfg.auto_enabled and cfg.auto_status else 'off'}")


# --------------------------------------------------------------------------
# Activity across all employees
# --------------------------------------------------------------------------
ACTIVITY_SCOPES = [
    ("", "Everything"),
    ("changes", "Everything except records being opened"),
    ("general", "Not about one person (imports, exports, settings)"),
    ("reveals", "Salary and ID numbers shown"),
    ("documents", "Documents opened or changed"),
    ("letters", "Letters"),
    ("probation", "Probation"),
]


@manager
def employee_activity(request):
    """Everything done in Employee records, newest first. Imports and exports belong to no one employee, so
    this is the only place they can be seen together with the rest."""
    g = request.GET
    qs = EmployeeLog.objects.select_related("actor", "employee")
    scope = g.get("scope", "")
    if scope == "changes":
        qs = qs.exclude(text="Opened the record")
    elif scope == "general":
        qs = qs.filter(employee__isnull=True)
    elif scope == "reveals":
        qs = qs.filter(text__startswith="Revealed")
    elif scope == "documents":
        qs = qs.filter(text__icontains="document")
    elif scope == "letters":
        qs = qs.filter(text__icontains="letter")
    elif scope == "probation":
        qs = qs.filter(Q(text__icontains="probation") | Q(text__icontains="regularization"))
    if g.get("who", "").isdigit():
        qs = qs.filter(actor_id=int(g["who"]))
    q = g.get("q", "").strip()
    if q:
        qs = qs.filter(Q(text__icontains=q) | Q(label__icontains=q))
    for key, field in (("from", "at__date__gte"), ("to", "at__date__lte")):
        try:
            qs = qs.filter(**{field: datetime.strptime(g.get(key, ""), "%Y-%m-%d").date()})
        except ValueError:
            pass
    page = Paginator(qs, 50).get_page(g.get("page"))
    from .models import User
    people = User.objects.filter(pk__in=EmployeeLog.objects.exclude(actor=None).values("actor")).order_by(
        "first_name", "username")
    return render(request, "employee_activity.html", {
        "page": page, "scopes": ACTIVITY_SCOPES, "people": people, "f": g,
        "query": "&".join(f"{k}={v}" for k, v in g.items() if k != "page" and v)})


# --------------------------------------------------------------------------
# Retention and erasure (administrators)
# --------------------------------------------------------------------------
def _erase_checked(request):
    """The reason and typed confirmation for an erasure, or an error sentence."""
    reason = " ".join(request.POST.get("reason", "").split())[:300]
    if not reason:
        return None, "Give the reason for erasing."
    if request.POST.get("confirm", "").strip() != "ERASE":
        return None, "Type ERASE in the box to confirm. Nothing was erased."
    return reason, ""


@admin_only
def employee_retention(request):
    cfg = EmployeeSettings.get()
    if request.method == "POST":
        p = request.POST
        if p.get("do") == "settings":
            raw = p.get("retention_years", "").strip()
            try:
                years = int(raw) if raw else None
                if years is not None and not 1 <= years <= 50:
                    raise ValueError
            except ValueError:
                messages.error(request, "Enter the number of years from 1 to 50, or leave it empty for no limit.")
                return redirect("employee_retention")
            cfg.retention_years = years
            cfg.save()
            EmployeeLog.objects.create(actor=request.user, label="Retention settings",
                                       text=f"Keep details of people who left for {years} years"
                                            if years else "No retention limit")
            messages.success(request, "Retention period saved.")
            return redirect("employee_retention")
        if p.get("do") == "erase":
            reason, problem = _erase_checked(request)
            if problem:
                messages.error(request, problem)
                return redirect("employee_retention")
            ids = [int(x) for x in p.getlist("ids") if x.isdigit()]
            people = list(retention.due(cfg.retention_years).filter(pk__in=ids))   # only people really due
            if not people:
                messages.error(request, "Choose at least one person from the list.")
                return redirect("employee_retention")
            for e in people:
                retention.erase_details(e, request.user, reason)
            messages.success(request, f"Personal details erased for {len(people)} "
                                      f"{'person' if len(people) == 1 else 'people'}.")
            return redirect("employee_retention")
        raise Http404
    years = cfg.retention_years
    return render(request, "employee_retention.html", {
        "cfg": cfg, "due": retention.due(years).select_related("department", "position", "work_location")
        if years else [],
        "erased": Employee.objects.filter(erased_on__isnull=False).order_by("-erased_on")[:20],
        "cutoff": retention.cutoff(timezone.localdate(), years) if years else None})


@admin_only
@require_POST
def employee_erase(request, pk):
    """Erase one person's details now, for example after a request to delete their data."""
    emp = _get(pk)
    if emp.active:
        messages.error(request, "Mark the employee inactive first. Only people who have left can be erased.")
        return redirect("employee_detail", emp.pk)
    reason, problem = _erase_checked(request)
    if problem:
        messages.error(request, problem)
        return redirect("employee_detail", emp.pk)
    retention.erase_details(emp, request.user, reason)
    messages.success(request, f"{emp.full_name}'s personal details were erased.")
    return redirect("employee_detail", emp.pk)
