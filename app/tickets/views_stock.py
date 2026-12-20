"""
Stock for Daily consumption: Head Office receives stock and issues it to centres; centres use it through their daily
entries (see stock.take_stock). Balances come from the ledger, so a deleted or corrected entry puts its stock back.

  stock_view    see Head Office and every centre
  stock_manage  receive, issue, opening balances, adjustments, items (also sees everything)
  enter         centre users see their own centres' stock and history only
Low or negative stock is a warning, never a block.
"""
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import stock
from .models import Centre, ConsumptionCentre, ConsumptionLog, StockItem, StockMove
from .views import role_required
from .views_consumption import _entry_centres, _log

viewer = role_required(lambda u: any(u.can_consumption(p) for p in ("stock_view", "stock_manage", "enter")))
manager = role_required(lambda u: u.can_consumption("stock_manage"))

MAX_QTY = Decimal("10000000")


def _sees_all(user):
    return user.can_consumption("stock_view") or user.can_consumption("stock_manage")


def _locations(user):
    """[(centre or None, label)] this person may see. None is Head Office."""
    if _sees_all(user):
        return [(None, "Head Office")] + [(cc.centre, cc.centre.name) for cc in
                                           ConsumptionCentre.objects.filter(centre__active=True).select_related("centre")]
    return [(cc.centre, cc.centre.name) for cc in _entry_centres(user)]


def _num(text, allow_negative=False):
    try:
        v = Decimal(str(text).replace(",", "").strip())
    except InvalidOperation:
        raise ValueError("Enter the quantity as a number.")
    if v == 0:
        raise ValueError("The quantity cannot be zero.")
    if v < 0 and not allow_negative:
        raise ValueError("The quantity must be more than zero.")
    if abs(v) > MAX_QTY:
        raise ValueError("That quantity looks like a typing slip.")
    return v.quantize(Decimal("0.01"))


@viewer
def stock_overview(request):
    locs = _locations(request.user)
    bal = stock.balances()
    items = list(StockItem.objects.all())
    cols = [{"centre": c, "label": l} for c, l in locs]
    rows = []
    for it in items:
        cells = []
        for col in cols:
            q = bal.get((it.pk, col["centre"].pk if col["centre"] else None), Decimal(0))
            cells.append({"qty": q, "state": stock.state(it, q)})
        total = sum((bal.get((it.pk, c["centre"].pk), Decimal(0)) for c in cols if c["centre"]), Decimal(0))
        if it.active or any(c["qty"] for c in cells):
            rows.append({"item": it, "cells": cells, "total": total})
    return render(request, "consumption_stock.html", {
        "cols": cols, "rows": rows, "has_ho": any(c["centre"] is None for c in cols),
        "can_manage": request.user.can_consumption("stock_manage"), "sees_all": _sees_all(request.user)})


@viewer
def stock_history(request):
    locs = _locations(request.user)
    ids = [c.pk for c, _ in locs if c]
    ho = any(c is None for c, _ in locs)
    from django.db.models import Q
    scope = Q(centre_id__in=ids)
    if ho:
        scope |= Q(centre__isnull=True) | Q(kind=StockMove.ISSUE)
    qs = StockMove.objects.filter(scope).select_related("item", "centre", "created_by", "entry")
    g = request.GET
    if g.get("item", "").isdigit():
        qs = qs.filter(item_id=int(g["item"]))
    if g.get("kind") in dict(StockMove.KINDS):
        qs = qs.filter(kind=g["kind"])
    if g.get("where") == "ho" and ho:
        qs = qs.filter(Q(centre__isnull=True) | Q(kind=StockMove.ISSUE))
    elif g.get("where", "").isdigit() and int(g["where"]) in ids:
        qs = qs.filter(centre_id=int(g["where"]))
    for key, field in (("from", "date__gte"), ("to", "date__lte")):
        try:
            qs = qs.filter(**{field: datetime.strptime(g.get(key, ""), "%Y-%m-%d").date()})
        except ValueError:
            pass
    page = Paginator(qs, 40).get_page(g.get("page"))
    return render(request, "consumption_stock_history.html", {
        "page": page, "items": StockItem.objects.all(), "kinds": StockMove.KINDS, "locs": locs, "f": g,
        "query": "&".join(f"{k}={v}" for k, v in g.items() if k != "page" and v)})


FORMS = {
    "in": {"kind": StockMove.STOCK_IN, "title": "Add stock received at Head Office", "needs_centre": False,
           "note": "Supplier or delivery reference"},
    "issue": {"kind": StockMove.ISSUE, "title": "Issue stock from Head Office to a centre", "needs_centre": True,
              "note": "Note (optional)"},
    "opening": {"kind": StockMove.OPENING, "title": "Opening balance", "needs_centre": True, "ho_ok": True,
                "note": "Note (optional)"},
    "adjust": {"kind": StockMove.ADJUST, "title": "Correct a balance", "needs_centre": True, "ho_ok": True,
               "negative": True, "note": "Reason (required)", "note_required": True},
}


@manager
def stock_move(request, form):
    cfg = FORMS.get(form)
    if not cfg:
        raise Http404
    items = StockItem.objects.filter(active=True)
    centres = [cc.centre for cc in ConsumptionCentre.objects.filter(centre__active=True).select_related("centre")]
    ctx = {"cfg": cfg, "form": form, "items": items, "centres": centres, "today": timezone.localdate(), "v": {}}
    if request.method == "POST":
        p = request.POST
        ctx["v"] = p
        errors = []
        item = items.filter(pk=p.get("item") or 0).first()
        if not item:
            errors.append("Choose the item.")
        try:
            qty = _num(p.get("qty", ""), allow_negative=cfg.get("negative", False))
        except ValueError as exc:
            errors.append(str(exc))
            qty = None
        try:
            day = datetime.strptime(p.get("date", ""), "%Y-%m-%d").date()
            if day > timezone.localdate():
                errors.append("The date cannot be in the future.")
        except ValueError:
            errors.append("Enter a valid date.")
            day = None
        centre = None
        where = p.get("centre", "")
        if cfg["needs_centre"]:
            if where == "ho" and cfg.get("ho_ok"):
                centre = None
            else:
                centre = next((c for c in centres if str(c.pk) == where), None)
                if centre is None:
                    errors.append("Choose the centre." if not cfg.get("ho_ok") else "Choose Head Office or a centre.")
        note = " ".join(p.get("notes", "").split())[:250]
        if cfg.get("note_required") and not note:
            errors.append("Give the reason for the correction.")
        if not errors:
            move = StockMove.objects.create(item=item, kind=cfg["kind"], qty=qty, centre=centre, date=day,
                                            notes=note, created_by=request.user)
            where_label = centre.name if centre else "Head Office"
            _log(request.user, cfg["title"], text=f"{item.name}: {qty:,.2f} {item.unit}, {where_label}"
                 + (f" ({note})" if note else ""), label="Stock")
            messages.success(request, f"{item.name}: {qty:,.2f} {item.unit} recorded.")
            touched = [(centre, [item.pk])]
            if cfg["kind"] == StockMove.ISSUE:
                touched.append((None, [item.pk]))
            for c, ids in touched:
                for w in stock.warnings_for(c, ids):
                    messages.warning(request, w)
            return redirect("stock_overview")
        ctx["errors"] = errors
    return render(request, "consumption_stock_form.html", ctx)


@manager
def stock_items(request):
    if request.method == "POST":
        p = request.POST
        name = " ".join(p.get("name", "").split())[:80]
        unit = p.get("unit", "").strip()[:15] or "ml"
        category = p.get("category", "").strip()[:40]
        try:
            level = Decimal(p["reorder_level"].replace(",", "")) if p.get("reorder_level", "").strip() else None
            if level is not None and level < 0:
                raise InvalidOperation
        except (InvalidOperation, KeyError):
            messages.error(request, "The reorder level must be a number, or left empty.")
            return redirect("stock_items")
        if p.get("do") == "add":
            if not name:
                messages.error(request, "Type the item name.")
            elif StockItem.objects.filter(name__iexact=name).exists():
                messages.error(request, f"{name} already exists.")
            else:
                StockItem.objects.create(name=name, unit=unit, category=category, reorder_level=level)
                _log(request.user, "Stock item added", text=name, label="Stock")
                messages.success(request, f"{name} added. Tie it to a daily form row under Setup if centres use it up.")
        elif p.get("do") == "edit":
            it = get_object_or_404(StockItem, pk=p.get("id") or 0)
            if not name or StockItem.objects.filter(name__iexact=name).exclude(pk=it.pk).exists():
                messages.error(request, "Give the item a name that is not already used.")
            else:
                it.name, it.unit, it.category, it.reorder_level = name, unit, category, level
                it.active = p.get("active") == "on"
                it.save()
                _log(request.user, "Stock item changed", text=name, label="Stock")
                messages.success(request, f"{it.name} saved.")
        return redirect("stock_items")
    return render(request, "consumption_stock_items.html", {"items": StockItem.objects.all()})
