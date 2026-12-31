"""Keeping personal data only as long as it is needed.

An employee who has left (inactive) can have their personal details erased: Aadhaar, PAN, salary and its history, birth date, family and
emergency details, contact details, address, photo and scanned documents. What stays is the record of who worked here and
when: employee ID, name, gender, department, position, status, type, work location, the dates, and the letters that were
issued (they are the organisation's own record of what it promised and certified). Erasing cannot be undone, so it
needs an administrator, a reason and a typed confirmation, and it is written to the activity log without any of the values.
"""
from datetime import date

from django.db import transaction
from django.utils import timezone

from .models import Employee, EmployeeLog

TEXT_FIELDS = ["aadhaar", "pan", "salary", "marital_status", "religion", "nationality", "mobile", "email", "landline",
               "emergency_contact", "emergency_number", "house", "street", "locality", "city", "state", "pin_code"]


def cutoff(today, years):
    """The latest 'left on' date that is old enough to be due, for a retention period in years."""
    try:
        return today.replace(year=today.year - years)
    except ValueError:                                  # 29 February
        return today.replace(year=today.year - years, day=28)


def due(years, today=None):
    """Inactive employees who left at least `years` ago and whose details have not been erased yet."""
    if not years:
        return Employee.objects.none()
    today = today or timezone.localdate()
    return Employee.objects.filter(active=False, erased_on__isnull=True, inactive_on__isnull=False,
                                   inactive_on__lte=cutoff(today, years))


def erase_details(emp, user, reason, today=None):
    """Erase an inactive employee's personal details. Returns the number of documents removed."""
    if emp.active:
        raise ValueError("Only an employee who has left can have their details erased.")
    if emp.erased_on:
        return 0
    today = today or timezone.localdate()
    with transaction.atomic():
        removed = 0
        for d in list(emp.documents.all()):
            d.file.delete(save=False)
            d.delete()
            removed += 1
        emp.salary_revisions.all().delete()                  # the salary history is part of the salary
        if emp.photo:
            emp.photo.delete(save=False)
        for f in TEXT_FIELDS:
            setattr(emp, f, "")
        emp.date_of_birth = None
        emp.erased_on = today
        emp.updated_by = user
        emp.save()                                       # also clears the Aadhaar and PAN lookup values
        EmployeeLog.objects.create(
            employee=emp, label=f"{emp.full_name} ({emp.employee_id})"[:250], actor=user,
            text=(f"Personal details erased ({removed} document{'s' if removed != 1 else ''} removed): "
                  f"{reason}")[:500])
    return removed
