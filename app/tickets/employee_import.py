"""
Employee records: bulk import from Excel.

template() gives a workbook with one column per form field, drop-down lists taken from the lists in DiagTrack, and a
Read me sheet. read() checks every row with the same rules as the employee form; apply() saves the whole file in one
transaction, so a file is either imported completely or not at all.

Rules:
  - a row whose Aadhaar number is already on record updates that employee; any other row adds a new employee whose ID
    is made from the work location
  - on an update, a filled cell sets the value and an empty cell leaves the existing value as it is
  - a department, position, status or type that is not on the lists is refused (add it under Drop-down lists first)
  - nobody is deleted by an import, photos and scanned documents cannot come from Excel
  - the activity log gets the field names that changed, never salary or ID numbers
"""
import io
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal

from django.db import transaction

from .models import Centre, Employee, EmployeeLog, EmployeeOption

MAX_ROWS = 2000


class ImportFileError(Exception):
    pass


# (heading, form field, required for a new employee, what to type)
COLUMNS = [
    ("First name", "first_name", True, "Text"),
    ("Last name", "last_name", True, "Text"),
    ("Gender", "gender", True, "Female, Male or Other"),
    ("Date of birth", "date_of_birth", False, "A date, for example 31/12/1990"),
    ("Marital status", "marital_status", False, "Single, Married, Divorced or Widowed"),
    ("Nationality", "nationality", False, "Text; blank means Indian on a new row"),
    ("Religion", "religion", False, "Hindu, Muslim, Christian, Sikh, Buddhist, Jain, Other or Prefer not to say"),
    ("Mobile", "mobile", False, "Digits"),
    ("Email", "email", False, "An email address"),
    ("Landline", "landline", False, "Digits"),
    ("Emergency contact", "emergency_contact", False, "A name"),
    ("Emergency number", "emergency_number", False, "Digits"),
    ("Aadhaar number", "aadhaar", True, "12 digits. This is how an existing employee is found for an update"),
    ("PAN card number", "pan", False, "For example ABCDE1234F"),
    ("Department", "department", True, "Must be on the Department list"),
    ("Position", "position", True, "Must be on the Position list"),
    ("Date hired", "date_hired", True, "A date, for example 01/06/2024"),
    ("Employment status", "status", True, "Must be on the Status list"),
    ("Employee type", "employee_type", False, "Must be on the Type list"),
    ("Work location", "work_location", True, "A centre's short code or its name"),
    ("Annual salary (INR)", "salary", False, "A number: the yearly amount"),
    ("Probation end date", "probation_end", False, "A date"),
    ("Regularization date", "regularization_date", False, "A date"),
    ("House or block no.", "house", False, "Text"),
    ("Street", "street", False, "Text"),
    ("Locality", "locality", False, "Text"),
    ("City", "city", False, "Text"),
    ("State", "state", False, "Text"),
    ("PIN code", "pin_code", False, "Digits"),
]
FIELD_LABEL = {k: h for h, k, _, _ in COLUMNS}
OPTION_KIND = {"department": "department", "position": "position", "status": "status", "employee_type": "type"}
CHOICES = {"gender": Employee.GENDERS, "marital_status": Employee.MARITAL, "religion": Employee.RELIGIONS}
DATES = {"date_of_birth", "date_hired", "probation_end", "regularization_date"}
DIGITS = {"mobile", "landline", "emergency_number", "pin_code", "aadhaar"}

ALIASES = {
    "aadhaar": ["aadhar", "aadharnumber", "aadhaarnumber"], "pan": ["pan", "pannumber", "pancard"],
    "status": ["status", "employmentstatus"], "date_hired": ["datehired", "hiredate", "dateofjoining", "joiningdate"],
    "work_location": ["worklocation", "location", "centre", "center"], "position": ["position", "positiontitle", "title"],
    "employee_type": ["employeetype", "type"], "salary": ["salary", "salaryinr"],
    "probation_end": ["probationenddate", "probationend"], "pin_code": ["pincode", "pin", "zipcode"],
    "house": ["houseorblockno", "houseblocklotno", "house"], "mobile": ["mobile", "mobilenumber"],
    "date_of_birth": ["dateofbirth", "dob"],
}


def _key(heading):
    return re.sub(r"[^a-z0-9]", "", str(heading or "").lower())


def _heading_map():
    out = {}
    for h, k, _, _ in COLUMNS:
        out[_key(h)] = k
        for a in ALIASES.get(k, []):
            out[a] = k
    return out


@dataclass
class Row:
    number: int
    label: str = ""
    action: str = "error"       # new, update, same, error
    errors: list = field(default_factory=list)
    form: object = None
    employee: object = None
    changed: list = field(default_factory=list)


@dataclass
class Plan:
    rows: list = field(default_factory=list)

    @property
    def errors(self):
        return [r for r in self.rows if r.action == "error"]

    def count(self, action):
        return sum(1 for r in self.rows if r.action == action)

    @property
    def new_count(self):
        return self.count("new")

    @property
    def update_count(self):
        return self.count("update")

    @property
    def same_count(self):
        return self.count("same")

    @property
    def changing(self):
        return [r for r in self.rows if r.action in ("new", "update")]

    @property
    def empty(self):
        return not self.count("new") and not self.count("update")


# --------------------------------------------------------------------------
# Reading cells
# --------------------------------------------------------------------------
def _text(v):
    if v is None:
        return ""
    if isinstance(v, float) and v == int(v):
        return str(int(v))
    if isinstance(v, (int, Decimal)):
        return str(v)
    return " ".join(str(v).split())


def _date(v):
    if v in (None, ""):
        return ""
    if isinstance(v, datetime):
        return v.date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    t = str(v).strip()
    for fmt in ("%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d", "%d.%m.%Y", "%d %b %Y", "%d %B %Y", "%d/%m/%y"):
        try:
            return datetime.strptime(t, fmt).date().isoformat()
        except ValueError:
            pass
    raise ValueError(f"'{t}' is not a date. Use a form such as 31/12/1990.")


def _lookup_tables():
    options = {}
    for o in EmployeeOption.objects.all():
        options.setdefault(o.kind, {})[o.name.lower()] = o
    centres = {}
    for c in Centre.objects.all():
        centres[c.code.lower()] = c
        centres.setdefault(c.name.lower(), c)
    return options, centres


def _current(emp):
    """The form values of an existing employee, so a row only has to carry what it changes."""
    d = {f: getattr(emp, f) for f in ("first_name", "last_name", "gender", "marital_status", "nationality", "religion",
                                      "mobile", "email", "landline", "emergency_contact", "emergency_number",
                                      "aadhaar", "pan", "salary", "house", "street", "locality", "city", "state",
                                      "pin_code")}
    for f in DATES:
        d[f] = getattr(emp, f).isoformat() if getattr(emp, f) else ""
    for f in ("department", "position", "status", "employee_type", "work_location"):
        d[f] = getattr(emp, f"{f}_id") or ""
    return d


# --------------------------------------------------------------------------
# Check
# --------------------------------------------------------------------------
def read(data):
    from openpyxl import load_workbook
    from .views_employees import EmployeeForm
    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception:
        raise ImportFileError("That is not an Excel (.xlsx) file. Download the template and fill it in.")
    ws = wb["Employees"] if "Employees" in wb.sheetnames else wb[wb.sheetnames[0]]
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        raise ImportFileError("The file is empty.")
    mapping = _heading_map()
    columns = {}
    for i, h in enumerate(rows[0]):
        k = mapping.get(_key(h))
        if k and k not in columns:
            columns[k] = i
    missing = [h for h, k, req, _ in COLUMNS if req and k not in columns]
    if missing:
        raise ImportFileError("These columns are missing from the first row: " + ", ".join(missing)
                              + ". Download the template to see the exact headings.")
    body = [(n, r) for n, r in enumerate(rows[1:], start=2) if any(_text(c) for c in r)]
    if len(body) > MAX_ROWS:
        raise ImportFileError(f"The file has {len(body)} employees. Import at most {MAX_ROWS} at a time.")

    options, centres = _lookup_tables()
    from .crypto import lookup_hash
    # Every existing Aadhaar and PAN is known by its lookup value, so nobody has to be decrypted for the check.
    known = {"aadhaar": dict(Employee.objects.exclude(aadhaar_key=None).values_list("aadhaar_key", "pk")),
             "pan": dict(Employee.objects.exclude(pan_key=None).values_list("pan_key", "pk"))}
    loaded = {}

    def employee_for(aadhaar_number):
        pk = known["aadhaar"].get(lookup_hash(aadhaar_number)) if aadhaar_number else None
        if pk and pk not in loaded:
            loaded[pk] = Employee.objects.select_related("department", "position", "status", "employee_type",
                                                         "work_location").get(pk=pk)
        return loaded.get(pk)

    plan = Plan()
    seen_aadhaar, seen_pan = {}, {}
    for number, cells in body:
        row = Row(number=number)
        plan.rows.append(row)
        raw = {k: cells[i] if i < len(cells) else None for k, i in columns.items()}
        aadhaar = re.sub(r"[\s-]", "", _text(raw.get("aadhaar")))
        existing = employee_for(aadhaar)
        row.employee = existing
        values = _current(existing) if existing else {"nationality": "Indian"}
        errors = []

        for fkey, v in raw.items():
            try:
                if fkey in DATES:
                    t = _date(v)
                elif fkey in OPTION_KIND:
                    t = _text(v)
                else:
                    t = _text(v)
            except ValueError as exc:
                errors.append(f"{FIELD_LABEL[fkey]}: {exc}")
                continue
            if t == "":
                continue
            if fkey in OPTION_KIND:
                opt = options.get(OPTION_KIND[fkey], {}).get(t.lower())
                if not opt:
                    errors.append(f'{FIELD_LABEL[fkey]} "{t}" is not on the list. Add it under Drop-down lists '
                                  f"first, or correct the spelling.")
                elif not opt.active and not (existing and getattr(existing, f"{fkey}_id") == opt.pk):
                    errors.append(f'{FIELD_LABEL[fkey]} "{t}" is hidden. Show it again under Drop-down lists first.')
                else:
                    values[fkey] = opt.pk
            elif fkey == "work_location":
                c = centres.get(t.lower())
                if not c:
                    errors.append(f'Work location "{t}" is not a centre code or name in DiagTrack.')
                elif not c.active and not (existing and existing.work_location_id == c.pk):
                    errors.append(f'Work location "{c.name}" is not active.')
                else:
                    values[fkey] = c.pk
            elif fkey in CHOICES:
                match = next((k for k, _ in CHOICES[fkey] if k.lower() == t.lower()), None)
                if match:
                    values[fkey] = match
                else:
                    errors.append(f'{FIELD_LABEL[fkey]} "{t}" must be one of: '
                                  + ", ".join(k for k, _ in CHOICES[fkey]) + ".")
            elif fkey == "aadhaar":
                values[fkey] = aadhaar
            elif fkey == "pan":
                values[fkey] = t.upper()
            elif fkey == "salary":
                try:  # 45000 and 45,000.00 are the same salary
                    values[fkey] = str(Decimal(t.replace(",", "").replace("₹", "").strip()).quantize(Decimal("0.01")))
                except Exception:
                    values[fkey] = t
            else:
                values[fkey] = t

        row.label = " ".join(x for x in (_text(values.get("first_name")), _text(values.get("last_name"))) if x) \
            or f"Row {number}"
        if aadhaar:
            if aadhaar in seen_aadhaar:
                errors.append(f"The same Aadhaar number is on row {seen_aadhaar[aadhaar]}.")
            seen_aadhaar[aadhaar] = number
        pan = _text(values.get("pan")).upper()
        if pan:
            if pan in seen_pan:
                errors.append(f"The same PAN is on row {seen_pan[pan]}.")
            seen_pan[pan] = number
        if errors:
            row.errors = errors
            continue

        form = EmployeeForm(values, instance=existing, known=known)
        if form.is_valid():
            row.form = form
            if existing is None:
                row.action = "new"
            elif form.has_changed():
                row.action = "update"
                row.changed = [FIELD_LABEL.get(f, f) for f in form.changed_data]
            else:
                row.action = "same"
        else:
            for name, errs in form.errors.items():
                label = FIELD_LABEL.get(name, name)
                row.errors += [f"{label}: {e}" if name != "__all__" else str(e) for e in errs]
    return plan


# --------------------------------------------------------------------------
# Save
# --------------------------------------------------------------------------
def apply(plan, user):
    counts = {"new": 0, "update": 0, "same": plan.count("same")}
    with transaction.atomic():
        for row in plan.rows:
            if row.action not in ("new", "update"):
                continue
            f = row.form
            e = f.save(commit=False)
            e.aadhaar, e.pan, e.salary = f.cleaned_data["aadhaar"], f.cleaned_data["pan"], f.cleaned_data["salary"]
            e.updated_by = user
            if row.action == "new":
                e.employee_id = Employee.next_id(e.work_location)
                e.created_by = user
            e.save()
            from . import employee_salary
            if row.action == "new":
                employee_salary.record_salary(e, e.salary, e.date_hired, "Joining salary (Excel import)", user)
            else:
                employee_salary.record_salary(e, e.salary, None, "Changed by Excel import", user)
            text = ("Added by Excel import" if row.action == "new"
                    else "Updated by Excel import: " + ", ".join(row.changed))
            EmployeeLog.objects.create(employee=e, label=f"{e.full_name} ({e.employee_id})"[:250],
                                       actor=user, text=text[:500])
            counts[row.action] += 1
        EmployeeLog.objects.create(
            actor=user, label="Import",
            text=f"Excel import: {counts['new']} added, {counts['update']} updated, {counts['same']} unchanged")
    return counts


# --------------------------------------------------------------------------
# Template
# --------------------------------------------------------------------------
def template():
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.datavalidation import DataValidation

    wb = Workbook()
    ws = wb.active
    ws.title = "Employees"
    lists = wb.create_sheet("Lists")
    notes = wb.create_sheet("Read me")

    sources = {
        "gender": [k for k, _ in Employee.GENDERS], "marital_status": [k for k, _ in Employee.MARITAL],
        "religion": [k for k, _ in Employee.RELIGIONS],
        "department": [o.name for o in EmployeeOption.objects.filter(kind="department", active=True)],
        "position": [o.name for o in EmployeeOption.objects.filter(kind="position", active=True)],
        "status": [o.name for o in EmployeeOption.objects.filter(kind="status", active=True)],
        "employee_type": [o.name for o in EmployeeOption.objects.filter(kind="type", active=True)],
        "work_location": [c.code for c in Centre.objects.filter(active=True)],
    }
    bold = Font(bold=True)
    req_fill = PatternFill("solid", fgColor="FDE9E7")
    for col, (key, items) in enumerate(sources.items(), start=1):
        lists.cell(1, col, FIELD_LABEL[key] + (" (centre code)" if key == "work_location" else "")).font = bold
        for r, item in enumerate(items, start=2):
            lists.cell(r, col, item)
        lists.column_dimensions[get_column_letter(col)].width = 26

    for i, (heading, key, required, _) in enumerate(COLUMNS, start=1):
        c = ws.cell(1, i, heading + (" *" if required else ""))
        c.font = bold
        c.alignment = Alignment(wrap_text=True, vertical="top")
        if required:
            c.fill = req_fill
        ws.column_dimensions[get_column_letter(i)].width = 20
        if key in sources and sources[key]:
            col = list(sources).index(key) + 1
            dv = DataValidation(type="list", allow_blank=True, showErrorMessage=False,
                                formula1=f"=Lists!${get_column_letter(col)}$2:${get_column_letter(col)}${len(sources[key]) + 1}")
            ws.add_data_validation(dv)
            dv.add(f"{get_column_letter(i)}2:{get_column_letter(i)}{MAX_ROWS + 1}")
        if key in DIGITS or key == "salary":
            for r in range(2, 200):
                ws.cell(r, i).number_format = "@"
        if key in DATES:
            for r in range(2, 200):
                ws.cell(r, i).number_format = "dd/mm/yyyy"
    ws.freeze_panes = "A2"

    lines = [
        "How to use this file",
        "1. Type one employee per row on the Employees sheet, starting at row 2. Columns marked * are required.",
        "2. Department, Position, Employment status and Employee type must match the lists in DiagTrack exactly "
        "(the Lists sheet shows them). A name that is not on the list is refused.",
        "3. Work location is a centre's short code (see the Lists sheet) or its full name.",
        "4. A row whose Aadhaar number is already on record updates that employee; blank cells leave the existing "
        "value as it is. Any other row adds a new employee with a new ID.",
        "5. Nobody is deleted by an import. Photos and scanned documents are added on each employee's page.",
        "6. If any row has a problem, nothing is imported. You see every problem with its row number, fix the file "
        "and upload it again.",
        "7. Delete this file after importing: it holds Aadhaar numbers and salaries.",
        "",
        "Columns",
    ]
    for i, line in enumerate(lines, start=1):
        notes.cell(i, 1, line).font = bold if line in ("How to use this file", "Columns") else Font()
    r = len(lines) + 1
    for heading, _, required, hint in COLUMNS:
        notes.cell(r, 1, f"{heading}{' *' if required else ''}: {hint}")
        r += 1
    notes.column_dimensions["A"].width = 130
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
