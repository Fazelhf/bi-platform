"""
تحلیل خودکار — a written reading of one month, computed, not generated.

The CEO asked for «هوش مصنوعی» over the company's figures. What the server can
honestly do without sending the books to an outside service is what an analyst
does first anyway: compare the month with the one before, with its own trend
and with its plan, find who and where moved most, and say which numbers are
not in yet. Every sentence below is one such comparison, so each can be traced
to the query that produced it — nothing is guessed.

Built entirely on :func:`apps.dashboards.query.run_query`, the engine the boards
use. That buys two things for free: the figures match the dashboards to the
rial, and every dataset read goes through the same access check a widget does.

A finding's text carries placeholders (``{a}``, ``{b}``) and the numbers travel
beside it with their unit. The frontend fills them in with the viewer's own
money unit (ریال / تومان), the same formatter every other page uses.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from django.utils import timezone

from apps.core import jalali
from apps.core.models import DimPeriod
from apps.dashboards.catalog import get_dataset
from apps.dashboards.permissions import can_read_section
from apps.dashboards.query import (
    QueryError, default_month, latest_month_with_data, month_periods, run_query,
)

GOOD, BAD, WARN, INFO = "good", "bad", "warn", "info"

#: Which sales channel each sales department's manager is shown.
SALES_SECTIONS = {
    "sales_team": "team",
    "sales_org": "organizational",
    "sales_b2b": "b2b",
}
ANALYST_ROLES = {"executive", "admin", "manager"}


def can_use(user) -> bool:
    """The CEO, administrators and department managers — see the product decision."""
    from apps.accounts.modules import allows

    return allows(user, "insights", bool(
        user and user.is_authenticated
        and (user.is_superuser or getattr(user, "role", "") in ANALYST_ROLES)
    ))


# ---------------------------------------------------------------------------
# Small vocabulary
# ---------------------------------------------------------------------------

def V(value: float | None, unit: str = "number") -> dict:
    """A number the frontend formats: unit is rial | percent | pp | number | ton."""
    return {"v": None if value is None else round(float(value), 4), "unit": unit}


def change(now: float, before: float) -> float | None:
    """Percent change, or None when there is nothing to compare against."""
    if not before:
        return None
    return (now - before) / abs(before) * 100


def trend_word(pct: float | None, *, up="افزایش", down="کاهش") -> str:
    if pct is None:
        return ""
    return up if pct >= 0 else down


@dataclass
class Finding:
    tone: str
    text: str
    values: dict[str, dict] = field(default_factory=dict)
    #: Higher is shown first in the summary.
    weight: float = 0.0
    #: The next step a manager would take on it, when there is an obvious one.
    action: str | None = None
    #: A question «بپرس» answers with the rows behind this sentence.
    ask: str | None = None
    #: The section it belongs to, set by `_section` — the report groups actions by it.
    section: str = ""

    def as_dict(self) -> dict:
        out = {"tone": self.tone, "text": self.text, "values": self.values}
        if self.action:
            out["action"] = self.action
        if self.ask:
            out["ask"] = self.ask
        return out


@dataclass
class Ctx:
    user: Any
    request: Any
    period: DimPeriod
    prev: DimPeriod | None
    last_year: DimPeriod | None
    #: Sales channels this user may read; None = all of them.
    channels: list[str] | None

    def q(self, dataset: str, metrics: list[str], *, dim: str | None = None,
          period: DimPeriod | None = None, time: dict | None = None,
          filters: list | None = None, limit: int = 200,
          unapproved: bool = False, sort: str = "metric_desc") -> dict:
        spec = {
            "dataset": dataset, "metrics": metrics, "dimension": dim,
            "time": time or {"mode": "selected"}, "filters": list(filters or []),
            "limit": limit, "include_unapproved": unapproved, "sort": sort,
        }
        if self.channels is not None and dataset in ("sales", "sales_province",
                                                     "sales_customer_group"):
            spec["filters"].append({"dim": "channel", "op": "in", "value": self.channels})
        p = period or self.period
        return run_query(spec, user=self.user, period_id=p.id if p else None,
                         request=self.request)

    def totals(self, *args, **kwargs) -> dict[str, float]:
        return self.q(*args, **kwargs)["totals"]

    def by(self, dataset, metrics, dim, **kwargs) -> dict[str, dict[str, float]]:
        """{label: {metric: value}} for one breakdown."""
        return {r["label"]: r["values"]
                for r in self.q(dataset, metrics, dim=dim, **kwargs)["rows"]}


def _neighbours(period: DimPeriod) -> tuple[DimPeriod | None, DimPeriod | None]:
    prev_y, prev_m = (period.jalali_year, period.jalali_month - 1) if period.jalali_month > 1 \
        else (period.jalali_year - 1, 12)
    months = DimPeriod.objects.filter(kind="month")
    return (
        months.filter(jalali_year=prev_y, jalali_month=prev_m).first(),
        months.filter(jalali_year=period.jalali_year - 1,
                      jalali_month=period.jalali_month).first(),
    )


def _progress(period: DimPeriod) -> tuple[int, int] | None:
    """(days gone, days in month) when `period` is the running month, else None."""
    jy, jm, jd = jalali.from_gregorian(timezone.localdate())
    if (jy, jm) != (period.jalali_year, period.jalali_month):
        return None
    return jd, jalali.month_days(jy, jm)


# ---------------------------------------------------------------------------
# Sections
# ---------------------------------------------------------------------------

def _pending(ctx: Ctx, dataset: str, what: str) -> Finding | None:
    """Rows keyed but not yet approved — left out of every figure above them."""
    try:
        all_rows = ctx.totals(dataset, ["rows"], unapproved=True).get("rows", 0)
        approved = ctx.totals(dataset, ["rows"]).get("rows", 0)
    except QueryError:
        return None
    waiting = int(all_rows - approved)
    if waiting <= 0:
        return None
    return Finding(WARN, f"{{a}} ردیف {what} این ماه هنوز تایید نشده و در این تحلیل حساب نشده است.",
                   {"a": V(waiting)}, weight=40)


def _movers(now: dict, before: dict, metric: str, noun: str, unit: str = "rial",
            *, min_share: float = 0.02, name_falls: bool = True) -> list[Finding]:
    """
    The biggest rise and fall between two breakdowns, ignoring crumbs.

    `name_falls=False` is for people: a fall is reported without the name —
    a report the whole team reads is not where one colleague is singled out.
    """
    total = sum(v.get(metric, 0) for v in now.values()) or 1
    deltas = []
    for name in set(now) | set(before):
        a = now.get(name, {}).get(metric, 0)
        b = before.get(name, {}).get(metric, 0)
        if max(a, b) / total < min_share:
            continue
        deltas.append((a - b, name, a, b))
    if not deltas:
        return []
    out = []
    up = max(deltas)
    down = min(deltas)
    if up[0] > 0:
        out.append(Finding(GOOD, f"بیشترین رشد نسبت به ماه قبل: {noun} «{up[1]}» — از {{b}} به {{a}}.",
                           {"a": V(up[2], unit), "b": V(up[3], unit)}, weight=20))
    if down[0] < 0 and not name_falls:
        out.append(Finding(WARN, f"فروش یکی از {noun}‌ها نسبت به ماه قبل کم بود — از {{b}} به {{a}}.",
                           {"a": V(down[2], unit), "b": V(down[3], unit)},
                           weight=24 + min(abs(down[0]) / total * 100, 20),
                           action="مدیر فروش جداگانه با او پیش‌فاکتورهای باز و مشتری‌هایش را مرور کند."))
    elif down[0] < 0:
        out.append(Finding(BAD, f"بیشترین افت نسبت به ماه قبل: {noun} «{down[1]}» — از {{b}} به {{a}}.",
                           {"a": V(down[2], unit), "b": V(down[3], unit)},
                           weight=30 + min(abs(down[0]) / total * 100, 30)))
    return out


def _grown_costs(now: dict, before: dict, metric: str, noun: str) -> list[Finding]:
    """
    Only the cost line that grew most. For money going out, a rise is the
    thing to look at and a fall is not news — so the «رشد» _movers reports is
    re-worded as a warning and its «افت» dropped.
    """
    out = []
    for f in _movers(now, before, metric, noun):
        if f.tone == GOOD:
            f.tone = WARN
            f.text = f.text.replace("بیشترین رشد", "بیشترین افزایش")
            out.append(f)
    return out


def _trend(ctx: Ctx, dataset: str, metric: str, noun: str, unit: str,
           *, higher_is_good: bool = True, filters: list | None = None) -> list[Finding]:
    """
    Where this month sits in its own last six, how long a run it is on, and —
    over a whole year — whether it is a record or simply outside its usual
    swing. One bad month in a noisy series is not news; one that the past
    twelve never came near is.
    """
    rows = ctx.q(dataset, [metric], dim="month", time={"mode": "last_n", "n": 13},
                 filters=filters)["rows"]
    year = [r["values"][metric] for r in rows]
    series = year[-6:]
    if len(series) < 3 or not series[-1]:
        return []
    out: list[Finding] = _unusual(year, noun, unit, higher_is_good=higher_is_good)
    history = series[:-1]
    avg = sum(history) / len(history)
    pct = change(series[-1], avg)
    # A record already says more than «above the six-month average».
    if pct is not None and abs(pct) >= 10 and not out:
        good = (pct > 0) == higher_is_good
        out.append(Finding(
            GOOD if good else BAD,
            f"{noun} این ماه {{p}} {trend_word(pct, up='بالاتر', down='پایین‌تر')} از میانگین "
            f"{len(history)} ماه قبل ({{a}}) است.",
            {"p": V(abs(pct), "percent"), "a": V(avg, unit)}, weight=15 + min(abs(pct) / 5, 15)))
    run = 1
    direction = 0
    for a, b in zip(reversed(series[:-1]), reversed(series[1:])):
        d = (b > a) - (b < a)
        if d == 0 or (direction and d != direction):
            break
        direction = d
        run += 1
    if run >= 3 and direction:
        good = (direction > 0) == higher_is_good
        out.append(Finding(
            GOOD if good else BAD,
            f"{noun} {{n}} ماه پشت سر هم {'بالا رفته' if direction > 0 else 'پایین آمده'} است.",
            {"n": V(run - 1)}, weight=25))
    return out


def _unusual(series: list[float], noun: str, unit: str, *,
             higher_is_good: bool = True) -> list[Finding]:
    """
    The last value against up to twelve before it: a record high or low, or
    else — when it lies more than two standard deviations from their mean —
    outside the usual range, which is given so the reader can see how far.
    """
    now, history = series[-1], series[:-1]
    if len(history) < 5 or not now:
        return []
    n = len(history)
    if now > max(history) or now < min(history):
        high = now > max(history)
        good = high == higher_is_good
        return [Finding(
            GOOD if good else BAD,
            f"{noun} این ماه {'بالاترین' if high else 'پایین‌ترین'} مقدار در {{n}} ماه اخیر است "
            f"(رکورد قبلی {{a}}).",
            {"n": V(n + 1), "a": V(max(history) if high else min(history), unit)},
            weight=38)]
    mean = sum(history) / n
    sd = (sum((x - mean) ** 2 for x in history) / (n - 1)) ** 0.5
    if not sd or abs(now - mean) < 2 * sd:
        return []
    good = (now > mean) == higher_is_good
    return [Finding(
        GOOD if good else BAD,
        f"{noun} این ماه خارج از نوسان معمول {{n}} ماه قبل است؛ معمولاً بین {{lo}} و {{hi}} بود.",
        {"n": V(n), "lo": V(max(mean - sd, 0), unit), "hi": V(mean + sd, unit)}, weight=34)]


def _yoy(ctx: Ctx, dataset: str, metric: str, noun: str, unit: str, now: float,
         mom: float | None, *, higher_is_good: bool = True,
         filters: list | None = None) -> list[Finding]:
    """
    The same month a year ago — and whether this month's move against the
    one before is the season's own. Most months rise or fall the same way
    every year (نوروز، پایان سال); saying so stops a seasonal dip from being
    read as a collapse, and flags the move that last year did not make.
    """
    if not ctx.last_year:
        return []
    ly = ctx.totals(dataset, [metric], period=ctx.last_year, filters=filters).get(metric, 0)
    yoy = change(now, ly)
    if yoy is None:
        return []
    out = [Finding(
        GOOD if (yoy >= 0) == higher_is_good else BAD,
        f"{noun} نسبت به همین ماه سال قبل ({{b}}) {{p}} {trend_word(yoy)} دارد.",
        {"b": V(ly, unit), "p": V(abs(yoy), "percent")}, weight=20 + min(abs(yoy) / 5, 10))]
    ly_prev = _neighbours(ctx.last_year)[0]
    if mom is None or ly_prev is None or abs(mom) < 5:
        return out
    before = ctx.totals(dataset, [metric], period=ly_prev, filters=filters).get(metric, 0)
    ly_mom = change(ly, before)
    if ly_mom is None:
        return out
    if (mom > 0) == (ly_mom > 0) and abs(mom - ly_mom) <= max(10, abs(ly_mom) / 2):
        out.append(Finding(
            INFO, f"این {trend_word(mom)} نسبت به ماه قبل احتمالاً فصلی است: پارسال هم در همین ماه "
                  f"{noun} {{q}} {trend_word(ly_mom)} داشت.",
            {"q": V(abs(ly_mom), "percent")}, weight=32))
    elif (mom > 0) != (ly_mom > 0) and abs(ly_mom) >= 5:
        good = (mom > 0) == higher_is_good
        out.append(Finding(
            GOOD if good else WARN,
            f"این {trend_word(mom)} فصلی نیست: پارسال در همین ماه {noun} {{q}} "
            f"{trend_word(ly_mom)} داشت.",
            {"q": V(abs(ly_mom), "percent")}, weight=36))
    return out


def _pace(prog: tuple[int, int], now: float, noun: str, unit: str, *,
          before: float = 0, target: float = 0) -> Finding | None:
    """
    Mid-month: where the month ends if the rest of it runs like the days so
    far — against the plan, or else against last month. Too early in the
    month the guess is noise, so nothing is said before the fifth day.
    """
    gone, days = prog
    if gone < 5 or not now:
        return None
    projected = now * days / gone
    if target:
        ach = projected / target * 100
        return Finding(
            GOOD if ach >= 100 else WARN if ach >= 85 else BAD,
            f"اگر بقیه‌ی ماه با همین سرعت پیش برود، {noun} ماه حدود {{a}} می‌شود — "
            "تحقق تارگت حدود {p}.",
            {"a": V(projected, unit), "p": V(ach, "percent")}, weight=42)
    if before:
        pct = change(projected, before)
        return Finding(
            INFO if abs(pct) < 5 else GOOD if pct > 0 else WARN,
            f"اگر بقیه‌ی ماه با همین سرعت پیش برود، {noun} ماه حدود {{a}} می‌شود؛ "
            f"{{p}} {trend_word(pct)} نسبت به ماه قبل.",
            {"a": V(projected, unit), "p": V(abs(pct), "percent")}, weight=30)
    return None


#: The older receivables sentences, computed from the monthly sales rows and the
#: invoices' due dates. Off: مطالبات has its own section now, read from آرپا's
#: ledger (`insights_receivables`), and two different totals for one debt would
#: be worse than one.
SHOW_RECEIVABLES = False


def analyse_sales(ctx: Ctx) -> dict | None:
    metrics = ["revenue", "target", "profit", "collected", "receivables", "quantity_ton"]
    now = ctx.totals("sales", metrics)
    before = ctx.totals("sales", metrics, period=ctx.prev) if ctx.prev else {}
    findings: list[Finding] = []
    stats = []

    pending = _pending(ctx, "sales", "فروش")
    if not now.get("revenue"):
        findings.append(Finding(INFO, "برای این ماه هنوز فروش تاییدشده‌ای ثبت نشده است.", weight=50))
        if pending:
            findings.append(pending)
        return _section("sales", "فروش", findings, stats)

    rev, prev_rev = now["revenue"], before.get("revenue", 0)
    prog = _progress(ctx.period)
    pct = change(rev, prev_rev) if not prog else None
    stats.append({"label": "فروش", "value": V(rev, "rial"), "change": V(pct, "percent")})
    if prog:
        # Half a month against a whole one reads as a collapse. Say where the
        # month stands instead, against the same share of last month.
        gone, days = prog
        findings.append(Finding(
            INFO, "ماه هنوز تمام نشده ({n} روز از {d} روز)؛ تا امروز فروش {a} ثبت شده است"
                  + ("؛ کل ماه قبل {b} بود و هم‌روند آن تا این روز حدود {c} می‌شد." if prev_rev else "."),
            {"n": V(gone), "d": V(days), "a": V(rev, "rial"), "b": V(prev_rev, "rial"),
             "c": V(prev_rev * gone / days, "rial")}, weight=60))
    elif pct is not None:
        findings.append(Finding(
            GOOD if pct >= 0 else BAD,
            f"فروش {{a}} بود؛ {{p}} {trend_word(pct)} نسبت به ماه قبل ({{b}}).",
            {"a": V(rev, "rial"), "p": V(abs(pct), "percent"), "b": V(prev_rev, "rial")},
            weight=35 + min(abs(pct) / 3, 25)))
    else:
        findings.append(Finding(INFO, "فروش {a} بود.", {"a": V(rev, "rial")}, weight=30))

    if not prog:
        findings += _yoy(ctx, "sales", "revenue", "فروش", "rial", rev, pct)

    target = now.get("target", 0)
    if prog:
        pace = _pace(prog, rev, "فروش", "rial", before=prev_rev, target=target)
        if pace:
            findings.append(pace)
    if target:
        ach = rev / target * 100
        stats.append({"label": "تحقق تارگت", "value": V(ach, "percent")})
        tone = GOOD if ach >= 100 else WARN if ach >= 80 else BAD
        if prog:  # mid-month, judge against the share of the month gone
            tone = GOOD if ach >= prog[0] / prog[1] * 100 else WARN
        findings.append(Finding(tone, "تحقق تارگت {p} است (تارگت {a}).",
                                {"p": V(ach, "percent"), "a": V(target, "rial")},
                                # A missed plan is the month's story, above who moved most.
                                weight=62 if tone == BAD else 30,
                                action="برای باقی‌مانده‌ی تارگت، پیش‌فاکتورهای باز و مشتری‌های بزرگ را با هر کارشناس "
                                       "مرور و برنامه‌ی هفتگی بگذارید." if tone == BAD else None))
        if prog and ach < 100:
            gone, days = prog
            findings.append(Finding(
                WARN if gone / days > ach / 100 else INFO,
                "تا رسیدن به تارگت {a} مانده و {n} روز از ماه باقی است "
                "(از ماه {t} گذشته و {p} تارگت محقق شده).",
                {"a": V(target - rev, "rial"), "n": V(days - gone),
                 "t": V(gone / days * 100, "percent"), "p": V(ach, "percent")}, weight=35))

    profit, prev_profit = now.get("profit", 0), before.get("profit", 0)
    if profit:
        margin = profit / rev * 100
        stats.append({"label": "حاشیه سود", "value": V(margin, "percent")})
        if prev_rev and prev_profit:
            prev_margin = prev_profit / prev_rev * 100
            diff = margin - prev_margin
            if abs(diff) >= 1:
                findings.append(Finding(
                    GOOD if diff > 0 else BAD,
                    f"حاشیه‌ی سود {{a}} است؛ {{d}} واحد درصد {trend_word(diff)} نسبت به ماه قبل.",
                    {"a": V(margin, "percent"), "d": V(abs(diff), "pp")},
                    weight=25 + min(abs(diff) * 2, 20)))
            else:
                findings.append(Finding(INFO, "حاشیه‌ی سود {a} است، تقریباً مثل ماه قبل.",
                                        {"a": V(margin, "percent")}, weight=10))

    collected = now.get("collected", 0)
    if collected:
        ratio = collected / rev * 100
        findings.append(Finding(GOOD if ratio >= 90 else WARN if ratio >= 60 else BAD,
                                "وصولی {a} بود، معادل {p} فروش همین ماه.",
                                {"a": V(collected, "rial"), "p": V(ratio, "percent")}, weight=20))
    rec, prev_rec = now.get("receivables", 0), before.get("receivables", 0)
    rec_pct = change(rec, prev_rec)
    if SHOW_RECEIVABLES and rec and rec_pct is not None and abs(rec_pct) >= 5:
        findings.append(Finding(
            BAD if rec_pct > 0 else GOOD,
            f"مطالبات به {{a}} رسید؛ {{p}} {trend_word(rec_pct)} نسبت به ماه قبل.",
            {"a": V(rec, "rial"), "p": V(abs(rec_pct), "percent")}, weight=25))
        # Receivables outrunning sales: what is sold is not coming in.
        if pct is not None and rec_pct > 0 and rec_pct - pct >= 10:
            findings.append(Finding(
                WARN, "مطالبات سریع‌تر از فروش رشد کرده ({p} در برابر {q})؛ بخشی از فروش "
                      "این ماه هنوز وصول نشده است.",
                {"p": V(rec_pct, "percent"), "q": V(pct, "percent")}, weight=37))

    if not prog:
        findings += _trend(ctx, "sales", "revenue", "فروش", "rial")

    # -- people --------------------------------------------------------------
    people = ctx.by("sales", ["revenue", "target"], "employee")
    if people:
        top = sorted(people.items(), key=lambda kv: kv[1]["revenue"], reverse=True)[:3]
        findings.append(Finding(
            INFO, "بیشترین فروش: " + "، ".join(
                f"«{name}» ({{t{i}}})" for i, (name, _) in enumerate(top)) + ".",
            {f"t{i}": V(v["revenue"], "rial") for i, (_, v) in enumerate(top)}, weight=12))
        behind = sorted(
            ((n, v["revenue"] / v["target"] * 100) for n, v in people.items() if v.get("target")),
            key=lambda x: x[1])
        behind = [(n, p) for n, p in behind if p < 60][:5] if not prog else []
        if behind:
            # Counted, not named: who is behind is a conversation for the
            # sales manager, not a line in a report the team reads.
            findings.append(Finding(
                WARN, "فروش {n} کارشناس این ماه کم بود و به ۶۰٪ تارگت نرسید (کمترین: {b}).",
                {"n": V(len(behind)), "b": V(behind[0][1], "percent")}, weight=30,
                action="مدیر فروش جداگانه با هر کدام برنامه‌ی باقی ماه و مشتری‌های هدف را مرور کند."))
        if ctx.prev and not prog:
            findings += _movers(people, ctx.by("sales", ["revenue", "target"], "employee",
                                               period=ctx.prev), "revenue", "کارشناس", name_falls=False)

    # -- provinces -----------------------------------------------------------
    prov = ctx.by("sales_province", ["sales", "target"], "province")
    prov_total = sum(v["sales"] for v in prov.values())
    if prov_total:
        top = sorted(prov.items(), key=lambda kv: kv[1]["sales"], reverse=True)[:3]
        share = sum(v["sales"] for _, v in top) / prov_total * 100
        findings.append(Finding(
            INFO, "سه استان اول («" + "»، «".join(n for n, _ in top) + "») {p} فروش استانی را ساختند.",
            {"p": V(share, "percent")}, weight=12))
        low = sorted(((n, v["sales"] / v["target"] * 100) for n, v in prov.items()
                      if v.get("target")), key=lambda x: x[1])
        low = [(n, p) for n, p in low if p < 60][:5] if not prog else []
        if low:
            findings.append(Finding(
                BAD, "استان‌های زیر ۶۰٪ تارگت: " + "، ".join(
                    f"«{n}» ({{l{i}}})" for i, (n, _) in enumerate(low)) + ".",
                {f"l{i}": V(p, "percent") for i, (_, p) in enumerate(low)}, weight=28))
        if ctx.prev and not prog:
            findings += _movers(prov, ctx.by("sales_province", ["sales"], "province",
                                             period=ctx.prev), "sales", "استان")

    # -- channels (the CEO sees all three) ----------------------------------
    if ctx.channels is None:
        ch = ctx.by("sales", ["revenue"], "channel")
        if len(ch) > 1:
            findings.append(Finding(INFO, "سهم کانال‌ها: " + "، ".join(
                f"{n} {{c{i}}}" for i, n in enumerate(ch)) + ".",
                {f"c{i}": V(v["revenue"] / rev * 100, "percent") for i, v in enumerate(ch.values())},
                weight=8))

    if pending:
        findings.append(pending)
    return _section("sales", "فروش", findings, stats)


def _cutting_ids() -> list[int]:
    from apps.production.models import DimMachine

    return list(DimMachine.objects.filter(kind="cutting").values_list("id", flat=True))


def _cutting(ctx: Ctx, metrics: list[str], period: DimPeriod | None = None) -> dict[str, float]:
    """Totals over the cutting lines only — the press counts m², not شاخص."""
    ids = _cutting_ids()
    if not ids:
        return {}
    return ctx.totals("production", metrics, period=period,
                      filters=[{"dim": "machine", "op": "in", "value": ids}])


def _actuals(period: DimPeriod) -> dict[str, float]:
    """Approved real output on the cutting lines: ژورنال، پوز، رسید (rolls)."""
    from django.db.models import Sum

    from apps.core.periods import unit_ids
    from apps.production.models import FactProduction
    from apps.sales.models import ApprovalStatus

    agg = FactProduction.objects.filter(
        period_id__in=unit_ids(period, "production"), machine__kind="cutting",
        status=ApprovalStatus.APPROVED,
    ).aggregate(journal=Sum("actual_journal"), pos=Sum("actual_pos"), receipt=Sum("actual_receipt"))
    return {k: float(v or 0) for k, v in agg.items()}


PROD_METRICS = ["output", "weighted_equivalent", "waste_kg", "shifts", "rows",
                "down_breakdown", "down_sizechange", "down_nowork"]
DOWN_CAUSES = (("down_breakdown", "خرابی"), ("down_sizechange", "تغییر سایز"),
               ("down_nowork", "ظرفیت خالی"))


def _waste_pct(t: dict) -> float | None:
    return t.get("waste_kg", 0) / t["weighted_equivalent"] * 100 if t.get("weighted_equivalent") else None


def _down_hours(t: dict) -> float:
    return sum(t.get(k, 0) for k, _ in DOWN_CAUSES)


def _down_pct(t: dict) -> float | None:
    """Idle hours over the hours of the shifts the lines were scheduled (8 to a shift)."""
    from apps.production.models import HOURS_PER_SHIFT

    shifts = max(t.get("shifts", 0), t.get("rows", 0))
    return _down_hours(t) / (float(HOURS_PER_SHIFT) * shifts) * 100 if shifts else None


def analyse_production(ctx: Ctx) -> dict | None:
    now = _cutting(ctx, PROD_METRICS)
    findings: list[Finding] = []
    stats = []
    table: list[dict] = []
    pending = _pending(ctx, "production", "تولید")
    if not now.get("output"):
        findings.append(Finding(INFO, "برای این ماه هنوز تولید تاییدشده‌ای ثبت نشده است.", weight=50))
        if pending:
            findings.append(pending)
        return _section("production", "تولید", findings, stats)

    before = _cutting(ctx, PROD_METRICS, period=ctx.prev) if ctx.prev else {}
    prog = _progress(ctx.period)

    def row(label, a, b, unit, higher_is_good=True):
        table.append({"label": label, "now": V(a, unit), "before": V(b, unit),
                      "change": V(None if a is None or b is None else change(a, b), "percent"),
                      "higher_is_good": higher_is_good})

    out, prev_out = now["output"], before.get("output", 0)
    pct = change(out, prev_out) if not prog else None
    stats.append({"label": "تولید (شاخص)", "value": V(out), "change": V(pct, "percent")})
    row("تولید (شاخص)", out, prev_out or None, "number")
    weq, prev_weq = now.get("weighted_equivalent", 0), before.get("weighted_equivalent", 0)
    if weq:
        stats.append({"label": "معادل وزنی", "value": V(weq / 1000, "ton")})
        row("معادل وزنی (تن)", weq / 1000, prev_weq / 1000 if prev_weq else None, "ton")
    findings.append(Finding(
        INFO if pct is None else GOOD if pct >= 0 else BAD,
        "تولید خطوط برش {a} واحد شاخص" + (" (معادل وزنی {w})" if weq else "")
        + (f"؛ {{p}} {trend_word(pct)} نسبت به ماه قبل." if pct is not None else "."),
        {"a": V(out), "w": V(weq / 1000, "ton"), "p": V(abs(pct or 0), "percent")},
        weight=35 + min(abs(pct or 0) / 3, 25)))
    if prog:
        pace = _pace(prog, out, "تولید", "number", before=prev_out)
        if pace:
            findings.append(pace)
    else:
        findings += _yoy(ctx, "production", "output", "تولید", "number", out, pct,
                         filters=[{"dim": "machine", "op": "in", "value": _cutting_ids()}])
        findings += _trend(ctx, "production", "output", "تولید", "number",
                           filters=[{"dim": "machine", "op": "in", "value": _cutting_ids()}])

    # Shifts: how much of the factory's time actually produced.
    per_shift = out / now["shifts"] if now.get("shifts") else None
    prev_per_shift = prev_out / before["shifts"] if before.get("shifts") else None
    if per_shift:
        row("تولید هر شیفت (شاخص)", per_shift, prev_per_shift, "number")
        d = change(per_shift, prev_per_shift) if prev_per_shift and not prog else None
        if d is not None and abs(d) >= 8:
            findings.append(Finding(
                GOOD if d > 0 else BAD,
                f"بهره‌وری هر شیفت {{a}} واحد شاخص بود؛ {{p}} {trend_word(d)} نسبت به ماه قبل.",
                {"a": V(per_shift), "p": V(abs(d), "percent")}, weight=29))

    # Waste: weighed kg over the weight equivalent of what was made.
    waste = _waste_pct(now)
    prev_waste = _waste_pct(before)
    if waste is not None and now.get("waste_kg"):
        stats.append({"label": "ضایعات", "value": V(waste, "percent")})
        row("ضایعات (٪ از معادل وزنی)", waste, prev_waste, "percent", higher_is_good=False)
        row("ضایعات (کیلو)", now["waste_kg"], before.get("waste_kg") or None, "number", higher_is_good=False)
        diff = waste - prev_waste if prev_waste is not None and not prog else None
        text = "ضایعات {k} کیلو بود، یعنی {a} معادل وزنی تولید"
        vals = {"k": V(now["waste_kg"]), "a": V(waste, "percent")}
        if diff is not None and abs(diff) >= 0.3:
            text += f"؛ {{d}} واحد درصد {trend_word(diff)} نسبت به ماه قبل."
            vals["d"] = V(abs(diff), "pp")
            tone, weight = (BAD if diff > 0 else GOOD), 30 + min(abs(diff) * 5, 20)
        else:
            text += "."
            tone, weight = INFO, 14
        findings.append(Finding(
            tone, text, vals, weight=weight,
            action="علت ضایعات خط‌های بالای میانگین را با سرپرست شیفت بررسی کنید." if tone == BAD else None))

    # Downtime, in hours, and what it was for.
    hours = _down_hours(now)
    if hours:
        dp = _down_pct(now)
        stats.append({"label": "خواب دستگاه", "value": V(dp, "percent")})
        row("خواب دستگاه (ساعت)", hours, _down_hours(before) or None, "number", higher_is_good=False)
        row("خواب دستگاه (٪ ساعت شیفت‌ها)", dp, _down_pct(before), "percent", higher_is_good=False)
        causes = {label: now.get(k, 0) for k, label in DOWN_CAUSES}
        worst = max(causes, key=causes.get)
        actions = {
            "خرابی": "برنامه‌ی تعمیرات پیشگیرانه‌ی خط‌های پرخرابی را بازبینی کنید.",
            "تغییر سایز": "سفارش‌های هم‌سایز را پشت سر هم برنامه‌ریزی کنید تا تعویض سایز کم شود.",
            "ظرفیت خالی": "ظرفیت خالی یعنی سفارش کم: با فروش برای پر کردن خط‌ها هماهنگ کنید.",
        }
        findings.append(Finding(
            BAD if (dp or 0) >= 20 else WARN,
            f"خطوط {{a}} ساعت خواب داشتند ({{p}} ساعت شیفت‌ها)؛ بیشترش بابت «{worst}» ({{b}} ساعت).",
            {"a": V(hours), "p": V(dp, "percent"), "b": V(causes[worst])},
            weight=24 + min((dp or 0) / 2, 16), action=actions[worst]))

    # Line by line: who wasted most and who stood still most.
    lines = ctx.by("production", ["output", "waste_kg", "weighted_equivalent", "shifts", "rows",
                                  "down_breakdown", "down_sizechange", "down_nowork"], "machine",
                   filters=[{"dim": "machine", "op": "in", "value": _cutting_ids()}])
    if len(lines) > 1:
        wasted = [(n, _waste_pct(v)) for n, v in lines.items() if v.get("waste_kg") and _waste_pct(v) is not None]
        if wasted and waste:
            name, w = max(wasted, key=lambda x: x[1])
            if w >= waste * 1.25:
                findings.append(Finding(
                    BAD, f"بیشترین ضایعات در خط «{name}» بود: {{a}} (میانگین کارخانه {{b}}).",
                    {"a": V(w, "percent"), "b": V(waste, "percent")}, weight=28,
                    action=f"تنظیمات و تیغه‌ی خط «{name}» بازدید شود."))
        idle = [(n, _down_hours(v)) for n, v in lines.items()]
        name, h = max(idle, key=lambda x: x[1])
        if h and hours and h >= hours * 0.4:
            findings.append(Finding(
                WARN, f"{{p}} ساعت‌های خواب مربوط به خط «{name}» ({{a}} ساعت) بود.",
                {"p": V(h / hours * 100, "percent"), "a": V(h)}, weight=23))
        if ctx.prev and not prog:
            findings += _movers(lines, ctx.by("production", ["output"], "machine", period=ctx.prev),
                                "output", "خط", "number")

    # Cost per unit of شاخص. Costs are not kept per line, so the month's whole
    # cost, print included, goes over the cutting lines' شاخص, and the text says so.
    cost_now = ctx.totals("production_cost", ["amount"]).get("amount", 0)
    if cost_now and out:
        cost_prev = ctx.totals("production_cost", ["amount"], period=ctx.prev).get("amount", 0) \
            if ctx.prev else 0
        unit = cost_now / out
        prev_unit = cost_prev / prev_out if cost_prev and prev_out else None
        stats.append({"label": "هزینه هر واحد شاخص", "value": V(unit, "rial")})
        row("هزینه‌ی تولید", cost_now, cost_prev or None, "rial", higher_is_good=False)
        row("هزینه هر واحد شاخص", unit, prev_unit, "rial", higher_is_good=False)
        uc_pct = change(unit, prev_unit) if prev_unit and not prog else None
        text = "هزینه‌ی تولید {a} بود؛ هر واحد شاخص حدود {u} (هزینه‌ی چاپ هم در آن است)"
        vals = {"a": V(cost_now, "rial"), "u": V(unit, "rial")}
        if uc_pct is not None:
            text += f"؛ {{p}} {trend_word(uc_pct)} نسبت به ماه قبل."
            vals["p"] = V(abs(uc_pct), "percent")
        else:
            text += "."
        tone = INFO if uc_pct is None or abs(uc_pct) < 3 else BAD if uc_pct > 0 else GOOD
        findings.append(Finding(tone, text, vals, weight=26 + min(abs(uc_pct or 0) / 3, 20)))
        if cost_prev and not prog:
            findings += _grown_costs(
                ctx.by("production_cost", ["amount"], "category"),
                ctx.by("production_cost", ["amount"], "category", period=ctx.prev),
                "amount", "سرفصل هزینه‌ی")

    if pending:
        findings.append(pending)
    from apps.dashboards.insights_daily import enrich

    lists = enrich(ctx, findings, table)
    section = _section("production", "تولید", findings, stats)
    section["table"], section["lists"] = table, lists
    return section


def analyse_finance(ctx: Ctx) -> dict | None:
    now = ctx.totals("cash", ["cash_in", "cash_out"])
    findings: list[Finding] = []
    stats = []
    pending = _pending(ctx, "cash", "گردش نقدینگی")
    cin, cout = now.get("cash_in", 0), now.get("cash_out", 0)
    if not (cin or cout):
        findings.append(Finding(INFO, "برای این ماه هنوز گردش نقدینگی تاییدشده‌ای ثبت نشده است.", weight=50))
        if pending:
            findings.append(pending)
        return _section("finance", "مالی", findings, stats)

    before = ctx.totals("cash", ["cash_in", "cash_out"], period=ctx.prev) if ctx.prev else {}
    net = cin - cout
    prev_net = before.get("cash_in", 0) - before.get("cash_out", 0)
    stats += [{"label": "دریافت", "value": V(cin, "rial"), "change": V(change(cin, before.get("cash_in", 0)), "percent")},
              {"label": "پرداخت", "value": V(cout, "rial"), "change": V(change(cout, before.get("cash_out", 0)), "percent")},
              {"label": "خالص", "value": V(net, "rial")}]
    findings.append(Finding(
        GOOD if net >= 0 else BAD,
        "دریافت‌ها {a} و پرداخت‌ها {b} بود؛ خالص نقدینگی ماه {c}"
        + (" (ماه قبل {d})." if ctx.prev and before else "."),
        {"a": V(cin, "rial"), "b": V(cout, "rial"), "c": V(net, "rial"), "d": V(prev_net, "rial")},
        weight=45 if net < 0 else 35))

    prog = _progress(ctx.period)
    out_pct = change(cout, before.get("cash_out", 0)) if not prog else None
    if out_pct is not None and out_pct >= 15:
        findings.append(Finding(BAD, "پرداخت‌ها {p} بیشتر از ماه قبل بود.",
                                {"p": V(out_pct, "percent")}, weight=30))

    outs = ctx.by("cash", ["cash_out"], "category")
    outs = {k: v for k, v in outs.items() if v["cash_out"]}
    if outs:
        top = sorted(outs.items(), key=lambda kv: kv[1]["cash_out"], reverse=True)[:3]
        findings.append(Finding(INFO, "بیشترین پرداخت‌ها: " + "، ".join(
            f"«{n}» ({{o{i}}})" for i, (n, _) in enumerate(top)) + ".",
            {f"o{i}": V(v["cash_out"], "rial") for i, (_, v) in enumerate(top)}, weight=15))
        if ctx.prev and not prog:
            findings += _grown_costs(outs, ctx.by("cash", ["cash_out"], "category", period=ctx.prev),
                                     "cash_out", "سرفصل پرداختِ")

    if not prog:
        findings += _yoy(ctx, "cash", "cash_out", "پرداخت‌ها", "rial", cout,
                         change(cout, before.get("cash_out", 0)), higher_is_good=False)
        findings += _trend(ctx, "cash", "cash_in", "دریافت‌ها", "rial")
        findings += _negative_run(ctx)
    if pending:
        findings.append(pending)
    return _section("finance", "مالی", findings, stats)


def _negative_run(ctx: Ctx) -> list[Finding]:
    """Months in a row that paid out more than came in, ending at this one."""
    rows = ctx.q("cash", ["cash_in", "cash_out"], dim="month",
                 time={"mode": "last_n", "n": 12})["rows"]
    run = 0
    for r in reversed(rows):
        if r["values"].get("cash_in", 0) - r["values"].get("cash_out", 0) >= 0:
            break
        run += 1
    if run < 2:
        return []
    return [Finding(BAD, "خالص نقدینگی {n} ماه پشت سر هم منفی بوده است.", {"n": V(run)},
                    weight=40 + min(run * 2, 10))]


def analyse_cross(ctx: Ctx, keys: set[str]) -> list[Finding]:
    """
    What only shows when two sections are read side by side. Only offered to
    someone who may read both — a production manager is not told about sales.
    """
    # One channel's sales against the whole factory or the whole till would
    # compare a part with a total, so this is for whoever reads every channel.
    if ctx.prev is None or _progress(ctx.period) or ctx.channels is not None:
        return []
    findings: list[Finding] = []
    if {"sales", "production"} <= keys:
        s_now = ctx.totals("sales", ["quantity_ton"]).get("quantity_ton", 0)
        s_before = ctx.totals("sales", ["quantity_ton"], period=ctx.prev).get("quantity_ton", 0)
        p_now = ctx.totals("production", ["output"]).get("output", 0)
        p_before = ctx.totals("production", ["output"], period=ctx.prev).get("output", 0)
        s_pct, p_pct = change(s_now, s_before), change(p_now, p_before)
        if s_pct is not None and p_pct is not None and abs(s_pct - p_pct) >= 20:
            if p_pct > s_pct:
                text = ("تولید {p} {pw} داشت ولی تناژ فروش {s} {sw}؛ احتمالاً موجودی انبار "
                        "در حال زیاد شدن است.")
            else:
                text = ("تناژ فروش {s} {sw} داشت ولی تولید {p} {pw}؛ احتمالاً فروش از "
                        "موجودی انبار تأمین شده و موجودی کم می‌شود.")
            text = text.replace("{pw}", trend_word(p_pct)).replace("{sw}", trend_word(s_pct))
            findings.append(Finding(WARN, text, {"p": V(abs(p_pct), "percent"),
                                                 "s": V(abs(s_pct), "percent")}, weight=36))
    if {"invoices", "production"} <= keys:
        findings += _rolls_made_and_sold(ctx)
    if {"sales", "finance"} <= keys:
        rev = ctx.totals("sales", ["revenue"])
        cash_in = ctx.totals("cash", ["cash_in"]).get("cash_in", 0)
        if rev.get("revenue") and cash_in and cash_in < rev["revenue"] * 0.5:
            findings.append(Finding(
                WARN, "دریافت‌های نقدی ماه ({a}) کمتر از نصف فروش ({b}) است؛ "
                      "فروش بیشتر نسیه بوده یا وصولش عقب افتاده.",
                {"a": V(cash_in, "rial"), "b": V(rev["revenue"], "rial")}, weight=30))
    return findings


def _rolls_made_and_sold(ctx: Ctx) -> list[Finding]:
    """
    Rolls made against rolls invoiced, width by width: 57 is پوز, 79 is
    ژورنال. Made far more than sold piles up in the warehouse; sold more than
    made is drawing the warehouse down.
    """
    from apps.dashboards.insights_invoices import Month

    made = _actuals(ctx.period)
    sold = Month(ctx.period.jalali_year, ctx.period.jalali_month, None)
    out = []
    for width, key, label in (("57", "pos", "پوز (۵۷)"), ("79", "journal", "ژورنال (۷۹)")):
        m, s = made.get(key, 0), float(sold.rolls(width))
        if not m or not s:
            continue
        gap = (m - s) / s * 100
        if abs(gap) < 15:
            continue
        if gap > 0:
            text = (f"از {label} {{m}} رول تولید و {{s}} رول فروخته شد؛ تولید {{g}} بیشتر از فروش بود "
                    "و احتمالاً به موجودی انبار اضافه شده است.")
            action = f"پیش از برنامه‌ی تولید ماه بعد، موجودی {label} را با فروش هماهنگ کنید."
        else:
            text = (f"از {label} {{s}} رول فروخته و فقط {{m}} رول تولید شد؛ فروش {{g}} بیشتر از تولید بود "
                    "و از موجودی انبار برداشته شده است.")
            action = f"اگر موجودی {label} کم است، سهم آن را در برنامه‌ی تولید بالا ببرید."
        out.append(Finding(WARN, text, {"m": V(m), "s": V(s), "g": V(abs(gap), "percent")},
                           weight=34, action=action))
    return out


def _section(key: str, label: str, findings: list[Finding], stats: list[dict]) -> dict:
    findings.sort(key=lambda f: f.weight, reverse=True)
    for f in findings:
        f.section = label
    return {"key": key, "label": label, "stats": stats,
            "findings": [f.as_dict() for f in findings],
            "_ranked": findings}


# ---------------------------------------------------------------------------
# Entry points
# ---------------------------------------------------------------------------

def sales_channels(user, request=None) -> list[str] | None | bool:
    """None = every channel; a list = these only; False = no sales at all."""
    if user.is_superuser or getattr(user, "role", "") == "executive":
        return None
    allowed = [ch for sec, ch in SALES_SECTIONS.items() if can_read_section(user, sec, request)]
    return allowed or False


def resolve_period(period_id: int | None) -> DimPeriod | None:
    """
    The month asked for, else the newest one that has figures in it.

    Like every board, the analysis opens on the month the numbers are in:
    reading «فروشی ثبت نشده» for a month nobody has keyed yet says nothing.
    Months still ahead of today are never picked, whatever they hold.
    """
    months = month_periods()
    if not months:
        return None
    if period_id:
        found = next((p for p in months if p.id == period_id), None)
        if found:
            return found
    today = jalali.from_gregorian(timezone.localdate())[:2]
    latest = [
        key for key in (latest_month_with_data(get_dataset(k))
                        for k in ("sales", "production", "cash"))
        if key and key <= today
    ]
    if latest:
        year, month = max(latest)
        found = next((p for p in months if (p.jalali_year, p.jalali_month) == (year, month)), None)
        if found:
            return found
    return next((p for p in months if (p.jalali_year, p.jalali_month) == today), None) \
        or default_month(months)


def context(user, period_id: int | None, request=None) -> Ctx | None:
    period = resolve_period(period_id)
    if period is None:
        return None
    prev, last_year = _neighbours(period)
    channels = sales_channels(user, request)
    return Ctx(user=user, request=request, period=period, prev=prev, last_year=last_year,
               channels=channels if channels is not False else [])


def _examples(user, request) -> list[str]:
    from apps.dashboards.ask import examples_for  # ask imports this module

    return examples_for(user, request)


def _example_groups(user, request, ranked: list[Finding]) -> list[dict]:
    """The questions on offer, by subject — led by the ones this month's own
    findings raise, worst first."""
    from apps.dashboards.ask import EXAMPLE_LABELS, EXAMPLES, sections_for

    raised = list(dict.fromkeys(f.ask for f in ranked if f.ask and f.tone in (BAD, WARN)))[:7]
    groups = [{"key": "now", "label": "پیشنهاد امروز", "questions": raised}] if raised else []
    return groups + [{"key": s, "label": EXAMPLE_LABELS[s], "questions": EXAMPLES[s]}
                     for s in sections_for(user, request)]


def analyse(user, period_id: int | None = None, request=None) -> dict:
    ctx = context(user, period_id, request)
    if ctx is None:
        return {"period": None, "sections": [], "summary": []}

    from apps.dashboards.insights_commercial import analyse_commercial, can_read as can_read_commercial
    from apps.dashboards.insights_invoices import analyse_invoices

    runners = []
    if sales_channels(user, request) is not False:
        runners += [analyse_sales, analyse_invoices]
    if can_read_section(user, "production", request):
        runners.append(analyse_production)
    from apps.dashboards import insights_ops as ops, insights_receivables as receivables

    if ops.can_read_orders(user):
        runners.append(ops.analyse_orders)
    if ops.can_read_plan(user):
        runners.append(ops.analyse_plan)
    if can_read_commercial(user):
        runners.append(analyse_commercial)
    from apps.dashboards.insights_crm import analyse_crm, can_read as can_read_crm

    if sales_channels(user, request) is not False and can_read_crm(user, request):
        runners.insert(2, analyse_crm)
    if receivables.can_read(user):
        runners.append(receivables.analyse_receivables)
    if can_read_section(user, "finance", request):
        runners.append(analyse_finance)

    sections = []
    for run in runners:
        try:
            section = run(ctx)
        except QueryError:
            continue
        if section:
            sections.append(section)
    keys = {s["key"] for s in sections if s["stats"]}
    try:
        cross = analyse_cross(ctx, keys)
    except QueryError:
        cross = []
    more, lists = ops.cross(ctx, keys)
    if cross or more:
        sections.append(_section("cross", "نگاه ترکیبی", cross + more, []) | {"lists": lists})

    ranked = [f for s in sections for f in s.pop("_ranked")]
    for s in sections:
        for k in [k for k in s if k.startswith("_")]:
            s.pop(k)
    # The report's «اقدام‌ها»: every finding that says what to do, worst first.
    actions = sorted((f for f in ranked if f.action), key=lambda f: (f.tone != BAD, -f.weight))
    ranked = [f for f in ranked if f.tone in (BAD, GOOD, WARN)]
    ranked.sort(key=lambda f: (f.tone != BAD, -f.weight))
    today = jalali.from_gregorian(timezone.localdate())[:2]
    return {
        "period": {"id": ctx.period.id, "label": ctx.period.label},
        # The picker offers months that have begun; the newest is last.
        "periods": [{"id": p.id, "label": p.label} for p in month_periods()
                    if (p.jalali_year, p.jalali_month) <= today],
        "compared_to": ctx.prev.label if ctx.prev else None,
        "examples": _examples(user, request),
        "example_groups": _example_groups(user, request, ranked),
        "sections": sections,
        "summary": [f.as_dict() for f in ranked[:5]],
        "actions": [{**f.as_dict(), "section": f.section} for f in actions[:12]],
    }
