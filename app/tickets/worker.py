"""
One round of background work: SLA checks, escalations, auto-close, AMC warnings and sending alerts.
Run every minute by `manage.py runworker` (Docker) or by `manage.py serve` (native Windows).
"""
import logging

from django.db import close_old_connections
from django.utils import timezone

from . import notify, services, state

log = logging.getLogger("diagtrack.worker")


class Worker:
    def __init__(self):
        self.amc_day = None

    def round(self):
        close_old_connections()
        if state.maintenance():
            return "paused for maintenance"
        if state.readonly():
            # Moving to another server: no ticket may change, but waiting alerts still go out.
            sent = notify.send_pending()
            services.beat("worker", f"read-only; {sent} alerts sent")
            return "read-only"
        fired = services.run_sla_checks()
        closed = services.auto_close()
        today = timezone.localdate()
        if self.amc_day != today:  # once a day, and at start
            amc = services.amc_checks()
            ins = services.insurance_checks()
            lic = services.licence_checks()
            pm_sent = services.run_pm_checks()
            try:
                from . import employee_probation
                prob_sent, prob_switched = employee_probation.probation_checks(today)
                if prob_sent or prob_switched:
                    log.info("Probation: %s reminders sent, %s statuses changed.", prob_sent, prob_switched)
            except Exception:
                log.exception("Probation checks failed.")
            self.amc_day = today
            if amc:
                log.info("Sent %s AMC expiry alerts.", amc)
            if ins:
                log.info("Sent %s insurance expiry alerts.", ins)
            if lic:
                log.info("Sent %s licence and certificate expiry alerts.", lic)
            if pm_sent:
                log.info("Auto-generated %s PM tickets.", pm_sent)

        try:  # daily-entry and stock reminders: checked every round, each sent once a day
            from . import consumption_alerts
            staff, summaries, announced = consumption_alerts.consumption_checks()
            if staff or summaries or announced:
                log.info("Daily consumption: %s centre reminders, %s summaries, %s stock items announced.",
                         staff, summaries, announced)
        except Exception:
            log.exception("Daily consumption reminders failed.")

        if today.weekday() == 0:  # Monday: executive summary to management
            try:
                from . import reports
                wr_sent = reports.send_weekly_management_report()
                if wr_sent:
                    log.info("Sent %s weekly management summary emails.", wr_sent)
            except Exception:
                log.exception("Failed to send weekly management report.")

            try:
                from . import insurance_summary
                n = insurance_summary.send_weekly()
                if n:
                    log.info("Sent %s weekly insurance summary emails.", n)
            except Exception:
                log.exception("Failed to send weekly insurance summary.")

        sent = notify.send_pending()
        services.beat("worker", f"{fired} escalations, {closed} auto-closed, {sent} alerts sent")
        if fired or closed or sent:
            log.info("Round done: %s escalations, %s auto-closed, %s alerts sent.", fired, closed, sent)
        return "ok"

    def safe_round(self):
        try:
            return self.round()
        except Exception:  # never let one bad round stop the worker
            log.exception("Worker round failed; trying again next minute.")
            return "error"
        finally:
            close_old_connections()
