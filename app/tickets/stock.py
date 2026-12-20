"""Stock ledger for Daily consumption: balances are worked out from the moves, never stored."""
from collections import defaultdict
from decimal import Decimal

from django.db.models import Sum

from .models import ConsumptionValue, StockItem, StockMove

HO = None  # a move's centre is empty for Head Office


def balances():
    """{(item_id, centre_id or None): Decimal}. None means Head Office."""
    bal = defaultdict(Decimal)
    rows = StockMove.objects.values("item_id", "kind", "centre_id").annotate(t=Sum("qty"))
    for r in rows:
        i, c, t, k = r["item_id"], r["centre_id"], r["t"], r["kind"]
        if k in (StockMove.OPENING, StockMove.ADJUST):
            bal[(i, c)] += t
        elif k == StockMove.STOCK_IN:
            bal[(i, HO)] += t
        elif k == StockMove.ISSUE:
            bal[(i, HO)] -= t
            bal[(i, c)] += t
        elif k == StockMove.CONSUMED:
            bal[(i, c)] -= t
    return bal


def state(item, qty):
    """'neg', 'low' or '' for a balance."""
    if qty < 0:
        return "neg"
    if item.reorder_level is not None and qty <= item.reorder_level:
        return "low"
    return ""


def take_stock(entry, user):
    """Replace the 'used' moves of a daily entry with the totals of what it now says.

    Each contrast or film row tied to a stock item deducts the sum of its columns. Returns the item ids touched."""
    entry.moves.filter(kind=StockMove.CONSUMED).delete()
    totals = defaultdict(Decimal)
    for v in ConsumptionValue.objects.filter(entry=entry, row__stock_item__isnull=False).select_related("row"):
        totals[v.row.stock_item_id] += v.value
    StockMove.objects.bulk_create([
        StockMove(item_id=i, kind=StockMove.CONSUMED, qty=t, centre=entry.centre, date=entry.date,
                  entry=entry, created_by=user)
        for i, t in totals.items() if t > 0])
    return list(totals)


def warnings_for(centre, item_ids):
    """Plain sentences for items at a centre that are now below zero or at or under their reorder level."""
    if not item_ids:
        return []
    bal = balances()
    out = []
    for item in StockItem.objects.filter(pk__in=item_ids):
        q = bal.get((item.pk, centre.pk if centre else None), Decimal(0))
        st = state(item, q)
        where = centre.name if centre else "Head Office"
        if st == "neg":
            out.append(f"{item.name} at {where} is now {q:,.2f} {item.unit}. Opening stock or a delivery may be missing.")
        elif st == "low":
            out.append(f"{item.name} at {where} is low: {q:,.2f} {item.unit} left (reorder level {item.reorder_level:,.2f}).")
    return out


def alert_count(locations):
    """How many (item, location) pairs are negative or low, for the dashboard."""
    bal = balances()
    items = {i.pk: i for i in StockItem.objects.filter(active=True)}
    n = 0
    for (i, c), q in bal.items():
        if i in items and (c in locations) and state(items[i], q):
            n += 1
    return n
