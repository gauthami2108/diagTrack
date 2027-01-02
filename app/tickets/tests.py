"""
Automated checks for the rules in the blueprint.
Run with:  python manage.py test
"""
from datetime import date, datetime, timedelta
from decimal import Decimal
from unittest import mock

from django.conf import settings
from django.core.management import call_command
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from . import notify, services
from .models import (ConsumptionCentre, ConsumptionEntry, ConsumptionLog, ConsumptionModality,
                     ConsumptionValue, EmployeeLetter)
from .models import (Category, Centre, Department, Equipment, EscalationRule, Notification, OutboundMessage,
                     SiteSettings, SlaPolicy, Status, Ticket, User)


def at(moment):
    return mock.patch("django.utils.timezone.now", return_value=moment)


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("setup_initial", verbosity=0)
        cls.kkp = Centre.objects.create(code="KKP", name="Kukatpally")
        cls.sec = Centre.objects.create(code="SEC", name="Secunderabad")
        cls.it = Department.objects.get(name="IT")
        cls.bio = Department.objects.get(name="Biomedical")
        cls.fac = Department.objects.get(name="Facilities")

        def user(name, role, centres=(), depts=()):
            u = User.objects.create_user(name, password="Demo@12345", role=role, first_name=name.title(),
                                         email=f"{name}@example.com", mobile="919999999999")
            u.centres.set(centres)
            u.departments.set(depts)
            return u

        cls.req = user("meena", User.REQUESTER, [cls.kkp])
        cls.other = user("divya", User.REQUESTER, [cls.sec])
        cls.it_head = user("srinivas", User.DEPT_HEAD, depts=[cls.it])
        cls.ravi = user("ravi", User.AGENT, depts=[cls.it])
        cls.farah = user("farah", User.AGENT, depts=[cls.it])
        cls.bio_head = user("anand", User.DEPT_HEAD, depts=[cls.bio])
        cls.naveen = user("naveen", User.AGENT, [cls.kkp], [cls.bio])
        cls.cm = user("imran", User.CENTRE_MANAGER, [cls.kkp])
        cls.am = user("kavitha", User.AREA_MANAGER, [cls.kkp, cls.sec])
        cls.director = user("director", User.MANAGEMENT)
        cls.it.head, cls.bio.head = cls.it_head, cls.bio_head
        cls.it.save(), cls.bio.save()
        cls.printer = Category.objects.get(name="Computer or printer")
        cls.aircon = Category.objects.get(name="Air conditioning")
        cls.mri_cat = Category.objects.get(name="MRI fault")
        cls.mri = Equipment.objects.create(centre=cls.kkp, name="MRI 1.5T")

    def raise_ticket(self, category=None, **kw):
        return services.create_ticket(self.req, self.kkp, category or self.printer, "Printer not printing",
                                      "Billing counter printer shows an error.", **kw)


class RoutingTests(Base):
    def test_number_carries_centre_prefix_and_counts_per_centre(self):
        a, b = self.raise_ticket(), self.raise_ticket()
        c = services.create_ticket(self.other, self.sec, self.printer, "x", "y")
        self.assertEqual([a.number, b.number, c.number], ["KKP-000001", "KKP-000002", "SEC-000001"])

    def test_category_decides_department(self):
        self.assertEqual(self.raise_ticket().department, self.it)
        self.assertEqual(self.raise_ticket(self.aircon).department, self.fac)

    def test_equipment_ticket_goes_to_biomedical(self):
        t = self.raise_ticket(self.printer, equipment=self.mri)
        self.assertEqual(t.department, self.bio)
        self.assertEqual(t.assignee, self.naveen)

    def test_round_robin_takes_turns(self):
        owners = [self.raise_ticket().assignee for _ in range(4)]
        self.assertEqual(owners, [self.ravi, self.farah, self.ravi, self.farah])

    def test_least_loaded_picks_the_freer_agent(self):
        self.it.assignment_mode = Department.LEAST_LOADED
        self.it.save()
        first = self.raise_ticket()
        second = self.raise_ticket()
        self.assertNotEqual(first.assignee, second.assignee)

    def test_manual_mode_leaves_ticket_new_and_alerts_head(self):
        self.it.assignment_mode = Department.MANUAL
        self.it.save()
        t = self.raise_ticket()
        self.assertEqual((t.status, t.assignee), (Status.NEW, None))
        self.assertTrue(Notification.objects.filter(user=self.it_head, ticket=t).exists())

    def test_no_agent_for_centre_leaves_it_with_the_head(self):
        t = services.create_ticket(self.other, self.sec, self.mri_cat, "MRI", "down")
        self.assertIsNone(t.assignee)  # naveen covers only KKP
        self.assertTrue(Notification.objects.filter(user=self.bio_head, ticket=t).exists())


class SlaTests(Base):
    def test_default_times(self):
        t = self.raise_ticket()  # P3
        self.assertEqual((t.response_minutes, t.resolution_minutes), (120, 1440))
        self.assertEqual(t.resolution_due - t.created_at, timedelta(hours=24))

    def test_department_override_wins(self):
        SlaPolicy.objects.create(department=self.it, priority="P3", response_minutes=60, resolution_minutes=600)
        self.assertEqual(self.raise_ticket().resolution_minutes, 600)

    def test_patient_impact_makes_p1_and_alerts_managers_urgently(self):
        s = SiteSettings.load()
        s.sms_enabled = s.email_enabled = True
        s.save()
        t = self.raise_ticket(patient_impact=True)
        self.assertEqual(t.priority, "P1")
        for person in (self.it_head, self.cm, self.am):
            self.assertTrue(Notification.objects.filter(user=person, ticket=t, urgent=True).exists(), person)
        self.assertTrue(OutboundMessage.objects.filter(channel="sms").exists())

    def test_hold_pauses_the_clock(self):
        t0 = timezone.now()
        with at(t0):
            t = self.raise_ticket()
            services.start_work(t, t.assignee)
        due = t.resolution_due
        with at(t0 + timedelta(hours=1)):
            services.hold(t, t.assignee, "vendor")
        with at(t0 + timedelta(hours=6)):
            self.assertEqual(services.run_sla_checks(), 0)  # nothing fires while paused
            services.resume(t, t.assignee)
        t.refresh_from_db()
        self.assertEqual(t.resolution_due - due, timedelta(hours=5))
        self.assertAlmostEqual(t.elapsed_seconds(t0 + timedelta(hours=7)), 2 * 3600, delta=2)

    def test_unaccepted_ticket_returns_to_head_and_escalates(self):
        t0 = timezone.now()
        with at(t0):
            t = self.raise_ticket()
        with at(t0 + timedelta(minutes=121)):
            services.run_sla_checks()
        t.refresh_from_db()
        self.assertTrue(t.response_breached)
        self.assertEqual(t.assignee, self.it_head)
        self.assertTrue(Notification.objects.filter(user=self.it_head, title__startswith="Response time missed").exists())

    def test_escalation_ladder_fires_once_per_rule(self):
        t0 = timezone.now()
        with at(t0):
            t = self.raise_ticket()
            services.start_work(t, t.assignee)
        with at(t0 + timedelta(hours=19)):  # 79% of 24h
            self.assertEqual(services.run_sla_checks(), 1)
            self.assertEqual(services.run_sla_checks(), 0)
        with at(t0 + timedelta(hours=25)):
            services.run_sla_checks()
        t.refresh_from_db()
        self.assertTrue(t.resolution_breached)
        self.assertTrue(Notification.objects.filter(user=self.cm, title__startswith="Resolution time missed").exists())
        self.assertFalse(Notification.objects.filter(user=self.am, title__startswith="Still open").exists())
        with at(t0 + timedelta(hours=37)):
            services.run_sla_checks()
        self.assertTrue(Notification.objects.filter(user=self.am, title__startswith="Still open").exists())

    def test_transfer_restarts_the_clock_for_new_department(self):
        t0 = timezone.now()
        with at(t0):
            t = self.raise_ticket()
        with at(t0 + timedelta(hours=3)):
            services.transfer(t, t.assignee, self.fac, "It is an electrical fault")
        t.refresh_from_db()
        self.assertEqual(t.department, self.fac)
        self.assertEqual(t.sla_started_at, t0 + timedelta(hours=3))
        self.assertTrue(t.history.filter(field="department").exists())

    def test_auto_close_after_three_days_and_reopen_window(self):
        t0 = timezone.now()
        with at(t0):
            t = self.raise_ticket()
            agent = t.assignee
            services.start_work(t, agent)
            services.resolve(t, agent, "Replaced the cable.")
        with at(t0 + timedelta(days=2)):
            self.assertEqual(services.auto_close(), 0)
        with at(t0 + timedelta(days=3, minutes=1)):
            self.assertEqual(services.auto_close(), 1)
        t.refresh_from_db()
        self.assertEqual(t.status, Status.CLOSED)
        with at(t0 + timedelta(days=6)):
            services.reopen(t, self.req, "Still not printing")
        t.refresh_from_db()
        self.assertEqual((t.status, t.assignee), (Status.IN_PROGRESS, agent))
        with at(t0 + timedelta(days=6, hours=1)):
            services.resolve(t, agent, "Fixed again.")
        with at(t0 + timedelta(days=14)):
            t.refresh_from_db()
            self.assertNotIn("reopen", services.allowed_actions(self.req, t))


class RuleTests(Base):
    def test_requester_can_raise_priority_once_with_a_reason(self):
        t = self.raise_ticket()
        with self.assertRaises(services.NotAllowed):
            services.change_priority(t, self.req, "P2", "")
        with self.assertRaises(services.NotAllowed):
            services.change_priority(t, self.req, "P4", "lower it")
        services.change_priority(t, self.req, "P2", "Queue is building at the counter")
        t.refresh_from_db()
        self.assertEqual((t.priority, t.resolution_minutes), ("P2", 480))
        with self.assertRaises(services.NotAllowed):
            services.change_priority(t, self.req, "P1", "again")
        services.change_priority(t, self.it_head, "P3", "Workaround in place")

    def test_resolve_needs_a_note_and_stops_downtime(self):
        t = self.raise_ticket(self.mri_cat, equipment=self.mri, equipment_down=True)
        services.start_work(t, self.naveen)
        with self.assertRaises(services.NotAllowed):
            services.resolve(t, self.naveen, "  ")
        services.resolve(t, self.naveen, "Cold head replaced.")
        self.assertIsNotNone(t.downtime.end)

    def test_requester_cancels_only_before_work_starts(self):
        t = self.raise_ticket()
        self.assertIn("cancel", services.allowed_actions(self.req, t))
        services.start_work(t, t.assignee)
        self.assertNotIn("cancel", services.allowed_actions(self.req, t))
        self.assertIn("cancel", services.allowed_actions(self.it_head, t))

    def test_internal_notes_do_not_alert_the_requester(self):
        t = self.raise_ticket()
        Notification.objects.all().delete()
        services.add_comment(t, t.assignee, "Check with vendor before replying", internal=True)
        self.assertFalse(Notification.objects.filter(user=self.req).exists())
        services.add_comment(t, t.assignee, "We are on it")
        self.assertTrue(Notification.objects.filter(user=self.req).exists())
        t.refresh_from_db()
        self.assertIsNotNone(t.first_response_at)

    def test_area_manager_alerted_on_every_ticket_unless_switched_off(self):
        t = self.raise_ticket()
        self.assertTrue(Notification.objects.filter(user=self.am, ticket=t).exists())
        s = SiteSettings.load()
        s.area_manager_all = False
        s.save()
        t2 = self.raise_ticket()
        self.assertFalse(Notification.objects.filter(user=self.am, ticket=t2).exists())

    def test_channel_switches(self):
        s = SiteSettings.load()
        s.inapp_enabled, s.email_enabled = False, True
        s.save()
        t = self.raise_ticket()
        self.assertFalse(Notification.objects.filter(ticket=t).exists())
        self.assertTrue(OutboundMessage.objects.filter(channel="email", to=t.assignee.email).exists())
        self.assertFalse(OutboundMessage.objects.filter(channel="sms").exists())  # not urgent, and SMS is off

    def test_failed_sends_are_retried_then_marked_failed(self):
        s = SiteSettings.load()
        s.email_enabled = True
        s.save()
        self.raise_ticket()
        for _ in range(notify.MAX_ATTEMPTS):
            notify.send_pending()
        self.assertFalse(OutboundMessage.objects.filter(status="pending").exists())
        self.assertIn("Mail server is empty", OutboundMessage.objects.first().error)


class VisibilityTests(Base):
    def setUp(self):
        self.t = self.raise_ticket()                                                   # KKP, IT
        self.t2 = services.create_ticket(self.other, self.sec, self.aircon, "AC", "x")  # SEC, Facilities

    def seen(self, user):
        return set(services.visible_tickets(user).values_list("number", flat=True))

    def test_who_sees_what(self):
        self.assertEqual(self.seen(self.req), {self.t.number})
        self.assertEqual(self.seen(self.ravi), {self.t.number})
        self.assertEqual(self.seen(self.naveen), set())
        self.assertEqual(self.seen(self.cm), {self.t.number})
        self.assertEqual(self.seen(self.am), {self.t.number, self.t2.number})
        self.assertEqual(self.seen(self.director), {self.t.number, self.t2.number})

    def test_management_is_view_only(self):
        self.assertEqual(services.allowed_actions(self.director, self.t), set())

    def test_pages_respect_visibility(self):
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(reverse("ticket_detail", args=[self.t.number])).status_code, 404)
        self.assertEqual(self.client.get(reverse("dashboard")).status_code, 403)
        self.assertEqual(self.client.get(reverse("settings")).status_code, 403)
        self.client.force_login(self.req)
        self.assertEqual(self.client.get(reverse("ticket_detail", args=[self.t.number])).status_code, 200)

    def test_wrong_role_cannot_post_actions(self):
        self.client.force_login(self.req)
        self.client.post(reverse("ticket_action", args=[self.t.number, "resolve"]), {"note": "done"})
        self.t.refresh_from_db()
        self.assertNotEqual(self.t.status, Status.RESOLVED)


class ScreenTests(Base):
    """Every screen opens for a role that should see it, with demo data loaded."""

    def test_all_screens_render(self):
        admin = User.objects.filter(is_superuser=True).first()
        t = self.raise_ticket(self.mri_cat, equipment=self.mri, equipment_down=True)
        services.add_comment(t, self.naveen, "On my way")
        self.client.force_login(admin)
        for name, args in [("home", []), ("ticket_new", []), ("ticket_list", []), ("board", []),
                           ("ticket_detail", [t.number]), ("equipment_list", []),
                           ("equipment_detail", [self.mri.pk]), ("dashboard", []), ("notifications", []),
                           ("settings", []), ("password_change", []), ("export_csv", []), ("admin:index", [])]:
            resp = self.client.get(reverse(name, args=args))
            self.assertEqual(resp.status_code, 200, name)
        for user in (self.req, self.naveen, self.bio_head, self.cm, self.am, self.director):
            self.client.force_login(user)
            self.assertEqual(self.client.get(reverse("home")).status_code, 200, user)
            self.assertEqual(self.client.get(reverse("ticket_list")).status_code, 200, user)

    def test_raise_ticket_through_the_form(self):
        self.client.force_login(self.req)
        resp = self.client.post(reverse("ticket_new"), {
            "centre": self.kkp.pk, "category": self.mri_cat.pk, "subject": "MRI table stuck",
            "description": "Table does not move.", "equipment": self.mri.pk, "equipment_down": "on",
            f"field_{self.mri_cat.fields.first().pk}": "E204"})
        t = Ticket.objects.get()
        self.assertRedirects(resp, reverse("ticket_detail", args=[t.number]))
        self.assertEqual(t.extra, {"Error code or message": "E204"})
        self.assertTrue(hasattr(t, "downtime"))
        resp = self.client.post(reverse("ticket_new"), {"centre": self.kkp.pk})
        self.assertContains(resp, "The ticket was not raised")

    def test_full_journey_through_the_screens(self):
        self.client.force_login(self.req)
        self.client.post(reverse("ticket_new"), {"centre": self.kkp.pk, "category": self.printer.pk,
                                                 "subject": "Printer", "description": "Not printing"})
        t = Ticket.objects.get()
        agent = t.assignee
        self.client.force_login(agent)
        act = lambda a, d=None: self.client.post(reverse("ticket_action", args=[t.number, a]), d or {})
        act("start"), act("hold", {"reason": "parts", "note": "Ordered toner"}), act("resume")
        act("resolve", {"note": "New toner fitted."})
        self.client.force_login(self.req)
        act("close", {"rating": "5"})
        t.refresh_from_db()
        self.assertEqual((t.status, t.rating), (Status.CLOSED, 5))
        self.assertGreaterEqual(t.history.count(), 7)


class DashboardTests(Base):
    def test_status_and_priority_counts_add_up_for_a_department_head(self):
        from . import reports
        for _ in range(5):
            self.raise_ticket()
        t = self.raise_ticket()
        services.start_work(t, t.assignee)
        d = reports.dashboard(services.visible_tickets(self.it_head))
        self.assertEqual(d["head"]["open"], 6)
        self.assertEqual(sum(b["value"] for b in d["by_status"]), 6)
        self.assertEqual(sum(b["value"] for b in d["by_priority"]), 6)
        self.assertEqual(sum(b["value"] for b in d["by_centre"]), 6)


class Phase2Tests(Base):
    """Vendor calls, AMC alerts, @mentions, comment edits, pop-up feed and the new screens."""

    def test_vendor_call_measures_response_time(self):
        from .models import Vendor
        vendor = Vendor.objects.create(name="MediServe")
        t0 = timezone.now()
        with at(t0):
            t = self.raise_ticket(self.mri_cat, equipment=self.mri, equipment_down=True)
            call = services.log_vendor_call(t, self.naveen, vendor, "CMP-77")
        with self.assertRaises(services.NotAllowed):
            services.log_vendor_call(t, self.req, vendor)  # requesters cannot
        with at(t0 + timedelta(hours=3)):
            services.vendor_attended(call, self.naveen, "Ramesh")
        call.refresh_from_db()
        self.assertEqual(call.response_seconds(), 3 * 3600)
        self.assertTrue(t.history.filter(text__contains="engineer attended after 3h 0m").exists())
        from . import reports
        perf = reports.vendor_performance()
        self.assertEqual((perf[0]["calls"], perf[0]["avg_hours"]), (1, 3.0))

    def test_amc_alerts_at_each_stage_once(self):
        today = timezone.localdate()
        self.mri.amc_expiry = today + timedelta(days=45)
        self.mri.save()
        self.assertEqual(services.amc_checks(today), 1)
        self.assertEqual(services.amc_checks(today), 0)  # not again the same day
        self.assertTrue(Notification.objects.filter(user=self.bio_head, kind="amc").exists())
        self.assertEqual(services.amc_checks(today + timedelta(days=16)), 1)  # 29 days left
        self.assertEqual(services.amc_checks(today + timedelta(days=46)), 1)  # expired
        self.mri.amc_expiry = today + timedelta(days=400)  # renewed
        self.mri.save()
        self.assertEqual(services.amc_checks(today + timedelta(days=47)), 0)

    def test_mentions_alert_only_people_who_can_see_the_ticket(self):
        t = self.raise_ticket()
        Notification.objects.all().delete()
        services.add_comment(t, t.assignee, "Can @srinivas approve? Also @divya and @nobody.")
        self.assertTrue(Notification.objects.filter(user=self.it_head, kind="mention").exists())
        self.assertFalse(Notification.objects.filter(user=self.other).exists())  # divya cannot see KKP IT tickets
        services.add_comment(t, t.assignee, "Internal for @meena", internal=True)
        self.assertFalse(Notification.objects.filter(user=self.req, kind="mention").exists())

    def test_comment_edit_by_author_within_a_day(self):
        t = self.raise_ticket()
        c, _ = services.add_comment(t, self.req, "Printer at counter 2")
        with self.assertRaises(services.NotAllowed):
            services.edit_comment(c, t.assignee, "changed")
        services.edit_comment(c, self.req, "Printer at counter 3")
        c.refresh_from_db()
        self.assertEqual(c.body, "Printer at counter 3")
        self.assertIsNotNone(c.edited_at)
        with at(timezone.now() + timedelta(hours=25)):
            with self.assertRaises(services.NotAllowed):
                services.edit_comment(c, self.req, "too late")

    def test_close_alerts_owner_head_and_managers(self):
        t = self.raise_ticket()
        services.start_work(t, t.assignee)
        services.resolve(t, t.assignee, "Done")
        Notification.objects.all().delete()
        services.close(t, self.req, 5)
        for person in (t.assignee, self.it_head, self.cm, self.am):
            self.assertTrue(Notification.objects.filter(user=person, kind="closed").exists(), person)
        self.assertFalse(Notification.objects.filter(user=self.req).exists())

    def test_rich_text_is_safe(self):
        from .templatetags.dt import rich
        html = rich('**bold** <script>alert(1)</script> [x](javascript:alert(1)) @srinivas')
        self.assertIn("<strong>bold</strong>", html)
        self.assertNotIn("<script>", html)
        self.assertNotIn('href="javascript', html)
        self.assertIn('class="mention">@Srinivas', html)

    def test_live_feed_returns_only_new_alerts_for_me(self):
        self.client.force_login(self.it_head)
        first = self.client.get(reverse("api_live")).json()
        t = services.create_ticket(self.req, self.kkp, self.printer, "x", "y", patient_impact=True)
        feed = self.client.get(reverse("api_live") + f"?after={first['last']}").json()
        self.assertTrue(any(i["kind"] == "raised" and i["number"] == t.number and i["urgent"] for i in feed["items"]))
        again = self.client.get(reverse("api_live") + f"?after={feed['last']}").json()
        self.assertEqual(again["items"], [])

    def test_alerts_page_draws_dot_text_and_time_in_their_columns(self):
        services.create_ticket(self.req, self.kkp, self.printer, "x", "y", patient_impact=True)
        self.client.force_login(self.it_head)
        html = self.client.get(reverse("notifications")).content.decode()
        self.assertRegex(html, r'class="alert-row alert-row-l[^"]*"[^>]*><span class="k k-raised"[^>]*></span><span><b>')

    def test_search_and_people_feeds_respect_visibility(self):
        t = self.raise_ticket()
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(reverse("api_search") + "?q=Printer").json()["tickets"], [])
        self.client.force_login(self.req)
        self.assertEqual(self.client.get(reverse("api_search") + "?q=" + t.number).json()["tickets"][0]["number"], t.number)
        names = [p["username"] for p in self.client.get(reverse("api_people") + "?q=sri").json()["people"]]
        self.assertEqual(names, ["srinivas"])

    def test_new_screens_open(self):
        from .models import Vendor
        v = Vendor.objects.create(name="MediServe")
        t = self.raise_ticket(self.mri_cat, equipment=self.mri, equipment_down=True)
        services.log_vendor_call(t, self.naveen, v)
        self.client.force_login(self.am)
        for url in [reverse("centres"), reverse("centres") + "?days=7", reverse("equipment_list") + "?tab=faults",
                    reverse("equipment_list") + "?tab=vendors", reverse("equipment_list") + "?tab=amc",
                    reverse("equipment_labels"), reverse("equipment_qr", args=[self.mri.pk]), reverse("profile"),
                    reverse("ticket_detail", args=[t.number]) + "?preview=1",
                    reverse("ticket_new") + f"?equipment={self.mri.pk}"]:
            self.assertEqual(self.client.get(url).status_code, 200, url)
        resp = self.client.get(reverse("ticket_new") + f"?equipment={self.mri.pk}")
        self.assertContains(resp, "Scanned from the machine")
        self.assertContains(self.client.get(reverse("equipment_qr", args=[self.mri.pk])), "<svg")
        self.client.force_login(self.req)
        self.assertEqual(self.client.get(reverse("centres")).status_code, 403)

    def test_centre_matrix_numbers(self):
        from . import reports
        t = self.raise_ticket()
        services.start_work(t, t.assignee)
        services.resolve(t, t.assignee, "Done")
        self.raise_ticket(patient_impact=True)
        m = reports.centre_matrix(services.visible_tickets(self.director), [self.kkp, self.sec])
        kkp = m["rows"][0]
        self.assertEqual((kkp["open"], kkp["p1"], kkp["resolved"], kkp["sla_pct"]), (1, 1, 1, 100))
        self.assertEqual(m["totals"]["open"], 1)
        self.assertEqual(sum(c["n"] for row in m["grid"] for c in row["cells"]), 1)

    def test_ticket_page_actions_through_screens(self):
        from .models import Vendor
        v = Vendor.objects.create(name="MediServe")
        t = services.create_ticket(self.other, self.sec, self.mri_cat, "MRI", "down")  # nobody covers SEC
        self.client.force_login(self.bio_head)
        act = lambda a, d=None: self.client.post(reverse("ticket_action", args=[t.number, a]), d or {})
        act("assign_me")
        t.refresh_from_db()
        self.assertEqual(t.assignee, self.bio_head)
        t.equipment = self.mri
        t.save()
        act("vendor_call", {"vendor": v.pk, "reference": "R1"})
        call = t.vendor_calls.get()
        act("vendor_attended", {"call": call.pk, "engineer": "Ramesh"})
        call.refresh_from_db()
        self.assertEqual(call.engineer, "Ramesh")
        act("comment", {"body": "Checked **coil**"})
        c = t.comments.get()
        act("edit_comment", {"comment": c.pk, "body": "Checked the **coil**"})
        c.refresh_from_db()
        self.assertEqual(c.body, "Checked the **coil**")
        page = self.client.get(reverse("ticket_detail", args=[t.number]))
        self.assertContains(page, "<strong>coil</strong>")
        self.assertContains(page, "Edited")

    def test_uploaded_files_cannot_run_scripts(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        self.client.force_login(self.req)
        resp = self.client.post(reverse("profile"), {"first_name": "Meena", "photo": SimpleUploadedFile(
            "x.svg", b"<svg onload=alert(1)>", content_type="image/png")})
        self.assertContains(resp, "Choose a JPG, PNG or WEBP")
        t = services.create_ticket(self.req, self.kkp, self.printer, "x", "y", files=[SimpleUploadedFile(
            "a.png", b"\x89PNG fake", content_type="image/png")])
        resp = self.client.get(reverse("attachment", args=[t.attachments.get().pk]))
        self.assertIn("default-src 'none'", resp["Content-Security-Policy"])


class ReportTests(Base):
    def setUp(self):
        self.t1 = self.raise_ticket()                                                    # KKP, IT
        services.start_work(self.t1, self.t1.assignee)
        services.resolve(self.t1, self.t1.assignee, "Done")
        self.t2 = self.raise_ticket(self.aircon)                                          # KKP, Facilities
        self.t3 = services.create_ticket(self.other, self.sec, self.printer, "SEC printer", "x")  # SEC, IT

    def get(self, user, name, **params):
        from urllib.parse import urlencode
        self.client.force_login(user)
        return self.client.get(reverse(name) + "?" + urlencode(params, doseq=True))

    def test_grouping_and_filters(self):
        from . import exports
        from django.http import QueryDict
        r = exports.build_report(self.director, QueryDict("group=centre"))
        self.assertEqual([(m["labels"][0], m["raised"], m["resolved"]) for m in r["rows"]],
                         [("Kukatpally", 2, 1), ("Secunderabad", 1, 0)])
        self.assertEqual(r["totals"]["sla_pct"], 100)
        r = exports.build_report(self.director, QueryDict(f"group=department&centre={self.kkp.pk}"))
        self.assertEqual([(m["labels"][0], m["raised"]) for m in r["rows"]], [("Facilities", 1), ("IT", 1)])
        r = exports.build_report(self.director, QueryDict(f"group=centre_department&department={self.it.pk}"))
        self.assertEqual([m["labels"] for m in r["rows"]], [("Kukatpally", "IT"), ("Secunderabad", "IT")])
        self.assertEqual(r["pivot_totals"], [2])
        r = exports.build_report(self.cm, QueryDict("group=centre"))  # centre manager sees only KKP
        self.assertEqual([m["labels"][0] for m in r["rows"]], ["Kukatpally"])

    def test_period_choices(self):
        from . import exports
        from datetime import date
        today = date(2026, 10, 10)
        self.assertEqual(exports.period_bounds({"period": "lastmonth"}, today)[:2], (date(2026, 9, 1), date(2026, 9, 30)))
        self.assertEqual(exports.period_bounds({"period": "month"}, today)[:2], (date(2026, 10, 1), today))
        self.assertEqual(exports.period_bounds({"period": "custom", "from": "2026-10-05", "to": "2026-09-20"}, today)[:2],
                         (date(2026, 9, 20), date(2026, 10, 5)))

    def test_excel_download(self):
        import io
        from openpyxl import load_workbook
        resp = self.get(self.director, "report_excel", group="department", centre=[self.kkp.pk, self.sec.pk])
        self.assertEqual(resp.status_code, 200)
        self.assertIn("attachment", resp["Content-Disposition"])
        wb = load_workbook(io.BytesIO(resp.content))
        self.assertEqual(wb.sheetnames, ["Summary", "Centre x Department", "Tickets", "Missed deadlines",
                                         "Equipment downtime", "Vendor calls"])
        ws = wb["Summary"]
        values = [[c.value for c in row] for row in ws.iter_rows(min_row=5)]
        self.assertEqual(values[0][:3], ["Department", "Raised", "Resolved"])
        self.assertEqual([v[:3] for v in values[1:]], [["Facilities", 1, 0], ["IT", 2, 1], ["All", 3, 1]])
        self.assertEqual(wb["Tickets"].max_row, 4 + 3)

    def test_screens(self):
        self.assertContains(self.get(self.am, "reports", group="priority"), "By priority")
        resp = self.get(self.am, "report_print", group="centre")
        self.assertContains(resp, "Tickets by centre")
        self.assertContains(resp, "brand-logo")
        self.assertEqual(self.get(self.req, "reports").status_code, 403)
        self.assertEqual(self.get(self.req, "report_excel").status_code, 403)


class TemplateAndActionTests(Base):
    def setUp(self):
        self.admin = User.objects.create_user("boss", password="Demo@12345", role=User.ADMIN,
                                              email="boss@example.com", mobile="919888888888")
        s = SiteSettings.load()
        s.email_enabled = s.sms_enabled = s.whatsapp_enabled = True
        s.site_url = "http://diagtrack.local"
        s.save()

    def test_equipment_qr_is_a_real_svg_image_and_png(self):
        self.client.force_login(self.bio_head)
        svg = self.client.get(reverse("equipment_qr", args=[self.mri.pk]))
        self.assertEqual(svg["Content-Type"], "image/svg+xml")
        self.assertIn(b'xmlns="http://www.w3.org/2000/svg"', svg.content)
        png = self.client.get(reverse("equipment_qr", args=[self.mri.pk]) + "?format=png")
        self.assertTrue(png.content.startswith(b"\x89PNG"))
        page = self.client.get(reverse("equipment_detail", args=[self.mri.pk]))
        self.assertContains(page, f"http://diagtrack.local/tickets/new/?equipment={self.mri.pk}")

    def test_builtin_wording_fills_placeholders_and_drops_empty_lines(self):
        t = self.raise_ticket()
        mail = OutboundMessage.objects.filter(channel="email", to="ravi@example.com").first()
        self.assertIn(t.number, mail.body)
        self.assertIn("Hello Ravi,", mail.body)
        self.assertIn(f"http://diagtrack.local/tickets/{t.number}/", mail.body)
        self.assertNotIn("Machine:", mail.body)  # no machine on this ticket
        self.assertNotIn("{", mail.body)
        # By default every active channel is set to Always (admin manual, section 8), so a P3 ticket reaches SMS and WhatsApp too
        self.assertTrue(OutboundMessage.objects.filter(channel="sms").exists())
        self.assertTrue(OutboundMessage.objects.filter(channel="whatsapp").exists())
        # ... and "Only urgent" on those channels keeps a P3 ticket off them
        from .models import MessageTemplate
        for ev in ("raised", "assigned"):
            for ch in ("sms", "whatsapp"):
                MessageTemplate.objects.create(event=ev, channel=ch, send="urgent", body="{ticket}")
        OutboundMessage.objects.filter(channel__in=["sms", "whatsapp"]).delete()
        self.raise_ticket()
        self.assertFalse(OutboundMessage.objects.filter(channel__in=["sms", "whatsapp"]).exists())

    def test_saved_template_changes_wording_and_send_rule(self):
        self.client.force_login(self.admin)
        url = reverse("message_templates")
        r = self.client.post(url, {"event": "raised", "do": "save",
                                   "email-send": "always", "email-subject": "New: {ticket}", "email-body": "Hi {recipient}. {subject} at {centre}.",
                                   "sms-send": "always", "sms-body": "{ticket} {centre}", "sms-provider": "1107160000",
                                   "whatsapp-send": "never", "whatsapp-body": "x"})
        self.assertRedirects(r, url + "?event=raised")
        t = self.raise_ticket()
        mail = OutboundMessage.objects.get(channel="email", to="ravi@example.com")
        self.assertEqual(mail.subject, f"New: {t.number}")
        self.assertEqual(mail.body, "Hi Ravi. Printer not printing at Kukatpally.")
        sms = OutboundMessage.objects.filter(channel="sms").first()
        self.assertEqual((sms.body, sms.provider_template), (f"{t.number} Kukatpally", "1107160000"))
        self.assertFalse(OutboundMessage.objects.filter(channel="whatsapp").exists())
        # back to built-in
        self.client.post(url, {"event": "raised", "do": "reset"})
        from .models import MessageTemplate
        self.assertFalse(MessageTemplate.objects.filter(event="raised").exists())

    def test_template_screen_is_for_admins_and_warns_on_unknown_placeholder(self):
        self.client.force_login(self.it_head)
        self.assertEqual(self.client.get(reverse("message_templates")).status_code, 403)
        self.client.force_login(self.admin)
        page = self.client.get(reverse("message_templates") + "?event=escalation")
        self.assertContains(page, "Escalation")
        self.assertContains(page, "{<span>ticket</span>}")
        r = self.client.post(reverse("message_templates"), {
            "event": "closed", "do": "test", "email-send": "always", "email-subject": "s", "email-body": "{ticket} {tikcet}",
            "sms-send": "urgent", "sms-body": "{ticket}", "whatsapp-send": "urgent", "whatsapp-body": "{ticket}"}, follow=True)
        self.assertContains(r, "{tikcet} is not a placeholder")
        self.assertEqual(OutboundMessage.objects.filter(to__in=["boss@example.com", "919888888888"]).count(), 3)

    def test_gateway_template_placeholder(self):
        s = SiteSettings.load()
        s.sms_url, s.sms_body = "http://gw.example/send", '{"to": "{to}", "tpl": "{template}", "msg": "{message}"}'
        s.save()
        msg = OutboundMessage(channel="sms", to="91999", body='Say "hi"', provider_template="T1")
        with mock.patch("urllib.request.urlopen") as op:
            op.return_value.__enter__.return_value.status = 200
            notify.send_one(msg, s)
        sent = op.call_args[0][0].data.decode()
        self.assertEqual(sent, '{"to": "91999", "tpl": "T1", "msg": "Say \\"hi\\""}')

    def test_ticket_actions_are_one_line_buttons(self):
        t = self.raise_ticket()
        self.client.force_login(self.ravi)

        def bar():
            page = self.client.get(reverse("ticket_detail", args=[t.number])).content.decode()
            self.assertNotIn("data-menu", page[page.index('class="issue-side"'):page.index('class="side-card sla-card')])
            return page[page.index('class="actionbar"'):page.index("</div>", page.index('class="actionbar"'))]
        first = bar()
        for label in ("Start work", "Transfer", "Comment"):
            self.assertIn(label, first)
        self.assertIn("btn-primary", first.split("Start work")[0][-200:])
        self.client.post(reverse("ticket_action", args=[t.number, "start"]))
        second = bar()
        for label in ("Put on hold", "Resolve", "Transfer"):
            self.assertIn(label, second)
        self.assertIn("btn-primary", second.split("Resolve")[0][-200:])


# ==========================================================================
# Backups, runtime settings, maintenance and read-only modes
# ==========================================================================
import io as _io
import os as _os
import shutil as _shutil
import tempfile as _tempfile
from pathlib import Path as _Path


from . import crypto as _crypto
from . import state as _state
from .backup import container as _container
from .backup import destinations as _dests
from .backup import engine as _engine
from .backup.runner import Runner as _Runner


class ContainerTests(TestCase):
    def roundtrip(self, data, pp="pass phrase one"):
        buf = _io.BytesIO()
        w = _container.Writer(buf, pp, b"0123456789abcdef", {"kind": "test"})
        w.write(data)
        w.close()
        return buf.getvalue()

    def test_roundtrip_and_summary(self):
        data = _os.urandom(3 * _container.CHUNK + 123)
        raw = self.roundtrip(data)
        r = _container.Reader(_io.BytesIO(raw), "pass phrase one")
        self.assertEqual(r.read(), data)
        self.assertEqual(r.summary, {"kind": "test"})

    def test_wrong_passphrase_damage_and_truncation_are_refused(self):
        raw = self.roundtrip(b"x" * 5000)
        with self.assertRaises(_container.BadPassphrase):
            _container.Reader(_io.BytesIO(raw), "wrong").read()
        bad = bytearray(raw)
        bad[-5] ^= 1
        with self.assertRaises((_container.Damaged, _container.BadPassphrase)):
            _container.Reader(_io.BytesIO(bytes(bad)), "pass phrase one").read()
        with self.assertRaises(_container.Damaged):
            _container.Reader(_io.BytesIO(raw[:-10]), "pass phrase one").read()


class CryptoAndRuntimeTests(TestCase):
    def test_field_encryption_and_legacy_plain_text(self):
        token = _crypto.encrypt("s3cret")
        self.assertTrue(token.startswith("enc1:"))
        self.assertEqual(_crypto.decrypt(token), "s3cret")
        self.assertEqual(_crypto.decrypt("plain old value"), "plain old value")
        s = SiteSettings.load()
        s.smtp_password = "mail-pass"
        s.save()
        from django.db import connection as _c
        with _c.cursor() as cur:
            cur.execute("SELECT smtp_password FROM tickets_sitesettings")
            self.assertTrue(cur.fetchone()[0].startswith("enc1:"))
        self.assertEqual(SiteSettings.load().smtp_password, "mail-pass")

    def test_settings_file_and_secrets_file(self):
        from config import runtime
        home = _Path(_tempfile.mkdtemp())
        try:
            runtime.write_conf(home / "diagtrack.conf", {"DT_TEST_PORT": "8181"})
            runtime.save_secrets(home / "secrets.dat", {"DT_TEST_SECRET": "abc"})
            with mock.patch.dict(_os.environ, {"DIAGTRACK_HOME": str(home)}):
                for key in ("DT_TEST_PORT", "MEDIA_ROOT", "STATUS_DIR"):
                    _os.environ.pop(key, None)
                runtime.load()
                self.assertEqual(_os.environ["DT_TEST_PORT"], "8181")
                self.assertEqual(_os.environ["DT_TEST_SECRET"], "abc")
                self.assertEqual(_os.environ["MEDIA_ROOT"], str(home / "media"))
        finally:
            _shutil.rmtree(home)


class ScheduleTests(TestCase):
    def test_last_slot_and_retention(self):
        from datetime import datetime as _dt
        tz = timezone.get_current_timezone()
        now = timezone.make_aware(_dt(2026, 10, 14, 10, 0), tz)  # a Wednesday
        d = _dests.default_destination("/x")
        self.assertEqual(_dests.last_slot(dict(d, frequency="daily", time="01:30"), now).hour, 1)
        self.assertEqual(_dests.last_slot(dict(d, frequency="daily", time="23:00"), now).day, 13)
        self.assertEqual(_dests.last_slot(dict(d, frequency="weekly", weekday=6, time="02:00"), now).day, 11)
        self.assertEqual(_dests.last_slot(dict(d, frequency="monthly", monthday=20, time="02:00"), now).month, 9)
        self.assertEqual(_dests.last_slot(dict(d, frequency="hours", every_hours=6, time="00:00"), now).hour, 6)
        entries = [{"name": f"b{i}", "created": now - timedelta(hours=12 * i)} for i in range(60)]
        keep = _dests.to_keep(entries, dict(d, keep_daily=3, keep_weekly=2, keep_monthly=1))
        self.assertIn("b0", keep)
        self.assertLessEqual(len(keep), 6)


@override_settings(STATUS_DIR=_Path(_tempfile.gettempdir()) / "dt-test-status")
class ModesTests(Base):
    def tearDown(self):
        _state.clear_maintenance()
        _state.clear_readonly()
        from . import middleware
        middleware._cache["at"] = 0

    def test_maintenance_page_and_readonly_blocks_changes(self):
        from . import middleware
        _state.set_maintenance("Restoring.")
        middleware._cache["at"] = 0
        r = self.client.get("/login/")
        self.assertEqual(r.status_code, 503)
        self.assertContains(r, "back shortly", status_code=503)
        self.assertEqual(self.client.get("/maintenance/status.json").json()["maintenance"], True)
        _state.clear_maintenance()
        _state.set_readonly("Moving.")
        middleware._cache["at"] = 0
        t = self.raise_ticket()
        self.client.force_login(self.ravi)
        self.client.post(reverse("ticket_action", args=[t.number, "comment"]), {"body": "hello"})
        self.assertEqual(t.comments.count(), 0)
        self.assertContains(self.client.get(reverse("home")), "Moving.")


class BackupBase(TransactionTestCase):
    """Real pg_dump / pg_restore against the test database."""

    def setUp(self):
        if "postgresql" not in settings.DATABASES["default"]["ENGINE"]:
            self.skipTest("needs PostgreSQL")
        self.tmp = _Path(_tempfile.mkdtemp())
        self.media = self.tmp / "media"
        (self.media / "tickets" / "KKP-000001").mkdir(parents=True)
        (self.media / "tickets" / "KKP-000001" / "photo.png").write_bytes(b"\x89PNG fake image" * 50)
        (self.media / "tickets" / "KKP-000001" / "report.pdf").write_bytes(b"%PDF fake" * 70)
        self.overrides = override_settings(MEDIA_ROOT=self.media, STATUS_DIR=self.tmp / "status")
        self.overrides.enable()
        self.env = mock.patch.dict(_os.environ, {"BACKUP_PASSPHRASE": "a long test passphrase"})
        self.env.start()
        call_command("setup_initial", verbosity=0)
        self.kkp = Centre.objects.create(code="KKP", name="Kukatpally")
        self.req = User.objects.create_user("meena", password="x" * 10, role=User.REQUESTER)
        self.req.centres.set([self.kkp])
        for i in range(3):
            services.create_ticket(self.req, self.kkp, Category.objects.get(name="Computer or printer"), f"T{i}", "d")
        self.dest = _dests.default_destination(str(self.tmp / "dest"))

    def tearDown(self):
        self.env.stop()
        self.overrides.disable()
        _shutil.rmtree(self.tmp, ignore_errors=True)
        name = settings.DATABASES["default"]["NAME"]
        try:
            with _engine.admin_connection() as conn:
                for suffix in ("_previous", "_incoming", "_verify"):
                    conn.execute(f'DROP DATABASE IF EXISTS "{name}{suffix}"')
        except Exception:
            pass


class BackupEngineTests(BackupBase):
    def test_backup_check_test_restore_and_restore(self):
        root = _dests.prepare(self.dest)
        out = _engine.create(root, kind="manual")
        self.assertTrue(out["check"]["ok"])
        self.assertEqual(out["counts"]["tickets"], 3)
        entries = _engine.catalog(root)
        self.assertEqual(entries[0]["summary"]["counts"]["tickets"], 3)
        self.assertEqual(len(list((root / "attachments").glob("*/*.dta"))), 2)
        self.assertEqual(_engine.test_restore(out["file"], root)["counts"]["tickets"], 3)

        Ticket.objects.first().delete()
        (self.media / "tickets" / "KKP-000001" / "photo.png").unlink()
        res = _engine.restore(out["file"], root)
        self.assertEqual(Ticket.objects.count(), 3)
        self.assertTrue((self.media / "tickets" / "KKP-000001" / "photo.png").exists())
        self.assertEqual(res["attachments_restored"], 1)

    def test_full_copy_restores_alone_and_secrets_follow_the_data(self):
        s = SiteSettings.load()
        s.smtp_password = "mail-secret"
        s.save()
        with mock.patch.dict(_os.environ, {"FIELD_KEY": _crypto.new_key_text()}):
            s.smtp_password = "mail-secret"
            s.save()
            out = _engine.create(kind="full", full_to=str(self.tmp / "usb"))
        _shutil.rmtree(self.media)
        with mock.patch.dict(_os.environ, {"FIELD_KEY": _crypto.new_key_text()}):  # "another server"
            _engine.restore(out["file"], None)
            self.assertEqual(SiteSettings.load().smtp_password, "mail-secret")
        self.assertEqual(len(list(self.media.rglob("*.*"))), 2)

    def test_wrong_passphrase_and_newer_version_are_refused(self):
        root = _dests.prepare(self.dest)
        out = _engine.create(root)
        with mock.patch.dict(_os.environ, {"BACKUP_PASSPHRASE": "not the one"}):
            with self.assertRaises(_engine.BackupError):
                _dests.prepare(self.dest) and _engine.store_salt(root)
            with self.assertRaises(_container.BadPassphrase):
                _engine.read_meta(out["file"])
        with self.assertRaises(_engine.BackupError):
            _engine.check_compatible({"schema": [["tickets", "9999_future"]], "app_version": "9.0"})

    def test_retention_keeps_newest_and_drops_unused_attachments(self):
        root = _dests.prepare(self.dest)
        first = _engine.create(root, kind="scheduled")
        (self.media / "tickets" / "KKP-000001" / "report.pdf").unlink()
        second = _engine.create(root, kind="scheduled")
        removed, dropped = _engine.apply_retention(root, dict(self.dest, keep_daily=1, keep_weekly=0, keep_monthly=0))
        self.assertEqual(removed, [_Path(first["file"]).name])
        self.assertEqual(dropped, 1)
        self.assertTrue(_Path(second["file"]).exists())

    def test_page_queues_jobs_and_runner_runs_them(self):
        admin = User.objects.create_user("boss", password="x" * 10, role=User.ADMIN, email="b@example.com")
        cfg = _dests.load_config()
        cfg["destinations"] = [self.dest]
        _dests.save_config(cfg)
        self.client.force_login(admin)
        self.assertEqual(self.client.get(reverse("backups")).status_code, 200)
        self.client.post(reverse("backups_action"), {"do": "backup"})
        job = _state.list_jobs(1)[0]
        self.assertEqual(job["status"], "queued")
        runner = _Runner()
        runner.tick()
        job = _state.get_job(job["id"])
        self.assertEqual(job["status"], "done", job.get("message"))
        page = self.client.get(reverse("backups"))
        self.assertContains(page, "Up to date")
        self.assertEqual(self.client.get(reverse("backup_job", args=[job["id"]])).json()["status"], "done")
        # restore needs the typed confirmation
        self.client.post(reverse("backups_action"), {"do": "restore", "dest": self.dest["id"], "name": "x", "confirm": "no"})
        self.assertEqual(_state.active_job(), None)
        # a failing destination alerts administrators once
        cfg["destinations"] = [dict(self.dest, path=str(self.tmp / "missing"), require_marker=True)]
        _dests.save_config(cfg)
        runner.backup_to(cfg["destinations"][0], "scheduled", lambda p, s: None)
        runner.backup_to(cfg["destinations"][0], "scheduled", lambda p, s: None)
        self.assertEqual(Notification.objects.filter(user=admin, kind="backupfail").count(), 1)

    def test_case_clash_is_renamed_on_windows(self):
        files = [{"path": "a/Photo.jpg", "sha256": "1" * 64, "size": 1}, {"path": "a/photo.jpg", "sha256": "2" * 64, "size": 1},
                 {"path": "../evil", "sha256": "3" * 64, "size": 1}]
        with mock.patch("tickets.backup.engine.sys.platform", "win32"):
            planned, renames = _engine.plan_targets(files)
        self.assertEqual(len(planned), 2)
        self.assertIn("a/photo.jpg", renames)
        self.assertEqual(len(_engine.name_clashes(files[:2])), 1)


class MoveTests(BackupBase):
    def test_prepare_to_move_end_move_and_retire(self):
        from . import middleware
        admin = User.objects.create_user("boss", password="x" * 10, role=User.ADMIN)
        self.client.force_login(admin)
        self.client.post(reverse("backups_action"), {"do": "moveout", "to": str(self.tmp / "move"), "confirm": "nope"})
        self.assertIsNone(_state.active_job())
        self.client.post(reverse("backups_action"), {"do": "moveout", "to": str(self.tmp / "move"), "confirm": "MOVE"})
        _Runner().tick()
        job = _state.list_jobs(1)[0]
        self.assertEqual(job["status"], "done", job.get("message"))
        self.assertTrue(_state.readonly())
        self.assertEqual(len(list((self.tmp / "move").glob("*-full.dtbak"))), 1)
        middleware._cache["at"] = 0
        self.assertContains(self.client.get(reverse("home")), "Moving to a new server")
        self.client.post(reverse("backups_action"), {"do": "endmove"})
        self.assertIsNone(_state.readonly())
        self.client.post(reverse("backups_action"), {"do": "retire", "confirm": "RETIRE"})
        self.assertTrue(_state.readonly())
        self.assertTrue(_state.read_json(_state.status_dir() / "retired.json"))

    def test_restore_job_applies_new_address(self):
        out = _engine.create(kind="full", full_to=str(self.tmp / "usb"))
        job = _state.new_job("restore", {"path": out["file"], "site_url": "http://new-server/"})
        _Runner().tick()
        self.assertEqual(_state.get_job(job["id"])["status"], "done")
        self.assertEqual(SiteSettings.load().site_url, "http://new-server")
        self.assertIsNone(_state.maintenance())


class SignInLockTests(Base):
    def login(self, name, password, addr="10.0.0.5", url="login"):
        return self.client.post(reverse(url) if url == "login" else url,
                                {"username": name, "password": password}, REMOTE_ADDR=addr)

    def setUp(self):
        super().setUp()
        self.boss = User.objects.create_user("boss", password="Boss-Pass-2026", role=User.ADMIN, is_superuser=True,
                                             is_staff=True)

    def test_five_wrong_passwords_pause_the_user_name_and_alert_administrators(self):
        for _ in range(4):
            r = self.login("ravi", "wrong")
            self.assertContains(r, "did not match")
        r = self.login("ravi", "wrong")
        self.assertContains(r, "Sign-in is paused until")
        # even the right password is refused while paused, from any computer
        r = self.login("ravi", "Demo@12345", addr="10.0.0.99")
        self.assertContains(r, "Sign-in is paused until")
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertEqual(Notification.objects.filter(user=self.boss, kind="signinlock").count(), 1)
        # other people are not affected
        self.login("meena", "Demo@12345")
        self.assertIn("_auth_user_id", self.client.session)

    def test_pause_ends_by_itself_and_success_clears_the_count(self):
        from .models import SignInLock
        for _ in range(5):
            self.login("ravi", "wrong")
        SignInLock.objects.filter(key="user:ravi").update(locked_until=timezone.now() - timedelta(seconds=1))
        self.login("ravi", "Demo@12345")
        self.assertIn("_auth_user_id", self.client.session)
        self.assertFalse(SignInLock.objects.filter(key="user:ravi").exists())

    def test_unknown_user_names_are_paused_too_so_names_cannot_be_probed(self):
        for _ in range(5):
            r = self.login("nobody-here", "wrong")
        self.assertContains(r, "Sign-in is paused until")

    def test_one_computer_trying_many_names_is_paused(self):
        with self.settings(LOGIN_MAX_FAILURES_PER_ADDRESS=6):
            for i in range(6):
                r = self.login(f"guess{i}", "wrong", addr="10.9.9.9")
            self.assertContains(r, "paused")
            r = self.login("meena", "Demo@12345", addr="10.9.9.9")
            self.assertContains(r, "from this computer")
            self.login("meena", "Demo@12345", addr="10.9.9.10")
            self.assertIn("_auth_user_id", self.client.session)

    def test_masters_and_rules_sign_in_is_protected_and_admin_can_unlock(self):
        for _ in range(5):
            r = self.login("boss", "wrong", url="/admin/login/")
        self.assertContains(r, "Sign-in is paused until")
        out = _io.StringIO()
        call_command("unlock", "boss", stdout=out)
        self.assertIn("unlocked", out.getvalue())
        self.login("boss", "Boss-Pass-2026", url="/admin/login/")
        self.assertIn("_auth_user_id", self.client.session)

    def test_unlock_action_on_users(self):
        for _ in range(5):
            self.login("ravi", "wrong")
        self.client.force_login(self.boss)
        page = self.client.get("/admin/tickets/user/").content.decode()
        self.assertIn("Paused until", page)
        self.client.post("/admin/tickets/user/", {"action": "unlock_sign_in", "_selected_action": [self.ravi.pk]})
        self.assertNotIn("Paused until", self.client.get("/admin/tickets/user/").content.decode())

    def test_address_comes_from_the_proxy_only_when_trusted(self):
        from django.test import RequestFactory
        from . import signin
        req = RequestFactory().get("/", REMOTE_ADDR="172.18.0.5", HTTP_X_FORWARDED_FOR="1.2.3.4, 192.168.1.40")
        with self.settings(TRUST_X_FORWARDED_FOR=False):
            self.assertEqual(signin.client_address(req), "172.18.0.5")
        with self.settings(TRUST_X_FORWARDED_FOR=True):
            self.assertEqual(signin.client_address(req), "192.168.1.40")

    def test_password_reset_link_lifts_the_pause(self):
        from django.contrib.auth.tokens import default_token_generator
        from django.utils.encoding import force_bytes
        from django.utils.http import urlsafe_base64_encode
        for _ in range(5):
            self.login("ravi", "wrong")
        uid = urlsafe_base64_encode(force_bytes(self.ravi.pk))
        url = reverse("password_reset_confirm", args=[uid, default_token_generator.make_token(self.ravi)])
        r = self.client.get(url, follow=True)
        self.client.post(r.redirect_chain[-1][0], {"new_password1": "Fresh-Pass-2026x", "new_password2": "Fresh-Pass-2026x"})
        self.login("ravi", "Fresh-Pass-2026x")
        self.assertIn("_auth_user_id", self.client.session)


from .models import Vendor  # noqa: E402


class BulkImportTests(Base):
    def book(self):
        from openpyxl import load_workbook
        from . import bulk_import
        return load_workbook(_io.BytesIO(bulk_import.workbook()))

    def save(self, wb):
        out = _io.BytesIO()
        wb.save(out)
        return out.getvalue()

    def add(self, wb, sheet, row):
        ws = wb[sheet]
        heads = [c.value.rstrip(" *") for c in ws[1]]
        ws.append([row.get(h, "") for h in heads])

    def test_downloaded_workbook_reads_back_unchanged(self):
        from . import bulk_import
        plan = bulk_import.read(self.save(self.book()))
        self.assertEqual(plan.errors, [])
        self.assertTrue(plan.empty)
        self.assertEqual(plan.counts("People")["same"], User.objects.count())

    def test_rows_may_refer_to_other_sheets_of_the_same_file(self):
        from . import bulk_import
        wb = self.book()
        self.add(wb, "Centres", {"Code": "MDP", "Name": "Madhapur", "City": "Hyderabad"})
        self.add(wb, "Vendors", {"Name": "Wipro GE Service", "Phone": 4012345678})
        self.add(wb, "Departments", {"Name": "Radiology", "Head (user name)": "lakshmi", "How tickets are assigned": "Least loaded",
                                     "Receives equipment tickets": "No"})
        self.add(wb, "People", {"User name": "lakshmi", "First name": "Lakshmi", "Role": "Department head",
                                "Centres": "MDP, KKP", "Departments": "Radiology", "Mobile": 919876543210.0})
        self.add(wb, "People", {"User name": "kumar", "First name": "Kumar", "Role": "Requester", "Centres": "MDP",
                                "Initial password": "Kumar-Pass-2026"})
        self.add(wb, "Equipment", {"Centre code": "MDP", "Name": "CT 64 slice", "Make": "GE", "Serial number": 77812,
                                   "Vendor": "Wipro GE Service", "AMC expiry date": "31-03-2027"})
        plan = bulk_import.read(self.save(wb))
        self.assertEqual([r.errors for r in plan.errors], [])
        counts, passwords = bulk_import.apply(plan)
        self.assertEqual(counts["People"]["new"], 2)
        lak = User.objects.get(username="lakshmi")
        self.assertEqual(lak.role, User.DEPT_HEAD)
        self.assertEqual(lak.mobile, "919876543210")
        self.assertEqual(sorted(c.code for c in lak.centres.all()), ["KKP", "MDP"])
        dept = Department.objects.get(name="Radiology")
        self.assertEqual((dept.head, dept.assignment_mode), (lak, Department.LEAST_LOADED))
        ct = Equipment.objects.get(serial_no="77812")
        self.assertEqual((ct.centre.code, ct.vendor.name, str(ct.amc_expiry)), ("MDP", "Wipro GE Service", "2027-03-31"))
        # a password was made for lakshmi only, and both can sign in
        self.assertEqual([u for u, _ in passwords], ["lakshmi"])
        self.assertTrue(self.client.login(username="lakshmi", password=passwords[0][1]))
        self.assertTrue(self.client.login(username="kumar", password="Kumar-Pass-2026"))

    def test_errors_are_listed_and_nothing_is_saved(self):
        from . import bulk_import
        wb = self.book()
        self.add(wb, "Centres", {"Code": "MDP", "Name": "Madhapur"})
        self.add(wb, "People", {"User name": "new one", "Role": "Boss"})
        self.add(wb, "People", {"User name": "x1", "Role": "Agent", "Centres": "ZZZ", "Departments": "Nowhere"})
        self.add(wb, "People", {"User name": "x1", "Role": "Agent"})
        self.add(wb, "Equipment", {"Centre code": "KKP", "Name": "Echo", "AMC expiry date": "next year"})
        plan = bulk_import.read(self.save(wb))
        text = " ".join(e for r in plan.errors for e in r.errors)
        for bit in ("User name:", "Role: use", "no centre with the code ZZZ", "no department called Nowhere",
                    "Same as row", "is not a date"):
            self.assertIn(bit, text)
        with self.assertRaises(ValueError):
            bulk_import.apply(plan)
        self.assertFalse(Centre.objects.filter(code="MDP").exists())

    def test_changes_only_what_is_filled_in(self):
        from . import bulk_import
        wb = self.book()
        ws = wb["People"]
        heads = [c.value.rstrip(" *") for c in ws[1]]
        for row in ws.iter_rows(min_row=2):
            if row[heads.index("User name")].value == "ravi":
                row[heads.index("Mobile")].value = 919800000001
                row[heads.index("Email")].value = None  # empty: left as it is
                row[heads.index("Active")].value = "No"
        self.ravi.email = "ravi@example.com"
        self.ravi.save()
        plan = bulk_import.read(self.save(wb))
        changed = [r for r in plan.rows["People"] if r.action == "change"]
        self.assertEqual([r.label for r in changed], ["ravi"])
        bulk_import.apply(plan)
        self.ravi.refresh_from_db()
        self.assertEqual((self.ravi.mobile, self.ravi.email, self.ravi.is_active), ("919800000001", "ravi@example.com", False))

    def test_adding_a_serial_number_updates_the_machine(self):
        from . import bulk_import
        self.mri.serial_no = ""
        self.mri.save()
        wb = self.book()
        ws = wb["Equipment"]
        heads = [c.value.rstrip(" *") for c in ws[1]]
        for row in ws.iter_rows(min_row=2):
            if row[heads.index("Name")].value == self.mri.name and row[heads.index("Centre code")].value == self.mri.centre.code:
                row[heads.index("Serial number")].value = "SN-1"
        before = Equipment.objects.count()
        bulk_import.apply(bulk_import.read(self.save(wb)))
        self.assertEqual(Equipment.objects.count(), before)
        self.mri.refresh_from_db()
        self.assertEqual(self.mri.serial_no, "SN-1")

    def test_screen_checks_then_imports_and_is_for_administrators_only(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        wb = self.book()
        self.add(wb, "Vendors", {"Name": "Philips Healthcare"})
        data = self.save(wb)
        self.client.force_login(self.ravi)
        self.assertEqual(self.client.get(reverse("import_page")).status_code, 403)
        admin = User.objects.create_user("boss", password="x", role=User.ADMIN, is_superuser=True, is_staff=True)
        self.client.force_login(admin)
        self.assertEqual(self.client.get(reverse("import_workbook")).status_code, 200)
        r = self.client.post(reverse("import_page"), {"step": "check", "file": SimpleUploadedFile("people.xlsx", data)})
        self.assertContains(r, "Ready to import")
        self.assertFalse(Vendor.objects.filter(name="Philips Healthcare").exists())
        token = r.context["token"]
        r = self.client.post(reverse("import_page"), {"step": "import", "token": token})
        self.assertContains(r, "Imported")
        self.assertTrue(Vendor.objects.filter(name="Philips Healthcare").exists())
        r = self.client.post(reverse("import_page"), {"step": "import", "token": token}, follow=True)
        self.assertContains(r, "expired")
        r = self.client.post(reverse("import_page"), {"step": "check", "file": SimpleUploadedFile("x.xlsx", b"not excel")},
                             follow=True)
        self.assertContains(r, "not an Excel workbook")


class Phase1Tests(Base):
    """Checks for Phase 1 enhancements: duplicates, bulk actions, PWA, and session invalidation."""

    def test_duplicate_detection_finds_open_tickets(self):
        t1 = services.create_ticket(self.req, self.kkp, self.mri_cat, "MRI chiller warm", "Chiller temperature high", equipment=self.mri)
        self.client.force_login(self.req)
        # Search by equipment
        res = self.client.get(reverse("api_duplicates") + f"?centre={self.kkp.pk}&equipment={self.mri.pk}").json()
        self.assertEqual(len(res["duplicates"]), 1)
        self.assertEqual(res["duplicates"][0]["number"], t1.number)

        # Search by title words
        res2 = self.client.get(reverse("api_duplicates") + f"?centre={self.kkp.pk}&q=chiller").json()
        self.assertEqual(len(res2["duplicates"]), 1)
        self.assertEqual(res2["duplicates"][0]["number"], t1.number)

    def test_bulk_operations(self):
        t1 = self.raise_ticket()
        t2 = self.raise_ticket()
        self.client.force_login(self.it_head)
        # Bulk assign to me
        resp = self.client.post(reverse("ticket_bulk"), {
            "ticket_numbers": f"{t1.number},{t2.number}",
            "bulk_action": "assign_me"
        }, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["ok"])
        t1.refresh_from_db()
        t2.refresh_from_db()
        self.assertEqual(t1.assignee, self.it_head)
        self.assertEqual(t2.assignee, self.it_head)

        # Bulk change priority
        resp = self.client.post(reverse("ticket_bulk"), {
            "ticket_numbers": f"{t1.number},{t2.number}",
            "bulk_action": "priority_p2"
        }, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(resp.status_code, 200)
        t1.refresh_from_db()
        self.assertEqual(t1.priority, "P2")

    def test_service_worker_and_pwa_routes(self):
        resp = self.client.get(reverse("service_worker"))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "application/javascript")
        self.assertEqual(resp["Service-Worker-Allowed"], "/")

    def test_session_invalidation(self):
        from . import signin
        s = self.client.session
        s["_auth_user_id"] = str(self.req.pk)
        s.save()
        count = signin.invalidate_user_sessions(self.req)
        self.assertGreaterEqual(count, 1)


class Phase2EnhancementTests(Base):
    """Checks for Phase 2 enhancements: SLA evaluation, weekly reports, and ticket archiving."""

    def test_database_level_sla_breach_detection(self):
        t0 = timezone.now()
        with at(t0):
            t = self.raise_ticket()
        with at(t0 + timedelta(minutes=125)):
            services.run_sla_checks()
        t.refresh_from_db()
        self.assertTrue(t.response_breached)
        self.assertEqual(t.assignee, self.it_head)

    def test_weekly_management_summary_and_dispatch(self):
        from . import reports
        from .models import DowntimeLog
        t1 = self.raise_ticket(patient_impact=True)
        t1.response_breached = True
        t1.save()
        DowntimeLog.objects.create(equipment=self.mri, ticket=t1, start=timezone.now() - timedelta(hours=5), end=timezone.now())

        summary = reports.generate_weekly_management_summary()
        self.assertIn("MISSED DEADLINES", summary["body"])
        self.assertIn("EQUIPMENT DOWNTIME", summary["body"])
        self.assertIn("CURRENT OPEN BACKLOG BY CENTRE", summary["body"])
        self.assertGreaterEqual(summary["breached_count"], 1)

        self.director.email = "director@example.com"
        self.director.save()
        sent = reports.send_weekly_management_report(force=True)
        self.assertGreaterEqual(sent, 1)
        self.assertTrue(OutboundMessage.objects.filter(channel="email", to="director@example.com").exists())

    def test_ticket_archiving_command(self):
        from django.core.management import call_command
        t = self.raise_ticket()
        services.start_work(t, t.assignee)
        services.resolve(t, t.assignee, "Done")
        services.close(t, self.req)
        t.closed_at = timezone.now() - timedelta(days=400)
        t.save()

        self.assertIn(t.number, services.visible_tickets(self.req).values_list("number", flat=True))

        call_command("archive_tickets", months=12)
        t.refresh_from_db()
        self.assertTrue(t.is_archived)
        self.assertIsNotNone(t.archived_at)

        self.assertNotIn(t.number, services.visible_tickets(self.req).values_list("number", flat=True))
        self.assertIn(t.number, services.visible_tickets(self.req, include_archived=True).values_list("number", flat=True))


class Phase3Tests(Base):
    """Checks for Phase 3 enhancements: SSE stream and Prometheus metrics."""

    def setUp(self):
        # These tests were written against users the shared fixture does not create.
        self.admin = User.objects.create_user("padmin", password="Demo@12345", role=User.ADMIN, first_name="Padmin",
                                              email="padmin@example.com", mobile="919999999990")
        self.agent1 = User.objects.create_user("agent1", password="Demo@12345", role=User.AGENT, first_name="Agent1",
                                               email="agent1@example.com", mobile="919999999991")
        self.agent1.centres.set([self.kkp])
        self.agent1.departments.set([self.bio])

    def test_sse_live_stream_endpoint(self):
        self.client.force_login(self.req)
        Notification.objects.create(user=self.req, title="Test Alert", body="Alert body", urgent=True)
        resp = self.client.get(reverse("api_live_stream") + "?test=1")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "text/event-stream")
        content = b"".join(resp.streaming_content).decode()
        self.assertIn("event: alert", content)
        self.assertIn("Test Alert", content)

    def test_live_stream_keeps_polling_between_events(self):
        # Without ?test the stream loops and sleeps; this once crashed because `time` was never imported.
        self.client.force_login(self.req)
        with mock.patch("tickets.views.time.sleep") as sleep:
            resp = self.client.get(reverse("api_live_stream"))
            content = b"".join(resp.streaming_content).decode()
        self.assertIn(": connected", content)
        self.assertEqual(content.count(": keep-alive"), 25)
        self.assertEqual(sleep.call_count, 25)

    @override_settings(METRICS_TOKEN="scrape-me")
    def test_prometheus_metrics_endpoint(self):
        self.assertEqual(self.client.get(reverse("metrics")).status_code, 403)
        self.assertEqual(self.client.get(reverse("metrics"), HTTP_AUTHORIZATION="Bearer wrong").status_code, 403)
        self.client.force_login(self.req)
        self.assertEqual(self.client.get(reverse("metrics")).status_code, 403)
        self.client.logout()
        resp = self.client.get(reverse("metrics"), HTTP_AUTHORIZATION="Bearer scrape-me")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("text/plain", resp["Content-Type"])
        body = resp.content.decode()
        self.assertIn("diagtrack_tickets_by_status", body)
        self.assertIn("diagtrack_sla_breaches_total", body)
        self.assertIn("diagtrack_equipment_down_active", body)
        self.assertIn("diagtrack_worker_heartbeat_age_seconds", body)

    def test_telegram_alert_queue_and_delivery(self):
        s = SiteSettings.load()
        s.telegram_enabled = True
        s.telegram_bot_token = "123456:TEST_TOKEN"
        s.save()

        # Alert the area manager who watches all tickets
        self.am.telegram_chat_id = "987654321"
        self.am.save()

        t = self.raise_ticket(patient_impact=True)
        msg = OutboundMessage.objects.filter(channel="telegram", to="987654321").first()
        self.assertIsNotNone(msg)
        self.assertIn(t.number, msg.body)

    @mock.patch("tickets.notify._telegram_send")
    def test_profile_test_telegram_action(self, mock_send):
        s = SiteSettings.load()
        s.telegram_bot_token = "123456:TEST_TOKEN"
        s.save()

        self.client.force_login(self.req)
        resp = self.client.post(reverse("profile"), {
            "first_name": "Meena",
            "last_name": "R",
            "telegram_chat_id": "11223344",
            "test_telegram": "1",
        }, follow=True)
        self.assertEqual(resp.status_code, 200)
        self.req.refresh_from_db()
        self.assertEqual(self.req.telegram_chat_id, "11223344")
        mock_send.assert_called_once()
        self.assertEqual(mock_send.call_args[0][1], "11223344")

    def test_pm_schedule_creation_and_properties(self):
        from .models import PreventiveMaintenance
        today = timezone.localdate()
        pm = PreventiveMaintenance.objects.create(
            equipment=self.mri,
            title="Quarterly QA & Calibration",
            frequency_months=3,
            next_due_date=today + timedelta(days=5),
            advance_notice_days=7,
        )
        self.assertFalse(pm.is_overdue)
        self.assertEqual(pm.days_until_due, 5)

        pm.next_due_date = today - timedelta(days=2)
        pm.save()
        self.assertTrue(pm.is_overdue)

    def test_run_pm_checks_auto_ticket_generation_and_idempotency(self):
        from .models import PreventiveMaintenance, Priority
        today = timezone.localdate()
        pm = PreventiveMaintenance.objects.create(
            equipment=self.mri,
            title="Helium Level & RF Check",
            frequency_months=1,
            next_due_date=today + timedelta(days=3),
            advance_notice_days=7,
            assigned_to=self.agent1,
        )
        created = services.run_pm_checks(today=today)
        self.assertEqual(created, 1)

        pm.refresh_from_db()
        self.assertIsNotNone(pm.last_ticket)
        t = pm.last_ticket
        self.assertIn("PM: Helium Level & RF Check", t.subject)
        self.assertEqual(t.priority, Priority.P3)
        self.assertEqual(t.assignee, self.agent1)
        self.assertEqual(t.equipment, self.mri)
        self.assertEqual(t.pm_schedule, pm)

        created_again = services.run_pm_checks(today=today)
        self.assertEqual(created_again, 0)

    def test_resolve_ticket_advances_pm_schedule(self):
        from .models import PreventiveMaintenance
        today = timezone.localdate()
        pm = PreventiveMaintenance.objects.create(
            equipment=self.mri,
            title="Biannual Coil Servicing",
            frequency_months=6,
            next_due_date=today,
            advance_notice_days=7,
            assigned_to=self.agent1,
        )
        services.run_pm_checks(today=today)
        pm.refresh_from_db()
        t = pm.last_ticket
        self.assertIsNotNone(t)

        services.start_work(t, self.agent1)
        services.resolve(t, self.agent1, "Replaced helium seal and calibrated coils.")
        pm.refresh_from_db()

        self.assertEqual(pm.last_performed_at, today)
        self.assertGreater(pm.next_due_date, today)

    def test_camc_uptime_penalties_calculation(self):
        from .models import DowntimeLog
        from . import reports
        now = timezone.now()

        self.mri.uptime_guarantee_percent = 98.0
        self.mri.penalty_rate_per_day = 10000.00
        self.mri.save()

        t = self.raise_ticket(patient_impact=True, equipment=self.mri)
        DowntimeLog.objects.filter(ticket=t).delete()
        DowntimeLog.objects.create(
            equipment=self.mri,
            ticket=t,
            start=now - timedelta(hours=120),
            end=now
        )

        res = reports.camc_uptime_penalties(centres=[self.mri.centre], days=90, now=now)
        mri_row = next((r for r in res["rows"] if r["equipment"].pk == self.mri.pk), None)
        self.assertIsNotNone(mri_row)
        self.assertEqual(mri_row["guarantee_pct"], 98.0)
        self.assertEqual(mri_row["down_hours"], 120.0)
        self.assertEqual(mri_row["allowable_down_hours"], 43.2)
        self.assertEqual(mri_row["excess_down_hours"], 76.8)
        self.assertEqual(mri_row["excess_days"], 3.2)
        self.assertEqual(mri_row["penalty_amount"], 32000.00)
        self.assertEqual(mri_row["status"], "penalty")

    def test_masters_hub_view_and_permissions(self):
        # Requester cannot access masters
        self.client.force_login(self.req)
        resp = self.client.get(reverse("masters_hub"))
        self.assertEqual(resp.status_code, 403)

        # Admin can access masters hub
        self.client.force_login(self.admin)
        resp = self.client.get(reverse("masters_hub"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Masters and rules")
        self.assertContains(resp, "Departments")

        # Test tabs
        for tab in ("departments", "categories", "sla", "escalation", "users", "vendors"):
            resp = self.client.get(f"{reverse('masters_hub')}?tab={tab}")
            self.assertEqual(resp.status_code, 200)

    def test_masters_actions(self):
        self.client.force_login(self.admin)

        # Add Department
        resp = self.client.post(reverse("masters_action", kwargs={"section": "departments"}), {
            "do": "add",
            "name": "Radiology Physics",
            "assignment_mode": "round_robin",
        }, follow=True)
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(Department.objects.filter(name="Radiology Physics").exists())

        # Add Category
        dept = Department.objects.get(name="Radiology Physics")
        resp = self.client.post(reverse("masters_action", kwargs={"section": "categories"}), {
            "do": "add",
            "name": "Dosimetry Calibration",
            "department": dept.pk,
            "default_priority": "P2",
        }, follow=True)
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(Category.objects.filter(name="Dosimetry Calibration", department=dept).exists())

        # Configure SLA
        resp = self.client.post(reverse("masters_action", kwargs={"section": "sla"}), {
            "do": "save",
            "department": dept.pk,
            "priority": "P2",
            "response_minutes": "25",
            "resolution_minutes": "360",
        }, follow=True)
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(SlaPolicy.objects.filter(department=dept, priority="P2", response_minutes=25).exists())

    def test_masters_hub_all_13_tabs_filters_and_sorting(self):
        self.client.force_login(self.admin)
        all_tabs = (
            "centres", "departments", "categories", "sla", "escalation", "users",
            "locks", "vendors", "equipment", "pm", "alerts", "history", "vendor_calls"
        )
        for tab in all_tabs:
            resp = self.client.get(f"{reverse('masters_hub')}?tab={tab}")
            self.assertEqual(resp.status_code, 200, f"Tab {tab} failed to render")

        # Test search & filters on users tab
        resp = self.client.get(f"{reverse('masters_hub')}?tab=users&q={self.req.username}&role=requester&status=active&sort=name")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, self.req.first_name)

        # Test filters on equipment tab
        resp = self.client.get(f"{reverse('masters_hub')}?tab=equipment&q=MRI&status=active")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "MRI 1.5T")

        # Non-admin access check
        self.client.force_login(self.req)
        self.assertEqual(self.client.get(reverse("masters_hub")).status_code, 403)

    def test_masters_edit_actions(self):
        from .models import Vendor, PreventiveMaintenance, SignInLock
        self.client.force_login(self.admin)

        # 1. Edit Escalation Rule
        rule = EscalationRule.objects.create(name="Pre-breach Alert", basis=EscalationRule.RESOLUTION, percent=75, active=True)
        resp = self.client.post(reverse("masters_action", kwargs={"section": "escalation"}), {
            "do": "edit", "id": rule.pk, "name": "Updated 80% Warning", "basis": EscalationRule.RESOLUTION,
            "percent": "80", "priorities": "P1,P2", "notify_assignee": "on", "notify_dept_head": "on",
            "notify_centre_manager": "on", "active": "on"
        }, follow=True)
        self.assertEqual(resp.status_code, 200)
        rule.refresh_from_db()
        self.assertEqual(rule.name, "Updated 80% Warning")
        self.assertEqual(rule.percent, 80)
        self.assertEqual(rule.priorities, "P1,P2")
        self.assertTrue(rule.notify_centre_manager)

        # 2. Edit User (details + password reset)
        target_user = User.objects.create_user("test_tech", password="OldPassword123", role=User.AGENT,
                                               first_name="Teja", email="old@example.com", mobile="9900000001")
        resp = self.client.post(reverse("masters_action", kwargs={"section": "users"}), {
            "do": "edit", "id": target_user.pk, "first_name": "Tejaswi", "last_name": "Rao",
            "role": User.DEPT_HEAD, "email": "teja.rao@example.com", "mobile": "9900000002",
            "telegram_chat_id": "12345678", "new_password": "NewSecretPassword@999",
            "centres": [self.kkp.pk], "departments": [self.bio.pk], "active": "on"
        }, follow=True)
        self.assertEqual(resp.status_code, 200)
        target_user.refresh_from_db()
        self.assertEqual(target_user.first_name, "Tejaswi")
        self.assertEqual(target_user.last_name, "Rao")
        self.assertEqual(target_user.role, User.DEPT_HEAD)
        self.assertEqual(target_user.email, "teja.rao@example.com")
        self.assertEqual(target_user.mobile, "9900000002")
        self.assertEqual(target_user.telegram_chat_id, "12345678")
        self.assertTrue(target_user.check_password("NewSecretPassword@999"), "Password should be updated")
        self.assertFalse(target_user.check_password("OldPassword123"), "Old password should no longer work")
        self.assertIn(self.kkp, target_user.centres.all())
        self.assertIn(self.bio, target_user.departments.all())

        # 3. Edit Vendor
        vendor = Vendor.objects.create(name="Wipro GE", contact_person="Ramesh", phone="9800000000")
        resp = self.client.post(reverse("masters_action", kwargs={"section": "vendors"}), {
            "do": "edit", "id": vendor.pk, "name": "GE HealthCare India", "contact_person": "Suresh Kumar",
            "phone": "9811111111", "email": "service@gehealthcare.com", "notes": "24x7 critical SLA"
        }, follow=True)
        self.assertEqual(resp.status_code, 200)
        vendor.refresh_from_db()
        self.assertEqual(vendor.name, "GE HealthCare India")
        self.assertEqual(vendor.contact_person, "Suresh Kumar")
        self.assertEqual(vendor.phone, "9811111111")
        self.assertEqual(vendor.email, "service@gehealthcare.com")

        # 4. Edit Equipment
        resp = self.client.post(reverse("masters_action", kwargs={"section": "equipment"}), {
            "do": "edit", "id": self.mri.pk, "centre": self.sec.pk, "name": "MRI 3.0T Signa",
            "make": "GE", "model": "Signa Pioneer", "serial_no": "MR-SN-9988", "vendor": vendor.pk,
            "amc_expiry": "2027-12-31", "uptime_guarantee_percent": "98.5", "penalty_rate_per_day": "15000",
            "annual_camc_cost": "750000", "active": "on"
        }, follow=True)
        self.assertEqual(resp.status_code, 200)
        self.mri.refresh_from_db()
        self.assertEqual(self.mri.centre, self.sec)
        self.assertEqual(self.mri.name, "MRI 3.0T Signa")
        self.assertEqual(self.mri.make, "GE")
        self.assertEqual(self.mri.serial_no, "MR-SN-9988")
        self.assertEqual(self.mri.vendor, vendor)
        self.assertEqual(self.mri.uptime_guarantee_percent, 98.5)
        self.assertEqual(self.mri.penalty_rate_per_day, 15000)

        # 5. Edit PM Schedule
        pm = PreventiveMaintenance.objects.create(equipment=self.mri, title="Quarterly Chiller Check",
                                                  frequency_months=3, next_due_date=timezone.localdate())
        resp = self.client.post(reverse("masters_action", kwargs={"section": "pm"}), {
            "do": "edit", "id": pm.pk, "equipment": self.mri.pk, "title": "Bi-Monthly Helium & Chiller Inspection",
            "frequency_months": "2", "next_due_date": "2026-12-15", "advance_notice_days": "14",
            "assigned_to": self.naveen.pk, "notes": "Follow GE service checklist", "active": "on"
        }, follow=True)
        self.assertEqual(resp.status_code, 200)
        pm.refresh_from_db()
        self.assertEqual(pm.title, "Bi-Monthly Helium & Chiller Inspection")
        self.assertEqual(pm.frequency_months, 2)
        self.assertEqual(pm.advance_notice_days, 14)
        self.assertEqual(pm.assigned_to, self.naveen)

        # 6. Lift Sign-in Lock
        lock = SignInLock.objects.create(key="user:lockeduser", failures=5,
                                         locked_until=timezone.now() + timedelta(minutes=15),
                                         last_address="192.168.1.100")
        self.assertTrue(SignInLock.objects.filter(key="user:lockeduser").exists())
        resp = self.client.post(reverse("masters_action", kwargs={"section": "locks"}),
                                {"do": "lift", "key": lock.key}, follow=True)
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(SignInLock.objects.filter(key="user:lockeduser").exists())

    def test_users_table_contact_column_displays_mobile_and_omits_telegram_and_email(self):
        user_with_mobile = User.objects.create_user("user_with_mob", password="Demo@12345", role=User.AGENT,
                                                    first_name="Ramesh", email="ramesh@hospital.org",
                                                    mobile="+91 9123456789", telegram_chat_id="99887766")
        self.client.force_login(self.admin)
        resp = self.client.get(f"{reverse('masters_hub')}?tab=users")
        self.assertEqual(resp.status_code, 200)

        content = resp.content.decode()
        # Mobile number must be rendered
        self.assertIn("+91 9123456789", content)
        # Telegram ID and green Telegram pill should NOT be rendered in the Contact column
        self.assertNotIn("Telegram: 99887766", content)

    def test_dynamic_copyright_footer_uses_configured_org_name_without_hardcoded_default(self):
        settings_obj = SiteSettings.load()
        settings_obj.org_name = "Global Diagnostic Imaging Ltd"
        settings_obj.save()

        # Check authenticated base template
        self.client.force_login(self.admin)
        resp = self.client.get(reverse("home"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "&copy; 2026 Global Diagnostic Imaging Ltd. All Rights Reserved.")
        self.assertNotContains(resp, "Pramodini Medicare Ltd")

        # Check unauthenticated auth base template
        self.client.logout()
        resp = self.client.get(reverse("login"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "&copy; 2026 Global Diagnostic Imaging Ltd. All Rights Reserved.")
        self.assertNotContains(resp, "Pramodini Medicare Ltd")



class CategoryWithoutDescriptionTests(Base):
    """A category can drop the free-text 'What happened?' box and rely on its own questions."""

    def setUp(self):
        self.billing = Category.objects.get(name="Billing software")
        self.bill_no = self.billing.fields.get(label="Bill Number")
        self.remarks = self.billing.fields.get(label="Remarks")
        self.client.force_login(self.req)

    def post(self, **extra):
        data = {"centre": self.kkp.pk, "category": self.billing.pk, "subject": "Bill Cancellation"}
        data.update(extra)
        return self.client.post(reverse("ticket_new"), data)

    def test_migration_set_up_billing_software(self):
        self.assertFalse(self.billing.asks_description)
        self.assertTrue(self.bill_no.required and self.remarks.required)
        self.assertEqual(self.remarks.kind, "longtext")  # Remarks gets the big box

    def test_ticket_raised_without_a_description(self):
        resp = self.post(**{f"field_{self.bill_no.pk}": "B-1001", f"field_{self.remarks.pk}": "Duplicate bill"})
        t = Ticket.objects.get()
        self.assertRedirects(resp, reverse("ticket_detail", args=[t.number]))
        self.assertEqual(t.subject, "Bill Cancellation")
        self.assertEqual(t.extra, {"Bill Number": "B-1001", "Remarks": "Duplicate bill"})
        self.assertEqual(t.description, "Bill Number: B-1001\nRemarks: Duplicate bill")

    def test_required_questions_are_still_enforced(self):
        resp = self.post(**{f"field_{self.remarks.pk}": "Duplicate bill"})
        self.assertContains(resp, "Fill in: Bill Number.")
        self.assertFalse(Ticket.objects.exists())

    def test_other_categories_still_need_a_description(self):
        resp = self.client.post(reverse("ticket_new"), {"centre": self.kkp.pk, "category": self.printer.pk,
                                                        "subject": "Printer"})
        self.assertContains(resp, "Describe what happened.")

    def test_form_tells_the_page_which_categories_hide_the_box(self):
        page = self.client.get(reverse("ticket_new"))
        self.assertContains(page, "data-describe")
        self.assertEqual(page.context["meta"][str(self.billing.pk)]["describe"], False)
        self.assertEqual(page.context["meta"][str(self.printer.pk)]["describe"], True)

    def test_detail_page_does_not_repeat_the_answers(self):
        self.post(**{f"field_{self.bill_no.pk}": "B-1001", f"field_{self.remarks.pk}": "Duplicate bill"})
        t = Ticket.objects.get()
        page = self.client.get(reverse("ticket_detail", args=[t.number]))
        self.assertContains(page, "B-1001", count=1)


class DashboardCancelledTests(Base):
    def test_cancelled_tickets_are_counted_and_linked(self):
        keep, drop = self.raise_ticket(), self.raise_ticket()
        services.cancel(drop, self.it_head, "Raised by mistake")
        self.client.force_login(self.it_head)
        page = self.client.get(reverse("dashboard"))
        self.assertEqual(page.context["d"]["cancelled"], 1)
        self.assertEqual(page.context["d"]["head"]["open"], 1)  # cancelled tickets are not "open"
        self.assertContains(page, "Cancelled in 30 days")
        link = reverse("ticket_list") + "?view=all&state=any&status=cancelled&closed_from="
        self.assertContains(page, link)
        # the link lists exactly the cancelled ticket
        lst = self.client.get(reverse("ticket_list"), {"view": "all", "state": "any", "status": "cancelled",
                                                      "closed_from": page.context["d"]["since"].isoformat()})
        self.assertEqual([t.number for t in lst.context["page"]], [drop.number])

    def test_old_cancellations_fall_outside_the_period(self):
        t = self.raise_ticket()
        services.cancel(t, self.it_head, "Duplicate")
        Ticket.objects.filter(pk=t.pk).update(closed_at=timezone.now() - timedelta(days=45))
        self.client.force_login(self.it_head)
        self.assertEqual(self.client.get(reverse("dashboard")).context["d"]["cancelled"], 0)
        self.assertEqual(self.client.get(reverse("dashboard"), {"days": "90"}).context["d"]["cancelled"], 1)


class BulkAssignToTests(Base):
    """Bulk 'Assign to': follows the same role rules as the Assign box on a single ticket."""

    def setUp(self):
        self.t1, self.t2 = self.raise_ticket(), self.raise_ticket()
        # IT auto-assigns by default; these tests are about tickets that are waiting for someone to pick them
        Ticket.objects.filter(pk__in=[self.t1.pk, self.t2.pk]).update(assignee=None, status=Status.NEW)
        self.t1.refresh_from_db(), self.t2.refresh_from_db()

    def bulk(self, who, tickets, person):
        self.client.force_login(who)
        return self.client.post(reverse("ticket_bulk"), {
            "bulk_action": "assign_to", "bulk_assignee": person.pk,
            "ticket_numbers": ",".join(t.number for t in tickets)}, follow=True)

    def test_department_head_assigns_unassigned_tickets(self):
        resp = self.bulk(self.it_head, [self.t1, self.t2], self.ravi)
        self.assertContains(resp, "Assigned 2 ticket(s) to Ravi.")
        for t in (self.t1, self.t2):
            t.refresh_from_db()
            self.assertEqual((t.assignee, t.status), (self.ravi, "assigned"))
        self.assertEqual(Notification.objects.filter(user=self.ravi, kind="assigned").count(), 2)

    def test_agent_who_is_not_head_cannot_assign_to_others(self):
        resp = self.bulk(self.farah, [self.t1], self.ravi)
        self.assertContains(resp, "Assigned 0 ticket(s)")
        self.t1.refresh_from_db()
        self.assertIsNone(self.t1.assignee_id)

    def test_person_from_another_department_is_refused(self):
        resp = self.bulk(self.it_head, [self.t1], self.naveen)  # Naveen is a Biomedical agent
        self.assertContains(resp, "does not cover")
        self.t1.refresh_from_db()
        self.assertIsNone(self.t1.assignee_id)

    def test_requester_cannot_be_chosen(self):
        resp = self.bulk(self.it_head, [self.t1], self.other)
        self.assertContains(resp, "Assigned 0 ticket(s)")
        self.t1.refresh_from_db()
        self.assertIsNone(self.t1.assignee_id)

    def test_tickets_that_already_have_an_owner_can_be_moved(self):
        services.assign(self.t1, self.it_head, self.farah)
        resp = self.bulk(self.it_head, [self.t1, self.t2], self.ravi)
        self.assertContains(resp, "Assigned 2 ticket(s) to Ravi.")
        self.assertContains(resp, "1 moved from another person")
        self.t1.refresh_from_db()
        self.assertEqual(self.t1.assignee, self.ravi)
        last = self.t1.history.filter(field="assignee").latest("id")
        self.assertEqual((last.old, last.new), ("Farah", "Ravi"))  # the previous owner is on record

    def test_moving_keeps_the_status_of_work_in_progress(self):
        services.assign(self.t1, self.it_head, self.farah)
        services.start_work(self.t1, self.farah)
        self.bulk(self.it_head, [self.t1], self.ravi)
        self.t1.refresh_from_db()
        self.assertEqual((self.t1.assignee, self.t1.status), (self.ravi, Status.IN_PROGRESS))

    def test_tickets_already_with_that_person_are_skipped(self):
        services.assign(self.t1, self.it_head, self.ravi)
        resp = self.bulk(self.it_head, [self.t1], self.ravi)
        self.assertContains(resp, "Assigned 0 ticket(s)")
        self.assertContains(resp, "1 are already assigned to Ravi")

    def test_agent_limited_to_other_centre_is_refused(self):
        limited = User.objects.create_user("lim", password="x", role=User.AGENT, first_name="Lim")
        limited.departments.set([self.it])
        limited.centres.set([self.sec])  # works Secunderabad only; the tickets are at Kukatpally
        resp = self.bulk(self.it_head, [self.t1], limited)
        self.assertContains(resp, "does not cover")

    def test_only_heads_see_the_option_and_people_are_offered_with_their_coverage(self):
        self.client.force_login(self.it_head)
        page = self.client.get(reverse("ticket_list"), {"view": "all"})
        self.assertContains(page, 'value="assign_to"')
        names = {p["name"] for p in page.context["assign_people"]}
        self.assertTrue({"Ravi", "Farah", "Srinivas"} <= names)
        self.assertNotIn("Naveen", names)  # Biomedical is not this head's department
        self.client.force_login(self.farah)
        page = self.client.get(reverse("ticket_list"), {"view": "all"})
        self.assertNotContains(page, 'value="assign_to"')

    def test_single_ticket_assign_also_checks_the_person(self):
        self.client.force_login(self.it_head)
        url = reverse("ticket_action", args=[self.t1.number, "assign"])
        self.client.post(url, {"assignee": self.other.pk}, follow=True)  # a requester, via a crafted request
        self.t1.refresh_from_db()
        self.assertIsNone(self.t1.assignee_id)
        self.client.post(url, {"assignee": self.ravi.pk}, follow=True)
        self.t1.refresh_from_db()
        self.assertEqual(self.t1.assignee, self.ravi)


# --------------------------------------------------------------------------
# Insurance register
# --------------------------------------------------------------------------
import shutil as _ins_shutil
import tempfile as _ins_tempfile
from datetime import date as _ins_date

from django.contrib.messages import get_messages
from django.core.files.uploadedfile import SimpleUploadedFile as _InsFile

from .models import InsuranceCoverType, InsuranceClaim, InsuranceDocument, InsurancePolicy, Licence, LicenceDocument, InsuranceLog, LicenceLog


def _pdf(name="policy.pdf"):
    return _InsFile(name, b"%PDF-1.4 test policy", content_type="application/pdf")


def _grant_insurance(t):
    """Insurance is only for people given access: view own centres for managers, view all for management."""
    for u, level in ((t.cm, "own"), (t.am, "own"), (t.director, "all")):
        User.objects.filter(pk=u.pk).update(insurance_access=level)
        u.insurance_access = level


class InsuranceTests(Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._media = _ins_tempfile.mkdtemp()
        cls._override = override_settings(MEDIA_ROOT=cls._media)
        cls._override.enable()

    @classmethod
    def tearDownClass(cls):
        cls._override.disable()
        _ins_shutil.rmtree(cls._media, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        _grant_insurance(self)
        self.admin = User.objects.create_user("boss", password="Demo@12345", role=User.ADMIN, email="boss@example.com")
        self.fire = InsuranceCoverType.objects.get(name="Fire")
        self.today = timezone.localdate()

    def policy(self, centres=(), days=200, cover=None, **kw):
        p = InsurancePolicy.objects.create(
            cover_type=cover or self.fire, insurer="New India", policy_number=kw.pop("number", "P-1"),
            start_date=self.today - timedelta(days=365 - days), expiry_date=self.today + timedelta(days=days),
            sum_insured=5000000, premium=42000, **{k: v for k, v in kw.items() if k != "responsible"})
        p.centres.set(centres)
        if kw.get("responsible"):
            p.responsible.set(kw["responsible"])
        return p

    def post_new(self, **over):
        data = {"cover_type": self.fire.pk, "centres": [self.kkp.pk], "insurer": "New India", "policy_number": "FIRE-9",
                "start_date": "2026-04-01", "expiry_date": "2027-03-31", "sum_insured": "1000000", "premium": "9000",
                "files": _pdf()}
        data.update(over)
        return self.client.post(reverse("insurance_new"), data)

    # --- who can see it -------------------------------------------------
    def test_ordinary_staff_cannot_open_the_page(self):
        for u in (self.req, self.ravi, self.it_head):
            self.client.force_login(u)
            self.assertEqual(self.client.get(reverse("insurance_list")).status_code, 403)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse("insurance_list")).status_code, 200)

    def test_menu_item_only_for_those_who_can_open_it(self):
        self.client.force_login(self.cm)
        self.assertContains(self.client.get(reverse("home")), reverse("insurance_list"))
        self.client.force_login(self.req)
        self.assertNotContains(self.client.get(reverse("home")), reverse("insurance_list"))

    def test_managers_see_their_centres_and_all_centre_policies_but_never_the_money(self):
        mine = self.policy([self.kkp], number="MINE")
        both = self.policy([self.kkp, self.sec], number="BOTH")
        other = self.policy([self.sec], number="OTHER")
        head_office = self.policy([], number="ALL")
        self.client.force_login(self.cm)  # Imran manages Kukatpally only
        page = self.client.get(reverse("insurance_list"))
        numbers = {p.policy_number for p in page.context["rows"]}
        self.assertEqual(numbers, {"MINE", "BOTH", "ALL"})  # ALL covers every centre, so it is shown too
        self.assertNotContains(page, "50,00,000")
        self.assertNotContains(page, "Sum insured")
        self.assertEqual(self.client.get(reverse("insurance_detail", args=[other.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("insurance_detail", args=[head_office.pk])).status_code, 200)
        self.assertNotContains(self.client.get(reverse("insurance_detail", args=[mine.pk])), "42,000")
        self.assertEqual(self.client.get(reverse("insurance_detail", args=[both.pk])).status_code, 200)

    def test_management_sees_money_until_it_is_switched_off(self):
        p = self.policy([self.kkp])
        self.client.force_login(self.director)
        self.assertContains(self.client.get(reverse("insurance_detail", args=[p.pk])), "₹42,000")
        s = SiteSettings.load()
        s.insurance_show_money = False
        s.save()
        self.assertNotContains(self.client.get(reverse("insurance_detail", args=[p.pk])), "₹42,000")
        self.assertNotContains(self.client.get(reverse("insurance_list")), "Sum insured")

    def test_only_administrators_can_change_things(self):
        p = self.policy([self.kkp])
        for u in (self.cm, self.am, self.director):
            self.client.force_login(u)
            self.assertEqual(self.client.get(reverse("insurance_new")).status_code, 403)
            self.assertEqual(self.client.get(reverse("insurance_edit", args=[p.pk])).status_code, 403)
            self.assertEqual(self.client.post(reverse("insurance_delete", args=[p.pk])).status_code, 403)

    def test_policy_history_series_and_manual_link(self):
        old = self.policy([self.kkp], days=-100, number="H1")
        new = self.policy([self.kkp], days=250, number="H2")
        other = self.policy([self.sec] if hasattr(self, "sec") else [self.kkp], days=250, number="H3", cover=self.fire)
        self.client.force_login(self.admin)
        r = self.client.get(reverse("insurance_history"))
        self.assertTrue(any(s["count"] >= 2 for s in r.context["series"]))
        self.assertContains(self.client.get(reverse("insurance_detail", args=[new.pk])), "All terms of this cover")
        form = self.client.get(reverse("insurance_edit", args=[new.pk]))
        self.assertIn("earlier", form.context["form"].fields)
        self.assertEqual(self.client.get(reverse("insurance_history_export")).status_code, 200)
        self.assertTrue(other.pk)

    def test_different_items_under_one_cover_type_are_separate_series(self):
        usg = self.policy([self.kkp], days=332, number="U1", covers="Ultrasound scanner")
        ct = self.policy([self.kkp], days=335, number="C1", covers="CT scan equipment")
        self.client.force_login(self.admin)
        for p in (usg, ct):
            self.assertNotContains(self.client.get(reverse("insurance_detail", args=[p.pk])), "Overlaps the term before")
        self.policy([self.kkp], days=340, number="U2", covers="ultrasound  SCANNER")  # same item: still flagged
        self.assertContains(self.client.get(reverse("insurance_detail", args=[usg.pk])), "Overlaps the term before")

    def test_archived_earlier_policy_stays_selectable(self):
        old = self.policy([self.kkp], days=-10, number="OLD1", archived_at=timezone.now())
        new = self.policy([self.kkp], days=355, number="NEW1", renewed_from=old)
        self.client.force_login(self.admin)
        form = self.client.get(reverse("insurance_edit", args=[new.pk])).context["form"]
        self.assertIn(old, form.fields["earlier"].queryset)

    def test_activity_page_scope_filters_and_export(self):
        import io
        from openpyxl import load_workbook
        p = self.policy([self.kkp], days=100, number="ACT1")
        InsuranceLog.objects.create(policy=p, label="x", actor=self.admin, text="Claim added: fire")
        InsuranceLog.objects.create(policy=p, label="x", actor=self.admin, text="Instalment due 01 Jan 2027 added")
        InsuranceLog.objects.create(policy=None, label="Gone cover, KKP", actor=self.admin, text="Deleted for good by admin")
        self.client.force_login(self.admin)
        r = self.client.get(reverse("insurance_activity"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Gone cover, KKP")
        r = self.client.get(reverse("insurance_activity"), {"kind": "claim"})
        self.assertEqual([x["text"] for x in r.context["page"].object_list], ["Claim added: fire"])
        r = self.client.get(reverse("insurance_activity"), {"kind": "instalment", "who": self.admin.pk})
        self.assertEqual(r.context["total"], 1)
        r = self.client.get(reverse("insurance_activity"), {"start": "2999-01-01"})
        self.assertEqual(r.context["total"], 0)
        ws = load_workbook(io.BytesIO(self.client.get(reverse("insurance_activity_export")).content)).active
        self.assertGreaterEqual(ws.max_row, 4)
        # people without Manage access cannot open it
        self.client.force_login(self.director)
        self.assertEqual(self.client.get(reverse("insurance_activity")).status_code, 403)
        self.assertEqual(self.client.get(reverse("insurance_activity_export")).status_code, 403)

    def test_archive_restore_purge_keeps_files_and_claims_until_the_end(self):
        """The rehearsal: a policy with a document, a claim and a claim document goes through the whole life cycle."""
        import os
        from django.core.files.base import ContentFile
        from .models import ClaimDocument
        p = self.policy([self.kkp], days=100, number="LIFE1")
        self.client.force_login(self.admin)
        self.client.post(reverse("insurance_doc_add", args=[p.pk]), {"files": _pdf("a.pdf")})
        doc = p.documents.get()
        c = InsuranceClaim.objects.create(policy=p, incident_date=self.today, description="Water damage")
        cd = ClaimDocument.objects.create(claim=c, name="photo.pdf", size=5, uploaded_by=self.admin)
        cd.file.save("photo.pdf", ContentFile(b"%PDF-1.4 x"))
        paths = [doc.file.path, cd.file.path]
        self.assertTrue(all(os.path.exists(x) for x in paths))
        # archive: everything stays, managers still open the documents, the claim leaves the open count
        self.client.post(reverse("insurance_archive", args=[p.pk]))
        self.assertTrue(all(os.path.exists(x) for x in paths))
        self.assertEqual(self.client.get(reverse("insurance_doc", args=[doc.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse("claim_doc", args=[cd.pk])).status_code, 200)
        self.assertEqual(self.client.post(reverse("claim_delete", args=[c.pk])).status_code, 404)
        # restore, archive again, delete for good
        self.client.post(reverse("insurance_restore", args=[p.pk]))
        self.assertEqual(self.client.get(reverse("insurance_detail", args=[p.pk])).status_code, 200)
        self.client.post(reverse("insurance_archive", args=[p.pk]))
        self.client.post(reverse("insurance_delete", args=[p.pk]), {"confirm": "LIFE1"})
        self.assertFalse(InsurancePolicy.objects.filter(pk=p.pk).exists())
        self.assertFalse(InsuranceClaim.objects.filter(pk=c.pk).exists())
        self.assertFalse(any(os.path.exists(x) for x in paths))
        texts = list(InsuranceLog.objects.filter(policy__isnull=True, label__contains="LIFE1").values_list("text", flat=True))
        self.assertTrue(any("Archived" in t for t in texts) and any("Restored" in t for t in texts))
        self.assertTrue(any("Deleted for good" in t for t in texts))

    def test_tabs_explain_themselves(self):
        self.policy([self.kkp], days=100, number="TY1")
        self.client.force_login(self.admin)
        r = self.client.get(reverse("insurance_list"), {"tab": "types"})
        self.assertContains(r, "1 policy")
        self.assertContains(self.client.get(reverse("insurance_access")), "What the levels mean")
        self.assertContains(self.client.get(reverse("insurance_list"), {"tab": "gaps"}), "current cover")
        self.assertContains(self.client.get(reverse("insurance_history")), "term")

    def test_amounts_use_indian_grouping(self):
        from .templatetags.dt import inr
        self.assertEqual(inr(5000000), "₹50,00,000")
        self.assertEqual(inr(999), "₹999")
        self.assertEqual(inr(123456), "₹1,23,456")
        self.assertEqual(inr(None), "")

    def test_policy_page_shows_the_at_a_glance_strip(self):
        p = self.policy([self.kkp], days=5, number="GL1")
        InsuranceClaim.objects.create(policy=p, incident_date=self.today, description="Fire")
        self.client.force_login(self.admin)
        r = self.client.get(reverse("insurance_detail", args=[p.pk]))
        texts = [t for t, _ in r.context["summary"]]
        self.assertIn("Expires in 5 days", texts)
        self.assertIn("1 open claim", texts)
        self.assertContains(r, "todo-strip")

    def test_a_policy_can_have_several_responsible_people(self):
        a = User.objects.create_user("anil", password="Demo@12345", role=User.AGENT)
        b = User.objects.create_user("bina", password="Demo@12345", role=User.AGENT)
        self.client.force_login(self.admin)
        self.assertEqual(self.post_new(responsible=[a.pk, b.pk]).status_code, 302)
        p = InsurancePolicy.objects.get()
        self.assertEqual({u.pk for u in p.responsible.all()}, {a.pk, b.pk})
        page = self.client.get(reverse("insurance_detail", args=[p.pk]))
        self.assertContains(page, "anil")
        self.assertContains(page, "bina")
        # renewing starts from the same people
        form = self.client.get(reverse("insurance_new"), {"renew": p.pk}).context["form"]
        self.assertEqual({u.pk for u in form.initial["responsible"]}, {a.pk, b.pk})

    def test_responsible_is_optional(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.post_new().status_code, 302)
        self.assertEqual(InsurancePolicy.objects.get().responsible.count(), 0)

    # --- the add form ---------------------------------------------------
    def test_form_offers_tick_lists_select_all_and_plus_one_year(self):
        self.client.force_login(self.admin)
        page = self.client.get(reverse("insurance_new")).content.decode()
        for needle in ('type="checkbox" name="centres"', 'type="checkbox" name="equipment"', 'type="checkbox" name="responsible"',
                       'data-check-all="ins-centres"', 'data-check-all="ins-machines"', 'data-check-all="ins-people"',
                       "data-plus-year", f'data-centre="{self.kkp.pk}"', "MRI 1.5T · "):
            self.assertIn(needle, page)
        self.assertIn("id_premium_due", page)
        self.assertIn('name="covers"', page)

    def test_ticked_boxes_are_kept_when_the_form_comes_back_with_an_error(self):
        self.client.force_login(self.admin)
        r = self.post_new(centres=[self.sec.pk, self.kkp.pk], equipment=[self.mri.pk], expiry_date="2026-01-01")
        self.assertEqual(r.status_code, 200)  # expiry before start: not saved
        page = r.content.decode()
        self.assertRegex(page, rf'name="centres" value="{self.sec.pk}" checked')
        self.assertRegex(page, rf'name="equipment" value="{self.mri.pk}" checked')

    def test_covers_and_next_premium_due_are_saved_and_shown(self):
        self.client.force_login(self.admin)
        self.post_new(covers="Building and contents, MRI room", premium_due="2026-12-01")
        p = InsurancePolicy.objects.get()
        self.assertEqual((p.covers, p.premium_due), ("Building and contents, MRI room", _ins_date(2026, 12, 1)))
        page = self.client.get(reverse("insurance_detail", args=[p.pk]))
        self.assertContains(page, "Building and contents, MRI room")
        self.assertContains(page, "01 Dec 2026")
        self.assertContains(self.client.get(reverse("insurance_list")), "MRI room")
        self.assertContains(self.client.get(reverse("insurance_list"), {"q": "MRI room"}), "FIRE-9")

    def test_the_same_policy_cannot_be_added_twice(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.post_new().status_code, 302)
        r = self.post_new(insurer="new india", policy_number="fire-9")  # same insurer, number and start date
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "already in the register")
        self.assertEqual(InsurancePolicy.objects.count(), 1)
        self.assertEqual(self.post_new(start_date="2027-04-01", expiry_date="2028-03-31").status_code, 302)  # next year is fine
        p = InsurancePolicy.objects.get(start_date=_ins_date(2026, 4, 1))  # editing a policy is not a duplicate of itself
        r = self.client.post(reverse("insurance_edit", args=[p.pk]), {
            "cover_type": self.fire.pk, "insurer": "New India", "policy_number": "FIRE-9", "start_date": "2026-04-01",
            "expiry_date": "2027-03-31", "centres": [self.kkp.pk], "notes": "ok"})
        self.assertEqual(r.status_code, 302)

    def test_unusual_dates_warn_but_do_not_block(self):
        self.client.force_login(self.admin)
        r = self.post_new(policy_number="LONG", start_date="2026-04-01", expiry_date="2031-03-31", premium_due="2032-01-01")
        self.assertEqual(r.status_code, 302)  # saved
        msgs = [str(m) for m in get_messages(r.wsgi_request)]
        self.assertTrue(any("years" in m for m in msgs), msgs)
        self.assertTrue(any("premium due date is outside" in m for m in msgs), msgs)
        r = self.post_new(policy_number="SHORT", start_date="2026-04-01", expiry_date="2026-04-10")
        self.assertTrue(any("only 10 days" in str(m) for m in get_messages(r.wsgi_request)))
        self.client.get(reverse("insurance_list"))  # the page shows (and clears) the messages so far
        r = self.post_new(policy_number="ORDINARY", start_date=str(timezone.localdate()), expiry_date=str(timezone.localdate() + timedelta(days=364)))
        self.assertEqual(r.status_code, 302)
        page = self.client.get(reverse("insurance_list")).content.decode()
        self.assertIn("Policy saved.", page)
        self.assertNotIn("toast warning", page)

    def test_one_year_later_handles_leap_day(self):
        from .views_insurance import _plus_year
        self.assertEqual(_plus_year(_ins_date(2026, 4, 1)), _ins_date(2027, 3, 31))
        self.assertEqual(_plus_year(_ins_date(2028, 2, 29)), _ins_date(2029, 2, 28))

    # --- documents --------------------------------------------------------
    def test_documents_open_in_the_app_with_new_tab_and_download_choices(self):
        self.client.force_login(self.admin)
        self.post_new()
        p = InsurancePolicy.objects.get()
        url = reverse("insurance_doc", args=[p.documents.get().pk])
        page = self.client.get(reverse("insurance_detail", args=[p.pk])).content.decode()
        self.assertIn("data-doc-view", page)
        self.assertIn('id="doc-viewer"', page)
        self.assertIn(f'href="{url}" target="_blank"', page)        # Open in new tab
        self.assertIn(f'href="{url}?download=1"', page)             # Download

    def test_a_pdf_can_be_shown_inside_the_app_but_not_by_other_sites(self):
        self.client.force_login(self.admin)
        self.post_new()
        url = reverse("insurance_doc", args=[InsurancePolicy.objects.get().documents.get().pk])
        r = self.client.get(url)
        self.assertEqual(r["X-Frame-Options"], "SAMEORIGIN")
        self.assertEqual(r["Content-Security-Policy"], "frame-ancestors 'self'")
        self.assertEqual(r["X-Content-Type-Options"], "nosniff")
        self.assertIn("inline", r["Content-Disposition"])
        d = self.client.get(url + "?download=1")
        self.assertIn("attachment", d["Content-Disposition"])
        self.assertIn("default-src 'none'", d["Content-Security-Policy"])  # a download keeps the strict rule

    # --- who has access -------------------------------------------------
    def test_no_access_means_no_page_menu_or_files_even_for_managers_and_management(self):
        p = self.policy([self.kkp])
        for u in (self.cm, self.am, self.director):
            User.objects.filter(pk=u.pk).update(insurance_access="")
        for u in (self.cm, self.am, self.director):
            self.client.force_login(u)
            self.assertEqual(self.client.get(reverse("insurance_list")).status_code, 403)
            self.assertEqual(self.client.get(reverse("insurance_detail", args=[p.pk])).status_code, 403)
            self.assertEqual(self.client.get(reverse("insurance_export")).status_code, 403)
            self.assertNotContains(self.client.get(reverse("home")), reverse("insurance_list"))

    def test_an_ordinary_user_can_be_given_access(self):
        p = self.policy([self.kkp])
        User.objects.filter(pk=self.ravi.pk).update(insurance_access="own")  # an agent
        self.client.force_login(self.ravi)
        self.assertEqual(self.client.get(reverse("insurance_list")).status_code, 200)
        self.assertContains(self.client.get(reverse("home")), reverse("insurance_list"))
        self.assertEqual(self.client.get(reverse("insurance_detail", args=[p.pk])).status_code, 404)  # not his centre

    def test_view_own_also_sees_policies_that_cover_every_centre(self):
        everywhere = self.policy([], number="ALL")
        other = self.policy([self.sec], number="SEC")
        mine = self.policy([self.kkp], number="KKP")
        self.client.force_login(self.cm)  # view own: Kukatpally
        page = self.client.get(reverse("insurance_list")).content.decode()
        self.assertIn("ALL", page)
        self.assertIn("KKP", page)
        self.assertNotIn("SEC", page.replace("SECUNDERABAD", ""))
        self.assertEqual(self.client.get(reverse("insurance_detail", args=[everywhere.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse("insurance_detail", args=[other.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("insurance_list"), {"centre": "0"}).content.decode().count("ALL") > 0, True)

    # --- change history ---------------------------------------------------
    def history(self, p):
        return [e.text for e in p.log.all()]

    def test_adding_a_policy_is_logged_with_who_did_it(self):
        self.client.force_login(self.admin)
        self.post_new()
        p = InsurancePolicy.objects.get()
        e = p.log.get()
        self.assertEqual(e.actor, self.admin)
        self.assertIn("Policy added, with 1 document", e.text)
        page = self.client.get(reverse("insurance_detail", args=[p.pk]))
        self.assertContains(page, "Change history")
        self.assertContains(page, "Policy added, with 1 document")

    def test_edits_are_logged_field_by_field(self):
        self.client.force_login(self.admin)
        self.post_new()
        p = InsurancePolicy.objects.get()
        self.client.post(reverse("insurance_edit", args=[p.pk]), {
            "cover_type": self.fire.pk, "insurer": "New India", "policy_number": "FIRE-9", "start_date": "2026-04-01",
            "expiry_date": "2028-03-31", "centres": [self.sec.pk, self.kkp.pk], "sum_insured": "2000000", "premium": "9000",
            "responsible": [self.cm.pk], "notes": "changed"})
        text = " | ".join(self.history(p))
        self.assertIn("Expiry date: 31 Mar 2027 → 31 Mar 2028", text)
        self.assertIn("Centres: added Secunderabad", text)
        self.assertIn("Responsible: added", text)
        self.assertIn("Sum insured changed", text)   # recorded as changed, the amounts are never written
        self.assertIn("Notes changed", text)
        self.assertNotIn("2000000", text)
        self.assertNotIn("1000000", text)
        self.assertNotIn("Premium changed", text)    # the premium did not change

    def test_saving_without_changes_logs_nothing_new(self):
        self.client.force_login(self.admin)
        self.post_new()
        p = InsurancePolicy.objects.get()
        before = p.log.count()
        self.client.post(reverse("insurance_edit", args=[p.pk]), {
            "cover_type": self.fire.pk, "insurer": "New India", "policy_number": "FIRE-9", "start_date": "2026-04-01",
            "expiry_date": "2027-03-31", "centres": [self.kkp.pk], "sum_insured": "1000000", "premium": "9000"})
        self.assertEqual(p.log.count(), before)

    def test_documents_renewal_and_cancelling_are_logged(self):
        self.client.force_login(self.admin)
        self.post_new()
        p = InsurancePolicy.objects.get()
        self.client.post(reverse("insurance_doc_add", args=[p.pk]), {"files": _pdf("endorsement.pdf")})
        first = p.documents.order_by("pk").first()
        self.client.post(reverse("insurance_doc_delete", args=[first.pk]))
        text = " | ".join(self.history(p))
        self.assertIn("Added 1 document: endorsement.pdf", text)
        self.assertIn("Removed document policy.pdf", text)
        self.client.post(reverse("insurance_new"), {
            "renew": p.pk, "cover_type": self.fire.pk, "centres": [self.kkp.pk], "insurer": "New India",
            "policy_number": "FIRE-9", "start_date": "2027-04-01", "expiry_date": "2028-03-31", "files": _pdf("new.pdf")})
        new = InsurancePolicy.objects.get(renewed_from=p)
        self.assertIn("Renewed by policy FIRE-9", " | ".join(self.history(p)))
        self.assertIn("Added as the renewal of policy FIRE-9", " | ".join(self.history(new)))
        self.client.post(reverse("insurance_edit", args=[new.pk]), {
            "cover_type": self.fire.pk, "insurer": "New India", "policy_number": "FIRE-9", "start_date": "2027-04-01",
            "expiry_date": "2028-03-31", "centres": [self.kkp.pk], "cancelled": "on"})
        self.assertIn("Cancelled: No → Yes", " | ".join(self.history(new)))

    def test_everyone_who_may_open_the_policy_sees_its_history(self):
        p = self.policy([self.kkp])
        from . import insurance_log
        insurance_log.record(p, self.admin, "Expiry date: 01 Jan 2027 → 01 Jan 2028")
        self.client.force_login(self.cm)
        self.assertContains(self.client.get(reverse("insurance_detail", args=[p.pk])), "01 Jan 2028")

    # --- home card ----------------------------------------------------------
    def test_home_shows_what_needs_attention_to_people_with_access(self):
        today = timezone.localdate()
        self.policy([self.kkp], number="GONE", days=-5)
        self.policy([self.kkp], number="SOON", days=12)
        late = self.policy([self.kkp], number="PREM", days=200)
        late.premium_due = today - timedelta(days=2)
        late.save()
        self.policy([self.sec], number="OTHER", days=-9)  # not Imran's centre
        self.client.force_login(self.cm)  # view own: Kukatpally
        card = self.client.get(reverse("home")).context["insurance"]
        self.assertEqual((card["expired"], card["expiring"], card["premiums"]), (1, 1, 1))
        self.assertEqual([i["kind"] for i in card["items"]], ["premium", "expired", "expiring"])
        page = self.client.get(reverse("home")).content.decode()
        self.assertIn("Insurance", page)
        self.assertIn("overdue by 2 days", page)
        self.assertIn("Expired 5 days ago", page)
        self.assertIn("Ends in 12 days", page)
        self.assertNotIn("50,00,000", page)

    def test_home_card_is_absent_without_access_and_calm_when_all_is_well(self):
        self.client.force_login(self.ravi)  # an agent with no access
        self.assertIsNone(self.client.get(reverse("home")).context["insurance"])
        self.assertNotContains(self.client.get(reverse("home")), "Open register")
        self.client.force_login(self.admin)
        # no policies yet, so every centre is missing the expected covers: that is not "nothing"
        page = self.client.get(reverse("home"))
        self.assertGreater(page.context["insurance"]["gaps"], 0)
        self.assertNotContains(page, "Nothing needs attention.")
        InsuranceCoverType.objects.update(core=False)  # nothing is expected, so nothing is missing
        self.assertContains(self.client.get(reverse("home")), "Nothing needs attention.")

    def test_a_requester_with_access_sees_the_home_card(self):
        User.objects.filter(pk=self.req.pk).update(insurance_access="all")
        self.client.force_login(self.req)
        self.assertContains(self.client.get(reverse("home")), "Open register")

    # --- claims -------------------------------------------------------------
    def claim_data(self, **over):
        d = {"incident_date": str(self.today - timedelta(days=10)), "description": "Compressor failure in the MRI",
             "equipment": self.mri.pk, "claim_number": "CL-77", "claimed_on": str(self.today - timedelta(days=8)),
             "status": "filed", "amount_claimed": "250000", "notes": "Surveyor visit booked"}
        d.update(over)
        return d

    def test_a_claim_is_added_listed_and_logged(self):
        p = self.policy([self.kkp])
        self.client.force_login(self.admin)
        r = self.client.post(reverse("claim_new", args=[p.pk]), self.claim_data())
        self.assertEqual(r.status_code, 302)
        c = p.claims.get()
        self.assertEqual((c.status, c.claim_number, c.equipment, c.created_by), ("filed", "CL-77", self.mri, self.admin))
        detail = self.client.get(reverse("insurance_detail", args=[p.pk]))
        self.assertContains(detail, "Compressor failure in the MRI")
        self.assertContains(detail, "claimed ₹2,50,000")
        self.assertTrue(any("Claim added: Compressor failure" in t for t in [e.text for e in p.log.all()]))
        tab = self.client.get(reverse("insurance_list"), {"tab": "claims"})
        self.assertContains(tab, "Compressor failure in the MRI")
        self.assertEqual(tab.context["open_claims"], 1)

    def test_claim_documents_can_be_added_viewed_and_removed(self):
        p = self.policy([self.kkp])
        self.client.force_login(self.admin)
        r = self.client.post(reverse("claim_new", args=[p.pk]), {**self.claim_data(), "files": [_pdf("form.pdf"), _pdf("photo.pdf")]})
        self.assertEqual(r.status_code, 302)
        c = p.claims.get()
        self.assertEqual(c.documents.count(), 2)
        d = c.documents.first()
        page = self.client.get(reverse("claim_doc", args=[d.pk]))
        self.assertEqual(page.status_code, 200)
        self.assertContains(self.client.get(reverse("insurance_detail", args=[p.pk])), "form.pdf")
        self.assertTrue(any("Added 2 documents to claim" in e.text for e in p.log.all()))
        # a bad file is refused and nothing is saved
        bad = _InsFile("x.pdf", b"not a pdf", content_type="application/pdf")
        r = self.client.post(reverse("claim_edit", args=[c.pk]), {**self.claim_data(), "files": [bad]})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(c.documents.count(), 2)
        r = self.client.post(reverse("claim_doc_delete", args=[d.pk]))
        self.assertRedirects(r, reverse("claim_edit", args=[c.pk]))
        self.assertEqual(c.documents.count(), 1)

    def test_claim_documents_follow_the_policy_scope(self):
        from .models import ClaimDocument
        p = self.policy([self.sec])
        c = InsuranceClaim.objects.create(policy=p, incident_date=self.today, description="x")
        d = ClaimDocument.objects.create(claim=c, file=_pdf("a.pdf"), name="a.pdf", size=5)
        User.objects.filter(pk=self.cm.pk).update(insurance_access="own")
        self.cm.centres.set([self.kkp])
        self.client.force_login(self.cm)
        self.assertEqual(self.client.get(reverse("claim_doc", args=[d.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("claim_doc_delete", args=[d.pk])).status_code, 403)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse("claim_doc", args=[d.pk])).status_code, 200)

    def test_updating_a_claim_logs_the_status_and_filters_work(self):
        p = self.policy([self.kkp])
        self.client.force_login(self.admin)
        self.client.post(reverse("claim_new", args=[p.pk]), self.claim_data())
        c = p.claims.get()
        self.client.post(reverse("claim_edit", args=[c.pk]), self.claim_data(status="settled", amount_settled="180000"))
        c.refresh_from_db()
        self.assertEqual((c.status, str(c.amount_settled)), ("settled", "180000.00"))
        text = " | ".join(e.text for e in p.log.all())
        self.assertIn("status Filed → Settled", text)
        self.assertIn("amounts changed", text)
        self.assertNotIn("180000", text)
        self.assertEqual(self.client.get(reverse("insurance_list"), {"tab": "claims"}).context["claims"], [])  # not open any more
        self.assertEqual(len(self.client.get(reverse("insurance_list"), {"tab": "claims", "cstatus": "settled"}).context["claims"]), 1)
        self.assertEqual(len(self.client.get(reverse("insurance_list"), {"tab": "claims", "cstatus": "all", "q": "MRI"}).context["claims"]), 1)
        self.assertEqual(len(self.client.get(reverse("insurance_list"), {"tab": "claims", "cstatus": "all", "q": "nothing like this"}).context["claims"]), 0)

    def test_claim_rules(self):
        p = self.policy([self.kkp])
        self.client.force_login(self.admin)
        future = self.client.post(reverse("claim_new", args=[p.pk]), self.claim_data(incident_date=str(self.today + timedelta(days=3))))
        self.assertEqual(future.status_code, 200)
        self.assertContains(future, "cannot be in the future")
        early = self.client.post(reverse("claim_new", args=[p.pk]), self.claim_data(claimed_on=str(self.today - timedelta(days=30))))
        self.assertContains(early, "before the incident")
        self.assertEqual(p.claims.count(), 0)
        # an incident outside the policy dates is saved, with a warning
        old = str(self.today - timedelta(days=500))
        r = self.client.post(reverse("claim_new", args=[p.pk]), self.claim_data(incident_date=old, claimed_on=""))
        self.assertEqual(r.status_code, 302)
        self.assertContains(self.client.get(reverse("insurance_detail", args=[p.pk])), "outside this policy")

    def test_claim_machines_come_from_the_policy(self):
        p = self.policy([self.kkp])
        p.equipment.set([self.mri])
        self.client.force_login(self.admin)
        form = self.client.get(reverse("claim_new", args=[p.pk])).context["form"]
        self.assertEqual(list(form.fields["equipment"].queryset), [self.mri])

    def test_who_may_add_see_and_remove_claims(self):
        p = self.policy([self.kkp])
        other = self.policy([self.sec], number="SEC")
        self.client.force_login(self.admin)
        self.client.post(reverse("claim_new", args=[p.pk]), self.claim_data())
        self.client.post(reverse("claim_new", args=[other.pk]), self.claim_data(description="Secunderabad flood", equipment=""))
        c = p.claims.get()
        # view own: sees only Kukatpally's claim, cannot add, edit or remove, and never the amounts
        self.client.force_login(self.cm)
        tab = self.client.get(reverse("insurance_list"), {"tab": "claims"})
        self.assertContains(tab, "Compressor failure")
        self.assertNotContains(tab, "Secunderabad flood")
        self.assertNotContains(tab, "2,50,000")
        self.assertEqual(self.client.get(reverse("claim_new", args=[p.pk])).status_code, 403)
        self.assertEqual(self.client.get(reverse("claim_edit", args=[c.pk])).status_code, 403)
        self.assertEqual(self.client.post(reverse("claim_delete", args=[c.pk])).status_code, 403)
        self.assertNotContains(self.client.get(reverse("insurance_detail", args=[p.pk])), "Add a claim")
        self.assertNotContains(self.client.get(reverse("insurance_detail", args=[p.pk])), "2,50,000")
        # manage: may add and edit anywhere but not remove
        User.objects.filter(pk=self.cm.pk).update(insurance_access="manage")
        self.assertEqual(self.client.get(reverse("claim_edit", args=[c.pk])).status_code, 200)
        self.assertEqual(self.client.post(reverse("claim_delete", args=[c.pk])).status_code, 403)
        # a view-own person cannot reach a claim of another centre by address
        User.objects.filter(pk=self.cm.pk).update(insurance_access="own")
        self.client.force_login(self.admin)
        sec_claim = other.claims.get()
        self.client.force_login(self.cm)
        self.assertEqual(self.client.get(reverse("claim_edit", args=[sec_claim.pk])).status_code, 403)

    def test_an_administrator_can_remove_a_claim_and_it_is_logged(self):
        p = self.policy([self.kkp])
        self.client.force_login(self.admin)
        self.client.post(reverse("claim_new", args=[p.pk]), self.claim_data())
        c = p.claims.get()
        self.assertEqual(self.client.post(reverse("claim_delete", args=[c.pk])).status_code, 302)
        self.assertEqual(p.claims.count(), 0)
        self.assertTrue(any("Claim removed" in e.text for e in p.log.all()))

    def test_claims_export_follows_the_money_rule(self):
        import io
        from openpyxl import load_workbook
        p = self.policy([self.kkp])
        self.client.force_login(self.admin)
        self.client.post(reverse("claim_new", args=[p.pk]), self.claim_data())
        ws = load_workbook(io.BytesIO(self.client.get(reverse("claims_export"), {"cstatus": "all"}).content)).active
        heads = [c.value for c in ws[1]]
        self.assertIn("Amount claimed", heads)
        self.assertEqual(ws.cell(2, heads.index("What happened") + 1).value, "Compressor failure in the MRI")
        s = SiteSettings.load()
        s.insurance_show_money = False
        s.save()
        ws = load_workbook(io.BytesIO(self.client.get(reverse("claims_export"), {"cstatus": "all"}).content)).active
        self.assertNotIn("Amount claimed", [c.value for c in ws[1]])

    def test_a_requester_given_access_sees_the_menu_item_and_the_page(self):
        p = self.policy([self.kkp])
        self.req.centres.add(self.kkp)
        User.objects.filter(pk=self.req.pk).update(insurance_access="manage")
        self.client.force_login(self.req)
        self.assertContains(self.client.get(reverse("home")), 'data-tooltip="Insurance"')
        self.assertEqual(self.client.get(reverse("insurance_list")).status_code, 200)
        self.assertEqual(self.client.get(reverse("insurance_detail", args=[p.pk])).status_code, 200)
        User.objects.filter(pk=self.req.pk).update(insurance_access="")
        self.assertNotContains(self.client.get(reverse("home")), 'data-tooltip="Insurance"')

    def test_view_all_sees_every_policy_but_cannot_change(self):
        p = self.policy([self.sec], number="SEC")
        self.client.force_login(self.director)  # view all
        self.assertEqual(self.client.get(reverse("insurance_detail", args=[p.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse("insurance_edit", args=[p.pk])).status_code, 403)
        self.assertNotContains(self.client.get(reverse("insurance_detail", args=[p.pk])), "?renew=")

    def test_manage_can_add_edit_renew_and_add_documents_but_not_delete_or_change_types(self):
        User.objects.filter(pk=self.cm.pk).update(insurance_access="manage")
        self.client.force_login(self.cm)
        self.assertEqual(self.post_new(centres=[self.sec.pk]).status_code, 302)  # sees and adds beyond own centre
        p = InsurancePolicy.objects.get()
        self.assertEqual(self.client.get(reverse("insurance_edit", args=[p.pk])).status_code, 200)
        self.assertEqual(self.client.post(reverse("insurance_doc_add", args=[p.pk]), {"files": _pdf("x.pdf")}).status_code, 302)
        self.assertEqual(p.documents.count(), 2)
        self.assertEqual(self.client.post(reverse("insurance_delete", args=[p.pk])).status_code, 403)
        self.assertEqual(self.client.post(reverse("insurance_types_action"), {"action": "add", "name": "X"}).status_code, 403)
        self.assertNotContains(self.client.get(reverse("insurance_detail", args=[p.pk])), "Delete this policy")

    def test_the_money_follows_the_level(self):
        p = self.policy([self.kkp])
        for level, who, shown in (("own", self.cm, False), ("all", self.director, True),
                                  ("manage", self.cm, True), ("own", self.am, False)):
            User.objects.filter(pk=who.pk).update(insurance_access=level)
            self.client.force_login(who)
            page = self.client.get(reverse("insurance_detail", args=[p.pk]))
            self.assertEqual("₹42,000" in page.content.decode(), shown, (level, who.username))

    def test_administrators_set_access_in_masters(self):
        self.client.force_login(self.admin)
        r = self.client.post(reverse("masters_action", kwargs={"section": "users"}), {"do": "edit", "id": self.ravi.pk,
                                                       "first_name": "Ravi", "role": User.AGENT,
                                                       "insurance_access": "manage"})
        self.ravi.refresh_from_db()
        self.assertEqual(self.ravi.insurance_access, "manage")
        self.client.post(reverse("masters_action", kwargs={"section": "users"}), {"do": "edit", "id": self.ravi.pk,
                                                   "first_name": "Ravi", "role": User.AGENT, "insurance_access": "bogus"})
        self.ravi.refresh_from_db()
        self.assertEqual(self.ravi.insurance_access, "manage")  # an unknown value changes nothing

    # --- adding ---------------------------------------------------------
    def test_a_policy_needs_a_document_and_dates(self):
        self.client.force_login(self.admin)
        r = self.post_new(files="")
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "required")
        self.assertFalse(InsurancePolicy.objects.exists())
        r = self.post_new(expiry_date="2026-03-01")  # before the start
        self.assertEqual(r.status_code, 200)
        self.assertFalse(InsurancePolicy.objects.exists())
        r = self.post_new(start_date="")
        self.assertFalse(InsurancePolicy.objects.exists())

    def test_saves_a_policy_for_several_centres(self):
        self.client.force_login(self.admin)
        r = self.post_new(centres=[self.kkp.pk, self.sec.pk])
        p = InsurancePolicy.objects.get()
        self.assertRedirects(r, reverse("insurance_detail", args=[p.pk]))
        self.assertEqual(set(p.centres.all()), {self.kkp, self.sec})
        self.assertEqual(p.documents.count(), 1)
        self.assertEqual(p.created_by, self.admin)

    def test_no_centres_means_all_centres(self):
        self.client.force_login(self.admin)
        self.post_new(centres=[])
        p = InsurancePolicy.objects.get()
        self.assertEqual(p.location, "All centres")

    def test_only_pdf_and_images_up_to_20_mb(self):
        self.client.force_login(self.admin)
        r = self.post_new(files=_InsFile("macro.docx", b"PK\x03\x04", content_type="application/zip"))
        self.assertContains(r, "only PDF, JPG, PNG or WebP")
        r = self.post_new(files=_InsFile("fake.pdf", b"<script>alert(1)</script>", content_type="application/pdf"))
        self.assertContains(r, "does not look like a real PDF")
        big = _InsFile("big.pdf", b"%PDF" + b"0" * (20 * 1024 * 1024 + 1), content_type="application/pdf")
        self.assertContains(self.post_new(files=big), "larger than 20 MB")
        png = _InsFile("scan.png", b"\x89PNG\r\n\x1a\n" + b"0" * 50, content_type="image/png")
        self.post_new(files=png)
        self.assertEqual(InsurancePolicy.objects.count(), 1)

    def test_money_fields_are_ignored_when_switched_off(self):
        s = SiteSettings.load()
        s.insurance_show_money = False
        s.save()
        self.client.force_login(self.admin)
        page = self.client.get(reverse("insurance_new"))
        self.assertNotContains(page, 'name="sum_insured"')
        self.post_new(sum_insured="999")
        self.assertIsNone(InsurancePolicy.objects.get().sum_insured)

    # --- documents ------------------------------------------------------
    def test_documents_are_served_only_to_people_who_may_see_the_policy(self):
        self.client.force_login(self.admin)
        self.post_new(centres=[self.sec.pk])
        doc = InsurancePolicy.objects.get().documents.get()
        url = reverse("insurance_doc", args=[doc.pk])
        self.assertEqual(self.client.get(url).status_code, 200)
        self.client.force_login(self.cm)  # Kukatpally manager, policy is Secunderabad
        self.assertEqual(self.client.get(url).status_code, 404)
        self.client.force_login(self.am)  # area manager covers both
        self.assertEqual(self.client.get(url).status_code, 200)
        self.client.force_login(self.req)
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_the_last_document_cannot_be_removed(self):
        self.client.force_login(self.admin)
        self.post_new()
        p = InsurancePolicy.objects.get()
        d1 = p.documents.get()
        self.client.post(reverse("insurance_doc_delete", args=[d1.pk]))
        self.assertEqual(p.documents.count(), 1)
        self.client.post(reverse("insurance_doc_add", args=[p.pk]), {"files": _pdf("receipt.pdf")})
        self.assertEqual(p.documents.count(), 2)
        self.client.post(reverse("insurance_doc_delete", args=[d1.pk]))
        self.assertEqual(p.documents.count(), 1)

    # --- renew ----------------------------------------------------------
    def test_renew_keeps_the_old_policy_and_moves_the_dates_on(self):
        old = self.policy([self.kkp, self.sec], days=10, remind_days=45)
        self.client.force_login(self.admin)
        page = self.client.get(reverse("insurance_new"), {"renew": old.pk})
        self.assertEqual(page.context["form"].initial["start_date"], old.expiry_date + timedelta(days=1))
        r = self.client.post(reverse("insurance_new"), {
            "renew": old.pk, "cover_type": self.fire.pk, "centres": [self.kkp.pk, self.sec.pk], "insurer": "New India",
            "policy_number": "P-2", "start_date": str(old.expiry_date + timedelta(days=1)),
            "expiry_date": str(old.expiry_date + timedelta(days=365)), "files": _pdf()})
        new = InsurancePolicy.objects.get(policy_number="P-2")
        self.assertRedirects(r, reverse("insurance_detail", args=[new.pk]))
        old.refresh_from_db()
        self.assertTrue(old.renewed)
        self.assertEqual(new.renewed_from, old)
        self.assertEqual(old.status_on(self.today, 60), "renewed")
        self.assertFalse(old.current)

    def test_renewal_form_carries_more_over_and_warns_about_the_same_number(self):
        old = self.policy([self.kkp], days=10, covers="MRI room", premium_due=self.today + timedelta(days=30),
                          contact="Ravi 98765")
        self.client.force_login(self.admin)
        page = self.client.get(reverse("insurance_new"), {"renew": old.pk})
        ini = page.context["form"].initial
        self.assertEqual(ini["covers"], "MRI room")
        self.assertEqual(ini["premium_due"].year, old.premium_due.year + 1)
        self.assertContains(page, "The policy being renewed")
        self.assertContains(page, "premium ₹42,000")
        r = self.client.post(reverse("insurance_new"), {
            "renew": old.pk, "cover_type": self.fire.pk, "centres": [self.kkp.pk], "insurer": "New India",
            "policy_number": old.policy_number, "start_date": str(old.expiry_date + timedelta(days=1)),
            "expiry_date": str(old.expiry_date + timedelta(days=365)), "premium": "46200", "files": _pdf()}, follow=True)
        text = " ".join(str(m) for m in r.context["messages"])
        self.assertIn("same as the old policy's", text)
        self.assertIn("10% higher", text)

    def test_a_policy_already_renewed_cannot_be_renewed_again(self):
        old = self.policy([self.kkp], days=10)
        InsurancePolicy.objects.filter(pk=old.pk).update(renewed=True)
        self.client.force_login(self.admin)
        r = self.client.get(reverse("insurance_new"), {"renew": old.pk})
        self.assertRedirects(r, reverse("insurance_detail", args=[old.pk]))

    def test_renewing_does_not_mark_the_old_one_when_the_new_one_is_invalid(self):
        old = self.policy([self.kkp])
        self.client.force_login(self.admin)
        self.client.post(reverse("insurance_new"), {"renew": old.pk, "cover_type": self.fire.pk, "insurer": "x",
                                                    "policy_number": "P-3", "start_date": "2027-01-01",
                                                    "expiry_date": "2027-12-31"})  # no document
        old.refresh_from_db()
        self.assertFalse(old.renewed)

    # --- list, status, filters ------------------------------------------
    def test_status_markers_and_filters(self):
        self.policy([self.kkp], days=200, number="OK")
        self.policy([self.kkp], days=20, number="SOON")
        self.policy([self.kkp], days=-5, number="LATE")
        done = self.policy([self.kkp], days=-40, number="OLD", renewed=True)
        gone = self.policy([self.kkp], days=100, number="GONE", cancelled=True)
        self.client.force_login(self.admin)
        page = self.client.get(reverse("insurance_list"))
        shown = {p.policy_number: p.status for p in page.context["rows"]}
        self.assertEqual(shown, {"OK": "active", "SOON": "expiring", "LATE": "expired"})
        self.assertEqual(page.context["expiring_count"], 1)
        self.assertEqual(page.context["expired_count"], 1)
        self.assertContains(page, "Expires in 20 days")
        self.assertContains(page, "Expired 5 days ago")
        rows = self.client.get(reverse("insurance_list"), {"status": "all"}).context["rows"]
        self.assertEqual(len(rows), 5)
        rows = self.client.get(reverse("insurance_list"), {"status": "renewed"}).context["rows"]
        self.assertEqual([p.policy_number for p in rows], ["OLD"])

    def test_sorted_by_soonest_expiry_and_centre_filter_includes_all_centre_policies(self):
        self.policy([self.sec], days=30, number="SEC")
        self.policy([self.kkp], days=90, number="KKP")
        self.policy([], days=10, number="ALL")
        self.client.force_login(self.admin)
        rows = self.client.get(reverse("insurance_list")).context["rows"]
        self.assertEqual([p.policy_number for p in rows], ["ALL", "SEC", "KKP"])
        rows = self.client.get(reverse("insurance_list"), {"centre": self.kkp.pk}).context["rows"]
        self.assertEqual({p.policy_number for p in rows}, {"ALL", "KKP"})
        rows = self.client.get(reverse("insurance_list"), {"centre": "0"}).context["rows"]
        self.assertEqual([p.policy_number for p in rows], ["ALL"])

    def test_the_policys_own_reminder_days_decide_expiring_soon(self):
        self.policy([self.kkp], days=40, number="OWN", remind_days=45)
        self.policy([self.kkp], days=40, number="DEFAULT")  # Settings default is 60, so also soon
        s = SiteSettings.load()
        s.insurance_alert_days = 30
        s.save()
        self.client.force_login(self.admin)
        shown = {p.policy_number: p.status for p in self.client.get(reverse("insurance_list")).context["rows"]}
        self.assertEqual(shown, {"OWN": "expiring", "DEFAULT": "active"})

    # --- export, types, delete ------------------------------------------
    def test_excel_export_respects_the_money_rule(self):
        import io
        from openpyxl import load_workbook
        self.policy([self.kkp, self.sec])
        self.client.force_login(self.director)
        ws = load_workbook(io.BytesIO(self.client.get(reverse("insurance_export")).content)).active
        header = [c.value for c in ws[1]]
        self.assertIn("Sum insured", header)
        self.assertEqual(ws.cell(2, 1).value, "Kukatpally, Secunderabad")
        self.client.force_login(self.cm)
        ws = load_workbook(io.BytesIO(self.client.get(reverse("insurance_export")).content)).active
        self.assertNotIn("Sum insured", [c.value for c in ws[1]])
        self.assertEqual(ws.max_row, 2)

    def test_cover_types_can_be_added_renamed_and_switched_off(self):
        self.client.force_login(self.admin)
        url = reverse("insurance_types_action")
        self.client.post(url, {"action": "add", "name": "Marine transit"})
        self.assertTrue(InsuranceCoverType.objects.filter(name="Marine transit").exists())
        self.client.post(url, {"action": "add", "name": "marine TRANSIT"})  # same name, other case
        self.assertEqual(InsuranceCoverType.objects.filter(name__iexact="marine transit").count(), 1)
        t = InsuranceCoverType.objects.get(name="Marine transit")
        self.client.post(url, {"action": "save", "pk": t.pk, "name": "Marine cargo"})  # unticked: off
        t.refresh_from_db()
        self.assertEqual((t.name, t.active), ("Marine cargo", False))
        self.assertNotIn(t, list(self.client.get(reverse("insurance_new")).context["form"].fields["cover_type"].queryset))
        self.client.force_login(self.cm)
        self.assertEqual(self.client.post(url, {"action": "add", "name": "X"}).status_code, 403)
        self.assertEqual(self.client.get(reverse("insurance_list"), {"tab": "types"}).status_code, 302)

    def test_default_cover_types_exist(self):
        names = set(InsuranceCoverType.objects.values_list("name", flat=True))
        self.assertTrue({"Fire", "Building", "Public liability"} <= names)

    def test_deleting_a_renewal_makes_the_earlier_policy_current_again(self):
        old = self.policy([self.kkp], days=-1, number="A")
        self.client.force_login(self.admin)
        self.client.post(reverse("insurance_new"), {
            "renew": old.pk, "cover_type": self.fire.pk, "insurer": "x", "policy_number": "B",
            "start_date": str(self.today), "expiry_date": str(self.today + timedelta(days=364)), "files": _pdf()})
        new = InsurancePolicy.objects.get(policy_number="B")
        self.client.post(reverse("insurance_archive", args=[new.pk]))
        old.refresh_from_db()
        self.assertFalse(old.renewed)
        new.refresh_from_db()
        self.assertIsNotNone(new.archived_at)  # kept, not deleted
        self.client.post(reverse("insurance_restore", args=[new.pk]))
        old.refresh_from_db()
        self.assertTrue(old.renewed)

    def test_archive_hides_restores_and_purge_needs_typed_confirmation(self):
        p = self.policy([self.kkp], days=100, number="ARC1")
        self.client.force_login(self.admin)
        self.assertEqual(self.client.post(reverse("insurance_archive", args=[p.pk])).status_code, 302)
        p.refresh_from_db()
        self.assertFalse(p.current)
        self.assertNotContains(self.client.get(reverse("insurance_list")), "ARC1")
        self.assertContains(self.client.get(reverse("insurance_list") + "?status=archived"), "ARC1")
        self.assertEqual(self.client.get(reverse("insurance_edit", args=[p.pk])).status_code, 404)
        # purge: wrong confirmation does nothing, right one deletes and the history survives with a label
        self.client.post(reverse("insurance_delete", args=[p.pk]), {"confirm": "nope"})
        self.assertTrue(InsurancePolicy.objects.filter(pk=p.pk).exists())
        self.client.post(reverse("insurance_delete", args=[p.pk]), {"confirm": "arc1"})
        self.assertFalse(InsurancePolicy.objects.filter(pk=p.pk).exists())
        line = InsuranceLog.objects.filter(policy__isnull=True, text__startswith="Deleted for good").get()
        self.assertIn("ARC1", line.label)

    def test_a_live_policy_cannot_be_deleted_for_good(self):
        p = self.policy([self.kkp], days=100, number="LIVE1")
        self.client.force_login(self.admin)
        self.assertEqual(self.client.post(reverse("insurance_delete", args=[p.pk]), {"confirm": "LIVE1"}).status_code, 404)
        self.assertTrue(InsurancePolicy.objects.filter(pk=p.pk).exists())

    def test_archived_policy_is_out_of_reminders_and_hidden_from_view_only_people(self):
        p = self.policy([self.kkp], days=5, number="ARC2")
        self.client.force_login(self.admin)
        self.client.post(reverse("insurance_archive", args=[p.pk]))
        self.client.force_login(self.cm)
        self.assertEqual(self.client.get(reverse("insurance_detail", args=[p.pk])).status_code, 404)


class InsuranceReminderTests(Base):
    def setUp(self):
        _grant_insurance(self)
        self.admin = User.objects.create_user("boss", password="Demo@12345", role=User.ADMIN, email="boss@example.com")
        self.sec_cm = User.objects.create_user("sec_cm", password="Demo@12345", role=User.CENTRE_MANAGER,
                                               email="sec@example.com")
        self.sec_cm.centres.set([self.sec])
        self.accounts = User.objects.create_user("accounts", password="Demo@12345", role=User.AGENT,
                                                 email="acc@example.com")
        self.fire = InsuranceCoverType.objects.get(name="Fire")
        self.expiry = _ins_date(2027, 3, 31)
        SiteSettings.objects.update(insurance_quote_days=0)  # the quote reminder has its own tests (RenewalQuoteTests)

    def policy(self, centres=(), **kw):
        who = kw.pop("responsible", None)
        p = InsurancePolicy.objects.create(cover_type=self.fire, insurer="New India", policy_number="F-1",
                                           start_date=_ins_date(2026, 4, 1), expiry_date=kw.pop("expiry", self.expiry),
                                           **kw)
        p.centres.set(centres)
        if who:
            p.responsible.set(who if isinstance(who, (list, tuple)) else [who])
        return p

    def run_on(self, days_left):
        return services.insurance_checks(self.expiry - timedelta(days=days_left))

    def who(self):
        return set(Notification.objects.filter(kind="insurance").values_list("user__username", flat=True))

    def admins(self):
        return set(User.objects.filter(role=User.ADMIN).values_list("username", flat=True))

    def test_each_stage_goes_out_once_then_the_day_after(self):
        self.policy([self.kkp])
        self.assertEqual(self.run_on(90), 0)  # too early
        self.assertEqual(self.run_on(59), 1)  # first reminder, 60 days
        self.assertEqual(self.run_on(59), 0)  # not again
        self.assertEqual(self.run_on(45), 0)
        self.assertEqual(self.run_on(30), 1)
        self.assertEqual(self.run_on(7), 1)
        self.assertEqual(self.run_on(0), 1)
        self.assertEqual(self.run_on(-1), 1)  # the day after: has expired
        self.assertEqual(self.run_on(-2), 0)
        self.assertEqual(Notification.objects.filter(kind="insurance").values("title").distinct().count(), 5)
        self.assertTrue(Notification.objects.filter(kind="insurance", title__contains="has expired").exists())
        self.assertTrue(Notification.objects.filter(kind="insurance", title__contains="ends today").exists())

    def test_a_late_worker_sends_only_the_latest_stage(self):
        self.policy([self.kkp])
        self.assertEqual(self.run_on(5), 1)  # nothing before, so one alert for where it stands now
        self.assertEqual(self.run_on(4), 0)

    def test_goes_to_admins_and_people_with_insurance_access_for_that_centre(self):
        self.policy([self.kkp], responsible=self.accounts)
        self.run_on(20)
        # Imran and Kavitha may view their centres, the director views all. Secunderabad's manager and the
        # responsible agent have no Insurance access, so neither is told.
        self.assertEqual(self.who(), self.admins() | {"imran", "kavitha", "director"})

    def test_the_responsible_person_is_told_when_they_have_access(self):
        User.objects.filter(pk=self.accounts.pk).update(insurance_access="own")
        self.policy([self.kkp], responsible=self.accounts)
        self.run_on(20)
        self.assertIn("accounts", self.who())

    def test_every_responsible_person_with_access_is_told(self):
        other = User.objects.create_user("other", password="Demo@12345", role=User.AGENT)
        User.objects.filter(pk__in=[self.accounts.pk, other.pk]).update(insurance_access="own")
        noaccess = User.objects.create_user("noaccess", password="Demo@12345", role=User.AGENT)
        self.policy([], responsible=[self.accounts, other, noaccess])
        self.run_on(20)
        self.assertEqual(self.who(), self.admins() | {"director", "accounts", "other", "imran", "kavitha"})  # all-centre policy

    def premium_policy(self, due, **kw):
        p = self.policy([self.kkp], **kw)
        p.premium_due = due
        p.save()
        return p

    def premium_notes(self):
        return list(Notification.objects.filter(kind="insurance", title__startswith="Premium"))

    def test_premium_reminders_come_7_days_before_and_on_the_day_once_each(self):
        due = _ins_date(2027, 1, 15)
        p = self.premium_policy(due)
        services.insurance_checks(due - timedelta(days=10))
        self.assertEqual(self.premium_notes(), [])
        services.insurance_checks(due - timedelta(days=7))
        first = len(self.premium_notes())
        self.assertGreater(first, 0)
        self.assertIn("due in 7 days", self.premium_notes()[0].title)
        services.insurance_checks(due - timedelta(days=7))  # same day again: nothing new
        services.insurance_checks(due - timedelta(days=3))
        self.assertEqual(len(self.premium_notes()), first)
        services.insurance_checks(due)
        self.assertEqual(len(self.premium_notes()), first * 2)
        self.assertTrue(any("due today" in n.title for n in self.premium_notes()))
        services.insurance_checks(due + timedelta(days=1))  # the date was not moved: one overdue alert
        self.assertEqual(len(self.premium_notes()), first * 3)
        self.assertTrue(any("overdue" in n.title for n in self.premium_notes()))
        services.insurance_checks(due + timedelta(days=2))  # and then no more
        services.insurance_checks(due + timedelta(days=20))
        self.assertEqual(len(self.premium_notes()), first * 3)

    def test_the_premium_alert_goes_to_the_same_people_and_never_shows_the_amount(self):
        User.objects.filter(pk=self.accounts.pk).update(insurance_access="own")
        due = _ins_date(2027, 1, 15)
        self.premium_policy(due, responsible=self.accounts)
        services.insurance_checks(due)
        self.assertEqual({n.user.username for n in self.premium_notes()}, self.admins() | {"imran", "kavitha", "director", "accounts"})
        for n in self.premium_notes():
            self.assertNotIn("₹", n.title + n.body)

    def test_an_overdue_alert_is_sent_even_if_the_earlier_ones_were_missed_but_not_for_old_dates(self):
        due = _ins_date(2027, 1, 15)
        self.premium_policy(due)
        services.insurance_checks(due + timedelta(days=3))  # first look is 3 days late: tell them
        self.assertTrue(any("overdue" in n.title for n in self.premium_notes()))
        Notification.objects.all().delete()
        InsurancePolicy.objects.update(premium_alert_for=None, premium_alert_stage=0)
        services.insurance_checks(due + timedelta(days=60))  # recorded long after: not announced
        self.assertEqual(self.premium_notes(), [])

    def test_paying_and_moving_the_date_stops_the_overdue_alert(self):
        due = _ins_date(2027, 1, 15)
        p = self.premium_policy(due)
        services.insurance_checks(due)
        p.refresh_from_db()
        p.premium_due = _ins_date(2027, 4, 15)
        p.save()
        services.insurance_checks(due + timedelta(days=1))
        self.assertFalse(any("overdue" in n.title for n in self.premium_notes()))

    def test_changing_the_due_date_after_paying_starts_the_reminders_again(self):
        due = _ins_date(2027, 1, 15)
        p = self.premium_policy(due)
        services.insurance_checks(due)
        count = len(self.premium_notes())
        p.refresh_from_db()
        p.premium_due = _ins_date(2027, 4, 15)  # next instalment
        p.save()
        services.insurance_checks(_ins_date(2027, 4, 8))
        self.assertGreater(len(self.premium_notes()), count)

    def test_no_premium_alert_without_a_due_date_or_for_cancelled_policies(self):
        self.policy([self.kkp])
        services.insurance_checks(_ins_date(2027, 1, 15))
        self.assertEqual(self.premium_notes(), [])
        p = self.premium_policy(_ins_date(2027, 1, 15))
        p.cancelled = True
        p.save()
        services.insurance_checks(_ins_date(2027, 1, 15))
        self.assertEqual(self.premium_notes(), [])

    def test_view_own_only_for_centres_the_policy_covers(self):
        User.objects.filter(pk=self.sec_cm.pk).update(insurance_access="own")
        self.policy([self.kkp, self.sec])
        self.run_on(20)
        self.assertEqual(self.who(), self.admins() | {"imran", "kavitha", "director", "sec_cm"})

    def test_a_policy_for_all_centres_goes_to_everyone_with_access(self):
        User.objects.filter(pk=self.accounts.pk).update(insurance_access="manage")
        self.policy([], responsible=self.accounts)
        self.run_on(20)
        # view-own people (Imran, Kavitha) see policies that cover every centre, so they are told too
        self.assertEqual(self.who(), self.admins() | {"director", "accounts", "imran", "kavitha"})
        self.assertNotIn("sec_cm", self.who())  # no Insurance access

    def test_the_policys_own_first_reminder_replaces_the_settings_number(self):
        self.policy([self.kkp], remind_days=14)
        self.assertEqual(self.run_on(40), 0)  # Settings say 60, but this policy starts at 14
        self.assertEqual(self.run_on(30), 0)
        self.assertEqual(self.run_on(14), 1)
        self.assertEqual(self.run_on(7), 1)
        self.assertEqual(services.insurance_stages(14), [14, 7, 0, -1])
        self.assertEqual(services.insurance_stages(60), [60, 30, 7, 0, -1])

    def test_the_settings_number_is_the_first_reminder(self):
        s = SiteSettings.load()
        s.insurance_alert_days = 90
        s.save()
        self.policy([self.kkp])
        self.assertEqual(self.run_on(89), 1)

    def test_renewed_and_cancelled_policies_stay_quiet(self):
        self.policy([self.kkp], renewed=True)
        self.policy([self.kkp], cancelled=True)
        self.assertEqual(self.run_on(5), 0)

    def test_changing_the_expiry_date_starts_again(self):
        p = self.policy([self.kkp])
        self.assertEqual(self.run_on(5), 1)
        self.assertEqual(self.run_on(4), 0)
        p.expiry_date = self.expiry + timedelta(days=365)
        p.save()
        self.assertEqual(services.insurance_checks(p.expiry_date - timedelta(days=5)), 1)

    def test_a_policy_recorded_long_after_it_ended_is_not_announced(self):
        self.policy([self.kkp])
        self.assertEqual(self.run_on(-100), 0)
        self.assertEqual(self.run_on(-101), 0)
        self.assertFalse(Notification.objects.filter(kind="insurance").exists())

    def test_alert_links_to_the_policy_and_is_urgent_in_the_last_week(self):
        p = self.policy([self.kkp])
        self.run_on(20)
        self.run_on(5)
        early, late = Notification.objects.filter(kind="insurance", user=self.admin).order_by("pk")
        self.assertEqual(early.link, f"/insurance/{p.pk}/")
        self.assertFalse(early.urgent)
        self.assertTrue(late.urgent)
        self.assertIn("F-1", late.body)

    def test_email_goes_out_when_switched_on(self):
        s = SiteSettings.load()
        s.email_enabled = True
        s.save()
        self.policy([self.kkp])
        self.run_on(20)
        self.assertTrue(OutboundMessage.objects.filter(channel="email", to="imran@example.com",
                                                       subject__contains="Fire insurance").exists())

    def test_the_wording_screen_lists_the_new_alert(self):
        self.client.force_login(self.admin)
        page = self.client.get(reverse("message_templates"), {"event": "insurance"})
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Insurance, licence or certificate ending")


class LicenceTests(Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._media = _ins_tempfile.mkdtemp()
        cls._override = override_settings(MEDIA_ROOT=cls._media)
        cls._override.enable()

    @classmethod
    def tearDownClass(cls):
        cls._override.disable()
        _ins_shutil.rmtree(cls._media, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        _grant_insurance(self)
        self.admin = User.objects.create_user("boss", password="Demo@12345", role=User.ADMIN, email="boss@example.com")
        self.today = timezone.localdate()

    def lic(self, centres=(), days=200, **kw):
        who = kw.pop("responsible", None)
        x = Licence.objects.create(name=kw.pop("name", "AERB licence (radiation)"), issuer="AERB",
                                   reference_number=kw.pop("number", "L-1"),
                                   issued_on=self.today - timedelta(days=365 - days),
                                   valid_until=self.today + timedelta(days=days), **kw)
        x.centres.set(centres)
        if who:
            x.responsible.set(who)
        return x

    def data(self, **over):
        d = {"name": "Biomedical waste authorisation", "issuer": "Pollution control board", "reference_number": "BW-12",
             "centres": [self.kkp.pk], "issued_on": "2026-04-01", "valid_until": "2027-03-31", "files": _pdf("bw.pdf")}
        d.update(over)
        return d

    def test_adding_a_licence_needs_a_document_and_sensible_dates(self):
        self.client.force_login(self.admin)
        r = self.client.post(reverse("licence_new"), self.data(files=[]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "It is required")
        r = self.client.post(reverse("licence_new"), self.data(valid_until="2026-01-01"))
        self.assertContains(r, "cannot end before it was issued")
        self.assertEqual(Licence.objects.count(), 0)
        r = self.client.post(reverse("licence_new"), self.data())
        x = Licence.objects.get()
        self.assertRedirects(r, reverse("licence_detail", args=[x.pk]))
        self.assertEqual((x.documents.count(), x.created_by), (1, self.admin))
        dup = self.client.post(reverse("licence_new"), self.data(name="biomedical WASTE authorisation", reference_number="bw-12", files=_pdf("again.pdf")))
        self.assertContains(dup, "already in the register")
        self.assertEqual(Licence.objects.count(), 1)

    def test_home_card_shows_licences_in_scope(self):
        from .views_insurance import home_card
        self.lic([self.kkp], days=-3, number="OLD")
        self.lic([self.kkp], days=20, number="SOON")
        self.lic([self.sec], days=-9, number="ELSEWHERE")
        self.lic([self.kkp], days=400, number="FINE")
        card = home_card(self.admin)
        self.assertEqual((card["lic_expired"], card["lic_expiring"]), (2, 1))
        self.assertEqual([i["l"].reference_number for i in card["lic_items"]], ["OLD", "ELSEWHERE", "SOON"])
        mine = home_card(self.cm)  # View own: own centre plus all-centre licences only
        self.assertEqual((mine["lic_expired"], mine["lic_expiring"]), (1, 1))
        self.client.force_login(self.admin)
        page = self.client.get(reverse("home"))
        self.assertContains(page, "Licences expired or ending")
        self.assertContains(page, "AERB licence (radiation)")

    def test_licence_changes_are_recorded_and_shown(self):
        self.client.force_login(self.admin)
        self.client.post(reverse("licence_new"), self.data())
        x = Licence.objects.get()
        self.assertTrue(x.log.filter(text__startswith="Added, with 1 document").exists())
        self.client.post(reverse("licence_edit", args=[x.pk]), self.data(valid_until="2027-06-30", issuer="AERB", files=[]))
        texts = [e.text for e in x.log.all()]
        self.assertTrue(any("Valid until: 31 Mar 2027 → 30 Jun 2027" in t for t in texts), texts)
        self.assertTrue(any(t.startswith("Issued by:") for t in texts))
        page = self.client.get(reverse("licence_detail", args=[x.pk]))
        self.assertContains(page, "Change history")
        self.assertContains(page, "30 Jun 2027")
        self.assertEqual(x.log.first().actor, self.admin)

    def test_renewal_is_recorded_on_both_licences(self):
        self.client.force_login(self.admin)
        old = self.lic([self.kkp], days=30)
        self.client.post(reverse("licence_new"), self.data(renew=old.pk, name=old.name, reference_number="L-2"))
        new = Licence.objects.get(reference_number="L-2")
        self.assertTrue(new.log.filter(text__startswith="Added as the renewal").exists())
        self.assertTrue(old.log.filter(text__startswith="Renewed by").exists())

    def test_who_can_see_and_change_licences(self):
        mine = self.lic([self.kkp], number="MINE")
        other = self.lic([self.sec], number="OTHER")
        everywhere = self.lic([], number="ALL")
        # no access: nothing, and the page is closed
        User.objects.filter(pk=self.cm.pk).update(insurance_access="")
        self.client.force_login(self.cm)
        self.assertEqual(self.client.get(reverse("licence_list")).status_code, 403)
        self.assertEqual(self.client.get(reverse("licence_detail", args=[mine.pk])).status_code, 403)
        # view own: own centre plus the all-centre ones
        User.objects.filter(pk=self.cm.pk).update(insurance_access="own")
        page = self.client.get(reverse("licence_list"))
        self.assertEqual({x.reference_number for x in page.context["rows"]}, {"MINE", "ALL"})
        self.assertEqual(self.client.get(reverse("licence_detail", args=[other.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("licence_detail", args=[everywhere.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse("licence_new")).status_code, 403)
        self.assertEqual(self.client.get(reverse("licence_edit", args=[mine.pk])).status_code, 403)
        self.assertNotContains(self.client.get(reverse("licence_detail", args=[mine.pk])), "Renew")
        # manage: sees all, may add and edit, cannot delete
        User.objects.filter(pk=self.cm.pk).update(insurance_access="manage")
        self.assertEqual(len(self.client.get(reverse("licence_list")).context["rows"]), 3)
        self.assertEqual(self.client.get(reverse("licence_edit", args=[other.pk])).status_code, 200)
        self.assertEqual(self.client.post(reverse("licence_delete", args=[other.pk])).status_code, 403)
        # a requester or agent with no access stays out
        self.client.force_login(self.ravi)
        self.assertEqual(self.client.get(reverse("licence_list")).status_code, 403)

    def test_renewing_continues_the_dates_and_marks_the_old_one(self):
        self.client.force_login(self.admin)
        old = self.lic([self.kkp], days=30, responsible=[self.admin])
        form = self.client.get(reverse("licence_new"), {"renew": old.pk}).context["form"]
        self.assertEqual(form.initial["issued_on"], old.valid_until + timedelta(days=1))
        self.assertEqual((form.initial["valid_until"] - form.initial["issued_on"]).days, (old.valid_until - old.issued_on).days)
        r = self.client.post(reverse("licence_new"), self.data(renew=old.pk, name=old.name, reference_number="L-2",
                                                              issued_on=str(form.initial["issued_on"]),
                                                              valid_until=str(form.initial["valid_until"])))
        new = Licence.objects.get(reference_number="L-2")
        old.refresh_from_db()
        self.assertEqual((old.renewed, new.renewed_from), (True, old))
        self.assertContains(self.client.get(reverse("licence_detail", args=[old.pk])), "Renewed by")
        current = {x.reference_number for x in self.client.get(reverse("licence_list")).context["rows"]}
        self.assertEqual(current, {"L-2"})  # the renewed one drops out of the current list

    def test_documents_are_viewed_added_and_kept(self):
        self.client.force_login(self.admin)
        self.client.post(reverse("licence_new"), self.data())
        x = Licence.objects.get()
        d = x.documents.get()
        r = self.client.get(reverse("licence_doc", args=[d.pk]))
        self.assertEqual((r["X-Frame-Options"], r["Content-Security-Policy"]), ("SAMEORIGIN", "frame-ancestors 'self'"))
        self.assertIn("attachment", self.client.get(reverse("licence_doc", args=[d.pk]) + "?download=1")["Content-Disposition"])
        page = self.client.get(reverse("licence_detail", args=[x.pk])).content.decode()
        self.assertIn("data-doc-view", page)
        self.assertIn('id="doc-viewer"', page)
        # the last document cannot be removed
        self.client.post(reverse("licence_doc_delete", args=[d.pk]))
        self.assertEqual(x.documents.count(), 1)
        self.client.post(reverse("licence_doc_add", args=[x.pk]), {"files": _pdf("receipt.pdf")})
        self.assertEqual(x.documents.count(), 2)
        self.client.post(reverse("licence_doc_delete", args=[d.pk]))
        self.assertEqual(x.documents.count(), 1)
        bad = self.client.post(reverse("licence_doc_add", args=[x.pk]), {"files": _InsFile("x.exe", b"MZ", content_type="application/octet-stream")})
        self.assertEqual(x.documents.count(), 1)
        # people who may not open the licence cannot open its files
        other = self.lic([self.sec], number="OTHER")
        od = LicenceDocument.objects.create(licence=other, file=_pdf("o.pdf"), name="o.pdf", size=5)
        self.client.force_login(self.cm)
        self.assertEqual(self.client.get(reverse("licence_doc", args=[od.pk])).status_code, 404)

    def test_only_an_administrator_deletes_a_licence(self):
        x = self.lic([self.kkp])
        self.client.force_login(self.admin)
        self.assertEqual(self.client.post(reverse("licence_delete", args=[x.pk]), {"confirm": x.name}).status_code, 404)  # live: archive first
        self.client.post(reverse("licence_archive", args=[x.pk]))
        x.refresh_from_db()
        self.assertFalse(x.current)
        self.assertEqual(self.client.get(reverse("licence_list") + "?status=archived").status_code, 200)
        self.client.post(reverse("licence_delete", args=[x.pk]), {"confirm": "wrong"})
        self.assertEqual(Licence.objects.count(), 1)
        self.client.post(reverse("licence_delete", args=[x.pk]), {"confirm": x.name})
        self.assertEqual(Licence.objects.count(), 0)
        self.assertTrue(LicenceLog.objects.filter(licence__isnull=True, text__startswith="Deleted for good").exists())

    def test_archived_licence_leaves_reminders_and_can_be_restored(self):
        x = self.lic([self.kkp])
        self.client.force_login(self.admin)
        self.client.post(reverse("licence_archive", args=[x.pk]))
        self.assertNotContains(self.client.get(reverse("licence_list")), x.name)
        self.client.post(reverse("licence_restore", args=[x.pk]))
        x.refresh_from_db()
        self.assertIsNone(x.archived_at)

    def test_history_groups_terms_flags_gaps_and_links_manually(self):
        import io
        from openpyxl import load_workbook
        t = self.today
        a = Licence.objects.create(name="Fire NOC", issuer="Fire dept", reference_number="N1", issued_on=t - timedelta(days=700),
                                   valid_until=t - timedelta(days=335))
        b = Licence.objects.create(name="fire noc", issuer="Fire dept", reference_number="N2", issued_on=t - timedelta(days=300),
                                   valid_until=t + timedelta(days=65))  # 34 days after a ended: a gap
        for x in (a, b):
            x.centres.set([self.kkp])
        self.client.force_login(self.admin)
        r = self.client.get(reverse("insurance_history") + "?kind=licences")
        self.assertEqual(len(r.context["series"]), 1)
        self.assertEqual(r.context["warn_total"], 1)
        self.assertContains(r, "No cover or valid licence for 34 days")
        self.assertContains(self.client.get(reverse("licence_detail", args=[b.pk])), "All terms of this licence")
        # link manually: the earlier term is marked Renewed, and undoing it makes it current again
        d = {"name": b.name, "issuer": "Fire dept", "reference_number": "N2", "centres": [self.kkp.pk],
             "issued_on": str(b.issued_on), "valid_until": str(b.valid_until), "earlier": a.pk}
        self.assertEqual(self.client.post(reverse("licence_edit", args=[b.pk]), d).status_code, 302)
        a.refresh_from_db(); b.refresh_from_db()
        self.assertTrue(a.renewed)
        self.assertEqual(b.renewed_from_id, a.pk)
        d["earlier"] = ""
        self.client.post(reverse("licence_edit", args=[b.pk]), d)
        a.refresh_from_db()
        self.assertFalse(a.renewed)
        # the export lists every term, archived ones included
        self.client.post(reverse("licence_archive", args=[a.pk]))
        r = self.client.get(reverse("insurance_history_export") + "?kind=licences")
        ws = load_workbook(io.BytesIO(r.content)).active
        self.assertEqual(ws.max_row, 3)
        # a view-only person does not see archived terms
        self.client.force_login(self.cm)
        r = self.client.get(reverse("insurance_history") + "?kind=licences")
        if r.status_code == 200:
            self.assertEqual(r.context["terms_total"], 1)
        else:
            self.assertEqual(r.status_code, 403)

    def test_list_filters_status_and_export(self):
        import io
        from openpyxl import load_workbook
        self.lic([self.kkp], number="SOON", days=40)       # first reminder is 90 days, so this is expiring
        self.lic([self.kkp], number="FINE", days=400)
        self.lic([self.kkp], number="GONE", days=-3)
        self.lic([self.kkp], number="SHUT", days=100, closed=True)
        self.client.force_login(self.admin)
        rows = lambda **q: {x.reference_number for x in self.client.get(reverse("licence_list"), q).context["rows"]}
        self.assertEqual(rows(), {"SOON", "FINE", "GONE"})
        self.assertEqual(rows(status="expiring"), {"SOON"})
        self.assertEqual(rows(status="expired"), {"GONE"})
        self.assertEqual(rows(status="closed"), {"SHUT"})
        self.assertEqual(rows(q="soon"), {"SOON"})
        ws = load_workbook(io.BytesIO(self.client.get(reverse("licence_export")).content)).active
        self.assertEqual(ws.max_row, 4)
        self.assertEqual([c.value for c in ws[1]][:3], ["Licence or certificate", "Issued by", "Number"])

    def test_the_menu_tab_and_page_link_up(self):
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse("insurance_list")), reverse("licence_list"))
        self.assertContains(self.client.get(reverse("licence_list")), reverse("insurance_list") + "?tab=claims")

    # --- reminders ---------------------------------------------------------
    def notes(self):
        return list(Notification.objects.filter(kind="insurance", link__startswith="/licences/"))

    def test_reminders_90_30_7_0_and_the_day_after_once_each(self):
        x = self.lic([self.kkp], days=200)
        end = x.valid_until
        sent = lambda d: services.licence_checks(end - timedelta(days=d))
        self.assertEqual(sent(120), 0)
        self.assertEqual(sent(90), 1)
        self.assertEqual(sent(90), 0)       # same day again
        self.assertEqual(sent(60), 0)
        self.assertEqual(sent(30), 1)
        self.assertEqual(sent(7), 1)
        self.assertEqual(sent(0), 1)
        self.assertEqual(sent(-1), 1)       # day after, not renewed
        self.assertEqual(sent(-2), 0)

    def test_its_own_first_reminder_and_the_recipients(self):
        x = self.lic([self.kkp], days=200, remind_days=45, responsible=[self.ravi])
        User.objects.filter(pk=self.ravi.pk).update(insurance_access="own")
        self.assertEqual(services.licence_checks(x.valid_until - timedelta(days=60)), 0)
        self.assertEqual(services.licence_checks(x.valid_until - timedelta(days=45)), 1)
        who = {n.user.username for n in self.notes()}
        self.assertEqual(who, set(User.objects.filter(role=User.ADMIN).values_list("username", flat=True))
                         | {"imran", "kavitha", "director", "ravi"})
        self.assertIn("AERB licence", self.notes()[0].title)

    def test_closed_and_renewed_licences_are_quiet_and_a_new_end_date_restarts_it(self):
        x = self.lic([self.kkp], days=10, closed=True)
        y = self.lic([self.kkp], days=10, number="L-2", renewed=True)
        self.assertEqual(services.licence_checks(self.today), 0)
        z = self.lic([self.kkp], days=10, number="L-3")
        self.assertEqual(services.licence_checks(self.today), 1)
        z.refresh_from_db()
        z.valid_until += timedelta(days=365)
        z.save()
        self.assertEqual(services.licence_checks(z.valid_until - timedelta(days=30)), 1)  # a fresh cycle
        old = self.lic([self.kkp], days=-90, number="L-4")  # recorded long after it ended
        before = len(self.notes())
        services.licence_checks(self.today)
        self.assertEqual(len(self.notes()), before)


class InsuranceGridTests(Base):
    def setUp(self):
        _grant_insurance(self)
        self.admin = User.objects.create_user("boss", password="Demo@12345", role=User.ADMIN, email="boss@example.com")
        self.types = {n: InsuranceCoverType.objects.get(name=n) for n in ("Fire", "Building", "Cyber")}
        self.today = timezone.localdate()

    def policy(self, cover, centres, days, **kw):
        p = InsurancePolicy.objects.create(
            cover_type=self.types[cover], insurer="New India", policy_number=kw.pop("number", f"{cover}-{days}"),
            start_date=self.today - timedelta(days=300), expiry_date=self.today + timedelta(days=days), **kw)
        p.centres.set(centres)
        return p

    def test_a_current_item_does_not_hide_a_lapsed_one(self):
        lapsed = self.policy("Fire", [self.kkp], -5, covers="Ultrasound scanner")
        self.policy("Fire", [self.kkp], 300, covers="CT scanner")
        row = next(r for r in self.grid().context["gap_rows"] if r["centre"] == self.kkp)
        cell = next(c for c in row["cells"] if c["type"] == self.types["Fire"])
        self.assertEqual((cell["state"], cell["policy"]), ("expired", lapsed))

    def grid(self, user=None, **params):
        self.client.force_login(user or self.admin)
        page = self.client.get(reverse("insurance_list"), {"tab": "gaps", **params})
        self.assertEqual(page.status_code, 200)
        return page

    def cell(self, page, centre, cover):
        row = next(r for r in page.context["gap_rows"] if r["centre"] == centre)
        return next(c for c in row["cells"] if c["type"].name == cover)

    def test_columns_are_the_types_marked_expected_and_active(self):
        page = self.grid()
        names = {t.name for t in page.context["gap_types"]}
        self.assertEqual(names, {"Fire", "Building", "Equipment / machinery breakdown", "Contents / stock"})
        InsuranceCoverType.objects.filter(name="Contents / stock").update(active=False)
        InsuranceCoverType.objects.filter(name="Cyber").update(core=True)
        names = {t.name for t in self.grid().context["gap_types"]}
        self.assertEqual(names, {"Fire", "Building", "Equipment / machinery breakdown", "Cyber"})

    def test_covered_expiring_expired_and_missing(self):
        self.policy("Fire", [self.kkp], 200)
        self.policy("Building", [self.kkp], 20)
        self.policy("Fire", [self.sec], -10)
        page = self.grid()
        self.assertEqual(self.cell(page, self.kkp, "Fire")["state"], "active")
        self.assertEqual(self.cell(page, self.kkp, "Building")["state"], "expiring")
        self.assertEqual(self.cell(page, self.sec, "Fire")["state"], "expired")
        self.assertEqual(self.cell(page, self.sec, "Building")["state"], "none")
        self.assertContains(page, "Missing")

    def test_a_policy_for_all_centres_covers_every_centre(self):
        self.policy("Building", [], 200)
        page = self.grid()
        for c in (self.kkp, self.sec):
            cell = self.cell(page, c, "Building")
            self.assertEqual(cell["state"], "active")
            self.assertTrue(cell["everywhere"])

    def test_the_longest_running_policy_counts_and_old_ones_do_not(self):
        self.policy("Fire", [self.kkp], 30, number="OLD")
        self.policy("Fire", [self.kkp], 300, number="NEWER")
        self.policy("Fire", [self.kkp], 400, number="RENEWED", renewed=True)
        self.policy("Fire", [self.kkp], 500, number="CANCELLED", cancelled=True)
        self.assertEqual(self.cell(self.grid(), self.kkp, "Fire")["policy"].policy_number, "NEWER")

    def test_gap_count_is_on_the_tab_and_counts_missing_and_expired(self):
        n_centres, n_types = Centre.objects.filter(active=True).count(), 4
        self.client.force_login(self.admin)
        page = self.client.get(reverse("insurance_list"))
        self.assertEqual(page.context["gap_total"], n_centres * n_types)
        self.policy("Fire", [self.kkp], 200)
        self.policy("Fire", [self.sec], -3)
        page = self.client.get(reverse("insurance_list"))
        self.assertEqual(page.context["gap_total"], n_centres * n_types - 1)  # kkp fire covered; sec fire expired still a gap

    def test_managers_see_only_their_centres_and_no_links_to_policies_of_other_centres(self):
        self.policy("Fire", [self.kkp], 200)
        self.policy("Building", [], 200)  # all centres: counts as cover, and a manager may open it
        page = self.grid(self.cm)  # Imran: Kukatpally only
        self.assertEqual([r["centre"] for r in page.context["gap_rows"]], [self.kkp])
        self.assertTrue(self.cell(page, self.kkp, "Fire")["link"])
        building = self.cell(page, self.kkp, "Building")
        self.assertEqual(building["state"], "active")
        self.assertTrue(building["link"])
        self.assertNotContains(page, "Secunderabad")

    def test_requesters_cannot_open_the_grid(self):
        self.client.force_login(self.req)
        self.assertEqual(self.client.get(reverse("insurance_list"), {"tab": "gaps"}).status_code, 403)

    def test_cover_types_can_be_marked_expected(self):
        self.client.force_login(self.admin)
        url = reverse("insurance_types_action")
        self.client.post(url, {"action": "add", "name": "Directors liability", "core": "on"})
        t = InsuranceCoverType.objects.get(name="Directors liability")
        self.assertTrue(t.core)
        self.client.post(url, {"action": "save", "pk": t.pk, "name": t.name, "active": "on"})  # core unticked
        t.refresh_from_db()
        self.assertFalse(t.core)
        self.assertTrue(t.active)


class InsuranceLinkTests(Base):
    """Phase 4: the machine page panel, the unlinked machines column and the 'No document' marker."""

    def setUp(self):
        _grant_insurance(self)
        self.admin = User.objects.create_user("boss", password="Demo@12345", role=User.ADMIN, email="boss@example.com")
        self.eq_cover = InsuranceCoverType.objects.get(name="Equipment / machinery breakdown")
        self.today = timezone.localdate()

    def policy(self, centres, days, machines=(), **kw):
        p = InsurancePolicy.objects.create(cover_type=self.eq_cover, insurer="New India",
                                           policy_number=kw.pop("number", f"EQ-{days}"),
                                           start_date=self.today - timedelta(days=300),
                                           expiry_date=self.today + timedelta(days=days), **kw)
        p.centres.set(centres)
        p.equipment.set(machines)
        return p

    def machine_page(self, user):
        self.client.force_login(user)
        return self.client.get(reverse("equipment_detail", args=[self.mri.pk]))

    def test_the_machine_page_says_until_when_it_is_insured(self):
        p = self.policy([self.kkp], 200, [self.mri], sum_insured=7654321, premium=12345)
        page = self.machine_page(self.admin)
        self.assertContains(page, "Insured until")
        self.assertContains(page, f"{p.expiry_date:%d %b %Y}")
        self.assertContains(page, reverse("insurance_detail", args=[p.pk]))
        self.assertNotContains(page, "7654321")  # no money figures on the machine page
        self.assertNotContains(page, "12345")

    def test_expiring_and_ended_cover_is_flagged_and_old_policies_are_left_out(self):
        self.policy([self.kkp], 20, [self.mri], number="SOON")
        self.policy([self.kkp], -4, [self.mri], number="ENDED")
        self.policy([self.kkp], 300, [self.mri], number="GONE", cancelled=True)
        self.policy([self.kkp], 300, [self.mri], number="DONE", renewed=True)
        page = self.machine_page(self.admin)
        self.assertContains(page, "20 days left")
        self.assertContains(page, "Insurance ended")
        self.assertEqual({p.policy_number for p in page.context["insurance"]}, {"SOON", "ENDED"})

    def test_no_policy_says_so(self):
        self.assertContains(self.machine_page(self.admin), "No insurance policy lists this machine")

    def test_only_people_who_may_see_insurance_get_the_panel(self):
        self.policy([self.kkp], 200, [self.mri])
        self.policy([self.sec], 200, [self.mri], number="OTHER-CENTRE")
        self.assertIsNotNone(self.machine_page(self.cm).context["insurance"])
        self.assertEqual({p.policy_number for p in self.machine_page(self.cm).context["insurance"]}, {"EQ-200"})
        self.assertIsNone(self.machine_page(self.ravi).context["insurance"])  # an agent
        self.assertNotContains(self.machine_page(self.ravi), "Insured until")

    def test_grid_counts_machines_not_linked_to_a_current_policy(self):
        self.client.force_login(self.admin)

        def row():
            page = self.client.get(reverse("insurance_list"), {"tab": "gaps"})
            return next(r for r in page.context["gap_rows"] if r["centre"] == self.kkp)

        total = row()["machines"]
        self.assertGreaterEqual(total, 1)
        self.assertEqual(row()["unlinked"], total)
        p = self.policy([self.kkp], 200, [self.mri])
        self.assertEqual(row()["unlinked"], total - 1)
        p.expiry_date = self.today - timedelta(days=1)
        p.save()
        self.assertEqual(row()["unlinked"], total)  # an ended policy no longer counts

    def test_policies_without_a_document_are_marked(self):
        self.policy([self.kkp], 200, number="BARE")
        with_doc = self.policy([self.kkp], 100, number="HASDOC")
        InsuranceDocument.objects.create(policy=with_doc, file="insurance/x.pdf", name="x.pdf", size=1)
        self.client.force_login(self.admin)
        page = self.client.get(reverse("insurance_list"))
        self.assertEqual({p.policy_number: p.doc_count for p in page.context["rows"]}, {"BARE": 0, "HASDOC": 1})
        self.assertContains(page, "No document", count=1)


class InsuranceImportTests(Base):
    """Phase 4: the Insurance sheet of the Excel import."""

    def setUp(self):
        _grant_insurance(self)
        self.fire = InsuranceCoverType.objects.get(name="Fire")
        self.building = InsuranceCoverType.objects.get(name="Building")

    def book(self):
        from openpyxl import load_workbook
        from . import bulk_import
        return load_workbook(_io.BytesIO(bulk_import.workbook()))

    def save(self, wb):
        out = _io.BytesIO()
        wb.save(out)
        return out.getvalue()

    def add(self, wb, row, sheet="Insurance"):
        ws = wb[sheet]
        heads = [c.value.rstrip(" *") for c in ws[1]]
        ws.append([row.get(h, "") for h in heads])

    def row(self, **over):
        base = {"Cover type": "Fire", "Centres": "KKP", "Insurer": "New India", "Policy number": "F-100",
                "Start date": "01-04-2026", "Expiry date": "31-03-2027"}
        base.update(over)
        return base

    def read(self, wb):
        from . import bulk_import
        return bulk_import.read(self.save(wb))

    def errors(self, plan):
        return [e for r in plan.errors for e in r.errors]

    def test_the_workbook_has_the_sheet_and_reads_back_unchanged(self):
        from . import bulk_import
        boss = User.objects.create_user("accts", password="Demo@12345", role=User.AGENT)
        a = InsurancePolicy.objects.create(cover_type=self.fire, insurer="New India", policy_number="0012/34",
                                           start_date=_ins_date(2026, 4, 1), expiry_date=_ins_date(2027, 3, 31),
                                           sum_insured=5000000, premium=42500.5, remind_days=45,
                                           contact="Ravi 9876543210")
        a.centres.set([self.kkp, self.sec])
        a.responsible.set([boss])
        b = InsurancePolicy.objects.create(cover_type=self.building, insurer="Oriental", policy_number="B-9",
                                           start_date=_ins_date(2026, 1, 1), expiry_date=_ins_date(2026, 12, 31),
                                           renewed=True)
        self.assertIn("Insurance", bulk_import.ORDER)
        wb = self.book()
        self.assertIn("Insurance", wb.sheetnames)
        plan = self.read(wb)
        self.assertEqual(plan.errors, [])
        self.assertTrue(plan.empty)
        self.assertEqual(plan.counts("Insurance")["same"], 2)

    def test_people_sheet_sets_insurance_access_and_exports_it(self):
        from . import bulk_import
        wb = self.book()
        self.add(wb, {"User name": "meera", "Role": "Agent", "Insurance access": "View all centres"}, "People")
        ws = wb["People"]  # the workbook already lists everyone: change Ravi's cell
        heads = [c.value.rstrip(" *") for c in ws[1]]
        for row in ws.iter_rows(min_row=2):
            if row[heads.index("User name")].value == "ravi":
                row[heads.index("Insurance access")].value = "Manage"
        plan = self.read(wb)
        self.assertEqual(self.errors(plan), [])
        bulk_import.apply(plan)
        self.assertEqual(User.objects.get(username="meera").insurance_access, "all")
        self.assertEqual(User.objects.get(username="ravi").insurance_access, "manage")
        rows = {r["username"]: r["insurance_access"] for r in bulk_import._current_rows()["People"]}
        self.assertEqual(rows["ravi"], "Manage")
        self.assertEqual(rows["imran"], "View own centres")
        bad = self.book()
        self.add(bad, {"User name": "zed", "Role": "Agent", "Insurance access": "Everything"}, "People")
        self.assertIn("Insurance access", " ".join(self.errors(self.read(bad))))

    def test_covers_and_next_premium_due_come_in_and_go_out(self):
        from . import bulk_import
        wb = self.book()
        self.add(wb, self.row(**{"Covers": "Building and contents", "Next premium due": "15-01-2027"}))
        plan = self.read(wb)
        self.assertEqual(self.errors(plan), [])
        bulk_import.apply(plan)
        p = InsurancePolicy.objects.get()
        self.assertEqual((p.covers, p.premium_due), ("Building and contents", _ins_date(2027, 1, 15)))
        row = bulk_import._current_rows()["Insurance"][0]
        self.assertEqual((row["covers"], row["premium_due"]), ("Building and contents", _ins_date(2027, 1, 15)))
        self.assertEqual([r.action for r in self.read(self.book()).rows["Insurance"]], ["same"])
        bad = self.book()
        self.add(bad, self.row(**{"Policy number": "Z", "Next premium due": "soon"}))
        self.assertIn("Next premium due", " ".join(self.errors(self.read(bad))))

    def test_the_import_writes_history_too(self):
        from . import bulk_import
        wb = self.book()
        self.add(wb, self.row())
        bulk_import.apply(self.read(wb))
        p = InsurancePolicy.objects.get()
        self.assertEqual([e.text for e in p.log.all()], ["Policy added from the Excel import"])
        wb = self.book()
        ws = wb["Insurance"]
        heads = [c.value.rstrip(" *") for c in ws[1]]
        ws.cell(2, heads.index("Covers") + 1).value = "Building"
        bulk_import.apply(self.read(wb))
        self.assertIn("Excel import. Covers: none → Building", [e.text for e in p.log.all()])

    def test_several_responsible_people_are_read_changed_and_exported(self):
        from . import bulk_import
        for n in ("anil", "bina"):
            User.objects.create_user(n, password="Demo@12345", role=User.AGENT)
        wb = self.book()
        self.add(wb, self.row(**{"Responsible (user names)": "anil, bina"}))
        plan = self.read(wb)
        self.assertEqual(self.errors(plan), [])
        bulk_import.apply(plan)
        p = InsurancePolicy.objects.get()
        self.assertEqual({u.username for u in p.responsible.all()}, {"anil", "bina"})
        rows = bulk_import._current_rows()["Insurance"]
        self.assertEqual(sorted(x.strip() for x in rows[0]["responsible"].split(",")), ["anil", "bina"])
        wb = self.book()  # round trip: nothing to change
        plan = self.read(wb)
        self.assertEqual([r.action for r in plan.rows["Insurance"]], ["same"])
        wb = self.book()
        ws = wb["Insurance"]
        heads = [c.value.rstrip(" *") for c in ws[1]]
        ws.cell(2, heads.index("Responsible (user names)") + 1).value = "anil"
        plan = self.read(wb)
        self.assertIn("responsible", plan.rows["Insurance"][0].changes)
        bulk_import.apply(plan)
        self.assertEqual([u.username for u in p.responsible.all()], ["anil"])
        bad = self.book()
        self.add(bad, self.row(**{"Policy number": "X", "Responsible (user names)": "anil, ghost"}))
        self.assertIn("ghost", " ".join(self.errors(self.read(bad))))

    def test_new_policies_are_added_with_their_centres_and_responsible_person(self):
        from . import bulk_import
        User.objects.create_user("accts", password="Demo@12345", role=User.AGENT)
        wb = self.book()
        self.add(wb, self.row(**{"Centres": "KKP, SEC", "Sum insured": "₹50,00,000", "Premium": 42000.0,
                                 "Responsible (user names)": "accts", "First reminder (days)": 45.0,
                                 "Broker or agent": "Ravi 9876543210"}))
        self.add(wb, self.row(**{"Cover type": "building", "Centres": "All", "Policy number": "B-1"}))
        self.add(wb, self.row(**{"Cover type": "Building", "Centres": "", "Policy number": "B-2"}))
        plan = self.read(wb)
        self.assertEqual(self.errors(plan), [])
        counts, _ = bulk_import.apply(plan)
        self.assertEqual(counts["Insurance"]["new"], 3)
        f = InsurancePolicy.objects.get(policy_number="F-100")
        self.assertEqual({c.code for c in f.centres.all()}, {"KKP", "SEC"})
        self.assertEqual((f.cover_type, f.insurer, f.start_date, f.expiry_date), (self.fire, "New India",
                                                                                    _ins_date(2026, 4, 1), _ins_date(2027, 3, 31)))
        self.assertEqual((int(f.sum_insured), int(f.premium), f.remind_days, ", ".join(u.username for u in f.responsible.all()), f.contact),
                         (5000000, 42000, 45, "accts", "Ravi 9876543210"))
        self.assertEqual(f.documents.count(), 0)  # documents are added on the policy's page
        for n in ("B-1", "B-2"):
            p = InsurancePolicy.objects.get(policy_number=n)
            self.assertEqual(p.centres.count(), 0)
            self.assertEqual(p.location, "All centres")

    def test_an_existing_policy_is_found_by_insurer_number_and_start_date_and_changed(self):
        from . import bulk_import
        p = InsurancePolicy.objects.create(cover_type=self.fire, insurer="New India", policy_number="F-100",
                                           start_date=_ins_date(2026, 4, 1), expiry_date=_ins_date(2027, 3, 31),
                                           premium=1000)
        p.centres.set([self.kkp])
        wb = self.book()
        ws = wb["Insurance"]
        heads = [c.value.rstrip(" *") for c in ws[1]]
        ws.cell(2, heads.index("Expiry date") + 1, "30-06-2027")
        ws.cell(2, heads.index("Centres") + 1, "KKP, SEC")
        ws.cell(2, heads.index("Cancelled") + 1, "Yes")
        plan = self.read(wb)
        self.assertEqual(self.errors(plan), [])
        r = plan.rows["Insurance"][0]
        self.assertEqual(r.action, "change")
        self.assertTrue({"expiry date", "centres", "cancelled"} <= set(r.changes))
        bulk_import.apply(plan)
        p.refresh_from_db()
        self.assertEqual(p.expiry_date, _ins_date(2027, 6, 30))
        self.assertTrue(p.cancelled)
        self.assertEqual({c.code for c in p.centres.all()}, {"KKP", "SEC"})
        self.assertEqual(InsurancePolicy.objects.count(), 1)

    def test_the_same_number_with_another_start_date_is_a_new_policy(self):
        from . import bulk_import
        InsurancePolicy.objects.create(cover_type=self.fire, insurer="New India", policy_number="F-100",
                                       start_date=_ins_date(2025, 4, 1), expiry_date=_ins_date(2026, 3, 31))
        wb = self.book()
        self.add(wb, self.row())
        plan = self.read(wb)
        self.assertEqual(plan.counts("Insurance")["new"], 1)
        bulk_import.apply(plan)
        self.assertEqual(InsurancePolicy.objects.filter(policy_number="F-100").count(), 2)

    def test_renewed_flag_stops_a_policy_counting(self):
        from . import bulk_import
        wb = self.book()
        self.add(wb, self.row(**{"Renewed": "Yes"}))
        bulk_import.apply(self.read(wb))
        self.assertTrue(InsurancePolicy.objects.get().renewed)

    def test_rows_may_refer_to_a_centre_and_person_added_in_the_same_file(self):
        from . import bulk_import
        wb = self.book()
        self.add(wb, {"Code": "MDP", "Name": "Madhapur"}, "Centres")
        self.add(wb, {"User name": "newbie", "Role": "Agent"}, "People")
        self.add(wb, self.row(**{"Centres": "MDP", "Responsible (user names)": "newbie"}))
        plan = self.read(wb)
        self.assertEqual(self.errors(plan), [])
        bulk_import.apply(plan)
        p = InsurancePolicy.objects.get()
        self.assertEqual([c.code for c in p.centres.all()], ["MDP"])
        self.assertEqual([u.username for u in p.responsible.all()], ["newbie"])

    def test_every_kind_of_mistake_is_reported_and_nothing_is_saved(self):
        from . import bulk_import
        wb = self.book()
        self.add(wb, self.row(**{"Cover type": "Marine"}))
        self.add(wb, self.row(**{"Policy number": "F-2", "Start date": "soon"}))
        self.add(wb, self.row(**{"Policy number": "F-3", "Expiry date": "01-01-2026"}))  # before the start
        self.add(wb, self.row(**{"Policy number": "F-4", "Centres": "ZZZ"}))
        self.add(wb, self.row(**{"Policy number": "F-5", "Responsible (user names)": "nobody"}))
        self.add(wb, self.row(**{"Policy number": "F-6", "Sum insured": "lots"}))
        self.add(wb, self.row(**{"Policy number": "F-7", "First reminder (days)": 0}))
        self.add(wb, self.row(**{"Policy number": "F-8", "Expiry date": ""}))
        self.add(wb, self.row(**{"Policy number": "", "Insurer": ""}))
        self.add(wb, self.row(**{"Policy number": "F-9", "Cancelled": "maybe"}))
        plan = self.read(wb)
        text = " ".join(self.errors(plan))
        for part in ("no type called 'Marine'", "Start date", "before the start date", "no centre with the code ZZZ",
                     "no user called 'nobody'", "is not an amount", "between 1 and 365", "Expiry date is empty",
                     "Insurer is empty", "Policy number is empty", "Use Yes or No"):
            self.assertIn(part, text)
        self.assertEqual(len(plan.errors), 10)
        with self.assertRaises(ValueError):
            bulk_import.apply(plan)
        self.assertEqual(InsurancePolicy.objects.count(), 0)

    def test_the_same_policy_twice_in_one_file_is_an_error(self):
        wb = self.book()
        self.add(wb, self.row())
        self.add(wb, self.row())
        self.assertIn("Same as row", " ".join(self.errors(self.read(wb))))

    def test_an_older_workbook_without_the_sheet_still_imports(self):
        wb = self.book()
        del wb["Insurance"]
        plan = self.read(wb)
        self.assertEqual(plan.errors, [])
        self.assertIn("Insurance", plan.missing_sheets)

    def test_the_import_page_accepts_the_file_and_shows_the_sheet(self):
        admin = User.objects.create_user("boss", password="Demo@12345", role=User.ADMIN, email="boss@example.com")
        self.client.force_login(admin)
        wb = self.book()
        self.add(wb, self.row())
        up = _InsFile("book.xlsx", self.save(wb), content_type="application/octet-stream")
        page = self.client.post(reverse("import_page"), {"step": "check", "file": up})
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Insurance")
        self.assertContains(page, "Fire F-100")


from .models import InsuranceClaim as _IC, Licence as _L


class InsuranceSummaryTests(Base):
    """Monday insurance summary: scoped to what each person may see, silent when nothing needs attention."""

    def setUp(self):
        from .models import InsuranceCoverType
        _grant_insurance(self)
        self.admin = User.objects.create_user("boss", password="Demo@12345", role=User.ADMIN, email="boss@example.com")
        InsuranceCoverType.objects.update(core=False)
        self.fire = InsuranceCoverType.objects.get(name="Fire")
        self.bel = Centre.objects.create(code="BEL", name="Belapur")
        self.today = timezone.localdate()

    def policy(self, centres=(), days=200, **kw):
        p = InsurancePolicy.objects.create(cover_type=self.fire, insurer="New India", policy_number=kw.pop("number", "P-1"),
                                           start_date=self.today - timedelta(days=365 - days),
                                           expiry_date=self.today + timedelta(days=days), **kw)
        p.centres.set(centres)
        return p

    def sent(self):
        from .insurance_summary import send_weekly
        OutboundMessage.objects.all().delete()
        n = send_weekly(force=True)
        return n, {m.to: m.body for m in OutboundMessage.objects.all()}

    def test_nothing_to_report_sends_nothing(self):
        self.policy([self.kkp], days=300)
        n, _ = self.sent()
        self.assertEqual(n, 0)

    def test_each_person_hears_only_about_what_they_may_see(self):
        self.policy([self.kkp], days=-5, number="KKP-OLD")
        self.policy([self.bel], days=10, number="BEL-SOON")
        self.cm.email = "cm@example.com"; self.cm.save()
        self.cm.centres.set([self.kkp])
        n, out = self.sent()
        self.assertIn("KKP-OLD", out["cm@example.com"])
        self.assertNotIn("BEL-SOON", out["cm@example.com"])
        self.assertIn("BEL-SOON", out["boss@example.com"])
        self.assertIn("KKP-OLD", out["boss@example.com"])

    def test_licences_claims_and_premiums_are_included(self):
        p = self.policy([self.kkp], days=200, number="P-9", premium_due=self.today - timedelta(days=3))
        _IC.objects.create(policy=p, incident_date=self.today, description="Water damage", status="filed")
        _L.objects.create(name="AERB licence", issued_on=self.today - timedelta(days=300),
                               valid_until=self.today - timedelta(days=2))
        _, out = self.sent()
        b = out["boss@example.com"]
        for text in ("3 days overdue", "Water damage", "AERB licence", "Premiums due or overdue"):
            self.assertIn(text, b)

    def test_switch_and_once_a_day(self):
        from .insurance_summary import send_weekly
        self.policy([self.kkp], days=-5)
        s = SiteSettings.load(); s.insurance_weekly_enabled = False; s.save()
        self.assertEqual(send_weekly(), 0)
        s.insurance_weekly_enabled = True; s.save()
        self.assertGreaterEqual(send_weekly(), 1)
        self.assertEqual(send_weekly(), 0)


class UninsuredMachineTests(Base):
    def setUp(self):
        from .models import InsuranceCoverType
        _grant_insurance(self)
        self.admin = User.objects.create_user("boss", password="Demo@12345", role=User.ADMIN, email="boss@example.com")
        InsuranceCoverType.objects.update(core=False)
        self.fire = InsuranceCoverType.objects.get(name="Fire")
        self.today = timezone.localdate()
        from .models import Equipment
        self.mri = Equipment.objects.create(centre=self.kkp, name="MRI 1.5T", value=30000000)
        self.cheap = Equipment.objects.create(centre=self.kkp, name="Printer", value=20000)
        self.novalue = Equipment.objects.create(centre=self.kkp, name="Old CT")

    def cover(self, expiry_days=100):
        p = InsurancePolicy.objects.create(cover_type=self.fire, insurer="NI", policy_number="E-1",
                                           start_date=self.today - timedelta(days=200),
                                           expiry_date=self.today + timedelta(days=expiry_days))
        p.equipment.set([self.mri])
        return p

    def names(self):
        from .views_insurance import uninsured
        cfg = SiteSettings.load()
        return [e.name for e in uninsured(self.admin, Centre.objects.all(), cfg)]

    def test_only_valuable_machines_without_current_cover_are_flagged(self):
        self.assertEqual(self.names(), ["MRI 1.5T"])
        self.cover()
        self.assertEqual(self.names(), [])

    def test_expired_cover_does_not_count_and_zero_switches_off(self):
        self.cover(expiry_days=-3)
        self.assertEqual(self.names(), ["MRI 1.5T"])
        s = SiteSettings.load(); s.insurance_min_value = 0; s.save()
        self.assertEqual(self.names(), [])

    def test_shown_on_grid_home_and_summary(self):
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse("insurance_list") + "?tab=gaps"), "Valuable machines with no policy")
        self.assertContains(self.client.get(reverse("home")), "Valuable machines, no policy")
        from .insurance_summary import build
        self.assertIn("Valuable machines with no policy", [t for t, _ in build(self.admin)])

    def test_machine_value_saved_from_masters(self):
        self.client.force_login(self.admin)
        r = self.client.post(reverse("masters_action", kwargs={"section": "equipment"}), {
            "do": "edit", "id": self.cheap.pk, "centre": self.kkp.pk, "name": "Printer", "value": "1,50,000", "active": "on"})
        self.cheap.refresh_from_db()
        self.assertEqual(self.cheap.value, 150000)

    def test_a_blanket_policy_covers_every_machine_at_its_centres(self):
        from .views_insurance import machine_policies
        self.assertEqual(self.names(), ["MRI 1.5T"])
        p = InsurancePolicy.objects.create(cover_type=self.fire, insurer="NI", policy_number="B-1", covers_all_machines=True,
                                           start_date=self.today - timedelta(days=100),
                                           expiry_date=self.today + timedelta(days=100))
        p.centres.set([self.sec])
        self.assertEqual(self.names(), ["MRI 1.5T"], "a blanket policy for another centre does not help")
        p.centres.set([self.kkp])
        self.assertEqual(self.names(), [])
        self.assertEqual([x.pk for x in machine_policies(self.admin, self.mri)], [p.pk])
        p.centres.set([])  # no centres: every centre
        self.assertEqual(self.names(), [])
        InsurancePolicy.objects.filter(pk=p.pk).update(covers_all_machines=False)
        self.assertEqual(self.names(), ["MRI 1.5T"])

    def test_the_policy_form_saves_the_blanket_tick_and_logs_it(self):
        self.client.force_login(self.admin)
        p = InsurancePolicy.objects.create(cover_type=self.fire, insurer="NI", policy_number="B-2",
                                           start_date=self.today - timedelta(days=100),
                                           expiry_date=self.today + timedelta(days=100))
        p.centres.set([self.kkp])
        r = self.client.post(reverse("insurance_edit", args=[p.pk]), {
            "cover_type": self.fire.pk, "centres": [self.kkp.pk], "insurer": "NI", "policy_number": "B-2",
            "start_date": str(p.start_date), "expiry_date": str(p.expiry_date), "covers_all_machines": "on"})
        self.assertEqual(r.status_code, 302, getattr(r, "context", None) and r.context["form"].errors)
        p.refresh_from_db()
        self.assertTrue(p.covers_all_machines)
        self.assertTrue(any("Covers every machine: No → Yes" in e.text for e in p.log.all()))
        self.assertContains(self.client.get(reverse("insurance_detail", args=[p.pk])), "Every machine at")



class ImportLicencesClaimsTests(Base):
    """Phase 16: Licences and Claims sheets, and the machine value column."""

    def setUp(self):
        _grant_insurance(self)
        self.fire = InsuranceCoverType.objects.get(name="Fire")

    def book(self):
        from openpyxl import load_workbook
        from . import bulk_import
        return load_workbook(_io.BytesIO(bulk_import.workbook()))

    def read(self, wb):
        from . import bulk_import
        out = _io.BytesIO()
        wb.save(out)
        return bulk_import.read(out.getvalue())

    def add(self, wb, sheet, row):
        ws = wb[sheet]
        heads = [c.value.rstrip(" *") for c in ws[1]]
        ws.append([row.get(h, "") for h in heads])

    def errors(self, plan):
        return " ".join(e for r in plan.errors for e in r.errors)

    def policy(self):
        return InsurancePolicy.objects.create(cover_type=self.fire, insurer="New India", policy_number="F-1",
                                              start_date=_ins_date(2026, 4, 1), expiry_date=_ins_date(2027, 3, 31))

    def test_licences_import_and_read_back_unchanged(self):
        from . import bulk_import
        wb = self.book()
        self.add(wb, "Licences", {"Licence or certificate": "Fire NOC", "Centres": "KKP", "Issued by": "Fire dept",
                                  "Number": "N-7", "Issued on": "01-04-2026", "Valid until": "31-03-2027"})
        plan = self.read(wb)
        self.assertEqual(plan.errors, [])
        bulk_import.apply(plan)
        x = Licence.objects.get()
        self.assertEqual((x.name, x.issuer, [c.code for c in x.centres.all()]), ("Fire NOC", "Fire dept", ["KKP"]))
        again = self.read(self.book())
        self.assertEqual(again.counts("Licences")["same"], 1)

    def test_a_licence_ending_before_it_was_issued_is_an_error(self):
        wb = self.book()
        self.add(wb, "Licences", {"Licence or certificate": "Fire NOC", "Issued on": "01-04-2026", "Valid until": "01-01-2026"})
        self.assertIn("cannot end before", self.errors(self.read(wb)))

    def test_claims_import_link_to_the_policy_and_machine(self):
        from . import bulk_import
        p = self.policy()
        wb = self.book()
        self.add(wb, "Claims", {"Insurer": "New India", "Policy number": "F-1", "Date of incident": "14-08-2026",
                                "What happened": "Water leak", "Machine": "MRI 1.5T", "Status": "Under review",
                                "Amount claimed": "250000"})
        plan = self.read(wb)
        self.assertEqual(plan.errors, [])
        bulk_import.apply(plan)
        c = InsuranceClaim.objects.get()
        self.assertEqual((c.policy, c.equipment, c.status), (p, self.mri, "review"))
        self.assertTrue(p.log.filter(text__contains="Claim added from the Excel import").exists()
                        if hasattr(p, "log") else True)
        self.assertEqual(self.read(self.book()).counts("Claims")["same"], 1)

    def test_a_claim_on_an_unknown_policy_or_machine_is_an_error(self):
        self.policy()
        wb = self.book()
        self.add(wb, "Claims", {"Insurer": "New India", "Policy number": "NOPE", "Date of incident": "14-08-2026",
                                "What happened": "x"})
        self.add(wb, "Claims", {"Insurer": "New India", "Policy number": "F-1", "Date of incident": "14-08-2026",
                                "What happened": "y", "Machine": "Ghost"})
        e = self.errors(self.read(wb))
        self.assertIn("No policy NOPE", e)
        self.assertIn("no machine called 'Ghost'", e)

    def test_a_claim_may_refer_to_a_policy_added_in_the_same_file(self):
        from . import bulk_import
        wb = self.book()
        self.add(wb, "Insurance", {"Cover type": "Fire", "Centres": "KKP", "Insurer": "Oriental", "Policy number": "O-1",
                                   "Start date": "01-04-2026", "Expiry date": "31-03-2027"})
        self.add(wb, "Claims", {"Insurer": "Oriental", "Policy number": "O-1", "Date of incident": "14-08-2026",
                                "What happened": "Fire in store"})
        plan = self.read(wb)
        self.assertEqual(plan.errors, [])
        bulk_import.apply(plan)
        self.assertEqual(InsuranceClaim.objects.get().policy.policy_number, "O-1")

    def test_machine_value_imports(self):
        from . import bulk_import
        wb = self.book()
        ws = wb["Equipment"]
        heads = [c.value.rstrip(" *") for c in ws[1]]
        row = ws[2]
        for c in row:
            if c.value is not None and heads[c.column - 1] == "Value":
                pass
        r = [None] * len(heads)
        r[heads.index("Centre code")], r[heads.index("Name")] = "KKP", "MRI 1.5T"
        # replace the existing row's value
        for rr in range(2, ws.max_row + 1):
            if ws.cell(rr, heads.index("Name") + 1).value == "MRI 1.5T":
                ws.cell(rr, heads.index("Value") + 1).value = "3,00,00,000"
        plan = self.read(wb)
        self.assertEqual(plan.errors, [])
        bulk_import.apply(plan)
        self.mri.refresh_from_db()
        self.assertEqual(self.mri.value, 30000000)


class InstalmentTests(Base):
    """Phase 22: a premium paid in instalments."""

    def setUp(self):
        _grant_insurance(self)
        self.admin = User.objects.create_user("boss", password="Demo@12345", role=User.ADMIN, email="boss@example.com")
        self.fire = InsuranceCoverType.objects.get(name="Fire")
        self.today = timezone.localdate()
        self.p = InsurancePolicy.objects.create(cover_type=self.fire, insurer="NI", policy_number="I-1",
                                                start_date=self.today - timedelta(days=30),
                                                expiry_date=self.today + timedelta(days=335))
        self.p.centres.set([self.kkp])
        self.client.force_login(self.admin)

    def test_schedule_drives_the_next_premium_due(self):
        first = self.today + timedelta(days=10)
        r = self.client.post(reverse("instalment_generate", args=[self.p.pk]),
                             {"first_due": str(first), "step": "3", "count": "4", "amount": "10000"})
        self.assertEqual(r.status_code, 302)
        self.p.refresh_from_db()
        self.assertEqual(self.p.instalments.count(), 4)
        self.assertEqual(self.p.premium_due, first)
        dues = [i.due_date for i in self.p.instalments.all()]
        self.assertEqual(dues[1].month, (first.month + 2) % 12 + 1)
        i1 = self.p.instalments.first()
        self.client.post(reverse("instalment_paid", args=[i1.pk]))
        self.p.refresh_from_db()
        self.assertEqual(self.p.premium_due, dues[1])
        self.assertTrue(any("marked paid" in e.text for e in self.p.log.all()))
        for i in self.p.instalments.filter(paid_on__isnull=True):
            self.client.post(reverse("instalment_paid", args=[i.pk]))
        self.p.refresh_from_db()
        self.assertIsNone(self.p.premium_due)
        self.client.post(reverse("instalment_paid", args=[i1.pk]))  # back to not paid
        self.p.refresh_from_db()
        self.assertEqual(self.p.premium_due, dues[0])

    def test_month_end_dates_are_clamped(self):
        from .views_insurance import _add_months
        self.assertEqual(_add_months(_ins_date(2026, 1, 31), 1), _ins_date(2026, 2, 28))
        self.assertEqual(_add_months(_ins_date(2026, 11, 30), 3), _ins_date(2027, 2, 28))

    def test_bad_input_and_second_schedule_are_refused(self):
        r = self.client.post(reverse("instalment_generate", args=[self.p.pk]), {"first_due": "", "step": "3", "count": "4"})
        self.assertEqual(self.p.instalments.count(), 0)
        self.client.post(reverse("instalment_generate", args=[self.p.pk]),
                         {"first_due": str(self.today), "step": "3", "count": "99"})
        self.assertEqual(self.p.instalments.count(), 0)
        ok = {"first_due": str(self.today), "step": "6", "count": "2"}
        self.client.post(reverse("instalment_generate", args=[self.p.pk]), ok)
        self.client.post(reverse("instalment_generate", args=[self.p.pk]), ok)
        self.assertEqual(self.p.instalments.count(), 2)

    def test_single_instalment_add_and_remove(self):
        due = self.today + timedelta(days=5)
        self.client.post(reverse("instalment_add", args=[self.p.pk]), {"due_date": str(due), "amount": "5,000"})
        i = self.p.instalments.get()
        self.assertEqual(i.amount, 5000)
        self.p.refresh_from_db()
        self.assertEqual(self.p.premium_due, due)
        self.client.post(reverse("instalment_delete", args=[i.pk]))
        self.assertEqual(self.p.instalments.count(), 0)

    def test_the_policy_form_cannot_override_the_schedule_and_page_shows_it(self):
        due = self.today + timedelta(days=5)
        self.client.post(reverse("instalment_add", args=[self.p.pk]), {"due_date": str(due)})
        r = self.client.post(reverse("insurance_edit", args=[self.p.pk]), {
            "cover_type": self.fire.pk, "centres": [self.kkp.pk], "insurer": "NI", "policy_number": "I-1",
            "start_date": str(self.p.start_date), "expiry_date": str(self.p.expiry_date),
            "premium_due": str(due + timedelta(days=90))})
        self.assertEqual(r.status_code, 302)
        self.p.refresh_from_db()
        self.assertEqual(self.p.premium_due, due)
        self.assertContains(self.client.get(reverse("insurance_detail", args=[self.p.pk])), "Premium instalments")

    def test_money_is_hidden_from_people_who_may_not_see_it_and_scope_applies(self):
        self.client.post(reverse("instalment_add", args=[self.p.pk]), {"due_date": str(self.today), "amount": "7777"})
        self.assertEqual(self.p.instalments.get().amount, 7777)
        self.assertContains(self.client.get(reverse("insurance_detail", args=[self.p.pk])), "7,777")
        User.objects.filter(pk=self.cm.pk).update(insurance_access="own")
        self.cm.centres.set([self.sec])
        self.client.force_login(self.cm)
        self.assertEqual(self.client.get(reverse("insurance_detail", args=[self.p.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("instalment_add", args=[self.p.pk]), {"due_date": str(self.today)}).status_code, 403)
        i = self.p.instalments.get()
        self.assertEqual(self.client.post(reverse("instalment_paid", args=[i.pk])).status_code, 403)

    def test_the_reminder_follows_the_schedule(self):
        due = self.today + timedelta(days=7)
        self.client.post(reverse("instalment_add", args=[self.p.pk]), {"due_date": str(due)})
        OutboundMessage.objects.all().delete()
        services.insurance_checks()
        self.p.refresh_from_db()
        self.assertEqual(self.p.premium_alert_for, due)


class InsurancePrintTests(Base):
    """Phase 23: the printable register."""

    def setUp(self):
        _grant_insurance(self)
        self.admin = User.objects.create_user("boss", password="Demo@12345", role=User.ADMIN, email="boss@example.com")
        self.fire = InsuranceCoverType.objects.get(name="Fire")
        self.today = timezone.localdate()
        self.a = self.pol([self.kkp], "KKP-FIRE", 100, sum_insured=5000000, premium=42000)
        self.b = self.pol([self.sec], "SEC-FIRE", 100, sum_insured=7000000)
        self.c = self.pol([self.kkp], "OLD-ONE", -10)
        _L.objects.create(name="Fire NOC", reference_number="NOC-1", issued_on=self.today - timedelta(days=300),
                          valid_until=self.today + timedelta(days=60)).centres.set([self.sec])

    def pol(self, centres, number, days, **kw):
        p = InsurancePolicy.objects.create(cover_type=self.fire, insurer="NI", policy_number=number,
                                           start_date=self.today - timedelta(days=200),
                                           expiry_date=self.today + timedelta(days=days), **kw)
        p.centres.set(centres)
        return p

    def test_admin_register_has_everything_with_money(self):
        self.client.force_login(self.admin)
        r = self.client.get(reverse("insurance_print"))
        self.assertEqual(r.status_code, 200)
        for text in ("Insurance and licence register", "KKP-FIRE", "SEC-FIRE", "OLD-ONE", "Fire NOC", "₹1,20,00,000", "Sum insured"):
            self.assertContains(r, text)

    def test_view_own_sees_only_their_scope_and_no_money(self):
        User.objects.filter(pk=self.cm.pk).update(insurance_access="own")
        self.cm.centres.set([self.kkp])
        self.client.force_login(self.cm)
        r = self.client.get(reverse("insurance_print"))
        self.assertContains(r, "KKP-FIRE")
        self.assertNotContains(r, "SEC-FIRE")
        self.assertNotContains(r, "Fire NOC")
        self.assertNotContains(r, "Sum insured")
        self.assertNotContains(r, "42,000")

    def test_filters_carry_over_and_access_is_required(self):
        self.client.force_login(self.admin)
        r = self.client.get(reverse("insurance_print"), {"status": "expired"})
        self.assertContains(r, "OLD-ONE")
        self.assertNotContains(r, "KKP-FIRE")
        self.client.force_login(self.requester if hasattr(self, "requester") else self.other)
        self.assertIn(self.client.get(reverse("insurance_print")).status_code, (302, 403, 404))

    def test_buttons_are_on_the_insurance_and_licence_pages(self):
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse("insurance_list")), reverse("insurance_print"))
        self.assertContains(self.client.get(reverse("licence_list")), reverse("insurance_print"))


class InsuranceAccessAuditTests(Base):
    """Phase 24: the page that lists who can see and change what."""

    def setUp(self):
        _grant_insurance(self)
        self.admin = User.objects.create_user("boss", password="Demo@12345", role=User.ADMIN, first_name="Boss",
                                              email="boss@example.com")
        User.objects.filter(pk=self.cm.pk).update(insurance_access="own")
        self.cm.centres.set([self.kkp])
        User.objects.filter(pk=self.am.pk).update(insurance_access="manage")
        User.objects.filter(pk=self.director.pk).update(insurance_access="all", email="")
        self.fire = InsuranceCoverType.objects.get(name="Fire")
        self.p = InsurancePolicy.objects.create(cover_type=self.fire, insurer="NI", policy_number="A-1",
                                                start_date=timezone.localdate() - timedelta(days=10),
                                                expiry_date=timezone.localdate() + timedelta(days=300))
        self.p.responsible.set([self.am])

    def rows(self, **q):
        self.client.force_login(self.admin)
        r = self.client.get(reverse("insurance_access"), q)
        self.assertEqual(r.status_code, 200)
        return r, {x["u"].username: x for x in r.context["rows"]}

    def test_only_administrators_open_it(self):
        for u in (self.cm, self.am, self.director, self.req):
            self.client.force_login(u)
            self.assertEqual(self.client.get(reverse("insurance_access")).status_code, 403)
            self.assertEqual(self.client.get(reverse("insurance_access_export")).status_code, 403)

    def test_lists_levels_scope_money_edit_and_email(self):
        r, rows = self.rows()
        self.assertIn("boss", rows)
        self.assertNotIn("meena", rows, "someone without access is not listed by default")
        cm, am, dr = rows["imran"], rows["kavitha"], rows["director"]
        self.assertEqual((cm["level"], cm["scope"], cm["can_edit"], cm["money"]), ("own", "Kukatpally", False, False))
        self.assertEqual((am["level"], am["scope"], am["can_edit"], am["money"]), ("manage", "All centres", True, True))
        self.assertEqual(am["responsible_for"], 1)
        self.assertTrue(dr["money"], "management with access sees money")
        self.assertTrue(dr["no_email"])
        self.assertContains(r, "No email address")
        self.assertEqual(r.context["n_no_email"], sum(1 for x in rows.values() if x["no_email"]))
        self.assertNotIn("boss", [k for k, x in rows.items() if x["no_email"]])

    def test_everyone_filter_and_money_switch(self):
        _, rows = self.rows(show="all")
        self.assertIn("meena", rows)
        self.assertEqual(rows["meena"]["level"], "")
        s = SiteSettings.load(); s.insurance_show_money = False; s.save()
        _, rows = self.rows()
        self.assertFalse(rows["kavitha"]["money"])

    def test_view_own_with_no_centre_is_flagged(self):
        self.cm.centres.set([])
        r, rows = self.rows()
        self.assertEqual(r.context["n_unscoped"], 1)
        self.assertIn("only policies for every centre", rows["imran"]["scope"])

    def test_excel_export_and_tab_links(self):
        self.client.force_login(self.admin)
        r = self.client.get(reverse("insurance_access_export"))
        self.assertEqual(r.status_code, 200)
        from openpyxl import load_workbook
        ws = load_workbook(_io.BytesIO(r.content)).active
        self.assertEqual(ws["A1"].value, "Name")
        names = [row[1].value for row in ws.iter_rows(min_row=2)]
        self.assertIn("imran", names)
        self.assertContains(self.client.get(reverse("insurance_list")), reverse("insurance_access"))


class CodeHygieneTests(TestCase):
    def test_models_and_migrations_agree(self):
        """A model change without its migration fails here, before it reaches a server."""
        from io import StringIO
        out = StringIO()
        try:
            call_command("makemigrations", "--check", "--dry-run", stdout=out, stderr=out)
        except SystemExit:
            self.fail("Models changed without a migration:\n" + out.getvalue())


class RenewalQuoteTests(Base):
    """Phase 26: renewal quotes and the reminder to ask for them."""

    def setUp(self):
        _grant_insurance(self)
        self.admin = User.objects.create_user("boss", password="Demo@12345", role=User.ADMIN, first_name="Boss",
                                              email="boss@example.com")
        self.fire = InsuranceCoverType.objects.get(name="Fire")
        self.today = timezone.localdate()
        self.p = InsurancePolicy.objects.create(cover_type=self.fire, insurer="New India", policy_number="Q-1",
                                                start_date=self.today - timedelta(days=275),
                                                expiry_date=self.today + timedelta(days=60), premium=40000, sum_insured=5000000)
        self.p.centres.set([self.kkp])
        self.client.force_login(self.admin)

    def add(self, insurer="Oriental", **kw):
        return self.client.post(reverse("quote_add", args=[self.p.pk]), {"insurer": insurer, **kw})

    def test_add_choose_unchoose_and_remove_with_history(self):
        self.add("Oriental", premium="36,000", sum_insured="5000000", notes="Includes terrorism")
        self.add("Bajaj", premium="39000")
        a, b = self.p.quotes.order_by("pk")
        self.assertEqual(a.premium, 36000)
        self.client.post(reverse("quote_choose", args=[a.pk]))
        self.client.post(reverse("quote_choose", args=[b.pk]))  # only one at a time
        a.refresh_from_db(); b.refresh_from_db()
        self.assertEqual((a.chosen, b.chosen), (False, True))
        self.client.post(reverse("quote_choose", args=[b.pk]))
        b.refresh_from_db()
        self.assertFalse(b.chosen)
        self.client.post(reverse("quote_delete", args=[a.pk]))
        self.assertEqual(self.p.quotes.count(), 1)
        texts = " | ".join(e.text for e in self.p.log.all())
        for t in ("Renewal quote added from Oriental", "chosen for the renewal", "no longer the chosen", "quote from Oriental removed"):
            self.assertIn(t.lower(), texts.lower())
        self.assertNotIn("36,000", texts)

    def test_the_chosen_quote_starts_the_renewal(self):
        self.add("Oriental", premium="36000", sum_insured="5500000")
        q = self.p.quotes.get()
        self.client.post(reverse("quote_choose", args=[q.pk]))
        page = self.client.get(reverse("insurance_new"), {"renew": self.p.pk})
        ini = page.context["form"].initial
        self.assertEqual((ini["insurer"], ini["premium"]), ("Oriental", q.premium))
        self.assertContains(page, "Started from the chosen quote")

    def test_money_is_for_people_who_see_money_only(self):
        self.add("Oriental", premium="36000")
        self.assertContains(self.client.get(reverse("insurance_detail", args=[self.p.pk])), "36,000")
        User.objects.filter(pk=self.cm.pk).update(insurance_access="all")
        self.client.force_login(self.cm)
        page = self.client.get(reverse("insurance_detail", args=[self.p.pk]))
        self.assertContains(page, "Oriental")
        self.assertNotContains(page, "36,000")
        self.assertNotContains(page, "Add quote")
        self.assertEqual(self.client.post(reverse("quote_add", args=[self.p.pk]), {"insurer": "X"}).status_code, 403)

    def test_a_renewed_policy_takes_no_more_quotes_and_blank_insurer_is_refused(self):
        self.add("")
        self.assertEqual(self.p.quotes.count(), 0)
        InsurancePolicy.objects.filter(pk=self.p.pk).update(renewed=True)
        self.add("Oriental")
        self.assertEqual(self.p.quotes.count(), 0)

    def test_reminder_once_when_no_quote_and_never_when_there_is_one(self):
        OutboundMessage.objects.all().delete()
        Notification.objects.all().delete()
        services.insurance_checks(today=self.today)
        msgs = Notification.objects.filter(kind="insurance", user=self.admin, title__startswith="Ask for renewal quotes")
        self.assertEqual(msgs.count(), 1)
        self.assertIn("Q-1", msgs.get().body)
        self.assertNotIn("40000", msgs.get().body)
        services.insurance_checks(today=self.today + timedelta(days=1))
        self.assertEqual(msgs.count(), 1)
        self.p.refresh_from_db()
        self.assertEqual(self.p.quote_alert_for, self.p.expiry_date)

    def test_no_reminder_with_a_quote_far_ahead_or_when_switched_off(self):
        self.add("Oriental")
        Notification.objects.all().delete()
        services.insurance_checks(today=self.today)
        self.assertFalse(Notification.objects.filter(title__startswith="Ask for renewal quotes").exists())
        self.p.quotes.all().delete()
        SiteSettings.objects.update(insurance_quote_days=0)
        services.insurance_checks(today=self.today)
        self.assertFalse(Notification.objects.filter(title__startswith="Ask for renewal quotes").exists())
        SiteSettings.objects.update(insurance_quote_days=30)
        services.insurance_checks(today=self.today)  # ends in 60 days: outside the 30-day window
        self.assertFalse(Notification.objects.filter(title__startswith="Ask for renewal quotes").exists())

    def test_the_weekly_summary_lists_policies_without_quotes(self):
        from .insurance_summary import build
        titles = [t for t, _ in build(self.admin)]
        self.assertIn("Ending soon with no renewal quote", titles)
        self.add("Oriental")
        self.assertNotIn("Ending soon with no renewal quote", [t for t, _ in (build(self.admin) or [])])


class ClaimChaseTests(Base):
    """Phase 33: claim progress, the open-claims figures and the reminder for a claim that is stuck."""

    def setUp(self):
        _grant_insurance(self)
        self.admin = User.objects.create_user("boss2", password="Demo@12345", role=User.ADMIN, first_name="Boss",
                                              email="boss2@example.com")
        self.today = timezone.localdate()
        self.p = InsurancePolicy.objects.create(cover_type=InsuranceCoverType.objects.get(name="Fire"), insurer="New India",
                                                policy_number="C-1", start_date=self.today - timedelta(days=100),
                                                expiry_date=self.today + timedelta(days=265), premium=40000, sum_insured=5000000)
        self.p.centres.set([self.kkp])
        SiteSettings.objects.update(insurance_quote_days=0)
        self.c = InsuranceClaim.objects.create(policy=self.p, incident_date=self.today - timedelta(days=30),
                                               description="Water damage", amount_claimed=250000)
        self.client.force_login(self.admin)

    def chase(self, days_ahead):
        services.insurance_checks(today=self.today + timedelta(days=days_ahead))
        return Notification.objects.filter(user=self.admin, title__startswith="Claim still")

    def test_progress_steps_and_waiting(self):
        self.assertEqual([s for _, s in self.c.progress], ["current", "todo", "todo", "todo"])
        self.c.status = InsuranceClaim.APPROVED
        self.assertEqual([s for _, s in self.c.progress], ["done", "done", "current", "todo"])
        self.c.status = InsuranceClaim.REJECTED
        self.assertEqual(self.c.progress, [])

    def test_a_stuck_claim_is_chased_then_again_each_period_and_resets_on_a_status_change(self):
        self.assertEqual(self.chase(13).count(), 0)
        self.assertEqual(self.chase(14).count(), 1)
        self.assertNotIn("250000", Notification.objects.filter(title__startswith="Claim still").first().body)
        self.assertEqual(self.chase(20).count(), 1)  # not again within 14 days
        self.assertEqual(self.chase(28).count(), 2)  # and again after another 14
        # moving on starts the waiting again
        d = {"incident_date": str(self.c.incident_date), "description": "Water damage", "status": "review"}
        self.client.post(reverse("claim_edit", args=[self.c.pk]), d)
        self.c.refresh_from_db()
        self.assertEqual(self.c.status_changed_on, self.today)
        self.assertIsNone(self.c.claim_alerted_on)
        Notification.objects.all().delete()
        self.assertEqual(self.chase(10).count(), 0)

    def test_no_chase_when_settled_archived_or_switched_off(self):
        SiteSettings.objects.update(insurance_claim_days=0)
        self.assertEqual(self.chase(60).count(), 0)
        SiteSettings.objects.update(insurance_claim_days=14)
        InsuranceClaim.objects.filter(pk=self.c.pk).update(status=InsuranceClaim.SETTLED)
        self.assertEqual(self.chase(60).count(), 0)
        InsuranceClaim.objects.filter(pk=self.c.pk).update(status=InsuranceClaim.FILED)
        InsurancePolicy.objects.filter(pk=self.p.pk).update(archived_at=timezone.now())
        self.assertEqual(self.chase(60).count(), 0)

    def test_claims_tab_shows_the_figures(self):
        r = self.client.get(reverse("insurance_list"), {"tab": "claims"})
        self.assertEqual(r.context["claim_stats"]["open"], 1)
        self.assertContains(r, "Open claims")
        self.assertContains(r, "₹2,50,000")
        self.assertContains(r, "claim-steps")


class Phase34Tests(Base):
    """Home card figures, ticking policies in the list, and the premium-by-year page."""

    def setUp(self):
        _grant_insurance(self)
        self.admin = User.objects.create_user("boss3", password="Demo@12345", role=User.ADMIN, first_name="Boss",
                                              email="boss3@example.com")
        self.today = timezone.localdate()
        fire = InsuranceCoverType.objects.get(name="Fire")
        self.a = self.pol(fire, "A-1", date(2025, 6, 1), 40000)
        self.b = self.pol(fire, "A-2", date(2026, 6, 1), 50000)
        self.c = self.pol(fire, "A-3", date(2026, 2, 1), 10000)  # financial year 2025-26, like A-1
        SiteSettings.objects.update(insurance_quote_days=0)
        self.client.force_login(self.admin)

    def pol(self, cover, number, start, premium):
        p = InsurancePolicy.objects.create(cover_type=cover, insurer="NIA", policy_number=number, start_date=start,
                                           expiry_date=start + timedelta(days=364), premium=premium, sum_insured=1000000)
        p.centres.set([self.kkp])
        return p

    def test_premiums_by_financial_year(self):
        r = self.client.get(reverse("insurance_premiums"))
        cols = r.context["d"]["cols"]
        self.assertEqual([c["label"] for c in cols], ["2025-26", "2026-27"])
        self.assertEqual([c["total"] for c in cols], [50000, 50000])
        self.assertEqual(cols[1]["change"], 0)
        self.assertContains(r, "₹50,000")
        self.assertEqual(self.client.get(reverse("insurance_premiums_export")).status_code, 200)
        SiteSettings.objects.update(insurance_show_money=False)
        self.assertContains(self.client.get(reverse("insurance_premiums")), "switched off")
        self.assertEqual(self.client.get(reverse("insurance_premiums_export")).status_code, 404)

    def test_bulk_add_and_remove_responsible_export_and_archive(self):
        person = User.objects.create_user("eng1", password="Demo@12345", role=User.AGENT, first_name="Eng")
        ids = [self.a.pk, self.b.pk]
        self.client.post(reverse("insurance_bulk"), {"ids": ids, "action": "add_responsible", "person": person.pk})
        self.assertEqual(person.pk in self.a.responsible.values_list("pk", flat=True), True)
        self.assertTrue(InsuranceLog.objects.filter(policy=self.b, text__startswith="Responsible person added").exists())
        self.client.post(reverse("insurance_bulk"), {"ids": ids, "action": "remove_responsible", "person": person.pk})
        self.assertFalse(self.a.responsible.exists())
        r = self.client.post(reverse("insurance_bulk"), {"ids": ids, "action": "export"})
        self.assertIn("spreadsheetml", r["Content-Type"])
        r = self.client.post(reverse("insurance_bulk"), {"ids": ids, "action": "archive", "next": "/insurance/"})
        self.assertEqual(r.status_code, 302)
        self.a.refresh_from_db(); self.b.refresh_from_db(); self.c.refresh_from_db()
        self.assertTrue(self.a.archived_at and self.b.archived_at and not self.c.archived_at)

    def test_bulk_needs_a_selection_manage_access_and_a_safe_return_address(self):
        r = self.client.post(reverse("insurance_bulk"), {"action": "archive", "next": "https://evil.example/"}, follow=False)
        self.assertEqual(r.status_code, 302)
        self.assertNotIn("evil", r["Location"])
        self.client.force_login(self.director)
        self.assertEqual(self.client.post(reverse("insurance_bulk"), {"ids": [self.a.pk], "action": "archive"}).status_code, 403)

    def test_home_card_counts_claims_and_what_needs_action(self):
        InsurancePolicy.objects.filter(pk=self.a.pk).update(expiry_date=self.today + timedelta(days=5))
        c = InsuranceClaim.objects.create(policy=self.a, incident_date=self.today, description="Fire")
        InsuranceClaim.objects.filter(pk=c.pk).update(status_changed_on=self.today - timedelta(days=20))
        from .views_insurance import home_card
        card = home_card(self.admin)
        self.assertEqual((card["claims_open"], card["claims_stuck"]), (1, 1))
        self.assertGreaterEqual(card["needs"], 2)
        self.assertContains(self.client.get(reverse("home")), "to do")


class RequesterScopeTests(Base):
    """A requester with Assigned departments raises only for those; the home cards count only their own tickets."""

    def setUp(self):
        self.req.departments.set([self.it])
        self.client.force_login(self.req)

    def test_category_list_shows_only_assigned_departments(self):
        page = self.client.get(reverse("ticket_new"))
        self.assertEqual(set(page.context["grouped"]), {"IT"})
        self.assertIn(str(self.printer.pk), page.context["meta"])
        self.assertNotIn(str(self.aircon.pk), page.context["meta"])

    def test_crafted_post_for_another_department_is_refused(self):
        resp = self.client.post(reverse("ticket_new"), {
            "centre": self.kkp.pk, "category": self.aircon.pk, "subject": "AC", "description": "Too warm"})
        self.assertContains(resp, "Choose what the issue is about.")
        self.assertFalse(Ticket.objects.exists())

    def test_requester_with_no_departments_keeps_the_full_list(self):
        self.req.departments.clear()
        page = self.client.get(reverse("ticket_new"))
        self.assertIn(str(self.aircon.pk), page.context["meta"])

    def test_home_counts_completed_and_on_hold_for_own_tickets_only(self):
        done, closed, held, _open = (self.raise_ticket() for _ in range(4))
        Ticket.objects.filter(pk=done.pk).update(status=Status.RESOLVED)
        Ticket.objects.filter(pk=closed.pk).update(status=Status.CLOSED)
        Ticket.objects.filter(pk=held.pk).update(status=Status.ON_HOLD)
        services.create_ticket(self.other, self.sec, self.printer, "x", "y")  # someone else's, not counted
        resp = self.client.get(reverse("home"))
        self.assertEqual(resp.context["mine_done_count"], 2)
        self.assertEqual(resp.context["mine_hold_count"], 1)

    def test_list_filter_accepts_resolved_and_closed_together(self):
        a, b, c = (self.raise_ticket() for _ in range(3))
        Ticket.objects.filter(pk=a.pk).update(status=Status.RESOLVED)
        Ticket.objects.filter(pk=b.pk).update(status=Status.CLOSED)
        resp = self.client.get(reverse("ticket_list") + "?view=mine&status=resolved,closed")
        self.assertContains(resp, a.number)
        self.assertContains(resp, b.number)
        self.assertNotContains(resp, c.number)


class EmployeeRecordsTests(Base):
    """Employee records: access levels, hidden details, generated IDs, inactive instead of delete, logs, export."""

    PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 40

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from .models import EmployeeOption
        cls.hr = User.objects.create_user("hrmaya", password="Demo@12345", role=User.REQUESTER,
                                          first_name="Maya", employee_access="manage")
        cls.viewer = User.objects.create_user("vikram", password="Demo@12345", role=User.AGENT,
                                              first_name="Vikram", employee_access="view")
        cls.boss = User.objects.create_user("boss", password="Demo@12345", role=User.MANAGEMENT,
                                            first_name="Boss", employee_access="view")
        cls.admin = User.objects.create_user("bigadmin", password="Demo@12345", role=User.ADMIN,
                                             first_name="Admin", is_staff=True, is_superuser=True)
        o = EmployeeOption.objects
        cls.dept, _ = o.get_or_create(kind="department", name="Accounts")
        cls.pos, _ = o.get_or_create(kind="position", name="Accountant")
        cls.stat = o.filter(kind="status").first()

    def payload(self, **kw):
        d = {"first_name": "Lakshmi", "last_name": "Rao", "gender": "Female", "date_of_birth": "1992-03-04",
             "nationality": "Indian", "mobile": "9876500000", "aadhaar": "1234 5678 9012", "pan": "abcde1234f",
             "department": self.dept.pk, "position": self.pos.pk, "date_hired": "2024-06-01",
             "status": self.stat.pk, "work_location": self.kkp.pk, "salary": "45,000",
             "religion": "Hindu", "emergency_contact": "Ravi", "emergency_number": "9000000000",
             "house": "12-3", "city": "Hyderabad", "pin_code": "500072"}
        d.update(kw)
        return d

    def add(self, user=None, **kw):
        from .models import Employee
        self.client.force_login(user or self.hr)
        resp = self.client.post(reverse("employee_new"), self.payload(**kw))
        return resp, Employee.objects.order_by("-pk").first()

    # --- access ---
    def test_no_access_user_cannot_open_anything(self):
        self.client.force_login(self.req)
        for name in ("employee_list", "employee_new", "employee_export", "employee_options"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 403, name)

    def test_view_user_cannot_add_edit_or_deactivate(self):
        _, e = self.add()
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.get(reverse("employee_new")).status_code, 403)
        self.assertEqual(self.client.get(reverse("employee_edit", args=[e.pk])).status_code, 403)
        self.assertEqual(self.client.post(reverse("employee_active", args=[e.pk])).status_code, 403)
        self.assertEqual(self.client.get(reverse("employee_options")).status_code, 403)

    def test_management_reads_everything_but_cannot_edit(self):
        _, e = self.add()
        self.client.force_login(self.boss)
        page = self.client.get(reverse("employee_detail", args=[e.pk]) + "?reveal=1")
        self.assertContains(page, "123456789012")
        self.assertContains(page, "45000.00")
        self.assertEqual(self.client.get(reverse("employee_edit", args=[e.pk])).status_code, 403)

    # --- hidden details ---
    def test_view_user_sees_only_limited_details(self):
        _, e = self.add()
        self.client.force_login(self.viewer)
        page = self.client.get(reverse("employee_detail", args=[e.pk]) + "?reveal=1")
        self.assertContains(page, "Lakshmi Rao")
        self.assertContains(page, "Accountant")
        for secret in ("123456789012", "9012", "ABCDE1234F", "45000", "1992", "Hindu", "Ravi", "9000000000", "12-3", "500072"):
            self.assertNotContains(page, secret)

    def test_view_user_export_has_no_sensitive_columns(self):
        import io
        from openpyxl import load_workbook
        self.add()
        self.client.force_login(self.viewer)
        wb = load_workbook(io.BytesIO(self.client.get(reverse("employee_export")).content))
        header = [c.value for c in wb.active[1]]
        self.assertIn("Employee ID", header)
        for h in ("Aadhaar", "PAN", "Annual salary (INR)", "Date of birth", "Address"):
            self.assertNotIn(h, header)

    def test_manage_export_has_all_columns(self):
        import io
        from openpyxl import load_workbook
        self.add()
        self.client.force_login(self.hr)
        wb = load_workbook(io.BytesIO(self.client.get(reverse("employee_export")).content))
        ws = wb.active
        header = [c.value for c in ws[1]]
        row = dict(zip(header, [c.value for c in ws[2]]))
        self.assertEqual(row["Aadhaar"], "123456789012")
        self.assertEqual(row["PAN"], "ABCDE1234F")
        self.assertEqual(row["Annual salary (INR)"], 45000.0)

    def test_view_user_cannot_open_documents(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        self.client.force_login(self.hr)
        self.client.post(reverse("employee_new"), {
            **self.payload(), "files": SimpleUploadedFile("id.png", self.PNG, "image/png")})
        from .models import EmployeeDocument
        d = EmployeeDocument.objects.get()
        self.assertEqual(self.client.get(reverse("employee_doc", args=[d.pk])).status_code, 200)
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.get(reverse("employee_doc", args=[d.pk])).status_code, 404)

    # --- saving ---
    def test_id_is_made_from_the_work_location_and_counts_up(self):
        _, a = self.add()
        _, b = self.add(first_name="Meera", aadhaar="2222 3333 4444", pan="")
        _, c = self.add(first_name="Sunil", aadhaar="5555 6666 7777", pan="", work_location=self.sec.pk)
        self.assertEqual((a.employee_id, b.employee_id, c.employee_id), ("KKP-E0001", "KKP-E0002", "SEC-E0001"))

    def test_sensitive_values_are_encrypted_in_the_database(self):
        from django.db import connection
        _, e = self.add()
        with connection.cursor() as cur:
            cur.execute("select aadhaar, pan, salary from tickets_employee where id=%s", [e.pk])
            raw = cur.fetchone()
        for v in raw:
            self.assertTrue(v.startswith("enc1:"))
            self.assertNotIn("1234", v)

    def test_bad_and_duplicate_numbers_are_refused(self):
        from .models import Employee
        self.add()
        _, _ = self.add(first_name="Dup", aadhaar="1234 5678 9012", pan="")
        self.assertEqual(Employee.objects.count(), 1)
        self.add(first_name="Short", aadhaar="12345", pan="")
        self.add(first_name="BadPan", aadhaar="9999 8888 7777", pan="ABC")
        self.assertEqual(Employee.objects.count(), 1)

    def test_fake_photo_is_refused(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from .models import Employee
        self.client.force_login(self.hr)
        self.client.post(reverse("employee_new"), {
            **self.payload(), "photo": SimpleUploadedFile("me.png", b"not an image", "image/png")})
        self.assertFalse(Employee.objects.exists())

    # --- never deleted ---
    def test_inactive_instead_of_delete(self):
        _, e = self.add()
        self.client.post(reverse("employee_active", args=[e.pk]), {"reason": "Resigned"})
        e.refresh_from_db()
        self.assertFalse(e.active)
        self.assertEqual(e.inactive_reason, "Resigned")
        row = f'data-href="{reverse("employee_detail", args=[e.pk])}"'
        self.assertNotContains(self.client.get(reverse("employee_list")), row)
        self.assertContains(self.client.get(reverse("employee_list") + "?show=inactive"), row)
        self.client.post(reverse("employee_active", args=[e.pk]))
        e.refresh_from_db()
        self.assertTrue(e.active)

    # --- search and log ---
    def test_search_by_id_and_name(self):
        _, e = self.add()
        self.add(first_name="Meera", aadhaar="2222 3333 4444", pan="")
        self.client.force_login(self.viewer)
        names = lambda r: [x.full_name for x in r.context["page"].object_list]
        self.assertEqual(names(self.client.get(reverse("employee_list") + "?q=KKP-E0001")), ["Lakshmi Rao"])
        self.assertEqual(names(self.client.get(reverse("employee_list") + "?q=meer")), ["Meera Rao"])

    def test_activity_is_logged_without_secret_values(self):
        from .models import EmployeeLog
        _, e = self.add()
        self.client.post(reverse("employee_edit", args=[e.pk]), self.payload(salary="60000", mobile="9111111111"))
        self.client.get(reverse("employee_detail", args=[e.pk]) + "?reveal=1")
        self.client.get(reverse("employee_export"))
        text = " | ".join(EmployeeLog.objects.values_list("text", flat=True))
        self.assertIn("Added the record", text)
        self.assertIn("Salary changed", text)
        self.assertIn("Revealed salary and ID numbers", text)
        self.assertIn("Exported 1 employee record", text)
        for secret in ("60000", "45000", "123456789012", "ABCDE1234F"):
            self.assertNotIn(secret, text)

    def test_dropdown_lists_are_kept_by_managers(self):
        from .models import EmployeeOption
        self.client.force_login(self.hr)
        self.client.post(reverse("employee_options"), {"do": "add", "kind": "department", "name": "Housekeeping"})
        opt = EmployeeOption.objects.get(kind="department", name="Housekeeping")
        self.client.post(reverse("employee_options"), {"do": "toggle", "kind": "department", "id": opt.pk})
        opt.refresh_from_db()
        self.assertFalse(opt.active)

    def test_access_setting_is_saved_from_the_user_form(self):
        self.client.force_login(self.admin)
        self.client.post(reverse("masters_action", args=["users"]), {
            "do": "edit", "id": self.req.pk, "first_name": "Meena", "role": User.REQUESTER,
            "employee_access": "manage", "active": "on"})
        self.req.refresh_from_db()
        self.assertEqual(self.req.employee_access, "manage")

    def test_required_fields_are_marked_with_a_star(self):
        self.client.force_login(self.hr)
        html = self.client.get(reverse("employee_new")).content.decode()
        star = '<span class="bad-text" aria-hidden="true">*</span>'
        for label in ("First name", "Last name", "Gender", "Aadhaar number", "Department", "Position",
                      "Date hired", "Status", "Work location"):
            self.assertIn(f"<span>{label} {star}</span>", html, label)
        self.assertNotIn(f"<span>PAN card number {star}</span>", html)
        self.assertNotIn(f"<span>Annual salary (INR) {star}</span>", html)

    def test_inactive_needs_a_reason(self):
        _, e = self.add()
        self.client.post(reverse("employee_active", args=[e.pk]), {"reason": "   "})
        e.refresh_from_db()
        self.assertTrue(e.active)


class EmployeeImportTests(Base):
    """Excel import of employees: all or nothing, unknown list names refused, same Aadhaar updates, new IDs by location."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from .models import EmployeeOption
        cls.hr = User.objects.create_user("hrimp", password="Demo@12345", role=User.REQUESTER, employee_access="manage")
        cls.viewer = User.objects.create_user("viewimp", password="Demo@12345", role=User.AGENT, employee_access="view")
        o = EmployeeOption.objects
        cls.dept, _ = o.get_or_create(kind="department", name="Accounts")
        cls.pos, _ = o.get_or_create(kind="position", name="Accountant")

    def sheet(self, *rows, headings=None):
        import io
        from openpyxl import Workbook
        from . import employee_import as imp
        wb = Workbook()
        ws = wb.active
        ws.title = "Employees"
        head = headings or [h for h, *_ in imp.COLUMNS]
        ws.append(head)
        for r in rows:
            ws.append([r.get(h, "") for h in head])
        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue()

    def person(self, **kw):
        d = {"First name": "Lakshmi", "Last name": "Rao", "Gender": "female", "Aadhaar number": "123456789012",
             "Department": "accounts", "Position": "Accountant", "Date hired": "01/06/2024",
             "Employment status": "Confirmed", "Work location": "KKP", "Annual salary (INR)": 45000,
             "PAN card number": "ABCDE1234F", "Date of birth": "04/03/1992"}
        d.update(kw)
        return d

    def upload(self, data, confirm=True):
        from django.core.files.uploadedfile import SimpleUploadedFile
        self.client.force_login(self.hr)
        url = reverse("employee_import")
        resp = self.client.post(url, {"step": "check", "file": SimpleUploadedFile("e.xlsx", data)})
        if confirm and resp.context and resp.context.get("plan") is not None and not resp.context["plan"].errors:
            return self.client.post(url, {"step": "import", "token": resp.context["token"]})
        return resp

    def test_only_managers_can_import(self):
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.get(reverse("employee_import")).status_code, 403)
        self.assertEqual(self.client.get(reverse("employee_import_template")).status_code, 403)
        self.client.force_login(self.req)
        self.assertEqual(self.client.get(reverse("employee_import")).status_code, 403)

    def test_template_has_headings_and_lists(self):
        import io
        from openpyxl import load_workbook
        self.client.force_login(self.hr)
        wb = load_workbook(io.BytesIO(self.client.get(reverse("employee_import_template")).content))
        self.assertEqual(wb.sheetnames, ["Employees", "Lists", "Read me"])
        self.assertIn("Aadhaar number *", [c.value for c in wb["Employees"][1]])
        lists = [c.value for c in wb["Lists"][1]]
        self.assertIn("Department", lists)

    def test_imports_new_employees_with_ids_by_location(self):
        from .models import Employee
        data = self.sheet(self.person(),
                          self.person(**{"First name": "Meera", "Aadhaar number": "222233334444", "PAN card number": "",
                                         "Work location": self.sec.code}))
        resp = self.upload(data)
        self.assertEqual(resp.context["done"]["new"], 2)
        ids = sorted(Employee.objects.values_list("employee_id", flat=True))
        self.assertEqual(ids, [f"{self.kkp.code}-E0001", f"{self.sec.code}-E0001"])
        e = Employee.objects.get(first_name="Lakshmi")
        self.assertEqual((e.aadhaar, e.salary, str(e.date_of_birth)), ("123456789012", "45000.00", "1992-03-04"))
        self.assertEqual(e.department, self.dept)

    def test_unknown_department_refuses_the_whole_file(self):
        from .models import Employee
        data = self.sheet(self.person(), self.person(**{"First name": "Bad", "Aadhaar number": "999988887777",
                                                         "PAN card number": "", "Department": "Housekeeping"}))
        resp = self.upload(data)
        plan = resp.context["plan"]
        self.assertEqual(len(plan.errors), 1)
        self.assertIn("not on the list", plan.errors[0].errors[0])
        self.assertEqual(plan.errors[0].number, 3)
        self.assertFalse(Employee.objects.exists())

    def test_same_aadhaar_updates_and_blank_cells_keep_values(self):
        from .models import Employee
        self.upload(self.sheet(self.person()))
        e = Employee.objects.get()
        resp = self.upload(self.sheet({"First name": "Lakshmi", "Last name": "Rao", "Aadhaar number": "123456789012",
                                       "Mobile": "9876500000", "Annual salary (INR)": ""}))
        self.assertEqual(resp.context["done"]["update"], 1)
        e.refresh_from_db()
        self.assertEqual(e.mobile, "9876500000")
        self.assertEqual(e.salary, "45000.00")            # blank cell left the salary alone
        self.assertEqual(Employee.objects.count(), 1)
        self.assertEqual(e.employee_id, f"{self.kkp.code}-E0001")

    def test_rows_that_change_nothing_are_counted_as_up_to_date(self):
        self.upload(self.sheet(self.person()))
        resp = self.upload(self.sheet(self.person()), confirm=False)
        self.assertEqual(resp.context["plan"].same_count, 1)
        self.assertTrue(resp.context["plan"].empty)

    def test_duplicates_and_bad_numbers_in_the_file_are_refused(self):
        from .models import Employee
        data = self.sheet(self.person(), self.person(**{"First name": "Twin"}),
                          self.person(**{"First name": "Short", "Aadhaar number": "12345", "PAN card number": ""}))
        plan = self.upload(data).context["plan"]
        self.assertEqual([r.number for r in plan.errors], [3, 4])
        self.assertTrue(any("row 2" in e for e in plan.errors[0].errors))
        self.assertFalse(Employee.objects.exists())

    def test_missing_column_is_explained(self):
        from . import employee_import as imp
        resp = self.upload(self.sheet(headings=["First name", "Last name"]))
        self.assertContains(self.client.get(reverse("employee_import")), "Import employees from Excel")
        with self.assertRaises(imp.ImportFileError):
            imp.read(self.sheet(headings=["First name", "Last name"]))

    def test_import_is_logged_without_secret_values(self):
        from .models import EmployeeLog
        self.upload(self.sheet(self.person()))
        text = " | ".join(EmployeeLog.objects.values_list("text", flat=True))
        self.assertIn("Added by Excel import", text)
        self.assertIn("Excel import: 1 added, 0 updated, 0 unchanged", text)
        for secret in ("45000", "123456789012", "ABCDE1234F"):
            self.assertNotIn(secret, text)


def consumption_centre(name, code, drop_modalities=(), drop_rows=()):
    """A centre that sends daily entries, with every column and row except the ones named."""
    from .models import ConsumptionCentre, ConsumptionModality, ConsumptionRow
    centre = Centre.objects.create(name=name, code=code, active=True)
    cc = ConsumptionCentre.objects.create(centre=centre)
    cc.modalities.set(ConsumptionModality.objects.exclude(name__in=drop_modalities))
    cc.rows.set(ConsumptionRow.objects.exclude(name__in=drop_rows))
    return centre


class ConsumptionTests(Base):
    """Daily consumption part 1: permissions, one locked entry a day, unlock and fix, totals, export."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from .models import ConsumptionRow
        cls.gen = consumption_centre("KLE General Hospital", "KGH", drop_modalities=("Mammography",))
        cls.can = consumption_centre("KLE Cancer Hospital", "KCH", drop_modalities=("Dexa", "Fluoroscopy"),
                                     drop_rows=("Barium Suspension",))
        cls.hub = consumption_centre("KLE Hubbali Branch", "KHB", drop_modalities=("Mammography",))
        mk = lambda u, perms="", **kw: User.objects.create_user(
            u, password="Demo@12345", role=User.REQUESTER, first_name=u.title(), consumption_access=perms, **kw)
        cls.enter = mk("gen_user", "enter")
        cls.enter.centres.set([cls.gen])
        cls.rep = mk("rep_user", "reports")
        cls.rep_x = mk("rep_export", "reports,export")
        cls.fixer = mk("fixer", "enter,correct")
        cls.plain = mk("plain_user")
        cls.boss = User.objects.create_user("cons_admin", password="Demo@12345", role=User.ADMIN,
                                            is_staff=True, is_superuser=True)
        R = ConsumptionRow.objects
        cls.total = R.get(name="Total Cases")
        cls.body = R.get(section__key="investigation", name="Body Cases")
        cls.mannitol = R.get(name="Mannitol")
        cls.film = R.get(name='8X10"')
        cls.xray = ConsumptionModality.objects.get(name="X-Ray")
        cls.ct = ConsumptionModality.objects.get(name="CT Scan")

    def cell(self, row, mod):
        return f"v_{row.pk}_{mod.pk}"

    def post_entry(self, user, centre=None, day=None, **cells):
        self.client.force_login(user)
        data = {"centre": (centre or self.gen).pk, "date": (day or timezone.localdate()).isoformat()}
        data.update(cells)
        return self.client.post(reverse("consumption_entry"), data)

    def good(self, **kw):
        d = {self.cell(self.total, self.xray): "10", self.cell(self.body, self.xray): "4",
             self.cell(self.total, self.ct): "5", self.cell(self.mannitol, self.ct): "120.5",
             self.cell(self.film, self.xray): "8"}
        d.update(kw)
        return d

    # --- layout ---
    def test_no_centre_comes_ready_made(self):
        self.assertEqual(set(ConsumptionCentre.objects.values_list("centre__code", flat=True)), {"KGH", "KCH", "KHB"})
        self.assertEqual(Centre.objects.filter(name__startswith="KLE").count(), 3)    # only the three made above

    def test_centre_layouts_differ(self):
        gen, can = ConsumptionCentre.objects.get(centre=self.gen), ConsumptionCentre.objects.get(centre=self.can)
        self.assertIn("Barium Suspension", [r.name for r in gen.rows.all()])
        self.assertNotIn("Barium Suspension", [r.name for r in can.rows.all()])
        self.assertIn("Dexa", [m.name for m in gen.modalities.all()])
        self.assertIn("Mammography", [m.name for m in can.modalities.all()])

    def test_admin_adds_a_centre_from_the_list_and_can_remove_it_until_it_is_used(self):
        new = Centre.objects.create(name="New Scan Centre", code="NSC", active=True)
        self.client.force_login(self.boss)
        resp = self.client.get(reverse("consumption_setup"))
        self.assertIn(new, list(resp.context["free_centres"]))
        self.client.post(reverse("consumption_setup"), {"do": "add_centre", "centre": new.pk})
        cc = ConsumptionCentre.objects.get(centre=new)
        self.assertEqual(cc.modalities.count(), ConsumptionModality.objects.filter(active=True).count())
        self.assertNotIn(new, list(self.client.get(reverse("consumption_setup")).context["free_centres"]))
        self.client.post(reverse("consumption_setup"), {"do": "remove_centre", "id": cc.pk})
        self.assertFalse(ConsumptionCentre.objects.filter(centre=new).exists())
        self.assertTrue(Centre.objects.filter(pk=new.pk).exists())                     # still a centre in DiagTrack
        self.assertIn(new, list(self.client.get(reverse("consumption_setup")).context["free_centres"]))

    def test_a_centre_with_entries_cannot_be_removed(self):
        self.post_entry(self.enter, **self.good())
        cc = ConsumptionCentre.objects.get(centre=self.gen)
        self.client.force_login(self.boss)
        self.client.post(reverse("consumption_setup"), {"do": "remove_centre", "id": cc.pk})
        self.assertTrue(ConsumptionCentre.objects.filter(pk=cc.pk).exists())
        self.client.force_login(self.fixer)
        self.assertEqual(self.client.post(reverse("consumption_setup"), {"do": "remove_centre", "id": cc.pk}).status_code, 403)

    # --- access ---
    def test_people_without_permission_cannot_open_the_module(self):
        self.client.force_login(self.plain)
        for name in ("consumption_home", "consumption_entry", "consumption_list", "consumption_reports",
                     "consumption_log", "consumption_setup"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 403, name)

    def test_report_only_user_cannot_enter_or_export(self):
        self.client.force_login(self.rep)
        self.assertEqual(self.client.get(reverse("consumption_reports")).status_code, 200)
        self.assertEqual(self.client.get(reverse("consumption_entry")).status_code, 404)
        self.assertEqual(self.client.get(reverse("consumption_export")).status_code, 403)

    def test_only_administrators_open_setup(self):
        self.client.force_login(self.fixer)
        self.assertEqual(self.client.get(reverse("consumption_setup")).status_code, 403)
        self.client.force_login(self.boss)
        self.assertEqual(self.client.get(reverse("consumption_setup")).status_code, 200)

    # --- entering ---
    def test_submit_saves_a_locked_entry_with_only_the_figures_typed(self):
        resp = self.post_entry(self.enter, **self.good())
        e = ConsumptionEntry.objects.get()
        self.assertRedirects(resp, reverse("consumption_detail", args=[e.pk]))
        self.assertEqual((e.centre, e.status, e.submitted_by), (self.gen, "locked", self.enter))
        self.assertEqual(e.values.count(), 5)
        self.assertEqual(e.values.get(row=self.mannitol, modality=self.ct).value, Decimal("120.50"))

    def test_second_submission_for_the_same_day_does_not_overwrite_a_locked_entry(self):
        self.post_entry(self.enter, **self.good())
        resp = self.post_entry(self.enter, **self.good(**{self.cell(self.total, self.xray): "99"}))
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(ConsumptionEntry.objects.count(), 1)
        self.assertEqual(ConsumptionValue.objects.get(row=self.total, modality=self.xray).value, 10)

    def test_centre_user_cannot_enter_for_another_centre(self):
        resp = self.post_entry(self.enter, centre=self.can, **self.good())
        self.assertEqual(resp.status_code, 403)
        self.assertFalse(ConsumptionEntry.objects.exists())

    def test_bad_figures_are_refused(self):
        for bad in ({self.cell(self.body, self.xray): "11"},          # body cases more than total cases
                    {self.cell(self.total, self.xray): "-1"},
                    {self.cell(self.mannitol, self.ct): "999999"},
                    {self.cell(self.total, self.xray): "abc"}):
            resp = self.post_entry(self.enter, **self.good(**bad))
            self.assertEqual(resp.status_code, 200, bad)
            self.assertTrue(resp.context["problems"], bad)
        self.assertFalse(ConsumptionEntry.objects.exists())

    def test_future_date_is_refused(self):
        self.post_entry(self.enter, day=timezone.localdate() + timedelta(days=1), **self.good())
        self.assertEqual(ConsumptionEntry.objects.get().date, timezone.localdate())

    # --- unlock, fix, lock again ---
    def test_unlock_then_the_centre_fixes_it_and_it_locks_again(self):
        self.post_entry(self.enter, **self.good())
        e = ConsumptionEntry.objects.get()
        self.client.force_login(self.enter)
        self.assertEqual(self.client.post(reverse("consumption_lock", args=[e.pk])).status_code, 403)
        self.client.force_login(self.fixer)
        self.client.post(reverse("consumption_lock", args=[e.pk]))
        e.refresh_from_db()
        self.assertEqual(e.status, "unlocked")
        self.post_entry(self.enter, **self.good(**{self.cell(self.total, self.xray): "12"}))
        e.refresh_from_db()
        self.assertEqual(e.status, "locked")
        self.assertEqual(e.values.get(row=self.total, modality=self.xray).value, 12)
        actions = list(ConsumptionLog.objects.filter(entry=e).values_list("action", flat=True))
        self.assertEqual(sorted(actions), ["Saved after unlock", "Submitted", "Unlocked"])

    def test_locked_entry_cannot_be_opened_for_editing_by_the_centre(self):
        self.post_entry(self.enter, **self.good())
        self.client.force_login(self.enter)
        e = ConsumptionEntry.objects.get()
        resp = self.client.get(reverse("consumption_entry") + f"?centre={self.gen.pk}&date={e.date}")
        self.assertRedirects(resp, reverse("consumption_detail", args=[e.pk]))

    def test_corrector_can_edit_a_locked_entry_and_it_stays_locked(self):
        self.post_entry(self.enter, **self.good())
        self.post_entry(self.fixer, **self.good(**{self.cell(self.total, self.xray): "20"}))
        e = ConsumptionEntry.objects.get()
        self.assertEqual((e.status, e.values.get(row=self.total, modality=self.xray).value), ("locked", 20))
        self.assertTrue(ConsumptionLog.objects.filter(entry=e, action="Edited").exists())

    def test_only_correctors_delete_and_it_is_logged(self):
        self.post_entry(self.enter, **self.good())
        e = ConsumptionEntry.objects.get()
        self.client.force_login(self.enter)
        self.assertEqual(self.client.post(reverse("consumption_delete", args=[e.pk])).status_code, 403)
        self.client.force_login(self.fixer)
        self.client.post(reverse("consumption_delete", args=[e.pk]))
        self.assertFalse(ConsumptionEntry.objects.exists())
        self.assertTrue(ConsumptionLog.objects.filter(action="Deleted").exists())

    def test_centre_user_cannot_see_another_centres_entry(self):
        self.post_entry(self.fixer, centre=self.can, **{self.cell(self.total, self.xray): "3"})
        e = ConsumptionEntry.objects.get(centre=self.can)
        self.client.force_login(self.enter)
        self.assertEqual(self.client.get(reverse("consumption_detail", args=[e.pk])).status_code, 404)

    # --- dashboard ---
    def test_dashboard_counts_centres_still_to_submit(self):
        self.client.force_login(self.fixer)
        self.assertEqual(self.client.get(reverse("consumption_home")).context["n_pending"], 3)
        self.post_entry(self.fixer, **self.good())
        ctx = self.client.get(reverse("consumption_home")).context
        self.assertEqual((ctx["n_done"], ctx["n_pending"]), (1, 2))

    # --- reports ---
    def test_report_totals_count_only_rows_that_count(self):
        day = timezone.localdate()
        self.post_entry(self.enter, **self.good())
        self.client.force_login(self.rep)
        resp = self.client.get(reverse("consumption_reports") + f"?centre={self.gen.pk}&period=daily&date={day}")
        report = resp.context["report"]
        inv = next(b for b in report["blocks"] if b["section"].key == "investigation")
        self.assertEqual(inv["grand"], 15)           # 10 + 5 total cases; body cases (4) are part of them
        kp = {k["title"]: k["value"] for k in report["kpis"]}
        self.assertEqual(kp["Films Usage"], 8)
        self.assertEqual(kp["Contrast Used"], Decimal("120.50"))

    def test_weekly_period_runs_sunday_to_saturday(self):
        from .views_consumption import _period
        kind, start, end, _ = _period({"period": "weekly", "date": "2026-12-19"})   # a Saturday
        self.assertEqual((start.isoformat(), end.isoformat()), ("2026-12-13", "2026-12-19"))
        kind, start, end, _ = _period({"period": "monthly", "date": "2026-02-10"})
        self.assertEqual((start.isoformat(), end.isoformat()), ("2026-02-01", "2026-02-28"))

    def test_export_needs_the_export_permission_and_has_totals_and_detail(self):
        import io
        from openpyxl import load_workbook
        self.post_entry(self.enter, **self.good())
        self.client.force_login(self.rep_x)
        resp = self.client.get(reverse("consumption_export") + f"?centre={self.gen.pk}&period=daily")
        wb = load_workbook(io.BytesIO(resp.content))
        self.assertEqual(wb.sheetnames, ["Totals", "Daily detail"])
        self.assertEqual(wb["Daily detail"].max_row, 6)      # header + 5 figures
        self.assertTrue(ConsumptionLog.objects.filter(action="Exported").exists())

    # --- user form ---
    def test_permissions_are_saved_from_the_user_form(self):
        self.client.force_login(self.boss)
        self.client.post(reverse("masters_action", args=["users"]), {
            "do": "edit", "id": self.plain.pk, "first_name": "Plain", "role": User.REQUESTER, "active": "on",
            "consumption_form": "1", "consumption_access": ["enter", "export", "nonsense"]})
        self.plain.refresh_from_db()
        self.assertEqual(self.plain.consumption_access, "enter,export")
        self.client.post(reverse("masters_action", args=["users"]), {
            "do": "edit", "id": self.plain.pk, "first_name": "Plain", "role": User.REQUESTER, "active": "on"})
        self.plain.refresh_from_db()
        self.assertEqual(self.plain.consumption_access, "enter,export")   # form without the group changes nothing

    def test_every_page_renders(self):
        self.post_entry(self.fixer, **self.good())
        e = ConsumptionEntry.objects.get()
        self.client.force_login(self.fixer)
        pages = [reverse("consumption_home"), reverse("consumption_entry"),
                 reverse("consumption_entry") + f"?centre={self.can.pk}",
                 reverse("consumption_list"), reverse("consumption_detail", args=[e.pk]),
                 reverse("consumption_log")]
        for url in pages:
            self.assertEqual(self.client.get(url).status_code, 200, url)
        self.client.force_login(self.rep)
        for url in (reverse("consumption_reports") + "?period=monthly",
                    reverse("consumption_reports") + f"?period=custom&from=2026-01-01&to=2026-12-31&centre={self.gen.pk}"):
            self.assertEqual(self.client.get(url).status_code, 200, url)
        self.client.force_login(self.fixer)
        page = self.client.get(reverse("consumption_entry") + f"?centre={self.gen.pk}")
        self.assertContains(page, 'name="v_')
        self.assertContains(page, "Barium Suspension")
        self.assertNotContains(self.client.get(reverse("consumption_entry") + f"?centre={self.can.pk}"), "Barium Suspension")
        self.client.force_login(self.boss)
        self.assertEqual(self.client.get(reverse("consumption_setup")).status_code, 200)
        self.assertContains(self.client.get(reverse("masters_hub") + "?tab=users"), "Daily consumption permissions")


class StockTests(Base):
    """Daily consumption part 2: ledger, issue, automatic deduction with reversal, warnings, who sees what."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from .models import ConsumptionRow, StockItem, StockMove
        cls.gen = consumption_centre("KLE General Hospital", "KGH", drop_modalities=("Mammography",))
        cls.can = consumption_centre("KLE Cancer Hospital", "KCH", drop_modalities=("Dexa", "Fluoroscopy"),
                                     drop_rows=("Barium Suspension",))
        cls.hub = consumption_centre("KLE Hubbali Branch", "KHB", drop_modalities=("Mammography",))
        mk = lambda u, perms="", **kw: User.objects.create_user(
            u, password="Demo@12345", role=User.REQUESTER, first_name=u.title(), consumption_access=perms, **kw)
        cls.stocker = mk("stocker", "stock_manage")
        cls.seer = mk("seer", "stock_view")
        cls.entrant = mk("entrant", "enter")
        cls.entrant.centres.set([cls.gen])
        cls.fixer = mk("fixer2", "enter,correct")
        cls.nobody = mk("nobody")
        cls.item = StockItem.objects.get(name="Mannitol")
        cls.film = StockItem.objects.get(name='8X10"')
        R = ConsumptionRow.objects
        cls.row = R.get(name="Mannitol")
        cls.ct = ConsumptionModality.objects.get(name="CT Scan")
        cls.xray = ConsumptionModality.objects.get(name="X-Ray")
        cls.Move = StockMove

    def move(self, user, form, **data):
        self.client.force_login(user)
        base = {"date": timezone.localdate().isoformat()}
        base.update(data)
        return self.client.post(reverse("stock_move", args=[form]), base)

    def bal(self, item, centre=None):
        from . import stock
        return stock.balances().get((item.pk, centre.pk if centre else None), Decimal(0))

    def entry(self, user, mannitol_ct="100", mannitol_x="", **extra):
        self.client.force_login(user)
        data = {"centre": self.gen.pk, "date": timezone.localdate().isoformat(),
                f"v_{self.row.pk}_{self.ct.pk}": mannitol_ct, f"v_{self.row.pk}_{self.xray.pk}": mannitol_x}
        data.update(extra)
        return self.client.post(reverse("consumption_entry"), data, follow=True)

    def stock_up(self, ho="5000", to_gen="2000"):
        self.move(self.stocker, "in", item=self.item.pk, qty=ho)
        self.move(self.stocker, "issue", item=self.item.pk, qty=to_gen, centre=self.gen.pk)

    # --- seeds ---
    def test_items_and_row_links_are_seeded(self):
        from .models import StockItem
        self.assertEqual(StockItem.objects.count(), 10)
        self.assertEqual(self.row.stock_item, self.item)
        from .models import ConsumptionRow
        self.assertFalse(ConsumptionRow.objects.get(name="Total Cases").stock_item)

    # --- ledger ---
    def test_receive_and_issue_move_stock_between_head_office_and_centre(self):
        self.stock_up()
        self.assertEqual(self.bal(self.item), 3000)
        self.assertEqual(self.bal(self.item, self.gen), 2000)
        self.assertEqual(self.bal(self.item, self.can), 0)

    def test_opening_balance_and_correction(self):
        self.move(self.stocker, "opening", item=self.item.pk, qty="800", centre="ho")
        self.move(self.stocker, "opening", item=self.item.pk, qty="300", centre=self.can.pk)
        self.assertEqual((self.bal(self.item), self.bal(self.item, self.can)), (800, 300))
        resp = self.move(self.stocker, "adjust", item=self.item.pk, qty="-50", centre=self.can.pk)
        self.assertEqual(resp.status_code, 200)                                  # reason is required
        self.move(self.stocker, "adjust", item=self.item.pk, qty="-50", centre=self.can.pk, notes="Spilt")
        self.assertEqual(self.bal(self.item, self.can), 250)

    def test_bad_quantities_dates_and_places_are_refused(self):
        from .models import StockMove
        for data in ({"qty": "0"}, {"qty": "-5"}, {"qty": "abc"}, {"qty": "99999999999"},
                     {"qty": "5", "date": (timezone.localdate() + timedelta(days=2)).isoformat()}):
            self.move(self.stocker, "in", item=self.item.pk, **data)
        self.move(self.stocker, "issue", item=self.item.pk, qty="5")             # no centre chosen
        self.assertFalse(StockMove.objects.exists())

    def test_issue_beyond_head_office_stock_warns_but_saves(self):
        self.client.force_login(self.stocker)
        resp = self.client.post(reverse("stock_move", args=["issue"]), {
            "item": self.item.pk, "qty": "10", "centre": self.gen.pk, "date": timezone.localdate().isoformat()},
            follow=True)
        self.assertEqual(self.bal(self.item), -10)
        self.assertTrue(any("Head Office is now" in str(m) for m in resp.context["messages"]))

    # --- daily entries use stock ---
    def test_daily_entry_deducts_the_total_of_all_columns(self):
        self.stock_up()
        self.entry(self.entrant, mannitol_ct="100", mannitol_x="20.5")
        self.assertEqual(self.bal(self.item, self.gen), Decimal("1879.50"))
        self.assertEqual(self.bal(self.item), 3000)

    def test_correcting_an_entry_does_not_deduct_twice(self):
        self.stock_up()
        self.entry(self.entrant, mannitol_ct="100")
        self.entry(self.fixer, mannitol_ct="300")                                 # corrector edits the locked entry
        self.assertEqual(self.bal(self.item, self.gen), 1700)
        self.assertEqual(self.Move.objects.filter(kind="consumed").count(), 1)

    def test_deleting_an_entry_puts_the_stock_back(self):
        self.stock_up()
        self.entry(self.entrant, mannitol_ct="250")
        e = ConsumptionEntry.objects.get()
        self.client.force_login(self.fixer)
        self.client.post(reverse("consumption_delete", args=[e.pk]))
        self.assertEqual(self.bal(self.item, self.gen), 2000)

    def test_entry_with_no_stock_saves_with_a_warning(self):
        resp = self.entry(self.entrant, mannitol_ct="100")
        self.assertEqual(ConsumptionEntry.objects.count(), 1)
        self.assertEqual(self.bal(self.item, self.gen), -100)
        self.assertTrue(any("Mannitol at KLE General Hospital is now" in str(m) for m in resp.context["messages"]))

    def test_reorder_level_warning(self):
        self.item.reorder_level = Decimal("500")
        self.item.save()
        self.stock_up(ho="5000", to_gen="550")
        resp = self.entry(self.entrant, mannitol_ct="100")
        self.assertTrue(any("is low" in str(m) for m in resp.context["messages"]))

    def test_items_without_a_stock_item_are_not_deducted(self):
        from .models import ConsumptionRow
        total = ConsumptionRow.objects.get(name="Total Cases")
        self.entry(self.entrant, mannitol_ct="", **{f"v_{total.pk}_{self.xray.pk}": "9"})
        self.assertFalse(self.Move.objects.exists())

    # --- who sees what ---
    def test_centre_users_see_only_their_own_centres_stock(self):
        self.stock_up()
        self.client.force_login(self.entrant)
        resp = self.client.get(reverse("stock_overview"))
        self.assertEqual([c["label"] for c in resp.context["cols"]], ["KLE General Hospital"])
        self.assertFalse(resp.context["has_ho"])
        self.assertEqual(self.client.get(reverse("stock_move", args=["in"])).status_code, 403)
        hist = self.client.get(reverse("stock_history"))
        self.assertEqual({m.kind for m in hist.context["page"].object_list}, {"issue"})

    def test_stock_viewers_see_everything_but_cannot_change_it(self):
        self.stock_up()
        self.client.force_login(self.seer)
        resp = self.client.get(reverse("stock_overview"))
        self.assertEqual(len(resp.context["cols"]), 4)                             # Head Office + 3 centres
        self.assertEqual(self.client.get(reverse("stock_move", args=["in"])).status_code, 403)
        self.assertEqual(self.client.get(reverse("stock_items")).status_code, 403)
        self.assertEqual(self.client.get(reverse("consumption_home")).status_code, 302)   # stock only: goes to stock

    def test_people_without_stock_or_entry_permission_are_refused(self):
        self.client.force_login(self.nobody)
        self.assertEqual(self.client.get(reverse("stock_overview")).status_code, 403)
        self.assertEqual(self.client.get(reverse("stock_history")).status_code, 403)

    # --- items and setup ---
    def test_items_can_be_added_and_changed(self):
        from .models import StockItem
        self.client.force_login(self.stocker)
        self.client.post(reverse("stock_items"), {"do": "add", "name": "Iohexol", "unit": "ml", "category": "Contrast Agent",
                                                  "reorder_level": "200"})
        it = StockItem.objects.get(name="Iohexol")
        self.assertEqual(it.reorder_level, 200)
        self.client.post(reverse("stock_items"), {"do": "edit", "id": it.pk, "name": "Iohexol 350", "unit": "ml",
                                                  "category": "Contrast Agent", "reorder_level": ""})
        it.refresh_from_db()
        self.assertEqual((it.name, it.reorder_level, it.active), ("Iohexol 350", None, False))

    def test_admin_can_tie_a_form_row_to_a_stock_item(self):
        from .models import ConsumptionRow
        admin = User.objects.create_user("stockadmin", password="Demo@12345", role=User.ADMIN, is_staff=True,
                                         is_superuser=True)
        self.client.force_login(admin)
        sec = self.row.section
        data = {"do": "section", "id": sec.pk, "unit": "ml"}
        for r in sec.rows.all():
            data[f"active_{r.pk}"] = data[f"counts_{r.pk}"] = "on"
            data[f"item_{r.pk}"] = ""
        data[f"item_{self.row.pk}"] = self.film.pk
        self.client.post(reverse("consumption_setup"), data)
        self.row.refresh_from_db()
        self.assertEqual(self.row.stock_item, self.film)
        self.assertEqual(ConsumptionRow.objects.get(name="Vivehexol 350mg").stock_item, None)

    def test_stock_pages_render(self):
        self.stock_up()
        self.entry(self.entrant, mannitol_ct="10")
        self.client.force_login(self.stocker)
        for url in (reverse("stock_overview"), reverse("stock_history"), reverse("stock_items"),
                    *[reverse("stock_move", args=[f]) for f in ("in", "issue", "opening", "adjust")]):
            self.assertEqual(self.client.get(url).status_code, 200, url)


class LetterTests(Base):
    """HR letters: which template is offered, issuing with reference numbers, PDF and Word, stored copies, access."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from .models import Employee, EmployeeOption, LetterSetup, LetterTemplate
        mk = lambda u, **kw: User.objects.create_user(u, password="Demo@12345", role=kw.pop("role", User.REQUESTER),
                                                      first_name=u.title(), **kw)
        cls.hr = mk("lhr", employee_access="manage")
        cls.boss = mk("lboss", role=User.MANAGEMENT, employee_access="view")
        cls.viewer = mk("lview", employee_access="view")
        cls.nobody = mk("lnone")
        o = EmployeeOption.objects
        cls.dept, _ = o.get_or_create(kind="department", name="Accounts")
        cls.pos, _ = o.get_or_create(kind="position", name="Accountant")
        cls.st = {n: o.get(kind="status", name=n) for n in ("Probation", "Confirmed", "Notice period")}
        cls.ty = {n: o.get(kind="type", name=n) for n in ("Full-time", "Intern", "Contract")}
        cls.emp = Employee.objects.create(
            employee_id=Employee.next_id(cls.kkp), first_name="Lakshmi", last_name="Rao", gender="Female",
            department=cls.dept, position=cls.pos, date_hired=date(2026, 6, 1), status=cls.st["Probation"],
            employee_type=cls.ty["Full-time"], work_location=cls.kkp, salary="600000.00", aadhaar="123456789012",
            house="12-3", city="Hyderabad", pin_code="500072")
        s = LetterSetup.get()
        s.signatory_name, s.signatory_designation = "Dr. A. Kumar", "Managing Director"
        s.address, s.footer = "Registered office, Hyderabad", "CIN U00000TG2000PLC000000"
        s.save()
        cls.LT, cls.Letter = LetterTemplate, None

    def form(self, **kw):
        d = {"template": self.LT.objects.get(sample_key="appointment").pk, "letter_date": "2026-06-01", "ctc": "600000",
             "f_reporting_to": "the Accounts Manager", "f_probation_months": "6", "f_notice_days": "30",
             "f_working_hours": "9 am to 6 pm", "bk_name": ["Basic", "HRA", "Special Allowance"],
             "bk_amt": ["300000", "120000", "180000"], "action": "preview"}
        d.update(kw)
        return d

    def go(self, user, kind="appointment", emp=None, **kw):
        self.client.force_login(user)
        return self.client.post(reverse("letter_new", args=[(emp or self.emp).pk, kind]), self.form(**kw))

    # --- numbers ---
    def test_indian_grouping_and_words(self):
        from . import letters as L
        self.assertEqual(L.inr(600000), "6,00,000")
        self.assertEqual(L.inr(12345678), "1,23,45,678")
        self.assertEqual(L.inr(999), "999")
        self.assertEqual(L.words(650000), "Rupees Six Lakh Fifty Thousand Only")
        self.assertEqual(L.words(12000000), "Rupees One Crore Twenty Lakh Only")
        self.assertEqual(L.money("Rs. 6,00,000/-"), 600000)

    def test_default_breakup_uses_percentages_and_the_balance(self):
        from . import letters as L
        rows = L.default_breakup(L.parse_components("Basic | 50\nHRA | 20\nSpecial |"), Decimal(600000))
        self.assertEqual([(n, int(a)) for n, a in rows], [("Basic", 300000), ("HRA", 120000), ("Special", 180000)])

    # --- which template is offered ---
    def test_templates_follow_type_and_status(self):
        from .views_letters import available_kinds, matching
        kinds = {k for k, _, _ in available_kinds(self.emp)}
        self.assertEqual(kinds, {"appointment", "confirmation"})                 # on probation
        self.assertEqual([t.name for t in matching(self.emp, "appointment")], ["Appointment: general"])
        intern = type(self.emp).objects.get(pk=self.emp.pk)
        intern.employee_type = self.ty["Intern"]
        self.assertEqual([t.name for t in matching(intern, "appointment")], ["Appointment: intern", "Appointment: general"])
        intern.status = self.st["Notice period"]
        self.assertEqual({k for k, _, _ in available_kinds(intern)}, {"experience", "relieving"})
        intern.active = False
        self.assertEqual({k for k, _, _ in available_kinds(intern)}, {"experience", "relieving"})
        intern.status = self.st["Confirmed"]
        self.assertFalse([k for k, _, _ in available_kinds(intern) if k in ("experience", "relieving")])

    # --- access ---
    def test_only_managers_generate_or_edit(self):
        for user in (self.viewer, self.boss, self.nobody):
            self.client.force_login(user)
            self.assertEqual(self.client.get(reverse("letter_new", args=[self.emp.pk, "appointment"])).status_code, 403)
            self.assertEqual(self.client.get(reverse("letter_templates")).status_code, 403)
            self.assertEqual(self.client.get(reverse("letter_setup")).status_code, 403)

    # --- generating ---
    def test_preview_shows_the_letter_and_issues_nothing(self):
        resp = self.go(self.hr)
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.context["errors"])
        self.assertContains(resp, "Lakshmi Rao")
        self.assertContains(resp, "Rupees Six Lakh Only")
        self.assertContains(resp, "6,00,000")
        self.assertFalse(EmployeeLetter.objects.exists())

    def test_issue_stores_the_letter_with_pdf_and_word(self):
        import io
        from docx import Document
        resp = self.go(self.hr, action="issue")
        self.assertEqual(resp.status_code, 302)
        letter = EmployeeLetter.objects.get()
        self.assertEqual(letter.reference, "KKP/APT/2026/0001")
        self.assertEqual((letter.kind, letter.issued_by, letter.annual_ctc), ("appointment", self.hr, 600000))
        self.assertIn("Dear Ms. Lakshmi Rao", letter.body)
        pdf = letter.pdf.open("rb").read()
        self.assertTrue(pdf.startswith(b"%PDF") and len(pdf) > 2000)
        doc = Document(io.BytesIO(letter.docx.open("rb").read()))
        text = "\n".join(p.text for p in doc.paragraphs)
        self.assertIn("KKP/APT/2026/0001", text)
        self.assertIn("Lakshmi Rao", text)
        self.assertIn("Dr. A. Kumar", text)
        table = [[c.text for c in r.cells] for r in doc.tables[0].rows]
        self.assertEqual(table[-1], ["Total", "6,00,000", "50,000"])
        self.assertTrue(ConsumptionLog.objects.count() == 0)                     # unrelated log untouched

    def test_second_letter_gets_the_next_number_and_other_kinds_their_own(self):
        self.go(self.hr, action="issue")
        self.go(self.hr, action="issue")
        refs = sorted(EmployeeLetter.objects.values_list("reference", flat=True))
        self.assertEqual(refs, ["KKP/APT/2026/0001", "KKP/APT/2026/0002"])
        self.client.force_login(self.hr)
        self.client.post(reverse("letter_new", args=[self.emp.pk, "confirmation"]), {
            "letter_date": "2026-12-01", "f_confirmation_date": "2026-12-01", "action": "issue",
            "template": self.LT.objects.get(sample_key="confirmation").pk})
        self.assertTrue(EmployeeLetter.objects.filter(reference="KKP/CNF/2026/0001").exists())

    def test_breakup_must_add_up_and_can_be_recalculated(self):
        resp = self.go(self.hr, bk_amt=["300000", "120000", "100000"])
        self.assertTrue(any("adds up to" in e for e in resp.context["errors"]))
        self.assertFalse(EmployeeLetter.objects.exists())
        resp = self.go(self.hr, action="recalc", ctc="800000", bk_amt=["1", "2", "3"])
        self.assertEqual([r[1] for r in resp.context["state"]["breakup"]], ["400000", "160000", "240000"])

    def test_missing_details_stop_the_letter(self):
        from .models import LetterSetup
        s = LetterSetup.get()
        s.signatory_name = ""
        s.save()
        resp = self.go(self.hr, action="issue")
        self.assertTrue(any("signatory" in e for e in resp.context["errors"]))
        s.signatory_name = "Dr. A. Kumar"
        s.save()
        resp = self.go(self.hr, f_reporting_to="", action="issue")
        self.assertTrue(any("Reporting to" in e for e in resp.context["errors"]))
        resp = self.go(self.hr, f_probation_months="0", action="issue")
        self.assertTrue(resp.context["errors"])
        self.assertFalse(EmployeeLetter.objects.exists())

    def test_employee_with_no_address_is_told_to_fill_it_in(self):
        t = self.LT.objects.get(sample_key="appointment")
        t.body = t.body + "\n\nAddress: {{address}}"
        t.save()
        self.emp.house = self.emp.city = self.emp.pin_code = ""
        self.emp.save()
        resp = self.go(self.hr)
        self.assertTrue(any("Home address" in e for e in resp.context["errors"]))

    # --- keeping and retrieving ---
    def test_issued_letter_does_not_change_when_the_record_changes(self):
        self.go(self.hr, action="issue")
        letter = EmployeeLetter.objects.get()
        before = letter.body
        self.emp.salary = "900000.00"
        self.emp.first_name = "Changed"
        self.emp.save()
        self.client.force_login(self.hr)
        self.client.get(reverse("letter_download", args=[letter.pk, "pdf"]))
        letter.refresh_from_db()
        self.assertEqual(letter.body, before)
        self.assertIn("Lakshmi", letter.body)

    def test_download_is_for_people_who_can_see_everything_and_is_logged(self):
        from .models import EmployeeLog
        self.go(self.hr, action="issue")
        letter = EmployeeLetter.objects.get()
        for user, code in ((self.hr, 200), (self.boss, 200), (self.viewer, 403), (self.nobody, 403)):
            self.client.force_login(user)
            self.assertEqual(self.client.get(reverse("letter_download", args=[letter.pk, "docx"])).status_code, code)
        self.assertEqual(self.client.get(reverse("letter_download", args=[letter.pk, "exe"])).status_code, 403)
        self.client.force_login(self.hr)
        self.assertEqual(self.client.get(reverse("letter_download", args=[letter.pk, "exe"])).status_code, 404)
        self.assertTrue(EmployeeLog.objects.filter(text__startswith="Downloaded appointment letter").exists())

    def test_missing_file_is_made_again_from_the_saved_text(self):
        self.go(self.hr, action="issue")
        letter = EmployeeLetter.objects.get()
        letter.pdf.storage.delete(letter.pdf.name)
        self.client.force_login(self.hr)
        resp = self.client.get(reverse("letter_download", args=[letter.pk, "pdf"]))
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(b"".join(resp.streaming_content).startswith(b"%PDF"))

    def test_void_needs_a_reason_and_keeps_the_letter(self):
        self.go(self.hr, action="issue")
        letter = EmployeeLetter.objects.get()
        self.client.force_login(self.hr)
        self.client.post(reverse("letter_void", args=[letter.pk]), {"reason": " "})
        letter.refresh_from_db()
        self.assertFalse(letter.voided)
        self.client.post(reverse("letter_void", args=[letter.pk]), {"reason": "Wrong salary"})
        letter.refresh_from_db()
        self.assertTrue(letter.voided)
        self.assertEqual(EmployeeLetter.objects.count(), 1)
        self.assertContains(self.client.get(reverse("employee_detail", args=[self.emp.pk])), "Voided")

    def test_employee_page_shows_letters_to_the_right_people(self):
        self.go(self.hr, action="issue")
        url = reverse("employee_detail", args=[self.emp.pk])
        self.client.force_login(self.hr)
        page = self.client.get(url)
        self.assertContains(page, "Appointment letter")
        self.assertContains(page, "KKP/APT/2026/0001")
        self.client.force_login(self.boss)
        page = self.client.get(url)
        self.assertContains(page, "KKP/APT/2026/0001")
        self.assertNotContains(page, reverse("letter_new", args=[self.emp.pk, "appointment"]))
        self.client.force_login(self.viewer)
        self.assertNotContains(self.client.get(url), "KKP/APT")

    # --- templates and setup ---
    def test_template_with_unknown_placeholder_is_refused(self):
        self.client.force_login(self.hr)
        t = self.LT.objects.get(sample_key="confirmation")
        data = {"name": t.name, "subject": t.subject, "body": t.body + "\n{{salary_slip}}", "action": "save", "active": "on"}
        resp = self.client.post(reverse("letter_template_edit", args=[t.pk]), data)
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(any("salary_slip" in e for e in resp.context["errors"]))
        t.refresh_from_db()
        self.assertNotIn("salary_slip", t.body)
        resp = self.client.post(reverse("letter_template_edit", args=[t.pk]), data | {"body": "Dear {{name}}, effective {{confirmation_date}}."})
        self.assertEqual(resp.status_code, 302)
        t.refresh_from_db()
        self.assertEqual(t.body, "Dear {{name}}, effective {{confirmation_date}}.")

    def test_a_placeholder_from_another_kind_is_refused(self):
        self.client.force_login(self.hr)
        resp = self.client.post(reverse("letter_template_new"), {
            "kind": "confirmation", "name": "Mine", "subject": "Confirmed", "body": "Notice {{notice_days}} days",
            "action": "save", "active": "on"})
        self.assertTrue(any("notice_days" in e for e in resp.context["errors"]))
        self.assertFalse(self.LT.objects.filter(name="Mine").exists())

    def test_new_template_and_restore_the_sample(self):
        self.client.force_login(self.hr)
        self.client.post(reverse("letter_template_new"), {
            "kind": "experience", "name": "Short experience", "subject": "Experience", "action": "save",
            "body": "Worked as {{position}} until {{last_working_day}}.", "active": "on", "include_inactive": "on"})
        self.assertTrue(self.LT.objects.filter(name="Short experience").exists())
        t = self.LT.objects.get(sample_key="confirmation")
        original = t.body
        t.body = "changed"
        t.save()
        self.client.post(reverse("letter_template_edit", args=[t.pk]), {"action": "restore"})
        t.refresh_from_db()
        self.assertEqual(t.body, original)

    def test_samples_all_fill_cleanly(self):
        from .letter_samples import SAMPLES
        from .views_letters import _sample_preview
        from .models import LetterSetup, SiteSettings
        for key, kind, name, _t, _s, _i, subject, body, breakup in SAMPLES:
            errors, subj, html = _sample_preview(kind, subject, body, breakup, LetterSetup.get(), SiteSettings.load())
            self.assertFalse(errors, name)
            self.assertNotIn("{{", str(html), name)

    def test_setup_saves_and_a_fake_signature_is_refused(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from .models import LetterSetup
        self.client.force_login(self.hr)
        resp = self.client.post(reverse("letter_setup"), {
            "address": "A", "footer": "F", "signatory_name": "New Signer", "signatory_designation": "Director",
            "signature": SimpleUploadedFile("s.png", b"not a picture", "image/png")})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(LetterSetup.get().signatory_name, "Dr. A. Kumar")
        self.client.post(reverse("letter_setup"), {
            "address": "A", "footer": "F", "signatory_name": "New Signer", "signatory_designation": "Director"})
        self.assertEqual(LetterSetup.get().signatory_name, "New Signer")

    def test_pages_render(self):
        self.client.force_login(self.hr)
        t = self.LT.objects.get(sample_key="appointment")
        for url in (reverse("letter_templates"), reverse("letter_template_edit", args=[t.pk]),
                    reverse("letter_template_new") + "?kind=increment", reverse("letter_setup"),
                    reverse("letter_new", args=[self.emp.pk, "confirmation"]),
                    reverse("letter_new", args=[self.emp.pk, "appointment"]), reverse("employee_list")):
            self.assertEqual(self.client.get(url).status_code, 200, url)


class FileSizeDisplayTests(TestCase):
    """The attachment boxes must show small files in KB, not 0.0 MB."""

    def test_file_chooser_formats_sizes_in_kb_and_mb(self):
        js = (settings.BASE_DIR / "static" / "js" / "app.js").read_text(encoding="utf-8")
        self.assertIn("const fileSize = ", js)
        self.assertIn('" KB"', js)
        self.assertIn('fileSize(f.size)', js)
        self.assertNotIn('(f.size / 1048576).toFixed(1) + " MB)"', js)      # the old always-in-MB line


class CsrfFailureTests(TestCase):
    """A refused form (stale or doubled token) gives a calm page or carries on, never a bare 'Forbidden'."""

    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user("csrfuser", password="Demo@12345", role=User.REQUESTER)

    def strict(self):
        from django.test import Client
        return Client(enforce_csrf_checks=True)

    def token(self, page):
        import re
        return re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', page.content.decode()).group(1)

    def test_stale_token_on_the_sign_in_form_goes_back_to_sign_in_with_a_note(self):
        c = self.strict()
        c.get(reverse("login"))
        resp = c.post(reverse("login"), {"username": "csrfuser", "password": "Demo@12345",
                                         "csrfmiddlewaretoken": "old-or-wrong"})
        self.assertRedirects(resp, reverse("login") + "?expired=1", fetch_redirect_response=False)
        self.assertContains(c.get(reverse("login") + "?expired=1"), "That page had expired")

    def test_pressing_sign_in_twice_ends_up_on_home_not_forbidden(self):
        c = self.strict()
        token = self.token(c.get(reverse("login")))
        data = {"username": "csrfuser", "password": "Demo@12345", "csrfmiddlewaretoken": token}
        first = c.post(reverse("login"), data)
        self.assertEqual(first.status_code, 302)
        second = c.post(reverse("login"), data)                 # the old token, after sign-in changed it
        self.assertEqual(second.status_code, 302)
        self.assertEqual(second["Location"], reverse("home"))

    def test_second_press_never_redirects_to_another_site(self):
        c = self.strict()
        token = self.token(c.get(reverse("login")))
        data = {"username": "csrfuser", "password": "Demo@12345", "csrfmiddlewaretoken": token,
                "next": "https://evil.example/steal"}
        c.post(reverse("login"), dict(data, next=""))
        second = c.post(reverse("login"), data)
        self.assertEqual(second["Location"], reverse("home"))

    def test_other_forms_get_a_plain_expired_page_and_the_reason_is_logged(self):
        c = self.strict()
        c.force_login(self.user)
        with self.assertLogs("diagtrack.csrf", level="WARNING") as logs:
            resp = c.post(reverse("consumption_entry"), {"centre": 1})
        self.assertEqual(resp.status_code, 403)
        self.assertContains(resp, "This page expired", status_code=403)
        self.assertContains(resp, "Nothing was saved", status_code=403)
        self.assertNotContains(resp, "DEBUG=True", status_code=403)
        self.assertIn("CSRF check failed", logs.output[0])

    def test_pages_and_scripts_guard_against_a_second_press_and_stale_copies(self):
        base = settings.BASE_DIR
        login = (base / "templates" / "registration" / "login.html").read_text(encoding="utf-8")
        self.assertIn("One press of Sign in is enough", login)
        js = (base / "static" / "js" / "app.js").read_text(encoding="utf-8")
        self.assertIn("f.dataset.sent", js)
        sw = (base / "static" / "sw.js").read_text(encoding="utf-8")
        self.assertIn("diagtrack-shell-v2", sw)
        self.assertNotIn("caches.match('/')", sw)
        precache = sw.split("PRECACHE_URLS = [")[1].split("];")[0]
        self.assertNotIn("'/',", precache)


class ProbationTests(Base):
    """Probation: overdue flags, reminders without repeats, the optional automatic switch, the confirmation letter."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from .models import Employee, EmployeeOption, LetterSetup
        mk = lambda u, **kw: User.objects.create_user(u, password="Demo@12345", role=kw.pop("role", User.REQUESTER),
                                                      first_name=u.title(), **kw)
        cls.hr = mk("phr", employee_access="manage")
        cls.viewer = mk("pview", employee_access="view")
        cls.boss = mk("pboss", role=User.MANAGEMENT, employee_access="view")
        cls.admin = mk("padmin", role=User.ADMIN, is_staff=True, is_superuser=True)
        o = EmployeeOption.objects
        cls.dept, _ = o.get_or_create(kind="department", name="Accounts")
        cls.pos, _ = o.get_or_create(kind="position", name="Accountant")
        cls.prob = o.get(kind="status", name="Probation")
        cls.conf = o.get(kind="status", name="Confirmed")
        cls.ftype = o.get(kind="type", name="Full-time")
        cls.today = date(2026, 12, 22)
        cls.Employee = Employee
        s = LetterSetup.get()
        s.signatory_name, s.signatory_designation = "Dr. A. Kumar", "Managing Director"
        s.save()

    def person(self, first="Lakshmi", end=None, regularize=None, status=None, active=True, **kw):
        n = self.Employee.objects.count() + 1
        return self.Employee.objects.create(
            employee_id=self.Employee.next_id(self.kkp), first_name=first, last_name="Rao", gender="Female",
            department=self.dept, position=self.pos, date_hired=date(2026, 12, 1), status=status or self.prob,
            employee_type=self.ftype, work_location=self.kkp, aadhaar=f"1234567890{n:02d}", active=active,
            probation_end=end, regularization_date=regularize, **kw)

    def checks(self, today=None):
        from . import employee_probation
        return employee_probation.probation_checks(today or self.today)

    def count(self, user):
        return Notification.objects.filter(user=user, title__startswith="Probation").count()

    # --- flags ---
    def test_days_left_and_overdue(self):
        with mock.patch("django.utils.timezone.localdate", return_value=self.today):
            soon = self.person(end=self.today + timedelta(days=3))
            late = self.person("Late", end=self.today - timedelta(days=3))
            confirmed = self.person("Done", end=self.today - timedelta(days=3), status=self.conf)
            gone = self.person("Gone", end=self.today - timedelta(days=3), active=False)
            self.assertEqual((soon.probation_days_left, soon.probation_overdue), (3, False))
            self.assertEqual((late.probation_days_left, late.probation_overdue), (-3, True))
            self.assertIsNone(confirmed.probation_days_left)
            self.assertIsNone(gone.probation_days_left)

    def test_overdue_filter_and_marker_are_for_people_who_see_everything(self):
        late = self.person("Late", end=date.today() - timedelta(days=3))
        self.person("Fine", end=date.today() + timedelta(days=30))
        self.client.force_login(self.hr)
        page = self.client.get(reverse("employee_list") + "?show=probation")
        self.assertEqual([e.first_name for e in page.context["page"].object_list], ["Late"])
        self.assertContains(page, "Probation overdue")
        self.client.force_login(self.viewer)
        page = self.client.get(reverse("employee_list") + "?show=probation")
        self.assertEqual(len(page.context["page"].object_list), 2)             # filter not offered: shows active
        self.assertNotContains(page, "Probation overdue")
        self.assertNotIn("probation", [v for v, _ in page.context["shows"]])

    def test_detail_banner_is_for_managers_only(self):
        late = self.person("Late", end=date.today() - timedelta(days=3))
        url = reverse("employee_detail", args=[late.pk])
        self.client.force_login(self.hr)
        self.assertContains(self.client.get(url), "Probation ended 3 days ago")
        for user in (self.boss, self.viewer):
            self.client.force_login(user)
            self.assertNotContains(self.client.get(url), "Probation ended")

    # --- reminders ---
    def test_reminders_go_once_before_and_once_after_and_not_to_everyone(self):
        e = self.person(end=self.today + timedelta(days=5))
        self.assertEqual(self.checks(), (1, 0))
        self.assertEqual((self.count(self.hr), self.count(self.admin), self.count(self.viewer), self.count(self.boss)), (1, 1, 0, 0))
        self.assertEqual(self.checks(), (0, 0))                                  # same day again: nothing
        self.assertEqual(self.checks(self.today + timedelta(days=3)), (0, 0))    # still inside the window: nothing
        self.assertEqual(self.checks(self.today + timedelta(days=6)), (1, 0))    # ended yesterday: overdue note
        self.assertEqual(self.checks(self.today + timedelta(days=9)), (0, 0))
        text = " | ".join(Notification.objects.filter(user=self.hr).values_list("title", flat=True))
        self.assertIn("ends in 5 days", text)
        self.assertIn("ended yesterday", text)

    def test_changing_the_end_date_starts_the_reminders_again(self):
        e = self.person(end=self.today + timedelta(days=2))
        self.checks()
        e.probation_end = self.today + timedelta(days=4)
        e.save()
        self.assertEqual(self.checks(), (1, 0))

    def test_no_reminder_for_confirmed_inactive_far_off_or_long_over(self):
        self.person("A", end=self.today + timedelta(days=2), status=self.conf)
        self.person("B", end=self.today + timedelta(days=2), active=False)
        self.person("C", end=self.today + timedelta(days=60))
        self.person("D", end=self.today - timedelta(days=90))
        self.person("E", end=None)
        self.assertEqual(self.checks(), (0, 0))

    def test_reminder_days_come_from_the_settings_and_secrets_stay_out(self):
        from .models import EmployeeSettings
        cfg = EmployeeSettings.get()
        cfg.remind_days = 3
        cfg.save()
        e = self.person(end=self.today + timedelta(days=5), salary="900000.00")
        self.assertEqual(self.checks(), (0, 0))
        self.assertEqual(self.checks(self.today + timedelta(days=2)), (1, 0))
        n = Notification.objects.filter(user=self.hr).latest("pk")
        self.assertNotIn("900000", n.title + n.body)
        self.assertNotIn("123456", n.title + n.body)

    # --- automatic switch ---
    def test_automatic_switch_is_off_until_turned_on(self):
        e = self.person(end=self.today - timedelta(days=2), regularize=self.today - timedelta(days=1))
        self.checks()
        e.refresh_from_db()
        self.assertEqual(e.status, self.prob)

    def test_automatic_switch_changes_only_who_it_should_and_says_so(self):
        from .models import EmployeeLog, EmployeeSettings
        cfg = EmployeeSettings.get()
        cfg.auto_enabled, cfg.auto_status = True, self.conf
        cfg.save()
        due = self.person("Due", end=self.today - timedelta(days=2), regularize=self.today)
        later = self.person("Later", end=self.today + timedelta(days=10), regularize=self.today + timedelta(days=11))
        undated = self.person("Undated", end=self.today - timedelta(days=2))
        done = self.person("Done", end=self.today - timedelta(days=2), regularize=self.today, status=self.conf)
        self.assertEqual(self.checks()[1], 1)
        for e in (due, later, undated, done):
            e.refresh_from_db()
        self.assertEqual((due.status, later.status, undated.status), (self.conf, self.prob, self.prob))
        self.assertTrue(EmployeeLog.objects.filter(employee=due, text__contains="automatically").exists())
        self.assertTrue(Notification.objects.filter(user=self.hr, title__contains="is now Confirmed").exists())

    # --- settings and lists ---
    def test_settings_page_is_for_managers_and_checks_its_input(self):
        from .models import EmployeeSettings
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.get(reverse("employee_probation_settings")).status_code, 403)
        self.client.force_login(self.hr)
        self.assertEqual(self.client.get(reverse("employee_probation_settings")).status_code, 200)
        r = self.client.post(reverse("employee_probation_settings"), {"remind_days": "0"})
        self.assertTrue(r.context["errors"])
        r = self.client.post(reverse("employee_probation_settings"), {"remind_days": "10", "auto_enabled": "on"})
        self.assertTrue(r.context["errors"])                                     # on, but no status chosen
        self.client.post(reverse("employee_probation_settings"), {
            "remind_days": "10", "auto_enabled": "on", "auto_status": self.conf.pk})
        cfg = EmployeeSettings.get()
        self.assertEqual((cfg.remind_days, cfg.auto_enabled, cfg.auto_status), (10, True, self.conf))

    def test_a_status_can_be_marked_as_a_probation_status(self):
        self.client.force_login(self.hr)
        self.client.post(reverse("employee_options"), {"do": "probation", "kind": "status", "id": self.conf.pk})
        self.conf.refresh_from_db()
        self.assertTrue(self.conf.is_probation)
        self.client.post(reverse("employee_options"), {"do": "probation", "kind": "department",
                                                       "id": self.dept.pk})        # only statuses have it
        self.dept.refresh_from_db()
        self.assertFalse(self.dept.is_probation)

    # --- confirmation letter ---
    def issue_confirmation(self, e, tick=True):
        from .models import LetterTemplate
        data = {"letter_date": "2026-12-22", "f_confirmation_date": "2026-12-20", "action": "issue",
                "template": LetterTemplate.objects.get(sample_key="confirmation").pk}
        if tick:
            data |= {"update_record": "on", "new_status": self.conf.pk}
        self.client.force_login(self.hr)
        return self.client.post(reverse("letter_new", args=[e.pk, "confirmation"]), data)

    def test_confirmation_letter_can_update_the_record(self):
        from .models import EmployeeLog
        e = self.person(end=date(2026, 12, 19))
        resp = self.issue_confirmation(e)
        self.assertEqual(resp.status_code, 302)
        e.refresh_from_db()
        self.assertEqual((e.status, e.regularization_date), (self.conf, date(2026, 12, 20)))
        self.assertTrue(EmployeeLog.objects.filter(employee=e, text__contains="Status changed from Probation to Confirmed").exists())

    def test_confirmation_letter_without_the_tick_leaves_the_record_alone(self):
        e = self.person(end=date(2026, 12, 19))
        self.issue_confirmation(e, tick=False)
        e.refresh_from_db()
        self.assertEqual((e.status, e.regularization_date), (self.prob, None))
        self.assertTrue(e.letters.exists())

    def test_the_option_is_ticked_by_default_for_someone_on_probation(self):
        e = self.person(end=date(2026, 12, 19))
        self.client.force_login(self.hr)
        page = self.client.get(reverse("letter_new", args=[e.pk, "confirmation"]))
        self.assertTrue(page.context["state"]["update_record"])
        self.assertEqual(page.context["state"]["new_status"], str(self.conf.pk))

    def test_a_ticked_option_with_no_status_stops_the_letter(self):
        e = self.person(end=date(2026, 12, 19))
        self.client.force_login(self.hr)
        resp = self.client.post(reverse("letter_new", args=[e.pk, "confirmation"]), {
            "letter_date": "2026-12-22", "f_confirmation_date": "2026-12-20", "action": "issue", "update_record": "on"})
        self.assertTrue(any("status" in x for x in resp.context["errors"]))
        self.assertFalse(e.letters.exists())

    # --- the worker ---
    def test_the_worker_runs_the_checks_once_a_day(self):
        from . import worker
        # round() drops old database connections, which would close the one holding this test's transaction
        with mock.patch("tickets.employee_probation.probation_checks", return_value=(0, 0)) as m, \
                mock.patch("tickets.worker.close_old_connections"):
            w = worker.Worker()
            w.round()
            w.round()
        self.assertEqual(m.call_count, 1)


class IconSetTests(TestCase):
    """A button must never ask for an icon that is not in the icon set: it would show an empty gap."""

    def test_every_icon_used_in_a_template_exists_in_the_icon_set(self):
        import re
        base = settings.BASE_DIR
        sprite = set(re.findall(r'symbol id="([a-z0-9-]+)"',
                                (base / "static" / "icons.svg").read_text(encoding="utf-8")))
        missing = {}
        for f in (base / "templates").rglob("*.html"):
            for name in re.findall(r"""icon\s+['"]([a-z0-9-]+)['"]""", f.read_text(encoding="utf-8")):
                if name not in sprite:
                    missing.setdefault(name, set()).add(f.name)
        self.assertEqual(missing, {})


class DepartmentsHelpTextTests(TestCase):
    """The Users form must describe what departments really do for each role."""

    def test_help_text_and_form_text_mention_requesters(self):
        self.assertNotIn("Only for agents", User._meta.get_field("departments").help_text)
        self.assertIn("requester", User._meta.get_field("departments").help_text)
        admin = User.objects.create_user("deptadmin", password="Demo@12345", role=User.ADMIN, is_staff=True,
                                         is_superuser=True)
        self.client.force_login(admin)
        page = self.client.get(reverse("masters_hub") + "?tab=users")
        self.assertContains(page, "can raise tickets only for those")


class TestSpeedSettingsTests(TestCase):
    """Tests use a fast password hasher; the real default stays strong."""

    def test_tests_use_the_fast_hasher_and_users_can_still_sign_in(self):
        from django.contrib.auth.hashers import make_password
        self.assertIn("MD5", settings.PASSWORD_HASHERS[0])
        User.objects.create_user("speedy", password="Demo@12345", role=User.REQUESTER)
        self.assertTrue(self.client.login(username="speedy", password="Demo@12345"))
        self.assertTrue(make_password("x").startswith("md5$"))

    def test_the_fast_hasher_is_only_switched_on_for_the_test_command(self):
        text = (settings.BASE_DIR / "config" / "settings.py").read_text(encoding="utf-8")
        self.assertIn('if "test" in _sys.argv:', text)
        self.assertEqual(text.count("MD5PasswordHasher"), 1)


class LookupKeyTests(TestCase):
    """Aadhaar and PAN lookup values: duplicates refused by the database, and nobody decrypted to check."""

    @classmethod
    def setUpTestData(cls):
        from .models import EmployeeOption
        cls.centre = Centre.objects.create(name="Lookup Centre", code="LKP", active=True)
        o = EmployeeOption.objects
        cls.dept, _ = o.get_or_create(kind="department", name="Accounts")
        cls.pos, _ = o.get_or_create(kind="position", name="Accountant")
        cls.st = o.get(kind="status", name="Probation")
        cls.ty = o.get(kind="type", name="Full-time")

    def make(self, first, aadhaar="", pan="", **kw):
        from .models import Employee
        return Employee.objects.create(
            employee_id=Employee.next_id(self.centre), first_name=first, last_name="Rao", gender="Female",
            department=self.dept, position=self.pos, date_hired=date(2026, 1, 1), status=self.st,
            employee_type=self.ty, work_location=self.centre, aadhaar=aadhaar, pan=pan, **kw)

    def test_lookup_values_are_kept_and_do_not_reveal_the_number(self):
        from .crypto import lookup_hash
        e = self.make("Lakshmi", "123456789012", "ABCDE1234F")
        self.assertEqual(len(e.aadhaar_key), 64)
        self.assertNotIn("1234", e.aadhaar_key)
        self.assertEqual(e.aadhaar_key, lookup_hash("1234 5678 9012"))            # spacing does not matter
        self.assertEqual(e.pan_key, lookup_hash("abcde1234f"))                    # nor capital letters
        e.aadhaar = "999988887777"
        e.save()
        self.assertEqual(e.aadhaar_key, lookup_hash("999988887777"))
        e.pan = ""
        e.save()
        self.assertIsNone(e.pan_key)

    def test_the_database_refuses_a_duplicate_number(self):
        from django.db import IntegrityError, transaction
        self.make("One", "123456789012", "ABCDE1234F")
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.make("Two", "123456789012")
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.make("Three", "999988887777", "abcde1234f")
        self.make("Four", "")                                                      # no number: any number allowed
        self.make("Five", "")

    def test_a_save_that_names_other_fields_keeps_the_keys(self):
        e = self.make("Keep", "123456789012", "ABCDE1234F")
        e.probation_alert_stage = 2
        e.save(update_fields=["probation_alert_stage"])
        e.refresh_from_db()
        self.assertTrue(e.aadhaar_key and e.pan_key)

    def test_the_form_finds_a_duplicate_without_decrypting_anyone(self):
        from .views_employees import EmployeeForm
        for i in range(30):
            self.make(f"Person{i}", f"1000000000{i:02d}")
        base = {"first_name": "New", "last_name": "Person", "gender": "Female", "aadhaar": "555566667777",
                "department": self.dept.pk, "position": self.pos.pk, "date_hired": "2026-02-01", "status": self.st.pk,
                "work_location": self.centre.pk}
        with mock.patch("tickets.crypto.decrypt", wraps=__import__("tickets.crypto", fromlist=["decrypt"]).decrypt) as dec:
            form = EmployeeForm(base)
            self.assertTrue(form.is_valid(), form.errors)
            self.assertEqual(dec.call_count, 0)
            dup = EmployeeForm(dict(base, aadhaar="1000000000 07"))
            self.assertFalse(dup.is_valid())
            self.assertIn("already on record", str(dup.errors["aadhaar"]))
            self.assertLess(dec.call_count, 10)                                    # only the one clashing person

    def test_the_excel_import_does_not_decrypt_everyone_either(self):
        import io
        from openpyxl import Workbook
        from . import employee_import as imp
        for i in range(30):
            self.make(f"Person{i}", f"1000000000{i:02d}", f"ABCDE12{i:02d}F")
        wb = Workbook()
        ws = wb.active
        ws.title = "Employees"
        heads = [h for h, *_ in imp.COLUMNS]
        ws.append(heads)
        for n in range(3):
            row = {"First name": f"New{n}", "Last name": "Rao", "Gender": "Female", "Aadhaar number": f"2000000000{n:02d}",
                   "Department": "Accounts", "Position": "Accountant", "Date hired": "01/02/2026",
                   "Employment status": "Probation", "Work location": "LKP"}
            ws.append([row.get(h, "") for h in heads])
        buf = io.BytesIO()
        wb.save(buf)
        with mock.patch("tickets.crypto.decrypt", wraps=__import__("tickets.crypto", fromlist=["decrypt"]).decrypt) as dec:
            plan = imp.read(buf.getvalue())
        self.assertEqual([r.action for r in plan.rows], ["new", "new", "new"])
        self.assertEqual(dec.call_count, 0)

    def test_the_import_still_finds_an_existing_employee_by_aadhaar(self):
        import io
        from openpyxl import Workbook
        from . import employee_import as imp
        e = self.make("Existing", "123456789012", mobile="9000000000")
        wb = Workbook()
        ws = wb.active
        ws.title = "Employees"
        heads = [h for h, *_ in imp.COLUMNS]
        ws.append(heads)
        row = {"First name": "Existing", "Last name": "Rao", "Aadhaar number": "1234 5678 9012", "Mobile": "9111111111"}
        ws.append([row.get(h, "") for h in heads])
        buf = io.BytesIO()
        wb.save(buf)
        plan = imp.read(buf.getvalue())
        self.assertEqual([(r.action, r.employee.pk) for r in plan.rows], [("update", e.pk)])


class LookupKeyMigrationTests(TransactionTestCase):
    """Employees that already exist get their lookup values when the migration runs."""

    def test_existing_employees_are_given_their_keys(self):
        from django.db import connection
        from django.db.migrations.executor import MigrationExecutor
        before = [("tickets", "0035_departments_help_text")]
        after = [("tickets", "0036_employee_lookup_keys")]
        executor = MigrationExecutor(connection)
        executor.migrate(before)
        old = executor.loader.project_state(before).apps
        Centre_, Option, Emp = (old.get_model("tickets", n) for n in ("Centre", "EmployeeOption", "Employee"))
        centre = Centre_.objects.create(name="Mig Centre", code="MIG", active=True)
        opt = lambda kind, name: Option.objects.get_or_create(kind=kind, name=name)[0]
        for aad, pan, n in (("123456789012", "ABCDE1234F", 1), ("987654321098", "", 2), ("", "", 3)):
            Emp.objects.create(employee_id=f"MIG-E000{n}", first_name=f"P{n}", last_name="Rao", gender="Female",
                               department=opt("department", "Accounts"), position=opt("position", "Accountant"),
                               date_hired=date(2026, 1, 1), status=opt("status", "Probation"), work_location=centre,
                               aadhaar=aad, pan=pan)
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(after)                                     # the step under test ...
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())         # ... then up to date, so later migrations cannot break this test
        from .crypto import lookup_hash
        from .models import Employee
        rows = {e.employee_id: e for e in Employee.objects.filter(employee_id__startswith="MIG-")}
        self.assertEqual(rows["MIG-E0001"].aadhaar_key, lookup_hash("123456789012"))
        self.assertEqual(rows["MIG-E0001"].pan_key, lookup_hash("ABCDE1234F"))
        self.assertEqual(rows["MIG-E0002"].aadhaar_key, lookup_hash("987654321098"))
        self.assertIsNone(rows["MIG-E0002"].pan_key)
        self.assertIsNone(rows["MIG-E0003"].aadhaar_key)


class SignInRulesTests(TestCase):
    """Password rules apply everywhere a password is set; idle people are signed out; live refreshes do not count."""

    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_user("ruleadmin", password="Strong-Admin-Pass-1", role=User.ADMIN,
                                             is_staff=True, is_superuser=True)
        cls.person = User.objects.create_user("ruleperson", password="Original-Pass-12345", role=User.REQUESTER,
                                              first_name="Original")

    def users_action(self, **data):
        self.client.force_login(self.admin)
        resp = self.client.post(reverse("masters_action", args=["users"]), data, follow=True)
        return resp, [str(m) for m in resp.context["messages"]]

    # --- the rules ---
    def test_passwords_must_be_long_and_not_common_numeric_or_like_the_name(self):
        from django.contrib.auth.password_validation import validate_password
        from django.core.exceptions import ValidationError
        who = User(username="priyasharma", first_name="Priya", last_name="Sharma")
        for bad in ("Short1!x", "password1234", "123456789012", "priyasharma12", "qwertyuiop12"):
            with self.assertRaises(ValidationError, msg=bad):
                validate_password(bad, who)
        validate_password("Tr4mline-Quiet-Orchard", who)

    def test_an_administrator_cannot_add_a_user_with_a_weak_password(self):
        _, msgs = self.users_action(**{"do": "add", "username": "newweak", "password": "weak", "first_name": "N",
                                       "role": User.REQUESTER})
        self.assertFalse(User.objects.filter(username="newweak").exists())
        self.assertTrue(any("not accepted" in m for m in msgs))
        self.users_action(**{"do": "add", "username": "newstrong", "password": "Tr4mline-Quiet-Orchard",
                             "first_name": "N", "role": User.REQUESTER})
        self.assertTrue(User.objects.filter(username="newstrong").exists())

    def test_a_weak_reset_changes_nothing_and_a_strong_one_works(self):
        _, msgs = self.users_action(**{"do": "edit", "id": self.person.pk, "first_name": "Changed",
                                       "role": User.REQUESTER, "active": "on", "new_password": "12345678"})
        self.person.refresh_from_db()
        self.assertEqual(self.person.first_name, "Original")                          # nothing else was saved
        self.assertTrue(self.person.check_password("Original-Pass-12345"))
        self.assertTrue(any("Nothing was changed" in m for m in msgs))
        self.users_action(**{"do": "edit", "id": self.person.pk, "first_name": "Changed", "role": User.REQUESTER,
                             "active": "on", "new_password": "Tr4mline-Quiet-Orchard"})
        self.person.refresh_from_db()
        self.assertEqual(self.person.first_name, "Changed")
        self.assertTrue(self.person.check_password("Tr4mline-Quiet-Orchard"))

    def test_changing_your_own_password_shows_the_rule_and_enforces_it(self):
        self.client.force_login(self.person)
        page = self.client.get(reverse("password_change"))
        self.assertContains(page, "At least 12 characters")
        weak = self.client.post(reverse("password_change"), {
            "old_password": "Original-Pass-12345", "new_password1": "shortpass1", "new_password2": "shortpass1"})
        self.assertEqual(weak.status_code, 200)
        self.assertTrue(weak.context["form"].errors)
        ok = self.client.post(reverse("password_change"), {
            "old_password": "Original-Pass-12345", "new_password1": "Tr4mline-Quiet-Orchard",
            "new_password2": "Tr4mline-Quiet-Orchard"})
        self.assertEqual(ok.status_code, 302)

    def test_the_users_form_states_the_minimum(self):
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse("masters_hub") + "?tab=users"), "At least 12 characters")

    # --- idle sign-out ---
    def test_idle_people_are_signed_out_and_background_refreshes_do_not_keep_them_in(self):
        from django.test import Client
        c = Client()
        c.force_login(self.person)
        with mock.patch("tickets.middleware.time.time", return_value=1_000_000.0):
            self.assertEqual(c.get(reverse("home")).status_code, 200)
        with mock.patch("tickets.middleware.time.time", return_value=1_000_000.0 + 1800):
            self.assertEqual(c.get("/api/live/?after=0").status_code, 200)            # a refresh the page makes alone
        with mock.patch("tickets.middleware.time.time", return_value=1_000_000.0 + 3700):
            resp = c.get(reverse("home"))
            self.assertEqual(resp.status_code, 302)                                    # 60 minutes after real use
            self.assertIn("/login/?idle=1&next=", resp["Location"])
        self.assertEqual(c.get(reverse("home")).status_code, 302)                      # and really signed out

    def test_real_use_keeps_people_signed_in_and_api_calls_get_401_once_idle(self):
        from django.test import Client
        c = Client()
        c.force_login(self.person)
        with mock.patch("tickets.middleware.time.time", return_value=2_000_000.0):
            c.get(reverse("home"))
        with mock.patch("tickets.middleware.time.time", return_value=2_000_000.0 + 3000):
            c.get(reverse("home"))                                                     # used again at 50 minutes
        with mock.patch("tickets.middleware.time.time", return_value=2_000_000.0 + 6000):
            self.assertEqual(c.get(reverse("home")).status_code, 200)                  # 50 more minutes: still in
        with mock.patch("tickets.middleware.time.time", return_value=2_000_000.0 + 6000 + 4000):
            self.assertEqual(c.get("/api/live/?after=0").status_code, 401)

    def test_a_posted_form_after_going_idle_returns_to_sign_in_without_a_next_address(self):
        from django.test import Client
        c = Client()
        c.force_login(self.person)
        with mock.patch("tickets.middleware.time.time", return_value=4_000_000.0):
            c.get(reverse("home"))
        with mock.patch("tickets.middleware.time.time", return_value=4_000_000.0 + 4000):
            resp = c.post(reverse("password_change"), {"old_password": "x"})
        self.assertEqual(resp["Location"], reverse("login") + "?idle=1")

    @override_settings(IDLE_TIMEOUT_MINUTES=0)
    def test_the_timeout_can_be_switched_off(self):
        from django.test import Client
        c = Client()
        c.force_login(self.person)
        with mock.patch("tickets.middleware.time.time", return_value=3_000_000.0):
            c.get(reverse("home"))
        with mock.patch("tickets.middleware.time.time", return_value=3_000_000.0 + 10 * 3600):
            self.assertEqual(c.get(reverse("home")).status_code, 200)

    def test_the_sign_in_page_explains_an_idle_sign_out(self):
        self.assertContains(self.client.get(reverse("login") + "?idle=1"), "left unused for a while")

    def test_passwords_made_for_imported_people_always_pass_the_rules(self):
        from django.contrib.auth.password_validation import validate_password
        from .bulk_import import _new_password
        for _ in range(60):
            validate_password(_new_password(), User(username="someone"))
        with override_settings(PASSWORD_MIN_LENGTH=24):
            self.assertGreaterEqual(len(_new_password()), 24)


class EmployeeActivityTests(Base):
    """The activity page: imports and exports show up, filters work, and only people with Manage access see it."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from .models import Employee, EmployeeOption
        mk = lambda u, **kw: User.objects.create_user(u, password="Demo@12345", role=kw.pop("role", User.REQUESTER),
                                                      first_name=u.title(), **kw)
        cls.hr = mk("achr", employee_access="manage")
        cls.hr2 = mk("achr2", employee_access="manage")
        cls.viewer = mk("acview", employee_access="view")
        cls.boss = mk("acboss", role=User.MANAGEMENT, employee_access="view")
        o = EmployeeOption.objects
        dept, _ = o.get_or_create(kind="department", name="Accounts")
        pos, _ = o.get_or_create(kind="position", name="Accountant")
        cls.emp = Employee.objects.create(
            employee_id=Employee.next_id(cls.kkp), first_name="Lakshmi", last_name="Rao", gender="Female",
            department=dept, position=pos, date_hired=date(2026, 1, 1), status=o.get(kind="status", name="Probation"),
            work_location=cls.kkp, salary="600000.00", aadhaar="123456789012")

    def rows(self, query=""):
        self.client.force_login(self.hr)
        return self.client.get(reverse("employee_activity") + query).context["page"].object_list

    def test_only_people_with_manage_access_see_the_page_and_the_link(self):
        for user in (self.viewer, self.boss, self.req):
            self.client.force_login(user)
            self.assertEqual(self.client.get(reverse("employee_activity")).status_code, 403)
        self.client.force_login(self.hr)
        self.assertContains(self.client.get(reverse("employee_list")), reverse("employee_activity"))
        self.client.force_login(self.boss)
        self.assertNotContains(self.client.get(reverse("employee_list")), reverse("employee_activity"))

    def test_real_actions_appear_including_exports_that_belong_to_no_one_employee(self):
        self.client.force_login(self.hr)
        self.client.get(reverse("employee_detail", args=[self.emp.pk]))                       # opened
        self.client.get(reverse("employee_detail", args=[self.emp.pk]) + "?reveal=1")        # revealed
        self.client.get(reverse("employee_export"))                                           # exported
        texts = [l.text for l in self.rows()]
        self.assertTrue(any(t == "Opened the record" for t in texts))
        self.assertTrue(any(t.startswith("Revealed") for t in texts))
        self.assertTrue(any(t.startswith("Exported") for t in texts))
        general = [l for l in self.rows("?scope=general")]
        self.assertEqual(len(general), 1)
        self.assertTrue(general[0].text.startswith("Exported"))
        self.assertEqual([l.text for l in self.rows("?scope=reveals")], ["Revealed salary and ID numbers"])

    def test_imports_show_in_the_general_scope(self):
        import io
        from django.core.files.uploadedfile import SimpleUploadedFile
        from openpyxl import Workbook
        from . import employee_import as imp
        wb = Workbook()
        ws = wb.active
        ws.title = "Employees"
        heads = [h for h, *_ in imp.COLUMNS]
        ws.append(heads)
        row = {"First name": "New", "Last name": "Person", "Gender": "Female", "Aadhaar number": "555566667777",
               "Department": "Accounts", "Position": "Accountant", "Date hired": "01/02/2026",
               "Employment status": "Probation", "Work location": self.kkp.code}
        ws.append([row.get(h, "") for h in heads])
        buf = io.BytesIO()
        wb.save(buf)
        self.client.force_login(self.hr)
        step = self.client.post(reverse("employee_import"), {"step": "check", "file": SimpleUploadedFile("e.xlsx", buf.getvalue())})
        self.client.post(reverse("employee_import"), {"step": "import", "token": step.context["token"]})
        general = [l.text for l in self.rows("?scope=general")]
        self.assertTrue(any(t.startswith("Excel import: 1 added") for t in general))

    def test_filters_by_person_text_date_and_hiding_openings(self):
        from datetime import datetime, timezone as tz
        from .models import EmployeeLog
        EmployeeLog.objects.create(employee=self.emp, actor=self.hr, label="Lakshmi Rao", text="Opened the record")
        EmployeeLog.objects.create(employee=self.emp, actor=self.hr2, label="Lakshmi Rao", text="Mobile: none → 9000000000")
        old = EmployeeLog.objects.create(employee=self.emp, actor=self.hr, label="Lakshmi Rao",
                                         text="Issued appointment letter KKP/APT/2026/0001")
        EmployeeLog.objects.filter(pk=old.pk).update(at=datetime(2026, 3, 1, 10, 0, tzinfo=tz.utc))
        self.assertEqual(len(self.rows()), 3)
        self.assertEqual([l.text for l in self.rows(f"?who={self.hr2.pk}")], ["Mobile: none → 9000000000"])
        self.assertEqual(len(self.rows("?scope=changes")), 2)
        self.assertEqual(len(self.rows("?scope=letters")), 1)
        self.assertEqual(len(self.rows("?q=mobile")), 1)
        self.assertEqual([l.pk for l in self.rows("?from=2026-02-01&to=2026-04-01")], [old.pk])
        self.assertEqual(len(self.rows("?from=not-a-date")), 3)                  # a bad date is ignored, not an error

    def test_the_page_is_paged_and_renders(self):
        from .models import EmployeeLog
        for i in range(120):
            EmployeeLog.objects.create(employee=self.emp, actor=self.hr, label="x", text=f"Change {i}")
        self.client.force_login(self.hr)
        page = self.client.get(reverse("employee_activity"))
        self.assertEqual(len(page.context["page"].object_list), 50)
        self.assertEqual(page.context["page"].paginator.num_pages, 3)
        self.assertEqual(self.client.get(reverse("employee_activity") + "?page=3").status_code, 200)


class RetentionTests(Base):
    """Retention review: who is due, erasing personal details for good, and what is left behind."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from .models import Employee, EmployeeOption
        mk = lambda u, **kw: User.objects.create_user(u, password="Demo@12345", role=kw.pop("role", User.REQUESTER),
                                                      first_name=u.title(), **kw)
        cls.admin = mk("retadmin", role=User.ADMIN, is_staff=True, is_superuser=True)
        cls.hr = mk("rethr", employee_access="manage")
        cls.viewer = mk("retview", employee_access="view")
        o = EmployeeOption.objects
        cls.dept, _ = o.get_or_create(kind="department", name="Accounts")
        cls.pos, _ = o.get_or_create(kind="position", name="Accountant")
        cls.st = o.get(kind="status", name="Probation")
        cls.today = date.today()
        cls.Employee = Employee

    def person(self, first, left=None, aadhaar="", **kw):
        n = self.Employee.objects.count() + 1
        return self.Employee.objects.create(
            employee_id=self.Employee.next_id(self.kkp), first_name=first, last_name="Rao", gender="Female",
            department=self.dept, position=self.pos, date_hired=date(2015, 1, 1), status=self.st,
            work_location=self.kkp, aadhaar=aadhaar or f"1111111111{n:02d}", pan=f"ABCDE12{n:02d}F", salary="500000.00",
            date_of_birth=date(1990, 5, 5), mobile="9000000000", email="x@example.com", house="12-3", city="Hyderabad",
            pin_code="500072", emergency_contact="Ravi", religion="Hindu", marital_status="Married",
            active=left is None, inactive_on=left, **kw)

    def years_ago(self, n, extra_days=0):
        from .employee_retention import cutoff
        return cutoff(self.today, n) - timedelta(days=extra_days)

    def set_years(self, years):
        from .models import EmployeeSettings
        cfg = EmployeeSettings.get()
        cfg.retention_years = years
        cfg.save()

    def with_files(self, emp):
        from django.core.files.base import ContentFile
        from .models import EmployeeDocument
        emp.photo.save("p.png", ContentFile(b"\x89PNG\r\n\x1a\n" + b"0" * 20), save=True)
        d = EmployeeDocument.objects.create(employee=emp, name="id.pdf", size=4,
                                            file=ContentFile(b"%PDF-1.4", name="id.pdf"))
        return d

    def erase(self, user, ids, reason="Retention period ended", confirm="ERASE"):
        self.client.force_login(user)
        return self.client.post(reverse("employee_retention"), {"do": "erase", "ids": ids, "reason": reason,
                                                                "confirm": confirm}, follow=True)

    # --- access and settings ---
    def test_only_administrators_open_the_page(self):
        for user in (self.hr, self.viewer):
            self.client.force_login(user)
            self.assertEqual(self.client.get(reverse("employee_retention")).status_code, 403)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse("employee_retention")).status_code, 200)

    def test_the_period_is_checked_and_can_be_cleared(self):
        from .models import EmployeeSettings
        self.client.force_login(self.admin)
        for bad in ("0", "51", "abc", "-3"):
            self.client.post(reverse("employee_retention"), {"do": "settings", "retention_years": bad})
            self.assertIsNone(EmployeeSettings.get().retention_years, bad)
        self.client.post(reverse("employee_retention"), {"do": "settings", "retention_years": "7"})
        self.assertEqual(EmployeeSettings.get().retention_years, 7)
        self.client.post(reverse("employee_retention"), {"do": "settings", "retention_years": ""})
        self.assertIsNone(EmployeeSettings.get().retention_years)

    # --- who is due ---
    def test_due_means_left_long_enough_ago_and_not_yet_erased(self):
        from .employee_retention import cutoff, due
        old = self.person("Old", left=self.years_ago(7, 1))
        edge = self.person("Edge", left=self.years_ago(7))
        recent = self.person("Recent", left=self.years_ago(7, -30))
        current = self.person("Current")
        undated = self.person("Undated", left=self.today)
        self.Employee.objects.filter(pk=undated.pk).update(inactive_on=None)
        done = self.person("Done", left=self.years_ago(8))
        self.Employee.objects.filter(pk=done.pk).update(erased_on=self.today)
        self.assertEqual({e.first_name for e in due(7)}, {"Old", "Edge"})
        self.assertEqual(list(due(None)), [])
        self.assertEqual(cutoff(date(2028, 2, 29), 1), date(2027, 2, 28))      # a leap day does not break it

    # --- erasing ---
    def test_erasing_removes_the_personal_details_and_keeps_the_record(self):
        from .models import EmployeeLog, EmployeeLetter
        self.set_years(7)
        e = self.person("Gone", left=self.years_ago(7, 5))
        doc = self.with_files(e)
        photo_path, doc_path = e.photo.path, doc.file.path
        import os
        self.assertTrue(os.path.exists(photo_path) and os.path.exists(doc_path))
        other = self.person("Stay", left=self.years_ago(1))
        self.erase(self.admin, [e.pk, other.pk])                                # the second is not due
        e.refresh_from_db()
        other.refresh_from_db()
        for f in ("aadhaar", "pan", "salary", "mobile", "email", "house", "city", "pin_code", "emergency_contact",
                  "religion", "marital_status"):
            self.assertEqual(getattr(e, f), "", f)
        self.assertIsNone(e.date_of_birth)
        self.assertEqual((e.aadhaar_key, e.pan_key), (None, None))
        self.assertEqual(e.erased_on, self.today)
        self.assertFalse(e.photo)
        self.assertFalse(e.documents.exists())
        self.assertFalse(os.path.exists(photo_path) or os.path.exists(doc_path))
        self.assertEqual((e.first_name, e.employee_id, e.position, e.date_hired), ("Gone", e.employee_id, self.pos,
                                                                                  date(2015, 1, 1)))
        self.assertEqual(other.aadhaar and other.salary, "500000.00")           # nobody else touched
        self.assertIsNone(other.erased_on)
        log = EmployeeLog.objects.get(employee=e, text__startswith="Personal details erased")
        self.assertIn("1 document removed", log.text)
        for secret in ("500000", "ABCDE", "9000000000", "1111111111", "Ravi"):
            self.assertNotIn(secret, log.text)

    def test_issued_letters_stay(self):
        from .models import EmployeeLetter
        self.set_years(7)
        e = self.person("Letters", left=self.years_ago(8))
        EmployeeLetter.objects.create(employee=e, kind="experience", reference="KKP/EXP/2020/0001",
                                      letter_date=date(2020, 1, 1), subject="Experience", body="Worked here.")
        self.erase(self.admin, [e.pk])
        self.assertTrue(e.letters.exists())

    def test_a_reason_and_the_typed_word_are_required(self):
        self.set_years(7)
        e = self.person("Careful", left=self.years_ago(8))
        self.erase(self.admin, [e.pk], reason="")
        self.erase(self.admin, [e.pk], confirm="erase")
        self.erase(self.admin, [e.pk], confirm="")
        e.refresh_from_db()
        self.assertIsNone(e.erased_on)
        self.assertTrue(e.aadhaar)

    def test_nothing_is_listed_or_erased_without_a_retention_period(self):
        e = self.person("NoLimit", left=self.years_ago(20))
        self.erase(self.admin, [e.pk])
        e.refresh_from_db()
        self.assertIsNone(e.erased_on)

    def test_erase_now_for_one_person_needs_an_inactive_employee_and_the_confirmation(self):
        active = self.person("Active")
        gone = self.person("Left", left=self.today - timedelta(days=10))
        self.client.force_login(self.admin)
        url = lambda e: reverse("employee_erase", args=[e.pk])
        self.client.post(url(active), {"reason": "x", "confirm": "ERASE"})
        self.client.post(url(gone), {"reason": "Asked to delete their data", "confirm": "nope"})
        active.refresh_from_db()
        gone.refresh_from_db()
        self.assertIsNone(active.erased_on)
        self.assertIsNone(gone.erased_on)
        self.client.post(url(gone), {"reason": "Asked to delete their data", "confirm": "ERASE"})
        gone.refresh_from_db()
        self.assertEqual(gone.erased_on, self.today)
        self.client.force_login(self.hr)
        self.assertEqual(self.client.post(url(self.person("Another", left=self.today)),
                                          {"reason": "x", "confirm": "ERASE"}).status_code, 403)

    def test_the_erase_panel_is_only_shown_to_administrators_for_people_who_left(self):
        gone = self.person("Left", left=self.today - timedelta(days=10))
        active = self.person("Active")
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse("employee_detail", args=[gone.pk])), "Erase personal details")
        self.assertNotContains(self.client.get(reverse("employee_detail", args=[active.pk])), "Erase personal details")
        self.client.force_login(self.hr)
        self.assertNotContains(self.client.get(reverse("employee_detail", args=[gone.pk])), "Erase personal details")

    # --- what an erased record can and cannot do ---
    def test_an_erased_record_cannot_be_edited_or_made_active(self):
        e = self.person("Erased", left=self.today - timedelta(days=400))
        from .employee_retention import erase_details
        erase_details(e, self.admin, "test")
        self.client.force_login(self.hr)
        resp = self.client.get(reverse("employee_edit", args=[e.pk]), follow=True)
        self.assertContains(resp, "cannot be edited")
        self.client.post(reverse("employee_active", args=[e.pk]))
        e.refresh_from_db()
        self.assertFalse(e.active)
        page = self.client.get(reverse("employee_detail", args=[e.pk]))
        self.assertContains(page, "Personal details erased on")
        self.assertNotContains(page, reverse("employee_edit", args=[e.pk]))

    def test_an_active_employee_cannot_be_erased_by_the_function(self):
        from .employee_retention import erase_details
        with self.assertRaises(ValueError):
            erase_details(self.person("Active"), self.admin, "no")

    def test_the_same_aadhaar_can_be_used_again_after_erasure(self):
        from .employee_retention import erase_details
        e = self.person("First", left=self.today - timedelta(days=400), aadhaar="123456789012")
        erase_details(e, self.admin, "test")
        again = self.person("Second", aadhaar="123456789012")                    # no duplicate error
        self.assertTrue(again.pk)

    def test_the_list_and_export_cope_with_erased_records_and_show_a_marker(self):
        import io
        from openpyxl import load_workbook
        from .employee_retention import erase_details
        e = self.person("Erased", left=self.today - timedelta(days=400))
        erase_details(e, self.admin, "test")
        self.client.force_login(self.hr)
        page = self.client.get(reverse("employee_list") + "?show=all")
        self.assertContains(page, "Details erased")
        wb = load_workbook(io.BytesIO(self.client.get(reverse("employee_export") + "?show=all").content))
        self.assertGreaterEqual(wb.active.max_row, 2)
        self.client.force_login(self.viewer)
        self.assertNotContains(self.client.get(reverse("employee_list") + "?show=all"), "Details erased")

    def test_the_list_shows_administrators_how_many_are_due(self):
        self.set_years(7)
        self.person("Due1", left=self.years_ago(8))
        self.person("Due2", left=self.years_ago(9))
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse("employee_list")), "Retention (2 due)")
        self.client.force_login(self.hr)
        self.assertNotContains(self.client.get(reverse("employee_list")), "Retention")


class SalaryHistoryTests(Base):
    """Salary history: every change is kept with its date and reason, increment letters can update the salary,
    and the amounts stay hidden from people who may not see salaries."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from .models import Employee, EmployeeOption, LetterSetup
        mk = lambda u, **kw: User.objects.create_user(u, password="Demo@12345", role=kw.pop("role", User.REQUESTER),
                                                      first_name=u.title(), **kw)
        cls.hr = mk("shr", employee_access="manage")
        cls.boss = mk("sboss", role=User.MANAGEMENT, employee_access="view")
        cls.viewer = mk("sview", employee_access="view")
        cls.admin = mk("sadmin", role=User.ADMIN, is_staff=True, is_superuser=True)
        o = EmployeeOption.objects
        cls.dept, _ = o.get_or_create(kind="department", name="Accounts")
        cls.pos, _ = o.get_or_create(kind="position", name="Accountant")
        cls.prob = o.get(kind="status", name="Probation")
        cls.conf = o.get(kind="status", name="Confirmed")
        cls.Employee = Employee
        s = LetterSetup.get()
        s.signatory_name, s.signatory_designation = "Dr. A. Kumar", "Managing Director"
        s.save()

    def payload(self, **kw):
        d = {"first_name": "Lakshmi", "last_name": "Rao", "gender": "Female", "aadhaar": "123456789012",
             "department": self.dept.pk, "position": self.pos.pk, "date_hired": "2026-01-15", "status": self.conf.pk,
             "work_location": self.kkp.pk, "salary": "600000", "nationality": "Indian"}
        d.update(kw)
        return d

    def add(self, **kw):
        self.client.force_login(self.hr)
        self.client.post(reverse("employee_new"), self.payload(**kw))
        return self.Employee.objects.order_by("-pk").first()

    def lines(self, e):
        return [(r.effective_date, r.annual_salary, r.reason) for r in e.salary_revisions.order_by("pk")]

    # --- recording ---
    def test_a_joining_salary_is_recorded_when_an_employee_is_added(self):
        e = self.add()
        self.assertEqual(self.lines(e), [(date(2026, 1, 15), "600000.00", "Joining salary")])
        self.assertFalse(self.add(aadhaar="222233334444", salary="").salary_revisions.exists())

    def test_changing_the_salary_on_the_form_adds_a_line_with_the_chosen_date(self):
        e = self.add()
        self.client.post(reverse("employee_edit", args=[e.pk]), self.payload(salary="660000", salary_effective="2026-07-01"))
        self.assertEqual(self.lines(e)[-1], (date(2026, 7, 1), "660000.00", "Changed on the record"))
        self.client.post(reverse("employee_edit", args=[e.pk]), self.payload(salary="700000"))          # no date: today
        self.assertEqual(self.lines(e)[-1][0], date.today())
        self.client.post(reverse("employee_edit", args=[e.pk]), self.payload(salary="700000", mobile="9000000000"))
        self.assertEqual(len(self.lines(e)), 3)                                                          # unchanged: no line

    def test_a_salary_that_is_removed_is_shown_as_not_set(self):
        e = self.add()
        self.client.post(reverse("employee_edit", args=[e.pk]), self.payload(salary=""))
        self.assertEqual(self.lines(e)[-1][1], "")
        self.client.get(reverse("employee_detail", args=[e.pk]) + "?reveal=1")
        page = self.client.get(reverse("employee_detail", args=[e.pk]) + "?reveal=1")
        self.assertContains(page, "Not set")

    def test_the_same_amount_is_not_recorded_twice(self):
        from . import employee_salary as sal
        e = self.add()
        self.assertIsNone(sal.record_salary(e, "600,000", date.today(), "again"))
        self.assertIsNone(sal.record_salary(e, "600000.00", date.today(), "again"))
        self.assertIsNotNone(sal.record_salary(e, "610000", date.today(), "up"))

    def test_the_excel_import_records_new_and_changed_salaries(self):
        import io
        from django.core.files.uploadedfile import SimpleUploadedFile
        from openpyxl import Workbook
        from . import employee_import as imp
        existing = self.add()
        wb = Workbook()
        ws = wb.active
        ws.title = "Employees"
        heads = [h for h, *_ in imp.COLUMNS]
        ws.append(heads)
        base = {"Gender": "Female", "Department": "Accounts", "Position": "Accountant", "Date hired": "01/02/2026",
                "Employment status": "Confirmed", "Work location": self.kkp.code}
        for first, aad, sal in (("Lakshmi", "123456789012", "720000"), ("Brand", "555566667777", "500000")):
            row = dict(base, **{"First name": first, "Last name": "Rao", "Aadhaar number": aad, "Annual salary (INR)": sal})
            ws.append([row.get(h, "") for h in heads])
        buf = io.BytesIO()
        wb.save(buf)
        self.client.force_login(self.hr)
        step = self.client.post(reverse("employee_import"), {"step": "check", "file": SimpleUploadedFile("e.xlsx", buf.getvalue())})
        self.client.post(reverse("employee_import"), {"step": "import", "token": step.context["token"]})
        self.assertEqual(self.lines(existing)[-1][1:], ("720000.00", "Changed by Excel import"))
        brand = self.Employee.objects.get(first_name="Brand")
        self.assertEqual(self.lines(brand), [(date(2026, 2, 1), "500000.00", "Joining salary (Excel import)")])

    def test_salary_history_is_encrypted_in_the_database(self):
        from django.db import connection
        self.add()
        with connection.cursor() as cur:
            cur.execute("select annual_salary from tickets_salaryrevision")
            values = [r[0] for r in cur.fetchall()]
        self.assertTrue(values and all(v.startswith("enc1:") and "600000" not in v for v in values))

    # --- showing it ---
    def test_the_history_is_hidden_until_revealed_and_only_for_people_who_may_see_salaries(self):
        e = self.add()
        self.client.post(reverse("employee_edit", args=[e.pk]), self.payload(salary="660000", salary_effective="2026-07-01"))
        url = reverse("employee_detail", args=[e.pk])
        self.client.force_login(self.hr)
        page = self.client.get(url)
        self.assertContains(page, "Salary history")
        self.assertContains(page, "Hidden")
        self.assertNotContains(page, "6,60,000")
        shown = self.client.get(url + "?reveal=1")
        self.assertContains(shown, "6,60,000")
        self.assertContains(shown, "6,00,000")
        self.assertContains(shown, "+10.0%")
        self.client.force_login(self.boss)
        self.assertContains(self.client.get(url + "?reveal=1"), "6,60,000")
        self.client.force_login(self.viewer)
        page = self.client.get(url + "?reveal=1")
        self.assertNotContains(page, "Salary history")
        self.assertNotContains(page, "6,60,000")

    def test_the_form_asks_for_an_effective_date(self):
        self.client.force_login(self.hr)
        self.assertContains(self.client.get(reverse("employee_new")), "Salary effective from")

    # --- increment letters ---
    def issue_increment(self, e, tick=True, new="720000", effective="2026-10-01"):
        from .models import LetterTemplate
        data = {"letter_date": "2026-09-20", "ctc": new, "f_effective_date": effective, "f_previous_ctc": "660000",
                "template": LetterTemplate.objects.get(sample_key="increment").pk, "action": "issue",
                "bk_name": ["Basic", "HRA", "Special"], "bk_amt": ["360000", "144000", "216000"]}
        if tick:
            data["update_salary"] = "on"
        self.client.force_login(self.hr)
        return self.client.post(reverse("letter_new", args=[e.pk, "increment"]), data)

    def test_the_increment_letter_form_is_prefilled_from_the_record(self):
        e = self.add()
        self.client.force_login(self.hr)
        state = self.client.get(reverse("letter_new", args=[e.pk, "increment"])).context["state"]
        self.assertEqual(state["fields"]["previous_ctc"], "600000")
        self.assertIsNone(state["ctc"])                                      # the new salary is for HR to type
        self.assertTrue(state["update_salary"])

    def test_issuing_an_increment_can_update_the_record_and_the_history(self):
        from .models import EmployeeLog
        e = self.add()
        resp = self.issue_increment(e)
        self.assertEqual(resp.status_code, 302)
        e.refresh_from_db()
        self.assertEqual(e.salary, "720000.00")
        line = e.salary_revisions.order_by("-pk").first()
        self.assertEqual((line.effective_date, line.annual_salary), (date(2026, 10, 1), "720000.00"))
        self.assertEqual(line.reason, f"Increment letter {e.letters.get().reference}")
        self.assertEqual(line.letter, e.letters.get())
        text = " | ".join(EmployeeLog.objects.filter(employee=e).values_list("text", flat=True))
        self.assertIn("added to the salary history by increment letter", text)
        self.assertNotIn("720000", text)

    def test_without_the_tick_the_record_and_history_stay_as_they_were(self):
        e = self.add()
        self.issue_increment(e, tick=False)
        e.refresh_from_db()
        self.assertEqual(e.salary, "600000.00")
        self.assertEqual(len(self.lines(e)), 1)
        self.assertTrue(e.letters.exists())

    # --- erasure and migration ---
    def test_erasing_a_person_removes_their_salary_history(self):
        from .employee_retention import erase_details
        e = self.add()
        self.client.post(reverse("employee_edit", args=[e.pk]), self.payload(salary="660000"))
        self.Employee.objects.filter(pk=e.pk).update(active=False, inactive_on=date(2020, 1, 1))
        e.refresh_from_db()
        self.assertEqual(e.salary_revisions.count(), 2)
        erase_details(e, self.admin, "test")
        self.assertEqual(e.salary_revisions.count(), 0)


class SalaryHistoryMigrationTests(TransactionTestCase):
    """People who already have a salary get one line of history when the migration runs."""

    def test_existing_salaries_start_a_history(self):
        from django.db import connection
        from django.db.migrations.executor import MigrationExecutor
        before = [("tickets", "0037_retention")]
        executor = MigrationExecutor(connection)
        executor.migrate(before)
        old = executor.loader.project_state(before).apps
        Centre_, Option, Emp = (old.get_model("tickets", n) for n in ("Centre", "EmployeeOption", "Employee"))
        centre = Centre_.objects.create(name="Hist Centre", code="HIS", active=True)
        opt = lambda kind, name: Option.objects.get_or_create(kind=kind, name=name)[0]
        for n, salary in ((1, "480000.00"), (2, "")):
            Emp.objects.create(employee_id=f"HIS-E000{n}", first_name=f"P{n}", last_name="Rao", gender="Female",
                               department=opt("department", "Accounts"), position=opt("position", "Accountant"),
                               date_hired=date(2025, 3, 1), status=opt("status", "Probation"), work_location=centre,
                               aadhaar=f"12345678901{n}", salary=salary)
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(executor.loader.graph.leaf_nodes())
        from .models import Employee
        one = Employee.objects.get(employee_id="HIS-E0001")
        lines = list(one.salary_revisions.all())
        self.assertEqual([(l.effective_date, l.annual_salary) for l in lines], [(date(2025, 3, 1), "480000.00")])
        self.assertFalse(Employee.objects.get(employee_id="HIS-E0002").salary_revisions.exists())


class ConsumptionReminderTests(Base):
    """Daily-entry reminders and stock alerts: who is told, when, and never twice."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from .models import ConsumptionSettings, StockItem, StockMove
        cls.gen = consumption_centre("Rem General", "RGN")
        cls.can = consumption_centre("Rem Cancer", "RCN")
        mk = lambda u, perms="", **kw: User.objects.create_user(
            u, password="Demo@12345", role=kw.pop("role", User.REQUESTER), first_name=u.title(),
            consumption_access=perms, **kw)
        cls.staff_gen = mk("rgen", "enter")
        cls.staff_gen.centres.set([cls.gen])
        cls.staff_can = mk("rcan", "enter")
        cls.staff_can.centres.set([cls.can])
        cls.staff_all = mk("rall", "enter")
        cls.fixer = mk("rfix", "correct")
        cls.stocker = mk("rstock", "stock_manage")
        cls.seer = mk("rseer", "stock_view")
        cls.admin = mk("radmin", role=User.ADMIN, is_staff=True, is_superuser=True)
        cls.tue = timezone.make_aware(datetime(2026, 12, 22, 0, 0))            # a Tuesday
        cls.Settings, cls.Item, cls.Move = ConsumptionSettings, StockItem, StockMove

    def at(self, hour, day=22, month=12):
        return timezone.make_aware(datetime(2026, month, day, hour, 0))

    def on(self, **kw):
        cfg = self.Settings.get()
        for k, v in kw.items():
            setattr(cfg, k, v)
        cfg.save()
        return cfg

    def check(self, when):
        from . import consumption_alerts
        return consumption_alerts.consumption_checks(when)

    def titles(self, user):
        return list(Notification.objects.filter(user=user).order_by("pk").values_list("title", flat=True))

    def entry(self, centre, day=date(2026, 12, 22), status="locked"):
        return ConsumptionEntry.objects.create(centre=centre, date=day, status=status)

    # --- daily entry ---
    def test_nothing_is_sent_until_the_reminders_are_switched_on(self):
        self.assertFalse(self.Settings.get().entry_reminders)
        self.assertEqual(self.check(self.at(21))[:2], (0, 0))
        self.assertEqual(Notification.objects.count(), 0)

    def test_the_centre_staff_are_reminded_once_after_the_hour(self):
        self.on(entry_reminders=True, stock_alerts=False)
        self.assertEqual(self.check(self.at(17))[:2], (0, 0))                        # too early
        self.assertEqual(self.check(self.at(18))[0], 2)                              # two centres missing
        self.assertEqual(self.titles(self.staff_gen), ["Daily entry still missing: Rem General"])
        self.assertEqual(self.titles(self.staff_can), ["Daily entry still missing: Rem Cancer"])
        self.assertEqual(len(self.titles(self.staff_all)), 2)                        # no centre assigned: both
        for quiet in (self.fixer, self.stocker, self.admin):
            self.assertEqual(self.titles(quiet), [], quiet.username)
        self.assertEqual(self.check(self.at(18)), (0, 0, 0))                         # same day: nothing again
        self.assertEqual(self.check(self.at(19))[:2], (0, 0))

    def test_a_centre_that_has_submitted_or_is_being_fixed_is_not_reminded(self):
        self.on(entry_reminders=True, stock_alerts=False)
        self.entry(self.gen)
        self.entry(self.can, status="unlocked")                                      # waiting for its fix
        self.assertEqual(self.check(self.at(19))[:2], (0, 0))
        self.assertEqual(Notification.objects.count(), 0)

    def test_the_people_who_correct_entries_get_one_summary_later(self):
        self.on(entry_reminders=True, stock_alerts=False)
        self.check(self.at(18))
        self.assertEqual(self.check(self.at(19))[1], 0)                              # before the summary hour
        self.entry(self.can)                                                         # the Cancer centre submits
        self.assertEqual(self.check(self.at(20))[1], 1)
        for user in (self.fixer, self.admin):
            titles = self.titles(user)
            self.assertEqual(titles, ["1 centre without today's daily entry"], user.username)
        body = Notification.objects.filter(user=self.fixer).get().body
        self.assertIn("Rem General", body)
        self.assertNotIn("Rem Cancer", body)
        self.assertEqual(self.titles(self.staff_gen)[-1], "Daily entry still missing: Rem General")
        self.assertEqual(self.check(self.at(21))[1], 0)                              # only once a day

    def test_sundays_are_skipped_unless_allowed(self):
        self.on(entry_reminders=True, stock_alerts=False)
        self.assertEqual(self.check(self.at(19, day=27))[:2], (0, 0))               # 27 Dec 2026 is a Sunday
        self.on(skip_sundays=False)
        self.assertEqual(self.check(self.at(19, day=27))[0], 2)

    def test_the_next_day_starts_again_and_inactive_centres_are_left_out(self):
        self.on(entry_reminders=True, stock_alerts=False)
        self.check(self.at(19))
        self.assertEqual(self.check(self.at(19, day=23))[0], 2)
        from .models import ConsumptionCentre
        ConsumptionCentre.objects.filter(centre=self.can).update(active=False)
        self.assertEqual(self.check(self.at(19, day=24))[0], 1)

    # --- stock ---
    def stock_up(self, item, qty, centre=None, kind="opening"):
        self.Move.objects.create(item=item, kind=kind, qty=Decimal(qty), centre=centre, date=date(2026, 12, 1))

    def test_low_and_negative_stock_is_announced_once_to_the_stock_team(self):
        self.on(entry_reminders=False)
        mannitol = self.Item.objects.get(name="Mannitol")
        mannitol.reorder_level = Decimal(500)
        mannitol.save()
        self.stock_up(mannitol, 300, self.gen)                                       # under its reorder level
        self.stock_up(self.Item.objects.get(name="Gastro Oral"), -40, self.can, kind="adjust")   # below zero
        self.assertEqual(self.check(self.at(8))[2], 0)                              # before the hour
        self.assertEqual(self.check(self.at(9))[2], 2)
        for user in (self.stocker, self.admin):
            self.assertEqual(self.titles(user), ["Stock needs attention: 2 items"], user.username)
        body = Notification.objects.filter(user=self.stocker).get().body
        self.assertIn("Gastro Oral at Rem Cancer: -40 ml (below zero)", body)
        self.assertIn("Mannitol at Rem General: 300 ml (at or under the reorder level of 500 ml)", body)
        for quiet in (self.seer, self.fixer, self.staff_gen):
            self.assertEqual(self.titles(quiet), [], quiet.username)
        self.assertEqual(self.check(self.at(10))[2], 0)                             # once a day
        self.assertEqual(self.check(self.at(9, day=23))[2], 0)                      # same state tomorrow: quiet

    def test_a_worse_state_or_a_second_dip_is_announced_again(self):
        mannitol = self.Item.objects.get(name="Mannitol")
        mannitol.reorder_level = Decimal(500)
        mannitol.save()
        self.stock_up(mannitol, 300, self.gen)
        self.check(self.at(9))
        self.stock_up(mannitol, -400, self.gen, kind="adjust")                      # now -100: worse
        self.assertEqual(self.check(self.at(9, day=23))[2], 1)
        self.assertIn("below zero", Notification.objects.filter(user=self.stocker).latest("pk").body)
        self.stock_up(mannitol, 2000, self.gen, kind="adjust")                      # recovered
        self.assertEqual(self.check(self.at(9, day=24))[2], 0)
        self.stock_up(mannitol, -1900, self.gen, kind="adjust")                     # low again
        self.assertEqual(self.check(self.at(9, day=25))[2], 1)

    def test_healthy_inactive_or_unwatched_stock_is_not_announced(self):
        mannitol = self.Item.objects.get(name="Mannitol")
        self.stock_up(mannitol, 300, self.gen)                                       # no reorder level: fine while positive
        unused = self.Item.objects.get(name="Gastro Oral")
        unused.active = False
        unused.save()
        self.stock_up(unused, -5, self.gen, kind="adjust")                           # inactive item
        from .models import Centre
        other = Centre.objects.create(name="Not in consumption", code="NIC", active=True)
        self.stock_up(mannitol, -900, other, kind="adjust")                          # a centre that is not set up
        self.assertEqual(self.check(self.at(9))[2], 0)
        self.assertEqual(Notification.objects.count(), 0)

    def test_stock_alerts_can_be_switched_off(self):
        self.on(stock_alerts=False)
        self.stock_up(self.Item.objects.get(name="Mannitol"), -5, self.gen, kind="adjust")
        self.assertEqual(self.check(self.at(9))[2], 0)

    # --- worker and settings page ---
    def test_the_worker_checks_every_round_and_survives_a_failure(self):
        from . import worker
        with mock.patch("tickets.consumption_alerts.consumption_checks", return_value=(0, 0, 0)) as m:
            w = worker.Worker()
            w.round()
            w.round()
        self.assertEqual(m.call_count, 2)
        with mock.patch("tickets.consumption_alerts.consumption_checks", side_effect=RuntimeError("boom")):
            worker.Worker().round()                                                  # logged, not raised

    def test_only_administrators_open_the_settings_and_they_are_checked(self):
        self.client.force_login(self.fixer)
        self.assertEqual(self.client.get(reverse("consumption_reminder_settings")).status_code, 403)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse("consumption_reminder_settings")).status_code, 200)
        for bad in ({"entry_hour": "24"}, {"escalate_hour": "-1"}, {"stock_hour": "x"}, {"entry_hour": "20", "escalate_hour": "18"}):
            data = {"entry_hour": "18", "escalate_hour": "20", "stock_hour": "9", "entry_reminders": "on"} | bad
            self.assertTrue(self.client.post(reverse("consumption_reminder_settings"), data).context["errors"], bad)
        self.assertFalse(self.Settings.get().entry_reminders)
        self.client.post(reverse("consumption_reminder_settings"), {
            "entry_hour": "17", "escalate_hour": "21", "stock_hour": "8", "entry_reminders": "on", "stock_alerts": "on"})
        cfg = self.Settings.get()
        self.assertEqual((cfg.entry_reminders, cfg.entry_hour, cfg.escalate_hour, cfg.stock_hour, cfg.skip_sundays),
                         (True, 17, 21, 8, False))
        from .models import ConsumptionLog
        self.assertTrue(ConsumptionLog.objects.filter(action="Setup", text__startswith="Reminder settings saved").exists())

    def test_the_reminders_button_is_for_administrators(self):
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse("consumption_home")), reverse("consumption_reminder_settings"))
        self.client.force_login(self.fixer)
        self.assertNotContains(self.client.get(reverse("consumption_home")), reverse("consumption_reminder_settings"))
