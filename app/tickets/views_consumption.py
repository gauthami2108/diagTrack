"""
Daily consumption (a separate module, like Insurance and Employee records).

Each centre sends one entry per day: cases, contrast cases, interventions, film sheets and contrast used. Entries lock
when they are submitted. An administrator or a user with the "Correct entries" permission can unlock one; the centre
then fixes it and saving locks it again.

Permissions (ticked per user; administrators have all):
  enter    submit for the user's own centres (all centres if none are assigned), see those entries
  reports  reports for every centre, with print
  export   download reports to Excel
  correct  unlock, edit and delete entries, see the activity log
Only administrators change the form layout (Setup).
"""
import io
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import stock
from .models import (Centre, ConsumptionCentre, ConsumptionEntry, ConsumptionLog, ConsumptionModality,
                     ConsumptionRow, ConsumptionSection, ConsumptionValue, StockItem)
from .views import admin_only, role_required

MAX_CELL = Decimal("100000")  # no single figure on the form is larger than this; bigger is a typing slip


def _any(*perms):
    return role_required(lambda u: any(u.can_consumption(p) for p in perms))


member = _any("enter", "reports", "correct", "stock_view", "stock_manage")
reporter = _any("reports")
exporter = _any("export")
corrector = _any("correct")


def _log(user, action, entry=None, text="", label=""):
    ConsumptionLog.objects.create(
        entry=entry, actor=user, action=action[:40], text=text[:500],
        label=(label or (f"{entry.centre.name}, {entry.date:%d %b %Y}" if entry else ""))[:250])


# --------------------------------------------------------------------------
# Who may use which centre
# --------------------------------------------------------------------------
def _enabled():
    return ConsumptionCentre.objects.filter(active=True, centre__active=True).select_related("centre")


def _entry_centres(user):
    """Centres this person may enter or fix: their own, or all for administrators and correctors."""
    qs = _enabled()
    if user.can_consumption("correct"):
        return qs
    assigned = list(user.centres.values_list("pk", flat=True))
    return qs.filter(centre_id__in=assigned) if assigned else qs


def _visible_centres(user):
    """Centres whose entries and totals this person may read."""
    if user.can_consumption("reports") or user.can_consumption("correct"):
        return _enabled()
    return _entry_centres(user) if user.can_consumption("enter") else _enabled().none()


# --------------------------------------------------------------------------
# The form layout of one centre
# --------------------------------------------------------------------------
def _sections():
    return ConsumptionSection.objects.prefetch_related("modalities", "rows")


def _layout(cc, sections=None):
    """[{section, cols, rows}] for a centre: the section's columns and rows that this centre uses."""
    mods = set(cc.modalities.values_list("pk", flat=True))
    rows = set(cc.rows.values_list("pk", flat=True))
    out = []
    for sec in sections or _sections():
        cols = [m for m in sec.modalities.all() if m.active and m.pk in mods]
        rws = [r for r in sec.rows.all() if r.active and r.pk in rows]
        if cols and rws:
            out.append({"section": sec, "cols": cols, "rows": rws})
    return out


def _union_layout(ccs):
    """The combined layout for several centres (used for 'All centres' in reports)."""
    out = {}
    for cc in ccs:
        for block in _layout(cc):
            sec = block["section"]
            cur = out.setdefault(sec.pk, {"section": sec, "cols": [], "rows": []})
            cur["cols"] += [c for c in block["cols"] if c not in cur["cols"]]
            cur["rows"] += [r for r in block["rows"] if r not in cur["rows"]]
    for cur in out.values():
        cur["cols"].sort(key=lambda m: (m.order, m.name))
        cur["rows"].sort(key=lambda r: (r.order, r.pk))
    return sorted(out.values(), key=lambda b: (b["section"].order, b["section"].pk))


def _date(text, default=None):
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return default


# --------------------------------------------------------------------------
# Dashboard
# --------------------------------------------------------------------------
@member
def consumption_home(request):
    perms = request.user.consumption_perms
    if not perms & {"enter", "reports", "correct"}:
        return redirect("stock_overview")
    centres = list(_visible_centres(request.user))
    today = timezone.localdate()
    ids = [c.centre_id for c in centres]
    todays = {e.centre_id: e for e in ConsumptionEntry.objects.filter(date=today, centre_id__in=ids)}
    status = [{"centre": c.centre, "entry": todays.get(c.centre_id)} for c in centres]
    recent = (ConsumptionEntry.objects.filter(centre_id__in=ids).select_related("centre", "submitted_by")
              .order_by("-date", "-submitted_at")[:10])
    return render(request, "consumption_home.html", {
        "status": status, "today": today, "recent": recent, "n_centres": len(centres),
        "n_done": len(todays), "n_pending": len(centres) - len(todays),
        "can_enter": request.user.can_consumption("enter") or request.user.can_consumption("correct"),
        "stock_alerts": (stock.alert_count({None} | set(ids)) if perms & {"stock_view", "stock_manage"} else None),
        "can_stock": bool(perms & {"stock_view", "stock_manage", "enter"}),
    })


# --------------------------------------------------------------------------
# Daily entry
# --------------------------------------------------------------------------
def _grid(layout, values, posted=None):
    """Blocks of rows with one cell per column, filled from saved values or from a failed post."""
    grid = []
    for block in layout:
        rows = []
        for r in block["rows"]:
            cells = []
            for m in block["cols"]:
                name = f"v_{r.pk}_{m.pk}"
                if posted is not None:
                    v = posted.get(name, "")
                else:
                    v = values.get((r.pk, m.pk))
                    v = "" if v is None else format(v.normalize(), "f")
                cells.append({"name": name, "value": v, "modality": m})
            rows.append({"row": r, "cells": cells})
        grid.append({"section": block["section"], "cols": block["cols"], "rows": rows})
    return grid


def _parse(request, layout):
    """Read the posted numbers. Returns ({(row, modality): Decimal}, [problems])."""
    out, problems = {}, []
    for block in layout:
        for m in block["cols"]:
            counted_total = {}
            for r in block["rows"]:
                raw = request.POST.get(f"v_{r.pk}_{m.pk}", "").strip()
                if raw == "":
                    continue
                try:
                    v = Decimal(raw)
                except InvalidOperation:
                    problems.append(f"{block['section'].title}, {r.name}, {m.name}: '{raw}' is not a number.")
                    continue
                if v < 0:
                    problems.append(f"{block['section'].title}, {r.name}, {m.name}: cannot be negative.")
                    continue
                if v > MAX_CELL:
                    problems.append(f"{block['section'].title}, {r.name}, {m.name}: {raw} looks like a typing slip.")
                    continue
                out[(r.pk, m.pk)] = v
            main = next((r for r in block["rows"] if r.counts and not r.part_of_total), None)
            if main is not None:
                total = out.get((main.pk, m.pk), Decimal(0))
                for r in block["rows"]:
                    if r.part_of_total and out.get((r.pk, m.pk), Decimal(0)) > total:
                        problems.append(f"{block['section'].title}, {m.name}: {r.name} cannot be more than {main.name}.")
    return out, problems


@member
def consumption_entry(request):
    user = request.user
    allowed = list(_entry_centres(user))
    if not (user.can_consumption("enter") or user.can_consumption("correct")):
        raise Http404
    if not allowed:
        return render(request, "consumption_entry.html", {"none": True})
    src = request.POST if request.method == "POST" else request.GET
    wanted = src.get("centre")
    cc = next((c for c in allowed if str(c.centre_id) == wanted), None)
    if cc is None:
        if wanted and request.method == "POST":
            raise PermissionDenied
        cc = allowed[0]
    today = timezone.localdate()
    day = _date(src.get("date"), today)
    if day > today:
        day = today
        messages.error(request, "An entry cannot be for a future date.")
    existing = ConsumptionEntry.objects.filter(centre=cc.centre, date=day).first()
    corrector_ = user.can_consumption("correct")
    if existing and existing.locked and not corrector_:
        messages.info(request, f"The entry for {cc.centre.name} on {day:%d %b %Y} is locked. "
                               "Ask a person who can correct entries to unlock it.")
        return redirect("consumption_detail", existing.pk)
    layout = _layout(cc)
    values = {}
    if existing:
        values = {(v.row_id, v.modality_id): v.value for v in existing.values.all()}
    problems = []
    posted = None
    if request.method == "POST":
        posted = request.POST
        parsed, problems = _parse(request, layout)
        if not problems:
            try:
                with transaction.atomic():
                    if existing:
                        entry = existing
                        entry.values.all().delete()
                        was_locked = entry.locked
                        entry.updated_by = user
                        entry.status = ConsumptionEntry.LOCKED
                        entry.save()
                        action = "Edited" if was_locked else "Saved after unlock"
                    else:
                        entry = ConsumptionEntry.objects.create(
                            centre=cc.centre, date=day, status=ConsumptionEntry.LOCKED,
                            submitted_by=user, updated_by=user)
                        action = "Submitted"
                    ConsumptionValue.objects.bulk_create([
                        ConsumptionValue(entry=entry, row_id=r, modality_id=m, value=v)
                        for (r, m), v in parsed.items()])
                    _log(user, action, entry, f"{len(parsed)} figures")
                    touched = stock.take_stock(entry, user)
            except IntegrityError:
                messages.error(request, "An entry for this centre and date was saved a moment ago. Open it again.")
                return redirect("consumption_list")
            messages.success(request, f"{cc.centre.name}, {day:%d %b %Y}: entry saved and locked.")
            for w in stock.warnings_for(cc.centre, touched):
                messages.warning(request, w)
            return redirect("consumption_detail", entry.pk)
    return render(request, "consumption_entry.html", {
        "centres": allowed, "cc": cc, "day": day, "today": today, "existing": existing,
        "grid": _grid(layout, values, posted), "problems": problems})


# --------------------------------------------------------------------------
# Entries
# --------------------------------------------------------------------------
@member
def consumption_list(request):
    centres = list(_visible_centres(request.user))
    ids = [c.centre_id for c in centres]
    g = request.GET
    qs = ConsumptionEntry.objects.filter(centre_id__in=ids).select_related("centre", "submitted_by")
    centre = g.get("centre", "")
    if centre.isdigit() and int(centre) in ids:
        qs = qs.filter(centre_id=int(centre))
    start, end = _date(g.get("from")), _date(g.get("to"))
    if start:
        qs = qs.filter(date__gte=start)
    if end:
        qs = qs.filter(date__lte=end)
    if g.get("status") in ("locked", "unlocked"):
        qs = qs.filter(status=g["status"])
    page = Paginator(qs, 30).get_page(g.get("page"))
    return render(request, "consumption_list.html", {
        "page": page, "centres": centres, "f": {"centre": centre, "from": g.get("from", ""), "to": g.get("to", ""),
                                               "status": g.get("status", "")},
        "can_correct": request.user.can_consumption("correct"),
        "query": "&".join(f"{k}={v}" for k, v in g.items() if k != "page" and v)})


def _get_entry(user, pk):
    entry = get_object_or_404(ConsumptionEntry.objects.select_related("centre", "submitted_by"), pk=pk)
    if entry.centre_id not in {c.centre_id for c in _visible_centres(user)}:
        raise Http404
    return entry


@member
def consumption_detail(request, pk):
    entry = _get_entry(request.user, pk)
    cc = get_object_or_404(ConsumptionCentre, centre=entry.centre)
    values = {(v.row_id, v.modality_id): v.value for v in entry.values.all()}
    blocks = []
    for block in _layout(cc):
        rows = [{"row": r, "cells": [values.get((r.pk, m.pk)) for m in block["cols"]]} for r in block["rows"]]
        blocks.append({"section": block["section"], "cols": block["cols"], "rows": rows})
    can_correct = request.user.can_consumption("correct")
    can_fix = can_correct or (not entry.locked and entry.centre_id in {c.centre_id for c in _entry_centres(request.user)})
    return render(request, "consumption_detail.html", {
        "e": entry, "blocks": blocks, "can_correct": can_correct, "can_fix": can_fix,
        "log": entry.log.select_related("actor")[:15] if can_correct else []})


@corrector
@require_POST
def consumption_lock(request, pk):
    entry = _get_entry(request.user, pk)
    if entry.locked:
        entry.status = ConsumptionEntry.UNLOCKED
        _log(request.user, "Unlocked", entry)
        messages.success(request, "Unlocked. The centre can now fix it; saving locks it again.")
    else:
        entry.status = ConsumptionEntry.LOCKED
        _log(request.user, "Locked", entry)
        messages.success(request, "Locked.")
    entry.updated_by = request.user
    entry.save()
    if request.POST.get("next") == "list":
        return redirect("consumption_list")
    return redirect("consumption_detail", entry.pk)


@corrector
@require_POST
def consumption_delete(request, pk):
    entry = _get_entry(request.user, pk)
    _log(request.user, "Deleted", entry, "The entry and its figures were removed; the stock it used is back")
    label = f"{entry.centre.name}, {entry.date:%d %b %Y}"
    entry.delete()
    messages.success(request, f"Entry for {label} deleted.")
    return redirect("consumption_list")


# --------------------------------------------------------------------------
# Reports
# --------------------------------------------------------------------------
def _period(g):
    today = timezone.localdate()
    kind = g.get("period") if g.get("period") in ("daily", "weekly", "monthly", "custom") else "weekly"
    day = _date(g.get("date"), today)
    if kind == "daily":
        return kind, day, day, f"Day: {day:%d %b %Y}"
    if kind == "weekly":  # Sunday to Saturday
        start = day - timedelta(days=(day.weekday() + 1) % 7)
        end = start + timedelta(days=6)
        return kind, start, end, f"Week: {start:%d %b} to {end:%d %b %Y}"
    if kind == "monthly":
        start = day.replace(day=1)
        end = (start.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        return kind, start, end, f"Month: {start:%B %Y}"
    start = _date(g.get("from"), day - timedelta(days=6))
    end = _date(g.get("to"), day)
    if end < start:
        start, end = end, start
    return kind, start, end, f"{start:%d %b %Y} to {end:%d %b %Y}"


def build_report(ccs, start, end):
    """Totals per section, row and column, plus one headline figure per section."""
    ids = [c.centre_id for c in ccs]
    entries = ConsumptionEntry.objects.filter(centre_id__in=ids, date__gte=start, date__lte=end)
    sums = {(x["row_id"], x["modality_id"]): x["t"] for x in
            ConsumptionValue.objects.filter(entry__in=entries).values("row_id", "modality_id").annotate(t=Sum("value"))}
    blocks, kpis = [], []
    layout = _layout(ccs[0]) if len(ccs) == 1 else _union_layout(ccs)
    for block in layout:
        rows, col_totals = [], defaultdict(Decimal)
        for r in block["rows"]:
            cells = [sums.get((r.pk, m.pk), Decimal(0)) for m in block["cols"]]
            rows.append({"row": r, "cells": cells, "total": sum(cells, Decimal(0))})
            if r.counts:
                for m, v in zip(block["cols"], cells):
                    col_totals[m.pk] += v
        totals = [col_totals[m.pk] for m in block["cols"]]
        grand = sum(totals, Decimal(0))
        blocks.append({"section": block["section"], "cols": block["cols"], "rows": rows,
                       "totals": totals, "grand": grand})
        kpis.append({"title": block["section"].title, "value": grand, "unit": block["section"].unit})
    return {"blocks": blocks, "kpis": kpis, "n_entries": entries.count(), "entries": entries}


@reporter
def consumption_reports(request):
    ccs = list(_enabled())
    g = request.GET
    chosen = g.get("centre", "")
    sel = [c for c in ccs if str(c.centre_id) == chosen]
    if not sel:
        chosen = "all"
        sel = ccs
    kind, start, end, label = _period(g)
    report = build_report(sel, start, end) if sel else None
    return render(request, "consumption_reports.html", {
        "ccs": ccs, "chosen": chosen, "kind": kind, "start": start, "end": end, "label": label, "report": report,
        "day": _date(g.get("date"), timezone.localdate()), "can_export": request.user.can_consumption("export"),
        "title": sel[0].centre.name if len(sel) == 1 else "All centres",
        "query": "&".join(f"{k}={v}" for k, v in g.items() if v)})


@exporter
def consumption_export(request):
    from openpyxl import Workbook
    from openpyxl.styles import Font
    ccs = list(_enabled())
    g = request.GET
    sel = [c for c in ccs if str(c.centre_id) == g.get("centre", "")] or ccs
    if not sel:
        raise Http404
    kind, start, end, label = _period(g)
    report = build_report(sel, start, end)
    bold = Font(bold=True)
    wb = Workbook()
    ws = wb.active
    ws.title = "Totals"
    ws.append([sel[0].centre.name if len(sel) == 1 else "All centres", label, f"{report['n_entries']} entries"])
    ws["A1"].font = bold
    for b in report["blocks"]:
        ws.append([])
        unit = f" ({b['section'].unit})" if b["section"].unit else ""
        ws.append([b["section"].title + unit, *[m.name for m in b["cols"]], "Total"])
        for c in ws[ws.max_row]:
            c.font = bold
        for r in b["rows"]:
            ws.append([r["row"].name, *[float(x) for x in r["cells"]], float(r["total"])])
        ws.append(["TOTAL", *[float(x) for x in b["totals"]], float(b["grand"])])
        for c in ws[ws.max_row]:
            c.font = bold
    ws.column_dimensions["A"].width = 30
    det = wb.create_sheet("Daily detail")
    det.append(["Date", "Centre", "Section", "Item", "Modality", "Value"])
    for c in det[1]:
        c.font = bold
    vals = (ConsumptionValue.objects.filter(entry__in=report["entries"])
            .select_related("entry__centre", "row__section", "modality")
            .order_by("entry__date", "entry__centre__name", "row__section__order", "row__order", "modality__order"))
    n = 0
    for v in vals:
        det.append([v.entry.date, v.entry.centre.name, v.row.section.title, v.row.name, v.modality.name, float(v.value)])
        det.cell(det.max_row, 1).number_format = "dd mmm yyyy"
        n += 1
    for col, w in zip("ABCDEF", (14, 26, 18, 24, 16, 12)):
        det.column_dimensions[col].width = w
    buf = io.BytesIO()
    wb.save(buf)
    _log(request.user, "Exported", text=f"{label}, {n} figures", label=ws["A1"].value)
    resp = HttpResponse(buf.getvalue(),
                        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    resp["Content-Disposition"] = f'attachment; filename="consumption-{start:%Y%m%d}-{end:%Y%m%d}.xlsx"'
    return resp


# --------------------------------------------------------------------------
# Activity log
# --------------------------------------------------------------------------
@corrector
def consumption_log(request):
    page = Paginator(ConsumptionLog.objects.select_related("actor"), 40).get_page(request.GET.get("page"))
    return render(request, "consumption_log.html", {"page": page})


# --------------------------------------------------------------------------
# Setup (administrators)
# --------------------------------------------------------------------------
@admin_only
def consumption_setup(request):
    if request.method == "POST":
        do = request.POST.get("do", "")
        p = request.POST
        if do == "add_centre":
            centre = get_object_or_404(Centre, pk=p.get("centre") or 0)
            cc, made = ConsumptionCentre.objects.get_or_create(centre=centre)
            if made:
                cc.modalities.set(ConsumptionModality.objects.filter(active=True))
                cc.rows.set(ConsumptionRow.objects.filter(active=True))
                _log(request.user, "Setup", text=f"Centre added: {centre.name}", label="Setup")
                messages.success(request, f"{centre.name} added. Untick what it does not use.")
            return redirect("consumption_setup")
        if do == "centre":
            cc = get_object_or_404(ConsumptionCentre, pk=p.get("id") or 0)
            cc.active = p.get("active") == "on"
            cc.save()
            cc.modalities.set(ConsumptionModality.objects.filter(pk__in=p.getlist("modalities")))
            cc.rows.set(ConsumptionRow.objects.filter(pk__in=p.getlist("rows")))
            _log(request.user, "Setup", text=f"Layout saved for {cc.centre.name}", label="Setup")
            messages.success(request, f"{cc.centre.name} saved.")
            return redirect("consumption_setup")
        if do == "remove_centre":
            cc = get_object_or_404(ConsumptionCentre, pk=p.get("id") or 0)
            from .models import StockMove
            if (ConsumptionEntry.objects.filter(centre=cc.centre).exists()
                    or StockMove.objects.filter(centre=cc.centre).exists()):
                messages.error(request, f"{cc.centre.name} already has daily entries or stock, so it cannot be removed. "
                                        "Untick 'Sends daily entries' to switch it off instead.")
            else:
                name = cc.centre.name
                cc.delete()
                _log(request.user, "Setup", text=f"Centre removed: {name}", label="Setup")
                messages.success(request, f"{name} removed from Daily consumption. It is still a centre in DiagTrack.")
            return redirect("consumption_setup")
        if do == "add_modality":
            name = " ".join(p.get("name", "").split())[:40]
            if name:
                ConsumptionModality.objects.get_or_create(
                    name=name, defaults={"order": ConsumptionModality.objects.count() + 1})
                _log(request.user, "Setup", text=f"Modality added: {name}", label="Setup")
                messages.success(request, f"{name} added. Tick it under the sections and centres that use it.")
            return redirect("consumption_setup")
        if do == "toggle_modality":
            m = get_object_or_404(ConsumptionModality, pk=p.get("id") or 0)
            m.active = not m.active
            m.save()
            messages.success(request, f"{m.name} {'is back' if m.active else 'hidden from the form'}.")
            return redirect("consumption_setup")
        if do == "section":
            sec = get_object_or_404(ConsumptionSection, pk=p.get("id") or 0)
            sec.unit = p.get("unit", "").strip()[:10]
            sec.save()
            sec.modalities.set(ConsumptionModality.objects.filter(pk__in=p.getlist("modalities")))
            for r in sec.rows.all():
                r.active = p.get(f"active_{r.pk}") == "on"
                r.counts = p.get(f"counts_{r.pk}") == "on"
                r.part_of_total = p.get(f"part_{r.pk}") == "on"
                r.stock_item = StockItem.objects.filter(pk=p.get(f"item_{r.pk}") or 0).first()
                r.save()
            _log(request.user, "Setup", text=f"Section saved: {sec.title}", label="Setup")
            messages.success(request, f"{sec.title} saved.")
            return redirect("consumption_setup")
        if do == "add_row":
            sec = get_object_or_404(ConsumptionSection, pk=p.get("id") or 0)
            name = " ".join(p.get("name", "").split())[:80]
            if name:
                row, made = ConsumptionRow.objects.get_or_create(
                    section=sec, name=name,
                    defaults={"order": sec.rows.count() + 1, "counts": p.get("counts") == "on",
                              "part_of_total": p.get("part") == "on",
                              "stock_item": StockItem.objects.filter(pk=p.get("item") or 0).first()})
                if made:
                    for cc in ConsumptionCentre.objects.all():
                        cc.rows.add(row)
                    _log(request.user, "Setup", text=f"Row added: {sec.title}, {name}", label="Setup")
                    messages.success(request, f"{name} added to {sec.title} for every centre. Untick it for the centres that do not use it.")
                else:
                    messages.info(request, f"{name} is already in {sec.title}.")
            return redirect("consumption_setup")
        raise Http404
    sections = list(_sections().prefetch_related("rows"))
    mods = list(ConsumptionModality.objects.all())
    ccs = list(ConsumptionCentre.objects.select_related("centre").prefetch_related("modalities", "rows"))
    for cc in ccs:
        cc.mod_ids = {m.pk for m in cc.modalities.all()}
        cc.row_ids = {r.pk for r in cc.rows.all()}
    for sec in sections:
        sec.mod_ids = {m.pk for m in sec.modalities.all()}
    free = Centre.objects.filter(active=True).exclude(consumption__isnull=False)
    return render(request, "consumption_setup.html", {
        "sections": sections, "mods": mods, "ccs": ccs, "free_centres": free,
        "stock_items": StockItem.objects.filter(active=True)})


@admin_only
def consumption_reminder_settings(request):
    from .models import ConsumptionSettings
    cfg = ConsumptionSettings.get()
    errors = []
    if request.method == "POST":
        p = request.POST

        def hour(name, current):
            try:
                v = int(p.get(name, ""))
                if not 0 <= v <= 23:
                    raise ValueError
                return v
            except ValueError:
                errors.append("Hours are whole numbers from 0 to 23.")
                return current
        entry_hour, escalate_hour, stock_hour = hour("entry_hour", cfg.entry_hour), hour("escalate_hour", cfg.escalate_hour), \
            hour("stock_hour", cfg.stock_hour)
        if not errors and escalate_hour < entry_hour:
            errors.append("The summary for the people who correct entries cannot come before the reminder to the centres.")
        if not errors:
            cfg.entry_reminders = p.get("entry_reminders") == "on"
            cfg.skip_sundays = p.get("skip_sundays") == "on"
            cfg.stock_alerts = p.get("stock_alerts") == "on"
            cfg.entry_hour, cfg.escalate_hour, cfg.stock_hour = entry_hour, escalate_hour, stock_hour
            cfg.save()
            _log(request.user, "Setup", text="Reminder settings saved: daily entry "
                 + (f"from {entry_hour}:00, summary from {escalate_hour}:00" if cfg.entry_reminders else "off")
                 + "; stock alerts " + (f"from {stock_hour}:00" if cfg.stock_alerts else "off"), label="Setup")
            messages.success(request, "Reminder settings saved.")
            return redirect("consumption_reminder_settings")
    return render(request, "consumption_reminders.html", {"cfg": cfg, "errors": errors})
