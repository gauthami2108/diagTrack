"""Reminders for Daily consumption, checked by the background worker every round.

Daily entry: once the day has reached the reminder hour, each centre without an entry for today has its staff reminded
(once); from the later hour, the people who correct entries and the administrators get one summary of the centres that
are still missing. An entry that is waiting to be fixed (unlocked) does not count as missing.

Stock: once a day, from the chosen hour, items that are at or under their reorder level or below zero are sent to the
stock team in one summary. An item is announced again only when its state gets worse or after it has recovered."""
from django.db.models import Q
from django.utils import timezone

from . import notify as nt
from . import stock
from .models import (ConsumptionCentre, ConsumptionEntry, ConsumptionReminder, ConsumptionSettings, StockAlert,
                     StockItem, User)


def _with_perm(perm, include_admins=True):
    people = User.objects.filter(is_active=True)
    return [u for u in people if perm in u.consumption_perms and (include_admins or not u.is_admin)]


def entry_users(centre):
    """People who enter the daily entry for this centre: 'Daily entry' users assigned to it (or to no centre at all)."""
    mine = User.objects.filter(is_active=True).filter(Q(centres=centre) | Q(centres__isnull=True)).distinct()
    return [u for u in mine if "enter" in u.consumption_perms and not u.is_admin]


def entry_checks(now, cfg):
    """Returns (staff reminders sent, summaries sent)."""
    if not cfg.entry_reminders:
        return 0, 0
    local = timezone.localtime(now)
    today, hour = local.date(), local.hour
    if (cfg.skip_sundays and today.weekday() == 6) or hour < cfg.entry_hour:
        return 0, 0
    done = set(ConsumptionEntry.objects.filter(date=today).values_list("centre_id", flat=True))
    missing = [cc.centre for cc in ConsumptionCentre.objects.filter(active=True, centre__active=True)
               .select_related("centre") if cc.centre_id not in done]
    staff = managers = 0
    sent = {(r.centre_id, r.stage) for r in ConsumptionReminder.objects.filter(date=today)}
    for centre in missing:
        if (centre.pk, ConsumptionReminder.STAFF) not in sent:
            nt.notify(entry_users(centre), None, f"Daily entry still missing: {centre.name}",
                      f"No daily entry has been submitted for {centre.name} for {today:%d %b %Y}. Please submit it.",
                      kind="other", link=f"/consumption/entry/?centre={centre.pk}")
            ConsumptionReminder.objects.get_or_create(centre=centre, date=today, stage=ConsumptionReminder.STAFF)
            staff += 1
    if hour >= cfg.escalate_hour:
        late = [c for c in missing if (c.pk, ConsumptionReminder.MANAGER) not in sent]
        if late:
            names = ", ".join(c.name for c in late)
            people = _with_perm("correct")
            nt.notify(people, None, f"{len(late)} centre{'s' if len(late) != 1 else ''} without today's daily entry",
                      f"Still missing for {today:%d %b %Y}: {names}.", urgent=False, kind="other", link="/consumption/")
            for c in late:
                ConsumptionReminder.objects.get_or_create(centre=c, date=today, stage=ConsumptionReminder.MANAGER)
            managers = 1
    return staff, managers


def stock_checks(now, cfg):
    """Returns the number of items announced."""
    local = timezone.localtime(now)
    today = local.date()
    if not cfg.stock_alerts or cfg.stock_checked_on == today or local.hour < cfg.stock_hour:
        return 0
    cfg.stock_checked_on = today
    cfg.save(update_fields=["stock_checked_on"])
    items = {i.pk: i for i in StockItem.objects.filter(active=True)}
    places = {None} | set(ConsumptionCentre.objects.filter(active=True).values_list("centre_id", flat=True))
    names = {c.centre_id: c.centre.name for c in ConsumptionCentre.objects.select_related("centre")}
    current = {}
    for (item_id, centre_id), qty in stock.balances().items():
        if item_id in items and centre_id in places:
            st = stock.state(items[item_id], qty)
            if st:
                current[(item_id, centre_id)] = (st, qty)
    known = {(a.item_id, a.centre_id): a for a in StockAlert.objects.all()}
    for key, alert in known.items():                       # recovered: forget it, so a later dip is announced
        if key not in current:
            alert.delete()
    news = []
    for key, (st, qty) in current.items():
        old = known.get(key)
        if old is None or old.state != st:
            news.append((key, st, qty))
            if old is None:
                StockAlert.objects.create(item_id=key[0], centre_id=key[1], state=st, notified_on=today)
            else:
                old.state, old.notified_on = st, today
                old.save()
    if not news:
        return 0
    news.sort(key=lambda n: (n[1] != "neg", items[n[0][0]].name))
    lines = []
    for (item_id, centre_id), st, qty in news[:12]:
        item = items[item_id]
        where = names.get(centre_id, "Head Office") if centre_id else "Head Office"
        why = "below zero" if st == "neg" else f"at or under the reorder level of {item.reorder_level:,.0f} {item.unit}"
        lines.append(f"{item.name} at {where}: {qty:,.0f} {item.unit} ({why})")
    if len(news) > 12:
        lines.append(f"and {len(news) - 12} more")
    team = _with_perm("stock_manage")
    nt.notify(team, None, f"Stock needs attention: {len(news)} item{'s' if len(news) != 1 else ''}",
              "; ".join(lines), urgent=any(n[1] == "neg" for n in news), kind="other", link="/consumption/stock/")
    return len(news)


def consumption_checks(now=None):
    """Called by the worker every round. Cheap when nothing is due."""
    now = now or timezone.now()
    cfg = ConsumptionSettings.get()
    staff, managers = entry_checks(now, cfg)
    announced = stock_checks(now, cfg)
    return staff, managers, announced
