"""
سفارش‌ها and برنامه تولید in the smart analysis: what was ordered, where each
open row is stuck and since when, how full the lines are, and what will be late.

Read from the order sheets and the plan themselves (:mod:`apps.orders`), through
the same doors the pages use: `visible_sheets` for the rows, `jobs_for` for the
jobs, and the modules «سفارش‌ها» / «برنامه تولید» for whether there is a section
at all. So nobody reads here a row they could not open there, and «نمابر مهر»
stays hidden from whoever it is hidden from.

Two kinds of sentence live side by side. What *happened* (orders sent, rolls
made) belongs to the month on the picker. Where things *stand* is this moment's,
and is only said beside the running month or the one just ended.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, timedelta
from statistics import median

from django.utils import timezone

from apps.core import jalali
from apps.dashboards.insights import (
    BAD, GOOD, INFO, WARN, Ctx, Finding, V, _progress, _section, change, trend_word,
)

#: A row waiting longer than this for one person's step is worth a sentence.
SLOW_DAYS = 3
#: Shifts a line has in a week of six working days.
AHEAD_DAYS = 7


def can_read_orders(user) -> bool:
    from apps.accounts.modules import has

    return has(user, "orders")


def can_read_plan(user) -> bool:
    from apps.accounts.modules import has

    return has(user, "production_plan")


# ---------------------------------------------------------------------------
# Small things both sections and «بپرس» use
# ---------------------------------------------------------------------------

_FA = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


def fa(v) -> str:
    return str(v).translate(_FA)


def day(d: date | None) -> str:
    """«۲ دی»."""
    if not d:
        return "—"
    _, m, dd = jalali.from_gregorian(d)
    return fa(f"{dd} {jalali.MONTHS_FA[m]}")


def bounds(period) -> tuple[date, date]:
    y, m = period.jalali_year, period.jalali_month
    return jalali.to_gregorian(y, m, 1), jalali.to_gregorian(y, m, jalali.month_days(y, m))


def is_live(period) -> bool:
    """The running month or the one just ended: «now» still means something beside it."""
    y, m, _ = jalali.from_gregorian(timezone.localdate())
    return 0 <= (y * 12 + m) - (period.jalali_year * 12 + period.jalali_month) <= 1


def _on(dt) -> date | None:
    return timezone.localtime(dt).date() if dt else None


def _row(label, now, before, unit="number", higher_is_good=True) -> dict:
    return {"label": label, "now": V(now, unit), "before": V(before, unit),
            "change": V(None if now is None or before is None else change(now, before), "percent"),
            "higher_is_good": higher_is_good}


def quoted(pairs, key="t", unit="number", suffix="") -> tuple[str, dict]:
    """«الف» ({t0} رول)، «ب» ({t1} رول) … with the numbers beside the text."""
    text = "، ".join(f"«{n}» ({{{key}{i}}}{suffix})" for i, (n, _) in enumerate(pairs))
    return text, {f"{key}{i}": V(v, unit) for i, (_, v) in enumerate(pairs)}


# ---------------------------------------------------------------------------
# Orders
# ---------------------------------------------------------------------------

def order_lines(user):
    """Every real row that was sent, that this person may open."""
    from apps.orders.models import OrderLine, Stage
    from apps.orders.views import visible_sheets

    return (OrderLine.objects.filter(sheet__in=visible_sheets(user).exclude(number=""))
            .exclude(stage=Stage.DRAFT).select_related("sheet", "marketer")
            .prefetch_related("jobs__runs__machine", "jobs__outputs", "dispatches")
            .order_by("sheet_id", "row"))


#: Where an open row is, in the order it travels. One place per row: the first
#: step somebody still has to take on it.
PLACES = (
    ("revision", "برگشت برای اصلاح", "کارشناس ثبت‌کننده"),
    ("sales", "امضای مدیر فروش", "مدیر فروش"),
    ("support", "امضای پشتیبانی", "مدیر پشتیبانی"),
    ("ceo", "امضای مدیرعامل", "مدیرعامل"),
    ("shortage", "کسری بی‌تکلیف", "مدیر پشتیبانی"),
    ("release", "تأیید ارسال مدیر فروش", "مدیر فروش"),
    ("ship", "آماده، منتظر ارسال انبار", "انبار"),
    ("buy", "سفارش لیبل/ریبون به تأمین‌کننده", "مدیر پشتیبانی"),
    ("unplanned", "منتظر برنامه‌ریزی کارخانه", "کارخانه"),
    ("held", "نگه‌داشته‌ی مدیر فروش", "مدیر فروش"),
    ("arriving", "در راه تأمین", "مدیر پشتیبانی"),
    ("making", "در برنامه تولید", "کارخانه"),
    ("transit", "ارسال‌شده، تحویل‌نشده", "انبار"),
)
PLACE = {k: (label, who) for k, label, who in PLACES}
#: Places that are normal work, not somebody's delay.
MOVING = {"arriving", "making", "transit", "held"}


def place(line) -> tuple[str, date | None] | None:
    """(where the row is, since when), or None for a row that is closed."""
    from apps.orders import workflow
    from apps.orders.models import Dispatch, ProductionJob, Stage

    if line.stage in (Stage.DONE, Stage.CANCELLED, Stage.REJECTED, Stage.DRAFT):
        return None
    since = _on(line.stage_since) or _on(line.sheet.submitted_at)
    if line.stage != Stage.EXECUTION:
        return str(line.stage), since
    if workflow.shortage(line):
        closed = max((d for d in (_on(j.finished_at) for j in line.jobs.all()) if d), default=since)
        return "shortage", closed
    ready = [d for d in line.dispatches.all() if d.status == Dispatch.Status.READY]
    for release, key in ((Dispatch.Release.WAITING, "release"), (Dispatch.Release.OK, "ship")):
        mine = [d for d in ready if d.release == release]
        if mine:
            return key, min(_on(d.released_at if key == "ship" and d.released_at else d.created_at) for d in mine)
    jobs = [j for j in line.jobs.all()
            if j.process == ProductionJob.Process.SLITTING and j.status in ProductionJob.OPEN]
    # Every roll of it made and handed over: only «پایان تولید» is missing, and
    # the row itself waits for nothing in the factory.
    jobs = [j for j in jobs if sum(o.qty for o in j.outputs.all() if not o.voided_at) < j.qty]
    if jobs:
        asked = min(_on(j.created_at) for j in jobs)
        if line.bought:
            return ("buy" if any(j.status == ProductionJob.Status.QUEUED for j in jobs) else "arriving"), asked
        idle = [j for j in jobs if not j.runs.all() and not any(not o.voided_at for o in j.outputs.all())]
        return ("unplanned", min(_on(j.created_at) for j in idle)) if idle else ("making", asked)
    if any(d.release == Dispatch.Release.HELD for d in ready):
        return "held", since
    return "transit", max((d.shipped_on for d in line.dispatches.all() if d.shipped_on), default=since)


def due(line) -> date | None:
    """What was promised: the customer's date, else the date the job was promised for."""
    from apps.orders.models import ProductionJob

    if line.due_date:
        return line.due_date
    return max((j.planned_date for j in line.jobs.all()
                if j.planned_date and j.status in ProductionJob.OPEN), default=None)


def open_rows(lines, today: date | None = None) -> list[dict]:
    """The open rows with where they are, for how many days, and how late."""
    today = today or timezone.localdate()
    out = []
    for line in lines:
        at = place(line)
        if at is None:
            continue
        key, since = at
        d = due(line)
        # Once every roll is on its way, the date was met or missed already.
        late = (today - d).days if d and d < today and key != "transit" else 0
        out.append({"line": line, "place": key, "days": max((today - since).days, 0) if since else 0,
                    "due": d, "late": late})
    return out


def rolls_of(line) -> int:
    """Paper rolls: a roll of labels is not one, and never adds up with them."""
    return 0 if line.bought else line.rolls


def customer_of(line) -> str:
    return line.customer_name or "—"


def rep_of(line) -> str:
    return line.marketer_name or (str(line.marketer) if line.marketer_id else NO_REP)


NO_REP = "بدون کارشناس"


def order_no(line) -> str:
    return f"{line.sheet.number} · ردیف {fa(line.row)}"


def sent_between(lines, start: date, end: date) -> list:
    return [x for x in lines if (d := _on(x.sheet.submitted_at)) and start <= d <= end]


def places_table(rows: list[dict]) -> dict:
    """How many rows and rolls wait at each step, and the oldest of them."""
    by: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by[r["place"]].append(r)
    return {"columns": ["مرحله", "نوبت با", "ردیف", "رول", "قدیمی‌ترین (روز)"],
            "rows": [[label, who, V(len(by[k])), V(sum(rolls_of(r["line"]) for r in by[k])),
                      V(max(r["days"] for r in by[k]))]
                     for k, label, who in PLACES if by.get(k)]}


def rows_table(rows: list[dict], limit: int = 10, late: bool = False) -> dict:
    return {"columns": ["سفارش", "مشتری", "کالا", "رول", "کجاست", "تأخیر (روز)" if late else "چند روز"],
            "rows": [[order_no(r["line"]), customer_of(r["line"]), r["line"].title or "—", V(r["line"].rolls),
                      PLACE[r["place"]][0], V(r["late"] if late else r["days"])] for r in rows[:limit]]}


def _speed(lines) -> tuple[float | None, float | None]:
    """Median days: sent → signed by the last of them, and signed → first load out."""
    from apps.orders.models import LineEvent, Stage

    ids = [x.pk for x in lines]
    signed: dict[int, object] = {}
    shipped: dict[int, object] = {}
    for line_id, action, stage, at in LineEvent.objects.filter(
            line_id__in=ids, action__in=("approved", "shipped")).values_list("line_id", "action", "stage", "at"):
        if action == "approved" and stage == Stage.CEO:
            signed[line_id] = at                      # the last signature counts
        elif action == "shipped":
            shipped.setdefault(line_id, at)           # the first load does
    sent = {x.pk: x.sheet.submitted_at for x in lines}

    def days(a, b):
        return max((b - a).total_seconds() / 86400, 0)

    to_sign = [days(sent[i], at) for i, at in signed.items() if sent.get(i)]
    to_ship = [days(signed[i], at) for i, at in shipped.items() if i in signed]
    return (median(to_sign) if to_sign else None, median(to_ship) if to_ship else None)


def analyse_orders(ctx: Ctx) -> dict | None:
    from apps.orders.models import LineEvent, Stage

    lines = list(order_lines(ctx.user))
    if not lines:
        return None
    start, end = bounds(ctx.period)
    now = sent_between(lines, start, end)
    prog = _progress(ctx.period)
    before: list = []
    if ctx.prev:
        p_start, p_end = bounds(ctx.prev)
        # Mid-month, against the same days of the last one.
        before = sent_between(lines, p_start, min(p_end, p_start + timedelta(days=prog[0] - 1)) if prog else p_end)
    live = is_live(ctx.period)
    rows = open_rows(lines) if live else []
    if not now and not rows:
        return None

    findings: list[Finding] = []
    stats, table, lists = [], [], []
    rolls = lambda xs: sum(rolls_of(x) for x in xs)  # noqa: E731
    n, prev_n = len(now), len(before)
    pct = change(n, prev_n)
    stats.append({"label": "ردیف سفارش", "value": V(n), "change": V(pct, "percent")})
    stats.append({"label": "رول سفارش", "value": V(rolls(now)),
                  "change": V(change(rolls(now), rolls(before)), "percent")})
    table += [_row("ردیف سفارش ثبت‌شده", n, prev_n or None), _row("رول سفارش", rolls(now), rolls(before) or None)]

    if now:
        text = "{n} ردیف سفارش در {s} برگه ثبت شد، روی هم {r} رول"
        vals = {"n": V(n), "s": V(len({x.sheet_id for x in now})), "r": V(rolls(now))}
        if pct is not None:
            text += f"؛ تعداد ردیف‌ها {{p}} {trend_word(pct)} نسبت به " + (
                "همین روزهای ماه قبل." if prog else "ماه قبل.")
            vals["p"] = V(abs(pct), "percent")
        else:
            text += "."
        findings.append(Finding(INFO if pct is None or abs(pct) < 10 else GOOD if pct > 0 else WARN,
                                text, vals, weight=26, ask="سفارش‌های این ماه به تفکیک کارشناس"))

        by_customer = Counter()
        by_product = Counter()
        for x in now:
            if not x.bought:
                by_customer[customer_of(x)] += x.rolls
                by_product[x.title or "—"] += x.rolls
        if by_customer and rolls(now):
            t, v = quoted(by_customer.most_common(3), suffix=" رول")
            share = by_customer.most_common(1)[0][1] / rolls(now) * 100
            findings.append(Finding(
                WARN if share >= 40 and len(by_customer) >= 4 else INFO,
                "بزرگ‌ترین سفارش‌دهنده‌ها: " + t + "؛ اولی {s} رول‌های سفارش‌شده است.",
                {**v, "s": V(share, "percent")}, weight=17, ask="سفارش‌های این ماه به تفکیک مشتری"))
            t, v = quoted(by_product.most_common(3), suffix=" رول")
            findings.append(Finding(INFO, "پرسفارش‌ترین کالاها: " + t + ".", v, weight=14,
                                    ask="پرسفارش‌ترین محصولات"))

        # Rows that came back: each one is a day lost and a form filled twice.
        back = set(LineEvent.objects.filter(line_id__in=[x.pk for x in now], action="revision")
                   .values_list("line_id", flat=True))
        prev_back = set(LineEvent.objects.filter(line_id__in=[x.pk for x in before], action="revision")
                        .values_list("line_id", flat=True))
        share = len(back) / n * 100
        table.append(_row("برگشت برای اصلاح (٪ ردیف‌ها)", share,
                          len(prev_back) / prev_n * 100 if prev_n else None, "percent", higher_is_good=False))
        if n >= 10 and share >= 10:
            findings.append(Finding(
                WARN, "{b} ردیف ({p} سفارش‌های ماه) دست‌کم یک بار برای اصلاح برگشت خورد.",
                {"b": V(len(back)), "p": V(share, "percent")}, weight=24,
                action="دلیل برگشت‌ها را مرور کنید؛ اگر یک اشتباه تکرار می‌شود، همان را در فرم سفارش یادآوری کنید."))
        dead = [x for x in now if x.stage in (Stage.CANCELLED, Stage.REJECTED)]
        if dead:
            findings.append(Finding(INFO, "{n} ردیف از سفارش‌های ماه رد یا لغو شد ({r} رول).",
                                    {"n": V(len(dead)), "r": V(rolls(dead))}, weight=11))

        # How long an order takes.
        (sign, ship), (p_sign, p_ship) = _speed(now), _speed(before) if before else (None, None)
        if sign is not None:
            stats.append({"label": "ثبت تا امضای آخر (روز)", "value": V(sign)})
            table.append(_row("ثبت تا امضای مدیرعامل (روز، میانه)", sign, p_sign, higher_is_good=False))
            findings.append(Finding(
                WARN if sign > SLOW_DAYS else GOOD,
                "نیمی از سفارش‌ها در کمتر از {a} روز همه‌ی امضاها را گرفتند."
                + (" از امضا تا اولین ارسال هم {b} روز طول کشید (میانه)." if ship is not None else ""),
                {"a": V(sign), "b": V(ship)}, weight=22 if sign > SLOW_DAYS else 13))
        if ship is not None:
            table.append(_row("امضا تا اولین ارسال (روز، میانه)", ship, p_ship, higher_is_good=False))

        signed = [x for x in now if x.stage in (Stage.EXECUTION, Stage.DONE) and not x.bought]
        total = sum(x.qty_tehran + x.qty_factory + x.qty_produce for x in signed)
        if total:
            stock = sum(x.qty_tehran + x.qty_factory for x in signed)
            findings.append(Finding(
                INFO, "{s} رول‌های تأییدشده از موجودی انبار داده شد و {p} باید تولید شود ({r} رول).",
                {"s": V(stock / total * 100, "percent"), "p": V((total - stock) / total * 100, "percent"),
                 "r": V(total - stock)}, weight=15))

    if rows:
        findings += _standing(rows, stats, table, lists)
    out = _section("orders", "سفارش‌ها", findings, stats)
    out["table"], out["lists"] = table, lists
    if rows:
        out["note"] = "مرحله و تأخیر سفارش‌های باز مربوط به همین لحظه است؛ بقیه‌ی عددها مربوط به ماه انتخاب‌شده."
    return out


def _standing(rows: list[dict], stats, table, lists) -> list[Finding]:
    """Where the open rows are right now, and who has to move them."""
    findings: list[Finding] = []
    late = sorted((r for r in rows if r["late"]), key=lambda r: -r["late"])
    stats.append({"label": "سفارش باز", "value": V(len(rows))})
    stats.append({"label": "از موعد گذشته", "value": V(len(late))})
    lists.append({"title": "سفارش‌های باز کجا مانده‌اند", **places_table(rows)})
    if late:
        lists.append({"title": "سفارش‌هایی که از موعدشان گذشته", **rows_table(late, late=True)})
        findings.append(Finding(
            BAD, "{n} ردیف سفارش از موعدش گذشته و هنوز کامل ارسال نشده؛ بدترین {d} روز، برای «"
                 + customer_of(late[0]["line"]) + "».",
            {"n": V(len(late)), "d": V(late[0]["late"])}, weight=44, ask="سفارش‌های عقب‌افتاده",
            action="برای هر سفارش عقب‌افتاده تاریخ تازه تعیین کنید و به مشتری خبر بدهید."))

    advice = {
        "revision": "کارشناس‌ها سفارش‌های برگشتی را اصلاح و دوباره ارسال کنند، یا لغو کنند.",
        "sales": "مدیر فروش سفارش‌های منتظر امضا را امروز تعیین تکلیف کند.",
        "support": "مدیر پشتیبانی سفارش‌های منتظر امضا را امروز تعیین تکلیف کند.",
        "ceo": "سفارش‌های منتظر امضای مدیرعامل را یک‌جا مرور و امضا کنید.",
        "shortage": "پشتیبانی برای کسری‌ها تصمیم بگیرد: تولید دوباره، تأمین از انبار یا پذیرش کسری.",
        "release": "مدیر فروش برای بارهای آماده «ارسال شود» یا «نگه‌دار» بزند؛ بار آماده جای انبار را گرفته است.",
        "ship": "انبار برای بارهای تأییدشده تاریخ ارسال بگذارد.",
        "buy": "پشتیبانی لیبل و ریبون‌های منتظر را سفارش بدهد و تاریخ رسیدن بگذارد.",
        "unplanned": "کارخانه برای این سفارش‌ها در برنامه تولید نوبت بگذارد.",
    }
    waiting: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        if r["place"] not in MOVING and r["days"] > SLOW_DAYS:
            waiting[r["place"]].append(r)
    for key, rs in sorted(waiting.items(), key=lambda kv: -len(kv[1]))[:4]:
        label, who = PLACE[key]
        oldest = max(r["days"] for r in rs)
        findings.append(Finding(
            BAD if len(rs) >= 10 or oldest >= 14 else WARN,
            f"{{n}} ردیف ({{r}} رول) بیش از {fa(SLOW_DAYS)} روز است در مرحله‌ی «{label}» مانده؛ قدیمی‌ترین {{d}} روز.",
            {"n": V(len(rs)), "r": V(sum(rolls_of(r["line"]) for r in rs)), "d": V(oldest)},
            weight=30 + min(len(rs) / 2, 10), action=advice[key], ask="سفارش‌ها کجا گیر کرده‌اند؟"))
    urgent = [r for r in rows if r["line"].priority != "normal" and r["place"] not in ("transit", "held")]
    if urgent:
        findings.append(Finding(
            WARN, "{n} سفارش فوری هنوز به مشتری ارسال نشده است.", {"n": V(len(urgent))}, weight=28,
            ask="سفارش‌های فوری", action="سفارش‌های فوری را در برنامه تولید و ارسال جلو بیندازید."))
    undated = [r for r in rows if not r["due"] and r["place"] != "transit"]
    if len(undated) >= max(5, len(rows) / 2):
        findings.append(Finding(
            WARN, "{n} سفارش باز از {t} سفارش هیچ تاریخ تحویلی ندارد؛ دیر شدنشان را سامانه نمی‌تواند بگوید.",
            {"n": V(len(undated)), "t": V(len(rows))}, weight=26,
            action="هنگام ثبت سفارش، «تاریخ تحویل» را از مشتری بپرسید و وارد کنید."))
    if not late and not waiting:
        findings.append(Finding(GOOD, "هیچ سفارشی بیش از " + fa(SLOW_DAYS)
                                + " روز پشت یک مرحله نمانده و موعد گذشته‌ای نیست.", weight=20))
    table.append(_row("سفارش باز (همین لحظه)", len(rows), None, higher_is_good=False))
    table.append(_row("از موعد گذشته (همین لحظه)", len(late), None, higher_is_good=False))
    return findings


# ---------------------------------------------------------------------------
# برنامه تولید
# ---------------------------------------------------------------------------

def plan_jobs(user, process: str = "slitting") -> list[tuple]:
    """(job, ledger) of every job this person may see."""
    from apps.orders import planning
    from apps.orders.views_plan import jobs_for

    return [(j, planning.ledger(j)) for j in jobs_for(user).filter(process=process)]


def job_title(j) -> str:
    return (j.line.title if j.line_id else j.title) or "—"


def job_customer(j) -> str:
    return (j.line.customer_name if j.line_id else j.customer_name) or "—"


def job_no(j) -> str:
    return j.number or (f"برنامه {fa(j.plan_no)}" if j.plan_no else "—")


def job_due(j) -> date | None:
    return (j.line.due_date if j.line_id and j.line.due_date else None) or j.planned_date


def last_run(led) -> date | None:
    return max((r["run"].date for r in led["runs"]), default=None)


def waiting_jobs(jobs) -> list[tuple]:
    """Open jobs nobody has put on a line yet, oldest first."""
    return sorted(((j, led) for j, led in jobs
                   if j.status in j.OPEN and not led["runs"] and led["remaining"]), key=lambda x: x[0].created_at)


def late_jobs(jobs, today: date) -> list[tuple]:
    """(job, ledger, days, why): past its date with rolls left, or planned to end after it."""
    out = []
    for j, led in jobs:
        d = job_due(j)
        if j.status not in j.OPEN or not led["remaining"] or not d:
            continue
        end = last_run(led)
        if d < today:
            out.append((j, led, (today - d).days, "موعد گذشته"))
        elif end and end > d:
            out.append((j, led, (end - d).days, "نوبت آخر بعد از موعد است"))
    return sorted(out, key=lambda x: (x[3] != "موعد گذشته", -x[2]))


def unrecorded_runs(jobs, today: date) -> list:
    """نوبت‌هایی که روزشان گذشته و هیچ تولیدی برایشان ثبت نشده."""
    return [r["run"] for j, led in jobs if j.status in j.OPEN
            for r in led["runs"] if r["run"].date < today and not r["recorded"]]


def daily_rate() -> tuple[float, int]:
    """Rolls a working day of the cutting lines makes: the last 30 days with approved production."""
    from django.db.models import F, Sum

    from apps.core.models import PeriodKind
    from apps.production.models import FactProduction
    from apps.sales.models import ApprovalStatus

    days = [r["s"] for r in FactProduction.objects.filter(
        machine__kind="cutting", status=ApprovalStatus.APPROVED, period__kind=PeriodKind.DAY)
        .order_by().values("period__start_date")
        .annotate(s=Sum(F("actual_journal") + F("actual_pos") + F("actual_receipt")))
        .order_by("-period__start_date")[:45] if r["s"]][:30]
    return (float(sum(days)) / len(days), len(days)) if days else (0.0, 0)


def load_ahead(jobs, today: date, days: int = AHEAD_DAYS) -> list[tuple[str, int, int]]:
    """(line, shifts with a نوبت, shifts there are) for the coming days, each cutting line."""
    from apps.production.models import DimMachine

    span = [today + timedelta(days=i) for i in range(days)]
    # Friday only counts when somebody planned it: the factory's day off.
    booked: dict[int, set] = defaultdict(set)
    for j, led in jobs:
        if j.status in j.OPEN:
            for r in led["runs"]:
                if span[0] <= r["run"].date <= span[-1]:
                    booked[r["run"].machine_id].add((r["run"].date, r["run"].shift))
    working = sum(1 for d in span if d.weekday() != 4) * 2
    return [(m.name_fa, len(booked[m.pk]), max(working, len(booked[m.pk])))
            for m in DimMachine.objects.filter(kind="cutting", is_active=True).order_by("sort_order", "id")]


def jobs_table(items, last: str, limit: int = 10) -> dict:
    """`items`: (job, ledger, value for the last column)."""
    return {"columns": ["برنامه", "کالا", "مشتری", "مانده (رول)", last],
            "rows": [[job_no(j), job_title(j), job_customer(j), V(led["remaining"]), v]
                     for j, led, v in items[:limit]]}


def made_between(jobs, start: date, end: date) -> int:
    return sum(o.qty for j, _ in jobs for o in j.outputs.all() if not o.voided_at and start <= o.date <= end)


def adherence(jobs, start: date, end: date) -> tuple[int, int, int]:
    """(target, made on those runs, runs) of the runs that had a target."""
    target = made = n = 0
    for j, led in jobs:
        for r in led["runs"]:
            run = r["run"]
            if run.target_qty and start <= run.date <= end and (j.status != "cancelled" or r["actual"]):
                target, made, n = target + run.target_qty, made + r["actual"], n + 1
    return target, made, n


def analyse_plan(ctx: Ctx) -> dict | None:
    from apps.orders.views_plan import printed_without_job

    jobs = plan_jobs(ctx.user)
    if not jobs:
        return None
    today = timezone.localdate()
    start, end = bounds(ctx.period)
    p_start, p_end = bounds(ctx.prev) if ctx.prev else (None, None)
    prog = _progress(ctx.period)
    if prog and p_start:
        p_end = min(p_end, p_start + timedelta(days=prog[0] - 1))
    findings: list[Finding] = []
    stats, table, lists = [], [], []

    # What the month's runs were, and what came off them. A run of the retired
    # Excel says «OK» and no figure, so it is counted as a run and never as rolls.
    def runs_in(a, b):
        return sum(1 for j, led in jobs if j.status != "cancelled" for r in led["runs"] if a <= r["run"].date <= b)

    n_runs = runs_in(start, min(end, today))
    prev_runs = runs_in(p_start, p_end) if p_start else 0
    live = is_live(ctx.period)
    if not n_runs and not live:
        return None
    done = [j for j, _ in jobs if j.status == "done" and (d := _on(j.finished_at)) and start <= d <= end
            and not j.excel_key]
    made = made_between(jobs, start, end)
    stats.append({"label": "نوبت ماه", "value": V(n_runs),
                  "change": V(change(n_runs, prev_runs), "percent")})
    table += [_row("نوبت تولید", n_runs, prev_runs or None),
              _row("تولید ثبت‌شده روی برنامه (رول)", made, (made_between(jobs, p_start, p_end) or None) if p_start else None)]
    if made or done:
        findings.append(Finding(INFO, "روی برنامه تولید {m} رول ثبت و {d} برنامه‌ی سفارش بسته شد.",
                                {"m": V(made), "d": V(len(done))}, weight=16))
    target, on_target, n_target = adherence(jobs, start, min(end, today - timedelta(days=1)))
    if n_target >= 3:
        got = on_target / target * 100
        stats.append({"label": "تحقق هدف نوبت‌ها", "value": V(got, "percent")})
        prev_t = adherence(jobs, p_start, p_end) if p_start else (0, 0, 0)
        table.append(_row("تحقق هدف نوبت‌ها", got, prev_t[1] / prev_t[0] * 100 if prev_t[0] else None, "percent"))
        findings.append(Finding(
            GOOD if got >= 90 else WARN if got >= 70 else BAD,
            "نوبت‌هایی که هدف داشتند {p} هدفشان را تولید کردند ({a} از {t} رول در {n} نوبت).",
            {"p": V(got, "percent"), "a": V(on_target), "t": V(target), "n": V(n_target)},
            weight=20 if got >= 90 else 33, ask="تحقق برنامه تولید چقدر بود؟",
            action=None if got >= 90 else "نوبت‌هایی را که به هدف نرسیدند با سرپرست شیفت مرور کنید: هدف زیاد بوده یا خط ایستاده؟"))

    if live:
        findings += _plan_now(jobs, today, stats, table, lists)
        unprinted = printed_without_job(ctx.user)
        if unprinted:
            findings.append(Finding(
                WARN, "{n} سفارش چاپی در صف یا برنامه‌ی برش است ولی هنوز برنامه‌ی چاپ ندارد.",
                {"n": V(len(unprinted))}, weight=31, ask="کدام سفارش‌ها برنامه چاپ ندارند؟",
                action="پیش از برش، در زبانه‌ی «چاپ» برنامه تولید برای این سفارش‌ها برنامه‌ی چاپ بسازید."))

    out = _section("plan", "برنامه تولید", findings, stats)
    out["table"], out["lists"] = table, lists
    if live:
        out["note"] = "صف، ظرفیت و عقب‌ماندگی مربوط به همین لحظه است؛ نوبت‌ها و تولید مربوط به ماه انتخاب‌شده."
    return out


def _plan_now(jobs, today: date, stats, table, lists) -> list[Finding]:
    findings: list[Finding] = []
    open_ = [(j, led) for j, led in jobs if j.status in j.OPEN]
    left = sum(led["remaining"] for _, led in open_)
    queue = waiting_jobs(jobs)
    stats.append({"label": "مانده‌ی تولید (رول)", "value": V(left)})
    stats.append({"label": "بدون نوبت", "value": V(len(queue))})
    table.append(_row("مانده‌ی تولید (رول، همین لحظه)", left, None, higher_is_good=False))

    rate, sample = daily_rate()
    if left and rate and sample >= 5:
        findings.append(Finding(
            WARN if left / rate > 21 else INFO,
            f"{{l}} رول از سفارش‌ها هنوز تولید نشده؛ با سرعت {fa(sample)} روز کاری آخر ({{r}} رول در روز) حدود {{d}} روز کار است.",
            {"l": V(left), "r": V(rate), "d": V(left / rate)}, weight=29 if left / rate > 21 else 21))
    if queue:
        waited = (today - _on(queue[0][0].created_at)).days
        findings.append(Finding(
            BAD if waited >= 7 else WARN,
            "{n} برنامه ({r} رول) هنوز نوبت نگرفته؛ قدیمی‌ترین {d} روز است در صف مانده.",
            {"n": V(len(queue)), "r": V(sum(led["remaining"] for _, led in queue)), "d": V(waited)},
            weight=34, ask="چه سفارش‌هایی در صف برنامه‌ریزی است؟",
            action="برای کارهای بدون نوبت خط و روز تعیین کنید؛ اول فوری‌ها و قدیمی‌ترها."))
        lists.append({"title": "منتظر برنامه‌ریزی", **jobs_table(
            [(j, led, V((today - _on(j.created_at)).days)) for j, led in queue], "در صف (روز)")})
    late = late_jobs(jobs, today)
    if late:
        past = [x for x in late if x[3] == "موعد گذشته"]
        findings.append(Finding(
            BAD if past else WARN,
            ("{n} برنامه از موعدش گذشته و هنوز مانده دارد" if past else "نوبت آخر {n} برنامه بعد از موعد تحویل است")
            + f"؛ اولی «{job_title(late[0][0])}» برای «{job_customer(late[0][0])}» با {{d}} روز.",
            {"n": V(len(past or late)), "d": V(late[0][2])}, weight=43 if past else 32,
            ask="کدام برنامه‌های تولید عقب است؟", action="این کارها را جلو بیندازید یا موعد تازه بگذارید تا فروش به مشتری خبر بدهد."))
        lists.append({"title": "برنامه‌های عقب از موعد", **jobs_table(
            [(j, led, V(d)) for j, led, d, _ in late], "تأخیر (روز)")})
    silent = unrecorded_runs(jobs, today)
    if silent:
        findings.append(Finding(
            WARN, "{n} نوبت روزش گذشته ولی تولیدی برایش ثبت نشده؛ تا ثبت نشود مانده‌ی کار درست نیست.",
            {"n": V(len(silent))}, weight=27, ask="کدام نوبت‌ها ثبت تولید ندارند؟",
            action="سرپرست تولید برای نوبت‌های گذشته مقدار تولید (حتی صفر) را ثبت کند."))

    whole = [j for j, led in open_ if led["qty"] and not led["remaining"]]
    if len(whole) >= 3:
        findings.append(Finding(
            INFO, "{n} برنامه همه‌ی رول‌هایش تولید شده ولی هنوز «پایان تولید» نخورده و در کارهای باز مانده است.",
            {"n": V(len(whole))}, weight=17))

    load = load_ahead(jobs, today)
    if load:
        booked, total = sum(b for _, b, _ in load), sum(t for *_, t in load)
        full = booked / total * 100 if total else 0
        stats.append({"label": "پر بودن خط‌ها (۷ روز)", "value": V(full, "percent")})
        lists.append({"title": "ظرفیت ۷ روز آینده", "columns": ["خط", "شیفت پر", "شیفت خالی", "پر بودن"],
                      "rows": [[n, V(b), V(t - b), V(b / t * 100 if t else 0, "percent")] for n, b, t in load]})
        empty = [n for n, b, _ in load if not b]
        if empty and queue:
            findings.append(Finding(
                BAD if len(empty) >= 3 else WARN,
                f"در ۷ روز آینده {'، '.join(f'«{n}»' for n in empty)} هیچ نوبتی ندارد، در حالی که {{q}} برنامه در صف است.",
                {"q": V(len(queue))}, weight=38, ask="ظرفیت خط‌ها در هفته آینده",
                action="کارهای صف را روی خط‌های خالی بگذارید."))
        elif full >= 85:
            findings.append(Finding(WARN, "خط‌های برش برای ۷ روز آینده {p} پرند؛ سفارش فوری تازه جا ندارد.",
                                    {"p": V(full, "percent")}, weight=25, ask="ظرفیت خط‌ها در هفته آینده"))
    return findings


# ---------------------------------------------------------------------------
# What only shows when the sections are read together
# ---------------------------------------------------------------------------

def orders_of_debtors(user, today: date | None = None) -> list[tuple[str, object, object, int]]:
    """(customer, old debt, whole balance, open rolls): open orders of customers
    whose debt is older than three months. For whoever may read both."""
    from apps.sales2 import owed

    snap = owed.snapshot(today)
    rolls: dict[int, list] = {}
    for r in open_rows(order_lines(user)):
        line = r["line"]
        if line.customer_id and r["place"] != "transit":
            rolls.setdefault(line.customer_id, [customer_of(line), 0])[1] += line.rolls
    out = [(name, snap["old_by_customer"].get(cid, 0), snap["by_customer"].get(cid, 0), n)
           for cid, (name, n) in rolls.items()]
    return sorted((x for x in out if x[1] > 0 and x[2] > 0), key=lambda x: -x[1])


def _demand(ctx: Ctx) -> list[Finding]:
    """Rolls the month's orders asked the factory for, against the rolls it cut."""
    from apps.dashboards.insights_daily import read
    from apps.orders.models import Stage

    start, end = bounds(ctx.period)
    asked = sum(x.qty_produce for x in sent_between(order_lines(ctx.user), start, end)
                if not x.bought and x.stage in (Stage.EXECUTION, Stage.DONE))
    cut = sum(read(start, end)["days"].values())
    if not asked or not cut:
        return []
    share = asked / cut * 100
    return [Finding(
        WARN if share > 100 else INFO,
        "سفارش‌های تأییدشده‌ی ماه {a} رول تولید می‌خواست و خط‌ها در همان ماه {c} رول برش زدند؛ یعنی سفارش‌ها {p} توان ماه بودند.",
        {"a": V(asked), "c": V(cut), "p": V(share, "percent")}, weight=30 if share > 100 else 18)]


def cross(ctx: Ctx, keys: set[str]) -> tuple[list[Finding], list[dict]]:
    findings: list[Finding] = []
    if {"orders", "production"} <= keys and not _progress(ctx.period):
        findings += _demand(ctx)
    if not {"orders", "receivables"} <= keys or not is_live(ctx.period):
        return findings, []
    owing = orders_of_debtors(ctx.user)
    if not owing:
        return findings, []
    text, vals = quoted([(n, old) for n, old, _, _ in owing[:3]], unit="rial")
    return findings + [Finding(
        BAD, "{n} مشتری سفارش باز دارند در حالی که بدهی بیش از سه ماه هم دارند: " + text + ".",
        {"n": V(len(owing)), **vals}, weight=42, ask="کدام مشتری‌ها هم بدهکارند هم سفارش باز دارند؟",
        action="پیش از ارسال بار بعدی این مشتری‌ها، تسویه یا چک بدهی قدیمی را بگیرید.")], [debtors_table(owing)]


def debtors_table(owing, limit: int = 10) -> dict:
    return {"title": "سفارش باز با بدهی قدیمی", "columns": ["مشتری", "بدهی بیش از ۳ ماه", "کل مانده", "رول سفارش باز"],
            "rows": [[n, V(old, "rial"), V(bal, "rial"), V(r)] for n, old, bal, r in owing[:limit]]}
