"""Salary history: every change of an employee's annual salary is kept as a line, with the date it applies from and
why. The salary on the record is the current one; this module adds the history behind it.

Amounts are encrypted and never written to the activity log."""
from decimal import Decimal, InvalidOperation

from django.utils import timezone

from .models import SalaryRevision


def _clean(value):
    """The amount as the record stores it, '600000.00', or '' when there is none."""
    text = str(value or "").replace(",", "").strip()
    if not text:
        return ""
    try:
        return str(Decimal(text).quantize(Decimal("0.01")))
    except InvalidOperation:
        return text


def record_salary(employee, amount, effective_date, reason, user=None, letter=None):
    """Add a line of history when the salary is different from the newest line. Returns the line, or None.

    A salary that is removed is recorded too (shown as 'Not set') so the history never claims a salary that is gone."""
    new = _clean(amount)
    latest = employee.salary_revisions.order_by("-pk").first()
    if latest is None and not new:
        return None
    if latest is not None and _clean(latest.annual_salary) == new:
        return None
    return SalaryRevision.objects.create(
        employee=employee, annual_salary=new, effective_date=effective_date or timezone.localdate(),
        reason=reason[:200], letter=letter, created_by=user)


def history(employee):
    """The lines oldest first, each with its change from the line before as a percentage (None when not workable)."""
    lines = sorted(employee.salary_revisions.all(), key=lambda r: (r.effective_date, r.pk))
    out, previous = [], None
    for r in lines:
        try:
            amount = Decimal(r.annual_salary) if r.annual_salary else None
        except InvalidOperation:
            amount = None
        change = None
        if amount is not None and previous:
            change = ((amount - previous) / previous * 100).quantize(Decimal("0.1"))
        out.append({"line": r, "amount": amount, "change": change})
        previous = amount if amount else previous
    return out
