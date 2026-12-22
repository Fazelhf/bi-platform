"""
«بپرس» about one customer by name — «پشتیبانی امید چقدر بدهکاره؟»،
«امید رایتی چی خریده»، «وضع بانک سپه سمنان».

The question is matched against the names of customers that have issued
invoices from آرپا. A name counts as said when its whole key is in the
question, or when enough of its own words are (and not words that are
everyday questions, months, provinces or people). A word several customers
share asks back «منظورتان کدام است؟» instead of guessing.

The answer is the customer's file from the invoices: purchases this year and
this month, invoices, returns, what they buy, what they still owe and how
much of it is overdue — the same rule as مطالبات (cancelled برگه‌ها out,
returns netted, settlement as آرپا has it).
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from django.core.cache import cache
from django.db.models import Sum

from apps.dashboards.insights import V

ZERO = Decimal(0)

#: Words a question is made of, never a customer's distinctive word.
GENERIC = frozenset("""
بانک شعبه شعب کاغذ حساس رول فروش خرید مشتری مشتریان فاکتور بدهی بدهکار بدهکاره مانده طلب مطالبات معوق
چقدر چقد چند چی چه چطور چطوره وضع وضعیت اوضاع کی کیه کجا کدام کدوم ماه سال امسال پارسال قبل بعد
این اون آن او از با به در تا برای که را رو هم و یا بود هست است شد کرد کرده کردن داره دارد داشت
خریده خریدن خریدند خرید کرده فروختیم پرداخت دریافت وصول وصولی تسویه سررسید مرجوعی ابطال
محصول محصولات کالا تعداد مبلغ جمع کل گزارش بده بگو نشون نشان ببینم اطلاعات پرونده حساب
مرکزی مدیریت اداره کل دفتر شرکت گروه تجارت تجاری صنایع پخش نمابر مهر
""".split())

_KEY = "ask:customer-names:v1"


def _key(text: str) -> str:
    from apps.crm.matching import name_key
    from apps.dashboards.nlu import clean

    return clean(name_key(text))


def _index() -> list[tuple[int, str, str, tuple[str, ...]]]:
    """(id, name, key, distinctive words) of every customer with an issued آرپا invoice."""
    rows = cache.get(_KEY)
    if rows is not None:
        return rows
    from apps.sales2.models import SalesDocument

    seen = (SalesDocument.objects.counted().filter(kind=SalesDocument.Kind.INVOICE, status=SalesDocument.Status.ISSUED,
                                         customer__isnull=False)
            .order_by().values_list("customer_id", "customer__name_fa").distinct())
    rows = []
    for cid, name in dict(seen).items():
        key = _key(name or "")
        words = tuple(w for w in key.split(" ") if len(w) >= 3 and w not in GENERIC)
        if key:
            rows.append((cid, name, key, words))
    cache.set(_KEY, rows, 600)
    return rows


def words() -> set[str]:
    """Customer words, so the spell step never «corrects» a name."""
    return {w for _, _, _, ws in _index() for w in ws}


@dataclass
class Match:
    customer_id: int | None = None
    name: str = ""
    #: several customers fit what was typed: (typed, [names])
    choices: tuple[str, list[str]] | None = None


def find(question: str, stop: set[str] | frozenset = frozenset()) -> Match | None:
    """The customer the question names, if it names one."""
    from apps.dashboards.nlu import clean

    q = _key(question)
    q_words = set(q.split(" "))
    if not q_words:
        return None
    says_customer = "مشتری" in clean(question)
    best: list[tuple[int, int, str]] = []   # (score, id, name)
    by_word: dict[str, list[tuple[int, str]]] = {}
    for cid, name, key, ws in _index():
        if len(key) >= 5 and re.search(rf"(^| ){re.escape(key)}( |$)", q):
            best.append((100 + len(key), cid, name))
            continue
        hit = [w for w in ws if w in q_words and w not in stop]
        if len(hit) >= 2 or (hit and len(ws) == 1):
            best.append((10 * len(hit) + (5 if len(hit) == len(ws) else 0), cid, name))
        for w in hit:
            by_word.setdefault(w, []).append((cid, name))
    if best:
        best.sort(reverse=True)
        top = [b for b in best if b[0] == best[0][0]]
        if len(top) == 1:
            return Match(top[0][1], top[0][2])
        typed = next((w for w in q.split(" ") if all(w in _key(n) for _, _, n in top)), q)
        return Match(choices=(typed, [n for _, _, n in top[:6]]))
    # One distinctive word: a single owner is that customer; several ask back,
    # but only when the question is clearly about a customer.
    owners = {w: v for w, v in by_word.items() if w not in stop}
    if len(owners) == 1:
        w, hits = next(iter(owners.items()))
        if len(hits) == 1 and (says_customer or len(w) >= 4):
            return Match(hits[0][0], hits[0][1])
        if says_customer and 1 < len(hits) <= 8:
            return Match(choices=(w, [n for _, n in hits]))
    return None


def answer(customer_id: int, ctx, question: str) -> dict:
    from apps.core import jalali
    from apps.crm.models import Customer
    from apps.dashboards.insights_invoices import family
    from apps.sales2 import services
    from apps.sales2.models import SalesDocument, SalesDocumentLine

    Kind, Status = SalesDocument.Kind, SalesDocument.Status
    customer = Customer.objects.get(pk=customer_id)
    name = customer.name_fa
    # Purchases as the analysis counts them (no فروش سوری / فی‌مابین); what
    # they owe below is all of it, as مطالبات shows.
    docs = SalesDocument.objects.counted().filter(customer_id=customer_id, status=Status.ISSUED)
    if ctx.channels is not None:
        docs = docs.filter(channel__in=ctx.channels)
    inv = docs.filter(kind=Kind.INVOICE)
    ret = docs.filter(kind=Kind.RETURN)
    if not inv.exists():
        return {"ok": True, "values": {}, "answer": f"برای «{name}» فاکتور صادرشده‌ای در آرپا نیست."}

    jy, jm = ctx.period.jalali_year, ctx.period.jalali_month
    y_start = jalali.to_gregorian(jy, 1, 1)
    m_start = jalali.to_gregorian(jy, jm, 1)
    m_end = jalali.to_gregorian(jy, jm, jalali.month_days(jy, jm))

    def net(qs, start=None, end=None) -> Decimal:
        if start:
            qs = qs.filter(doc_date__gte=start)
        if end:
            qs = qs.filter(doc_date__lte=end)
        return qs.aggregate(s=Sum("net_rial"))["s"] or ZERO

    year = net(inv, y_start, m_end) - net(ret, y_start, m_end)
    month = net(inv, m_start, m_end) - net(ret, m_start, m_end)
    returns_year = net(ret, y_start, m_end)
    n_year = inv.filter(doc_date__gte=y_start, doc_date__lte=m_end).count()
    last = inv.order_by("-doc_date", "-id").first()
    first = inv.order_by("doc_date", "id").first()

    # What they owe, invoice by invoice — overdue is past its due date.
    today = date.today()
    open_ = [(d, amt) for d, amt in services.open_invoices(customer)
             if ctx.channels is None or d.channel in ctx.channels]
    owed = sum((a for _, a in open_), ZERO)
    overdue = [(d, a) for d, a in open_ if d.due_date and d.due_date < today]
    overdue_sum = sum((a for _, a in overdue), ZERO)
    oldest = max(((today - d.due_date).days for d, _ in overdue), default=0)

    # Whoever reads مطالبات is told آرپا's own balance, the figure of that page.
    from apps.dashboards import insights_ops as ops, insights_receivables as rec

    ledger_old = None
    if ctx.channels is None and rec.can_read(ctx.user) and rec.has_ledger():
        from apps.sales2.owed import snapshot

        snap = snapshot(today)
        owed = snap["by_customer"].get(customer_id, ZERO)
        ledger_old = min(snap["old_by_customer"].get(customer_id, ZERO), max(owed, ZERO))
        if owed <= 0:
            overdue, overdue_sum, oldest = [], ZERO, 0

    # What they buy (last 12 months) and who sells to them.
    lines = SalesDocumentLine.objects.filter(document__in=inv.filter(doc_date__gte=y_start.replace(year=y_start.year - 1)))
    fams: Counter = Counter()
    for pname, n in lines.values_list("product_name", "net_rial"):
        fams[family(pname)] += n or ZERO
    people = Counter(inv.exclude(salesperson=None).values_list("salesperson__full_name_fa", flat=True))

    def day(d):
        return jalali.format_day(*jalali.from_gregorian(d)) if d else "—"

    values = {"y": V(year, "rial"), "m": V(month, "rial"), "n": V(n_year), "o": V(owed, "rial"),
              "od": V(overdue_sum, "rial"), "r": V(returns_year, "rial")}
    asks_debt = re.search(r"(بده|مطالبات|معوق|طلب|مانده|وصول|تسویه|چک)", question)
    values["ol"] = V(ledger_old, "rial")
    debt = ("چیزی بدهکار نیست." if owed <= 0 else
            "طبق دفتر آرپا {o} بدهکار است" + (" که {ol} آن بیش از سه ماه مانده." if ledger_old else
                                              " و بدهی بیش از سه ماه ندارد.") if ledger_old is not None else
            "{o} بدهکار است" + (f" که {{od}} آن از سررسید گذشته (قدیمی‌ترین {oldest} روز)." if overdue_sum
                                else " و هیچ‌کدام هنوز سررسید نشده."))
    buys = (f"از اول {jy} تا پایان {ctx.period.label} {{y}} خرید کرده ({{n}} فاکتور)؛ در {ctx.period.label} {{m}}."
            + (" مرجوعی امسال {r}." if returns_year else ""))
    text = (f"«{name}» {debt} " + buys) if asks_debt else (f"«{name}» {buys} از نظر بدهی: {debt}")

    bullets = []
    if fams:
        total = sum(fams.values(), ZERO) or 1
        top = fams.most_common(3)
        bullets.append({"tone": "info", "text": "بیشتر می‌خرد: " + "، ".join(
            f"«{f}» ({{f{i}}})" for i, (f, _) in enumerate(top)) + ".",
            "values": {f"f{i}": V(float(v / total * 100), "percent") for i, (_, v) in enumerate(top)}})
    bullets.append({"tone": "info", "values": {}, "text":
                    f"اولین فاکتور {day(first.doc_date)}، آخرین {day(last.doc_date)}"
                    + (f"؛ کارشناس: «{people.most_common(1)[0][0]}»." if people else ".")})
    if last and (today - last.doc_date).days > 60:
        bullets.append({"tone": "warn", "values": {"d": V((today - last.doc_date).days)},
                        "text": "{d} روز است فاکتوری نداشته؛ ارزش یک تماس را دارد."})
    if overdue_sum:
        bullets.append({"tone": "bad", "values": {"a": V(overdue_sum, "rial")},
                        "text": "پیگیری وصول {a} سررسیدگذشته.",
                        "action": "کارشناس مشتری همین هفته برای تسویه یا چک تماس بگیرد."})

    if ops.can_read_orders(ctx.user):
        waiting = ops.open_rows(ops.order_lines(ctx.user).filter(customer_id=customer_id))
        if waiting:
            late = sum(1 for r in waiting if r["late"])
            bullets.append({"tone": "warn" if late else "info",
                            "values": {"n": V(len(waiting)), "r": V(sum(r["line"].rolls for r in waiting)), "l": V(late)},
                            "text": "{n} ردیف سفارش باز دارد ({r} رول)" + ("؛ {l} ردیف از موعدش گذشته." if late else ".")})

    left_of = {o.pk: a for o, a in open_}

    def status(d) -> str:
        if left_of.get(d.pk, ZERO) <= 0:
            return "تسویه"
        return "سررسید گذشته" if d.due_date and d.due_date < today else "باز"

    recent = list(inv.order_by("-doc_date", "-id")[:8])
    rows = [[d.number.replace("ARPA-", ""), day(d.doc_date), V(d.total_rial, "rial"),
             V(left_of.get(d.pk, ZERO), "rial"), day(d.due_date), status(d)] for d in recent]
    short = name if len(name) <= 30 else name[:30]
    return {"ok": True, "understood": f"مشتری · {name}", "answer": text, "values": values,
            "bullets": bullets,
            "table": {"columns": ["فاکتور", "تاریخ", "مبلغ", "مانده", "سررسید", "وضعیت"], "rows": rows},
            "suggestions": [f"{short} چی خریده؟", "مشتری‌های جدید", "کیا دیگه خرید نکردن؟"],
            "context": {"period": ctx.period.id, "customer": customer_id}}
