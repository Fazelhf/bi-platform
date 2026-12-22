"""
مطالبات in the smart analysis — from آرپا's own ledger.

The figures are the ones on مالی › مطالبات: :mod:`apps.sales2.owed` for the
totals and :func:`apps.sales2.ledger.report` for the parties, so a corrected
balance or a party set aside there is corrected and set aside here. Whoever may
open that page reads this section; nobody else does.
"""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.core.cache import cache
from django.db.models import Max, Min, Sum
from django.utils import timezone

from apps.dashboards.insights import (
    BAD, GOOD, INFO, WARN, Ctx, Finding, V, _section, change, trend_word,
)
from apps.dashboards.insights_ops import _row, bounds, day, fa, is_live, quoted

ZERO = Decimal(0)
#: A debtor who has paid nothing for this long is named.
SILENT_DAYS = 60
#: The ledger file is brought in by hand; older than this, the section says so.
STALE_DAYS = 7


def can_read(user) -> bool:
    """The figures here are the company's: not for a reader of one channel."""
    from apps.sales2.permissions import can_manage_ledger, can_use_sales2, scope_filter

    return can_manage_ledger(user) or (can_use_sales2(user) and scope_filter(user)[0] == "all")


def has_ledger() -> bool:
    from apps.sales2.models import LedgerAccount

    return LedgerAccount.objects.exists()


def rows_at(as_of: date) -> dict:
    """The page's report on a day: columns and one row per party, cached like the totals."""
    from apps.sales2 import ledger, owed

    key = f"insights:owed-rows:{cache.get(owed.VERSION_KEY, 0)}:{as_of.isoformat()}"
    got = cache.get(key)
    if got is None:
        rep = ledger.report("all", as_of, owed.MONTHS)
        old = {c["key"] for c in rep["columns"][: max(0, len(rep["columns"]) - owed.RECENT)]}
        got = {"columns": [(c["key"], c["label"]) for c in rep["columns"]], "rows": [
            {"name": r["name"], "customer": r["customer"], "balance": r["balance"],
             "old": sum((v for k, v in r["buckets"].items() if k in old), ZERO),
             "buckets": r["buckets"], "oldest": r["oldest_open"], "marketer": r["marketer"],
             "accounts": r["accounts"]}
            for r in rep["rows"] if r["balance"]]}
        cache.set(key, got, owed.TTL)
    return got


def debtors(as_of: date) -> list[dict]:
    return [r for r in rows_at(as_of)["rows"] if r["balance"] > 0]


def as_of(ctx: Ctx) -> date:
    return min(timezone.localdate(), bounds(ctx.period)[1])


def last_entry() -> date | None:
    """How far آرپا's file runs."""
    from apps.sales2.models import LedgerEntry

    return LedgerEntry.objects.aggregate(d=Max("date"))["d"]


def first_entry() -> date | None:
    from apps.sales2.models import LedgerEntry

    return LedgerEntry.objects.aggregate(d=Min("date"))["d"]


def flow(start: date, end: date) -> tuple[Decimal, Decimal]:
    """(invoiced less returns, received) between two days, parties set aside left out."""
    from apps.sales2.models import LedgerEntry

    K = LedgerEntry.Kind
    s = {r["kind"]: (r["d"] or ZERO, r["c"] or ZERO) for r in LedgerEntry.objects.filter(
        date__range=(start, end), account__ignored=False).order_by().values("kind")
        .annotate(d=Sum("debit_rial"), c=Sum("credit_rial"))}
    inv, ret, rec = (s.get(k, (ZERO, ZERO)) for k in (K.INVOICE, K.RETURN, K.RECEIPT))
    return inv[0] - inv[1] - (ret[1] - ret[0]), rec[1] - rec[0]


def silent(rows: list[dict], on: date) -> list[tuple[dict, date | None]]:
    """Debtors with an old open item and no payment for `SILENT_DAYS`, largest first."""
    from apps.sales2.models import LedgerEntry

    since = on - timedelta(days=SILENT_DAYS)
    ids = [a for r in rows for a in r["accounts"]]
    paid = dict(LedgerEntry.objects.filter(account_id__in=ids, kind=LedgerEntry.Kind.RECEIPT, date__lte=on)
                .order_by().values("account_id").annotate(d=Max("date")).values_list("account_id", "d"))
    out = []
    for r in rows:
        last = max((paid[a] for a in r["accounts"] if paid.get(a)), default=None)
        if r["oldest"] and r["oldest"] < since and (last is None or last < since):
            out.append((r, last))
    return out


def debtors_table(rows: list[dict], on: date, limit: int = 10) -> dict:
    return {"columns": ["طرف حساب", "مانده", "بیش از ۳ ماه", "قدیمی‌ترین (روز)", "بازاریاب"],
            "rows": [[r["name"], V(r["balance"], "rial"), V(r["old"], "rial"),
                      V((on - r["oldest"]).days if r["oldest"] else None), r["marketer"] or "—"]
                     for r in rows[:limit]]}


def aging_table(on: date) -> dict:
    """What debtors still owe, by the month of the invoice it belongs to."""
    data = rows_at(on)
    owing = [r for r in data["rows"] if r["balance"] > 0]
    sums = [(label, sum((r["buckets"].get(k, ZERO) for r in owing), ZERO)) for k, label in data["columns"]]
    total = sum((v for _, v in sums), ZERO)
    return {"columns": ["فاکتورهای", "مانده", "سهم"],
            "rows": [[fa(label), V(v, "rial"), V(float(v / total * 100), "percent")]
                     for label, v in reversed(sums) if v]}


def by_marketer(rows: list[dict]) -> list[tuple[str, Decimal, Decimal, int]]:
    out: dict[str, list] = {}
    for r in rows:
        b = out.setdefault(r["marketer"] or "بدون بازاریاب", [ZERO, ZERO, 0])
        b[0] += r["balance"]
        b[1] += r["old"]
        b[2] += 1
    return sorted(((n, *v) for n, v in out.items()), key=lambda x: -x[1])


def analyse_receivables(ctx: Ctx) -> dict | None:
    from apps.sales2 import owed

    if not has_ledger():
        return None
    on = as_of(ctx)
    snap = owed.snapshot(on)
    total, old, credit = snap["total"], snap["old"], snap["credit"]
    if not total and not credit:
        return None
    start, _ = bounds(ctx.period)
    before = owed.snapshot(start - timedelta(days=1))
    rows = debtors(on)
    findings: list[Finding] = []
    lists: list[dict] = []
    pct = change(float(total), float(before["total"]))
    old_share = float(old / total * 100) if total else 0
    stats = [{"label": "مطالبات", "value": V(total, "rial")},
             {"label": "معوق بیش از ۳ ماه", "value": V(old, "rial")},
             {"label": "بدهکار", "value": V(len(rows))},
             {"label": "پیش‌دریافت", "value": V(credit, "rial")}]
    table = [_row("مطالبات", total, before["total"] or None, "rial", higher_is_good=False),
             _row("معوق بیش از سه ماه", old, before["old"] or None, "rial", higher_is_good=False),
             _row("پیش‌دریافت مشتری‌ها", credit, before["credit"] or None, "rial")]

    # Growing debt is only bad news when sales did not grow with it, so the
    # month's invoices and receipts are said in the next sentence.
    text, vals = "مطالبات در پایان دوره {a} است", {"a": V(total, "rial")}
    if pct is not None:
        text += f"؛ {{p}} {trend_word(pct)} نسبت به اول ماه ({{b}})"
        vals |= {"p": V(abs(pct), "percent"), "b": V(before["total"], "rial")}
    findings.append(Finding(INFO if pct is None or abs(pct) < 5 else WARN if pct > 0 else GOOD,
                            text + ".", vals, weight=32, ask="روند مطالبات ۶ ماه اخیر"))

    sold, got = flow(start, on)
    if sold > 0:
        ratio = float(got / sold * 100)
        p_start = bounds(ctx.prev)[0] if ctx.prev else None
        p_sold, p_got = flow(p_start, start - timedelta(days=1)) if p_start else (ZERO, ZERO)
        table += [_row("فاکتور ماه در دفتر", sold, p_sold or None, "rial"),
                  _row("دریافت ماه در دفتر", got, p_got or None, "rial")]
        findings.append(Finding(
            GOOD if ratio >= 100 else INFO if ratio >= 80 else WARN,
            "در این ماه {s} فاکتور و {g} دریافت در دفتر آرپا نشسته؛ یعنی به ازای هر ۱۰۰ تومان فروش {r} تومان وصول شده است.",
            {"s": V(sold, "rial"), "g": V(got, "rial"), "r": V(ratio)}, weight=24))
        d90, _ = flow(on - timedelta(days=89), on)
        if d90 > 0:
            dso = float(total / (d90 / 90))
            table.append(_row("روزهای فروشِ وصول‌نشده", dso, None, higher_is_good=False))
            findings.append(Finding(
                WARN if dso > 60 else INFO,
                "مطالبات برابر {d} روز فروش است (بر اساس فروش سه ماه اخیر).", {"d": V(dso)}, weight=19))

    if old > 0:
        worst = sorted((r for r in rows if r["old"] > 0), key=lambda r: -r["old"])
        t, v = quoted([(r["name"], r["old"]) for r in worst[:3]], unit="rial")
        findings.append(Finding(
            BAD if old_share >= 25 else WARN,
            "{o} از مطالبات ({s}) بیش از سه ماه مانده" + (f"؛ بیشترین: {t}." if t else "."),
            {"o": V(old, "rial"), "s": V(old_share, "percent"), **v}, weight=46 if old_share >= 25 else 34,
            ask="معوق‌ترین مشتری‌ها", action="برای هر بدهی بیش از سه ماه یک نفر مسئول و تاریخ تسویه تعیین کنید."))
        lists.append({"title": "معوق‌ترین‌ها", **debtors_table(worst, on)})
    if rows and total:
        first, five = rows[0], sum((r["balance"] for r in rows[:5]), ZERO)
        share = float(first["balance"] / total * 100)
        findings.append(Finding(
            WARN if share >= 30 else INFO,
            f"«{first['name']}» به‌تنهایی {{a}} ({{p}} مطالبات) و پنج بدهکار اول روی هم {{f}} آن را دارند.",
            {"a": V(first["balance"], "rial"), "p": V(share, "percent"), "f": V(float(five / total * 100), "percent")},
            weight=27 if share >= 30 else 16, ask="بدهکارترین مشتری‌ها"))
        lists.insert(0, {"title": "بزرگ‌ترین بدهکارها", **debtors_table(rows, on)})
        lists.append({"title": "مطالبات به تفکیک ماه فاکتور", **aging_table(on)})

        grown = {(r["customer"], r["name"]): r["balance"] for r in debtors(start - timedelta(days=1))}
        rise = sorted(((r["name"], r["balance"] - grown.get((r["customer"], r["name"]), ZERO)) for r in rows),
                      key=lambda x: -x[1])[:3]
        rise = [x for x in rise if x[1] > total * Decimal("0.03")]
        if rise:
            t, v = quoted(rise, unit="rial")
            findings.append(Finding(INFO, "بیشترین رشد بدهی در این ماه: " + t + ".", v, weight=18))
        quiet = silent(rows, on)
        if quiet:
            owed_sum = sum((r["balance"] for r, _ in quiet), ZERO)
            findings.append(Finding(
                BAD if owed_sum >= total * Decimal("0.15") else WARN,
                f"{{n}} بدهکار با {{a}} مانده بیش از {fa(SILENT_DAYS)} روز است هیچ پولی نداده‌اند.",
                {"n": V(len(quiet)), "a": V(owed_sum, "rial")}, weight=36, ask="کدام بدهکارها مدتی است پرداخت نکرده‌اند؟",
                action="با این بدهکارها جداگانه تماس بگیرید؛ تا تسویه، سفارش تازه فقط نقدی."))

    last = last_entry()
    if last and is_live(ctx.period) and (timezone.localdate() - last).days > STALE_DAYS:
        findings.append(Finding(
            WARN, f"آخرین ردیف دفتر آرپا مربوط به {day(last)} است؛ دریافت‌های بعد از آن هنوز در این عددها نیست.",
            weight=23, action="فایل تازه‌ی «بدهکاران تجاری» آرپا را در مالی › مطالبات وارد کنید."))

    out = _section("receivables", "مطالبات", findings, stats)
    out["table"], out["lists"] = table, lists
    out["note"] = "منبع: دفتر آرپا با اصلاح‌های حسابدار، همان عدد صفحه‌ی مطالبات" + (
        f"؛ دفتر تا {day(last)} وارد شده." if last else ".")
    return out
