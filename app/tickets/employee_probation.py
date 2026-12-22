"""Probation watching for Employee records.

Once a day (from the background worker):
  1. If the automatic switch is on, anyone still on a probation status whose regularization date has arrived gets the
     chosen status, and the HR team is told.
  2. People still on probation whose probation end date is near, or has passed, are reminded about: once when the
     end is within the reminder days, and once when it is overdue. Changing the end date starts the reminders again.
Reminders go to administrators and people with Manage access to Employee records. They name the employee and
the dates, never salary or ID numbers."""
from django.db.models import Q
from django.utils import timezone

from . import notify as nt
from .models import Employee, EmployeeLog, EmployeeSettings, User

SOON, OVERDUE = 1, 2


def managers():
    return list(User.objects.filter(is_active=True).filter(
        Q(role=User.ADMIN) | Q(is_superuser=True) | Q(employee_access="manage")))


def probation_checks(today=None):
    """Returns (reminders sent, statuses switched)."""
    today = today or timezone.localdate()
    cfg = EmployeeSettings.get()
    people = managers()
    live = Employee.objects.filter(active=True, status__is_probation=True).select_related("status", "work_location")
    switched = sent = 0

    if cfg.auto_enabled and cfg.auto_status_id and not cfg.auto_status.is_probation:
        for e in live.filter(regularization_date__isnull=False, regularization_date__lte=today):
            old = e.status.name
            e.status = cfg.auto_status
            e.save(update_fields=["status", "updated_at"])
            EmployeeLog.objects.create(
                employee=e, label=f"{e.full_name} ({e.employee_id})"[:250], actor=None,
                text=f"Status changed from {old} to {cfg.auto_status.name} automatically: the regularization date "
                     f"({e.regularization_date:%d %b %Y}) was reached"[:500])
            nt.notify(people, None, f"{e.full_name} is now {cfg.auto_status.name}",
                      f"{e.employee_id}: status changed from {old} on the regularization date.",
                      kind="other", link=f"/employees/{e.pk}/")
            switched += 1

    for e in live.filter(probation_end__isnull=False):
        if e.probation_alert_for != e.probation_end:  # new date, or it was changed: start again
            e.probation_alert_for, e.probation_alert_stage = e.probation_end, 0
        left = (e.probation_end - today).days
        stage = OVERDUE if left < 0 else SOON if left <= cfg.remind_days else 0
        if stage and stage > e.probation_alert_stage:
            if not (stage == OVERDUE and e.probation_alert_stage == 0 and left < -30):  # long over when recorded
                when = ("ended " + (f"{-left} day{'s' if left != -1 else ''} ago" if left < -1 else "yesterday")
                        if left < 0 else "ends today" if left == 0 else f"ends in {left} day{'s' if left != 1 else ''}")
                nt.notify(people, None, f"Probation {when}: {e.full_name}",
                          f"{e.employee_id}, {e.position.name}, {e.work_location.name}. Probation end "
                          f"{e.probation_end:%d %b %Y}. "
                          + ("Update the status or issue a confirmation letter." if left < 0
                             else "Decide on confirmation and issue the letter."),
                          urgent=left < 0, kind="other", link=f"/employees/{e.pk}/")
                sent += 1
            e.probation_alert_stage = stage
        e.save(update_fields=["probation_alert_for", "probation_alert_stage"])
    return sent, switched
