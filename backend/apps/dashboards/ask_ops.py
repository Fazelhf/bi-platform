"""
«بپرس» about سفارش‌ها، برنامه تولید and مطالبات.

These questions are not «one measure for one month»: they ask where a thing is,
whose turn it is, what is on the lines tomorrow, who owes the most. Each one is
recognised by its words (:func:`kind_of`) and answered from the same functions
the analysis reads (:mod:`insights_ops`, :mod:`insights_receivables`) — so an
answer and the sentence that led to it can never disagree, and nobody is told
about a row or a balance their own pages would not show them.
"""
from __future__ import annotations

import re
from collections import Counter
from datetime import date, timedelta

from django.utils import timezone

from apps.core import jalali
from apps.dashboards import insights_ops as ops, insights_receivables as rec
from apps.dashboards import insights_daily as daily
from apps.dashboards.insights import Ctx, V, change, trend_word

EXAMPLES = {
    "orders": ["سفارش‌ها کجا گیر کرده‌اند؟", "سفارش‌های عقب‌افتاده", "سفارش‌های فوری", "بارهای آماده‌ی ارسال",
               "سفارش‌های این ماه به تفکیک مشتری", "سفارش‌های این ماه به تفکیک کارشناس",
               "پرسفارش‌ترین محصولات", "روند سفارش‌ها ۶ ماه اخیر"],
    "plan": ["برنامه تولید امروز چیست؟", "چه سفارش‌هایی در صف برنامه‌ریزی است؟", "برنامه تولید فردا",
             "کدام برنامه‌های تولید عقب است؟", "ظرفیت خط‌ها در هفته آینده", "تحقق برنامه تولید چقدر بود؟",
             "چقدر از برنامه تولید مانده؟", "کدام نوبت‌ها ثبت تولید ندارند؟"],
    "receivables": ["مطالبات چقدر است؟", "بدهکارترین مشتری‌ها", "معوق‌ترین مشتری‌ها",
                    "کدام بدهکارها مدتی است پرداخت نکرده‌اند؟", "مطالبات به تفکیک ماه فاکتور",
                    "مطالبات به تفکیک بازاریاب", "روند مطالبات ۶ ماه اخیر"],
}
#: Only for whoever reads both orders and receivables.
BOTH = "کدام مشتری‌ها هم بدهکارند هم سفارش باز دارند؟"
SUBJECTS = {"orders": "سفارش‌ها، امضاها و ارسال", "plan": "برنامه تولید، صف و ظرفیت خط‌ها",
            "receivables": "مطالبات و بدهکارها"}

def _reads_production(user) -> bool:
    from apps.dashboards.permissions import can_read_section

    return can_read_section(user, "production", None)


SECTION = {"prod": _reads_production, "orders": ops.can_read_orders, "plan": ops.can_read_plan, "owed": rec.can_read}

# ---------------------------------------------------------------------------
# Which question it is
# ---------------------------------------------------------------------------

_ORDER = r"(سفارش|بار ?(ها|های|هایی)? ?(ی )?آماده|آماده ?(ی )?ارسال|منتظر ارسال)"
_PLAN = (r"(برنامه ?(ی |های |ها )?(ی )?(تولید|برش|چاپ|کارخانه|امروز|فردا)|برنامه ?ریزی|نوبت|بدون نوبت|صف |"
         r"ظرفیت|شیفت|(امروز|فردا|دیروز|شنبه|جمعه)\b.*(تولید می|برش می|چی تولید|چه تولید)|تولید (امروز|فردا)|"
         r"(خط|دستگاه)\S* .*(خالی|پر\b|پره))")
_PROD = (r"(تولید ?(ی |های )?(روزانه|هر روز|روز به روز)|(بهترین|بیشترین|کمترین|بدترین|کدام) روز.*تولید|"
         r"شیفت ?(های )?(روز|شب)|شیفت ?(ها)? ?(ی )?تولید|تولید .*شیفت)")
_OWED = r"(مطالبات|بدهکار|بدهی|طلب|معوق|پیش ?دریافت|وصول ?نشده)"
#: Another subject that shares a word: the company's purchasing, the sales plan.
_NOT = r"(سفارش ?(های |ها )?(ی )?خرید|خرید ?خارجی|تامین ?کننده|برنامه ?(ی )?فروش|پیش ?فاکتور)"
_LATE = r"(عقب|دیر|تاخیر|موعد|معوق|جا ?مانده|بدقول)"

#: (kind, pattern) inside a subject, the specific ones first; the last is its overview.
KINDS = {
    "orders": (
        ("orders.number", r"\b[a-z]{2}\W?\d{3,}|سفارش ?(شماره|نمره) ?\d+"),
        ("orders.trend", r"(روند|ماه ?به ?ماه)"),
        ("orders.late", _LATE),
        ("orders.urgent", r"(فوری|اورژانس|اولویت)"),
        ("orders.ready", r"(آماده|انبار|منتظر ارسال)"),
        ("orders.back", r"(برگشت|اصلاح|لغو|رد شد)"),
        ("orders.speed", r"(چند روز|چقدر طول|سرعت|زمان ?(تحویل|امضا))"),
        ("orders.place", r"(کجا|گیر|منتظر|معطل|امضا|مرحله|وضعیت|باز\b|مانده|مونده|تکلیف)"),
        ("orders.product", r"(محصول|کالا|پر ?سفارش|سایز)"),
        ("orders.rep", r"(کارشناس|فروشنده|بازاریاب|چه کسی|کی \b)"),
        ("orders.customer", r"(مشتری|به تفکیک|بیشترین|بزرگ)"),
        ("orders.month", r""),
    ),
    "plan": (
        ("plan.met", r"(تحقق|هدف|تارگت|درصد)"),
        ("plan.silent", r"(ثبت ?(تولید )?(ندار|نشده|نکرده)|بدون ثبت)"),
        ("plan.print", r"چاپ"),
        ("plan.load", r"(ظرفیت|خالی|پر\b|پره|جا دار)"),
        ("plan.late", _LATE),
        ("plan.queue", r"(صف|بدون نوبت|بدون برنامه|برنامه ?ریزی ?(نشده|ندار)|منتظر|نوبت ?(نگرفته|ندار))"),
        ("plan.day", r"(امروز|فردا|دیروز|امشب|شنبه|جمعه|هفته)"),
        ("plan.left", r"(مانده|مونده|باقی|چند روز|چقدر)"),
        ("plan.now", r""),
    ),
    "owed": (
        ("owed.trend", r"(روند|ماه ?به ?ماه)"),
        ("owed.aging", r"(تفکیک ماه|ماه فاکتور|سنی|عمر|چند ?ماهه)"),
        ("owed.marketer", r"(بازاریاب|کارشناس|فروشنده)"),
        ("owed.silent", r"(پرداخت ?(نکرد|نمی)|پول ?(نداد|نمی)|نداده|نمیدن|نمی ?دهند|مدتی)"),
        ("owed.credit", r"پیش ?دریافت"),
        ("owed.old", r"(معوق|قدیمی|سه ماه|3 ماه|کهنه|سررسید)"),
        ("owed.top", r"(بدهکار|مشتری|بیشترین|بزرگ|کدام|کیا|کی )"),
        ("owed.total", r""),
    ),
}
_COMPILED = {s: [(k, re.compile(rx)) for k, rx in rows] for s, rows in KINDS.items()}
#: Kinds about a month, which «ماه قبلش؟» moves; the rest are about now.
MONTHLY = {"prod.days", "prod.shift", "orders.month", "orders.customer", "orders.rep", "orders.product", "orders.back", "orders.speed",
           "plan.met", "owed.total", "owed.top", "owed.old", "owed.aging", "owed.marketer", "owed.credit"}
_NEXT_MONTH = re.compile(r"ماه ?(قبل|گذشته|پیش)|قبلش")


def kind_of(text: str, context: dict | None = None) -> str | None:
    """The question's kind, or None when it is about something else. `text` is cleaned."""
    if re.search(_NOT, text):
        return None
    if re.search(_PROD, text) and "برنامه" not in text and not _day(text):
        return "prod.shift" if "شیفت" in text else "prod.days"
    if "برنامه" in text and _day(text):
        return "plan.day"
    order, plan, owed = (re.search(rx, text) for rx in (_ORDER, _PLAN, _OWED))
    if order and re.search(r"(بدهکار|بدهی|مطالبات)", text):
        return "both"
    # «سفارش‌هایی که در صف برنامه‌ریزی است» is the plan's queue.
    subject = "plan" if plan else "orders" if order else "owed" if owed else None
    if subject is None:
        # «ماه قبلش؟» / «فردا چی؟» after one of these answers.
        last = (context or {}).get("ops")
        if isinstance(last, str) and len(text.split(" ")) <= 4:
            if last in MONTHLY and _NEXT_MONTH.search(text):
                return last
            if last == "plan.day" and _day(text):
                return last
        return None
    return next(k for k, rx in _COMPILED[subject] if rx.search(text))


def allowed(user, kind: str) -> bool:
    if kind == "both":
        return ops.can_read_orders(user) and rec.can_read(user)
    return SECTION[kind.split(".")[0]](user)


# ---------------------------------------------------------------------------
# Names and days in the question
# ---------------------------------------------------------------------------

_STOP = frozenset("""
سفارش سفارشات سفارشا سفارشهای سفارشی ها های هایی هاش مشتری کارشناس بازاریاب فروشنده محصول کالا رول لیبل ریبون چاپ برش تولید برنامه
ریزی کارخانه کارخونه نوبت صف خط دستگاه ظرفیت شیفت ارسال آماده بار انبار تهران فوری عقب افتاده مانده باز کجا گیر کرده کردن
اند است هست دارد دارند داره دارن چیست چیه چی چه چند چقدر کدام کدوم همه کل این آن اون ماه هفته سال روز امروز فردا دیروز
قبل بعد گذشته آینده اخیر روند تفکیک به از در تا با برای که را رو و یا بیشترین کمترین بزرگ وضعیت گزارش بده بگو نشون نشان
شماره امضا منتظر مدیر فروش پشتیبانی مدیرعامل مرحله کی کیا چرا شده شد نشده زمان تحویل پر خالی موعد تاخیر دیر ثبت ندارد ندارند
شرکت تجارت گروه پخش صنایع کاغذ حساس حرارتی فروشگاه چاپخانه بانک بازرگانی تجاری لیست فهرست آخرین جدید طول میکشد کشد می
""".split())


def _words(text: str) -> set[str]:
    return {w for w in text.split(" ") if len(w) >= 3 and w not in _STOP}


def _named(text: str, names) -> set[str]:
    """The names the question spells out, or names by one of their own words."""
    from apps.dashboards.nlu import clean

    asked, best, hits = _words(text), 0, set()
    for name in {n for n in names if n and n != "—"}:
        key = clean(name)
        score = 100 if len(key) >= 4 and re.search(rf"(^| ){re.escape(key)}( |$)", text) \
            and _words(key) else len(asked & _words(key))
        if score > best:
            best, hits = score, {name}
        elif score and score == best:
            hits.add(name)
    return hits


_WEEK = {"شنبه": 0, "یکشنبه": 1, "یک شنبه": 1, "دوشنبه": 2, "دو شنبه": 2, "سه شنبه": 3, "سهشنبه": 3,
         "چهارشنبه": 4, "چهار شنبه": 4, "پنجشنبه": 5, "پنج شنبه": 5, "جمعه": 6}


def _day(text: str) -> tuple[date, date, str] | None:
    """(from, to, what to call it) of the day or week the question names."""
    today = timezone.localdate()
    if "پس فردا" in text or "پسفردا" in text:
        return today + timedelta(2), today + timedelta(2), "پس‌فردا"
    for word, shift in (("فردا", 1), ("دیروز", -1), ("امروز", 0), ("امشب", 0)):
        if word in text:
            return today + timedelta(shift), today + timedelta(shift), word
    # The longest name first: «شنبه» is the end of every other one.
    for name in sorted(_WEEK, key=len, reverse=True):
        if name in text:
            d = today + timedelta((_WEEK[name] - jalali.weekday(today)) % 7)
            return d, d, jalali.WEEKDAYS_FA[_WEEK[name]]
    if "هفته" in text:
        if re.search(r"هفته ?(ی )?(قبل|گذشته|پیش)", text):
            return today - timedelta(7), today - timedelta(1), "هفت روز گذشته"
        return today, today + timedelta(6), "هفت روز آینده"
    return None


# ---------------------------------------------------------------------------
# Answers
# ---------------------------------------------------------------------------

def _out(understood, answer, values=None, table=None, ok=True, **more) -> dict:
    return {"ok": ok, "understood": understood, "answer": answer, "values": values or {},
            **({"table": table} if table else {}), **more}


def answer(kind: str, ctx: Ctx, text: str) -> dict:
    subject = kind.split(".")[0]
    out = {"prod": _prod, "orders": _orders, "plan": _plan, "owed": _owed, "both": _both}[subject](kind, ctx, text)
    pool = {"prod": ["تولید روزانه این ماه", "مقایسه شیفت روز و شب", "ضایعات هر خط تولید",
                     "چرا تولید نسبت به ماه قبل تغییر کرد؟"], "orders": EXAMPLES["orders"], "plan": EXAMPLES["plan"], "owed": EXAMPLES["receivables"],
            "both": ["بدهکارترین مشتری‌ها", "سفارش‌ها کجا گیر کرده‌اند؟"]}[subject]
    follow = ["ماه قبلش؟"] if kind in MONTHLY and out["ok"] else ["فردا چی؟"] if kind == "plan.day" else []
    asked = re.sub(r"\W", "", text)
    out.setdefault("suggestions", (follow + [q for q in pool if re.sub(r"\W", "", q) != asked])[:6])
    out["context"] = {"period": ctx.period.id, "ops": kind}
    return out


def _prod(kind: str, ctx: Ctx, text: str) -> dict:
    return _out(*daily.answer(kind, ctx))


# -- سفارش‌ها ----------------------------------------------------------------

def _orders(kind: str, ctx: Ctx, text: str) -> dict:
    lines = list(ops.order_lines(ctx.user))
    if not lines:
        return _out("سفارش‌ها", "سفارشی که به آن دسترسی داشته باشید ثبت نشده است.")
    if kind == "orders.number":
        digits = re.search(r"\d{2,}", text)[0]
        hit = [x for x in lines if re.sub(r"\D", "", x.sheet.number).endswith(digits)]
        if not hit:
            return _out("سفارش", f"سفارشی با شماره‌ی «{ops.fa(digits)}» پیدا نشد.", ok=False)
        return _file(f"سفارش {hit[0].sheet.number}" if len({x.sheet_id for x in hit}) == 1
                     else f"سفارش‌های با شماره‌ی {ops.fa(digits)}", hit)
    who = _named(text, {x.customer_name for x in lines})
    if who:
        mine = [x for x in lines if x.customer_name in who]
        if kind in ("orders.month", "orders.place", "orders.customer", "orders.speed", "orders.late",
                    "orders.ready", "orders.urgent"):
            return _file("سفارش‌های " + "، ".join(f"«{n}»" for n in sorted(who)[:3]), mine)
        lines = mine
    elif other := _other_customer(text):
        return _out(f"سفارش‌های «{other}»", f"برای «{other}» سفارشی در سامانه‌ی سفارش‌ها ثبت نشده است.")
    else:
        reps = _named(text, {ops.rep_of(x) for x in lines})
        if reps:
            lines = [x for x in lines if ops.rep_of(x) in reps]
            who = reps
    scope = (" · " + "، ".join(f"«{n}»" for n in sorted(who)[:3])) if who else ""

    if kind in ("orders.place", "orders.late", "orders.urgent", "orders.ready"):
        return _standing(kind, ops.open_rows(lines), scope)
    if kind == "orders.trend":
        return _orders_trend(ctx, lines, scope)
    return _orders_month(kind, ctx, lines, scope)


def _other_customer(text: str) -> str | None:
    """A customer the invoices know and the orders do not: said, never ignored."""
    from apps.dashboards import ask_customer

    found = ask_customer.find(text, _STOP)
    return found.name if found and found.customer_id else None


def _file(title: str, lines: list) -> dict:
    """One customer's, or one sheet's, rows: where each one is and when it is due."""
    rows = {r["line"].pk: r for r in ops.open_rows(lines)}
    lines = sorted(lines, key=lambda x: (x.pk not in rows, -x.pk))
    late = sum(1 for r in rows.values() if r["late"])
    text = f"{title}: {{n}} ردیف، {{r}} رول؛ " + (
        "{o} ردیف هنوز باز است" + (" و {l} ردیف از موعد گذشته." if late else ".") if rows else "همه بسته شده‌اند.")
    made = []
    for x in lines[:12]:
        r, p = rows.get(x.pk), x.progress()
        made.append([ops.order_no(x), x.title or "—", V(x.rolls), ops.PLACE[r["place"]][0] if r else x.get_stage_display(),
                     V(p["produced"]) if p["to_produce"] else "از انبار", V(p["shipped"]),
                     ops.day(r["due"]) if r else "—"])
    return _out(title, text, {"n": V(len(lines)), "r": V(sum(ops.rolls_of(x) for x in lines)), "o": V(len(rows)), "l": V(late)},
                {"columns": ["سفارش", "کالا", "رول", "کجاست", "تولیدشده", "ارسال‌شده", "موعد"], "rows": made})


def _standing(kind: str, rows: list[dict], scope: str) -> dict:
    if kind == "orders.late":
        late = sorted((r for r in rows if r["late"]), key=lambda r: -r["late"])
        dated = sum(1 for r in rows if r["due"])
        # Without a date nothing can be called late; say how many have none.
        tail = " {x} سفارش باز اصلاً تاریخ تحویل ندارد." if dated < len(rows) else ""
        vals = {"n": V(len(late)), "x": V(len(rows) - dated), "d": V(late[0]["late"] if late else 0)}
        if not late:
            return _out("سفارش‌های عقب‌افتاده" + scope, "سفارشی از موعدش نگذشته است." + tail, vals)
        return _out("سفارش‌های عقب‌افتاده" + scope,
                    "{n} ردیف از موعدش گذشته و هنوز کامل ارسال نشده؛ بیشترین تأخیر {d} روز است." + tail, vals,
                    ops.rows_table(late, 12, late=True))
    if kind == "orders.urgent":
        rows = sorted((r for r in rows if r["line"].priority != "normal" and r["place"] != "transit"),
                      key=lambda r: (r["line"].priority != "critical", -r["days"]))
        if not rows:
            return _out("سفارش‌های فوری" + scope, "سفارش فوریِ ارسال‌نشده‌ای نیست.")
        very = sum(1 for r in rows if r["line"].priority == "critical")
        return _out("سفارش‌های فوری" + scope, "{n} سفارش فوری هنوز ارسال نشده"
                    + (" ({c} تای آن «خیلی فوری»):" if very else ":"), {"n": V(len(rows)), "c": V(very)},
                    ops.rows_table(rows, 12))
    if kind == "orders.ready":
        rows = sorted((r for r in rows if r["place"] in ("release", "ship", "held")), key=lambda r: -r["days"])
        if not rows:
            return _out("بارهای آماده" + scope, "باری آماده و مانده در انبار نیست.")
        by = Counter(r["place"] for r in rows)
        return _out("بارهای آماده" + scope,
                    "{n} ردیف بار آماده دارد: {a} منتظر تأیید مدیر فروش، {b} منتظر ارسال انبار و {c} نگه‌داشته‌شده.",
                    {"n": V(len(rows)), "a": V(by["release"]), "b": V(by["ship"]), "c": V(by["held"])},
                    ops.rows_table(rows, 12))
    if not rows:
        return _out("سفارش‌های باز" + scope, "سفارش بازی نیست؛ همه تحویل یا بسته شده‌اند.")
    slow = [r for r in rows if r["place"] not in ops.MOVING and r["days"] > ops.SLOW_DAYS]
    text, vals = "{n} ردیف سفارش باز است", {"n": V(len(rows)), "s": V(len(slow))}
    if slow:
        key, count = Counter(r["place"] for r in slow).most_common(1)[0]
        label, who = ops.PLACE[key]
        text += (f"؛ {{s}} ردیف بیش از {ops.fa(ops.SLOW_DAYS)} روز پشت یک مرحله مانده و بیشترینش "
                 f"({{k}} ردیف) در «{label}» است، نوبت {who}.")
        vals["k"] = V(count)
    else:
        text += f" و هیچ‌کدام بیش از {ops.fa(ops.SLOW_DAYS)} روز پشت یک مرحله نمانده."
    return _out("سفارش‌های باز" + scope, text, vals, ops.places_table(rows))


def _orders_trend(ctx: Ctx, lines: list, scope: str) -> dict:
    from apps.dashboards.insights_invoices import _shift

    y, m = ctx.period.jalali_year, ctx.period.jalali_month
    months = [_shift(y, m, -i) for i in range(5, -1, -1)]
    count, rolls = Counter(), Counter()
    for x in lines:
        d = ops._on(x.sheet.submitted_at)
        if d:
            key = jalali.from_gregorian(d)[:2]
            count[key] += 1
            rolls[key] += ops.rolls_of(x)
    months = [k for k in months if count[k] or any(count[j] for j in months[: months.index(k)])]
    if not months:
        return _out("روند سفارش‌ها" + scope, "در این ماه‌ها سفارشی ثبت نشده است.")
    label = lambda k: f"{jalali.MONTHS_FA[k[1]]} {ops.fa(k[0])}"  # noqa: E731
    text = (f"ثبت سفارش در سامانه از {label(months[0])} شروع شده؛ " if len(months) < 6 else "") + \
        "در این ماه‌ها {n} ردیف سفارش با {r} رول ثبت شد."
    return _out("روند سفارش‌ها" + scope, text,
                {"n": V(sum(count[k] for k in months)), "r": V(sum(rolls[k] for k in months))},
                {"columns": ["ماه", "ردیف سفارش", "رول"], "rows": [[label(k), V(count[k]), V(rolls[k])] for k in months]})


def _orders_month(kind: str, ctx: Ctx, lines: list, scope: str) -> dict:
    from apps.orders.models import LineEvent

    now = ops.sent_between(lines, *ops.bounds(ctx.period))
    label = ctx.period.label
    if not now:
        return _out(f"سفارش‌ها{scope} · {label}", f"در {label} سفارشی ثبت نشده است.")
    rolls = sum(ops.rolls_of(x) for x in now)
    if kind in ("orders.customer", "orders.rep", "orders.product"):
        key, noun, column = {
            "orders.customer": (ops.customer_of, "مشتری", "مشتری"),
            "orders.rep": (ops.rep_of, "کارشناس", "کارشناس"),
            "orders.product": (lambda x: x.title or "—", "محصول", "کالا")}[kind]
        by_rolls, by_rows = Counter(), Counter()
        for x in now:
            by_rolls[key(x)] += ops.rolls_of(x)
            by_rows[key(x)] += 1
        # Rows with no name on them are listed, last, and never «the top one».
        top = sorted(by_rows, key=lambda n: (n in ("—", ops.NO_REP), -by_rolls[n], -by_rows[n], n))
        return _out(f"سفارش به تفکیک {noun}{scope} · {label}",
                    f"در {label}، «{top[0]}» با {{r}} رول ({{p}} کل) بیشترین سفارش را داشت؛ {{n}} {noun} سفارش داشتند.",
                    {"r": V(by_rolls[top[0]]), "p": V(by_rolls[top[0]] / rolls * 100 if rolls else 0, "percent"),
                     "n": V(sum(1 for n in top if n not in ("—", ops.NO_REP)))},
                    {"columns": [column, "ردیف", "رول"], "rows": [[n, V(by_rows[n]), V(by_rolls[n])] for n in top[:12]]})
    if kind == "orders.back":
        back = Counter(LineEvent.objects.filter(line_id__in=[x.pk for x in now], action__in=("revision", "rejected", "cancelled"))
                       .values_list("line_id", flat=True))
        rows = [x for x in now if back[x.pk]]
        if not rows:
            return _out(f"برگشتی‌ها{scope} · {label}", f"از سفارش‌های {label} هیچ‌کدام برگشت نخورده و لغو نشده است.")
        return _out(f"برگشتی‌ها{scope} · {label}", f"از {{t}} ردیف سفارش {label}، {{n}} ردیف برگشت خورده، رد یا لغو شده:",
                    {"t": V(len(now)), "n": V(len(rows))},
                    {"columns": ["سفارش", "مشتری", "کالا", "رول", "الان"],
                     "rows": [[ops.order_no(x), ops.customer_of(x), x.title or "—", V(x.rolls), x.get_stage_display()]
                              for x in rows[:12]]})
    sign, ship = ops._speed(now)
    if kind == "orders.speed":
        if sign is None:
            return _out(f"سرعت سفارش‌ها{scope} · {label}", f"هنوز هیچ سفارش {label} همه‌ی امضاها را نگرفته است.")
        return _out(f"سرعت سفارش‌ها{scope} · {label}", "نیمی از سفارش‌ها در کمتر از {a} روز همه‌ی امضاها را گرفتند"
                    + ("؛ از امضای آخر تا اولین ارسال هم {b} روز طول کشید (میانه)." if ship is not None
                       else " و هنوز ارسالی از آن‌ها ثبت نشده است."), {"a": V(sign), "b": V(ship)})
    before = ops.sent_between(lines, *ops.bounds(ctx.prev)) if ctx.prev else []
    text = "در {l} {n} ردیف سفارش با {r} رول ثبت شد".replace("{l}", label)
    vals = {"n": V(len(now)), "r": V(rolls)}
    from apps.dashboards.insights import _progress

    pct = change(len(now), len(before)) if not _progress(ctx.period) else None
    if pct is not None:
        text += f"؛ {{p}} {trend_word(pct)} نسبت به {ctx.prev.label}"
        vals["p"] = V(abs(pct), "percent")
    stages = Counter(x.get_stage_display() for x in now)
    return _out(f"سفارش‌ها{scope} · {label}", text + ". الان در این مرحله‌ها هستند:", vals,
                {"columns": ["مرحله", "ردیف", "رول"],
                 "rows": [[s, V(n), V(sum(ops.rolls_of(x) for x in now if x.get_stage_display() == s))]
                          for s, n in stages.most_common()]})


# -- برنامه تولید -------------------------------------------------------------

def _plan(kind: str, ctx: Ctx, text: str) -> dict:
    from apps.orders import planning
    from apps.orders.views_plan import printed_without_job

    today = timezone.localdate()
    if kind == "plan.print":
        waiting = printed_without_job(ctx.user)
        jobs = [(j, led) for j, led in ops.plan_jobs(ctx.user, "print") if j.status in j.OPEN]
        vals = {"n": V(len(waiting)), "j": V(len(jobs))}
        if not waiting:
            return _out("برنامه چاپ", "هیچ سفارش چاپی بدون برنامه‌ی چاپ نمانده؛ {j} برنامه‌ی چاپ باز است.", vals)
        return _out("برنامه چاپ", "{n} سفارش چاپی در کار برش است ولی برنامه‌ی چاپ ندارد؛ {j} برنامه‌ی چاپ باز است.", vals,
                    {"columns": ["سفارش", "مشتری", "کالا", "رول"],
                     "rows": [[ops.order_no(x), ops.customer_of(x), x.title or "—", V(x.rolls)] for x in waiting[:12]]})
    jobs = ops.plan_jobs(ctx.user)
    if not jobs:
        return _out("برنامه تولید", "برنامه‌ی تولیدی که به آن دسترسی داشته باشید ثبت نشده است.")
    if kind == "plan.day":
        start, end, label = _day(text) or (today, today, "امروز")
        runs = sorted(((r, j, led) for j, led in jobs if j.status != "cancelled" for r in led["runs"]
                       if start <= r["run"].date <= end),
                      key=lambda x: (x[0]["run"].date, x[0]["run"].machine.sort_order, x[0]["run"].shift, x[0]["run"].sequence))
        when = label + ("" if start != end else f" ({ops.day(start)})")
        if not runs:
            nxt = min((r["run"].date for j, led in jobs if j.status in j.OPEN for r in led["runs"]
                       if r["run"].date > end), default=None)
            return _out(f"برنامه تولید · {when}", f"برای {when} نوبتی در برنامه تولید نیست."
                        + (f" نزدیک‌ترین نوبت بعدی {ops.day(nxt)} است." if nxt else ""))
        made = sum(r["actual"] for r, *_ in runs)
        text_ = f"برای {when} {{n}} نوبت روی {{m}} خط در برنامه است" + ("؛ {a} رول آن ثبت شده." if made else ".")
        rows = [[*([ops.day(r["run"].date)] if start != end else []), str(r["run"].machine),
                 planning.shift_label(r["run"].shift), ops.job_title(j), ops.job_customer(j),
                 V(r["run"].target_qty or r["start"]), V(r["actual"]) if r["recorded"] else "ثبت نشده"]
                for r, j, _ in runs[:20]]
        return _out(f"برنامه تولید · {when}", text_,
                    {"n": V(len(runs)), "m": V(len({r["run"].machine_id for r, *_ in runs})), "a": V(made)},
                    {"columns": [*(["روز"] if start != end else []), "خط", "شیفت", "کالا", "مشتری", "هدف / مانده", "تولید"],
                     "rows": rows})
    if kind == "plan.queue":
        queue = ops.waiting_jobs(jobs)
        if not queue:
            return _out("صف برنامه‌ریزی", "همه‌ی سفارش‌های کارخانه نوبت دارند؛ چیزی در صف نیست.")
        return _out("صف برنامه‌ریزی", "{n} برنامه ({r} رول) هنوز خط و روز ندارد، قدیمی‌ترین اول:",
                    {"n": V(len(queue)), "r": V(sum(led["remaining"] for _, led in queue))},
                    ops.jobs_table([(j, led, V((today - ops._on(j.created_at)).days)) for j, led in queue], "در صف (روز)", 12))
    if kind == "plan.late":
        late = ops.late_jobs(jobs, today)
        if not late:
            return _out("برنامه‌های عقب", "هیچ برنامه‌ی تاریخ‌داری از موعدش عقب نیست.")
        past = sum(1 for x in late if x[3] == "موعد گذشته")
        table = ops.jobs_table([(j, led, V(d)) for j, led, d, _ in late], "تأخیر (روز)", 12)
        table["columns"].append("چرا")
        for row, x in zip(table["rows"], late):
            row.append(x[3])
        said = [t for t, n in (("{a} برنامه از موعدش گذشته", past), ("{b} برنامه نوبت آخرش بعد از موعد است", len(late) - past)) if n]
        return _out("برنامه‌های عقب", " و ".join(said) + ":",
                    {"a": V(past), "b": V(len(late) - past)}, table)
    if kind == "plan.load":
        load = ops.load_ahead(jobs, today)
        booked, total = sum(b for _, b, _ in load), sum(t for *_, t in load)
        if not total:
            return _out("ظرفیت خط‌ها", "خط برش فعالی تعریف نشده است.")
        empty = [n for n, b, _ in load if not b]
        return _out("ظرفیت خط‌ها · ۷ روز آینده", "{p} شیفت‌های ۷ روز آینده پر است ({b} از {t} شیفت)."
                    + (f" بدون نوبت: {'، '.join(empty)}." if empty else ""),
                    {"p": V(booked / total * 100, "percent"), "b": V(booked), "t": V(total)},
                    {"columns": ["خط", "شیفت پر", "شیفت خالی", "پر بودن"],
                     "rows": [[n, V(b), V(t - b), V(b / t * 100 if t else 0, "percent")] for n, b, t in load]})
    if kind == "plan.silent":
        runs = sorted(ops.unrecorded_runs(jobs, today), key=lambda r: r.date)
        if not runs:
            return _out("نوبت‌های بی‌ثبت", "همه‌ی نوبت‌های گذشته‌ی کارهای باز ثبت تولید دارند.")
        by_id = {j.pk: j for j, _ in jobs}
        return _out("نوبت‌های بی‌ثبت", "{n} نوبت روزش گذشته و تولیدی برایش ثبت نشده:", {"n": V(len(runs))},
                    {"columns": ["روز", "خط", "شیفت", "کالا", "مشتری"],
                     "rows": [[ops.day(r.date), str(r.machine), planning.shift_label(r.shift),
                               ops.job_title(by_id[r.job_id]), ops.job_customer(by_id[r.job_id])] for r in runs[:12]]})
    if kind == "plan.met":
        start, end = ops.bounds(ctx.period)
        target, made, n = ops.adherence(jobs, start, min(end, today - timedelta(days=1)))
        label = ctx.period.label
        if not n:
            return _out(f"تحقق برنامه · {label}", f"در {label} هیچ نوبتی هدف عددی نداشت، پس درصد تحقق معنی ندارد.")
        return _out(f"تحقق برنامه · {label}", f"نوبت‌های هدف‌دار {label} {{p}} هدف را تولید کردند: {{a}} از {{t}} رول در {{n}} نوبت.",
                    {"p": V(made / target * 100, "percent"), "a": V(made), "t": V(target), "n": V(n)})
    # what is left, and the overview
    open_ = [(j, led) for j, led in jobs if j.status in j.OPEN]
    left = sum(led["remaining"] for _, led in open_)
    if not left:
        return _out("برنامه تولید", "همه‌ی سفارش‌های کارخانه تولید شده؛ چیزی نمانده.")
    rate, days = ops.daily_rate()
    queue = ops.waiting_jobs(jobs)
    text = "{r} رول در {n} برنامه‌ی باز مانده؛ {q} برنامه هنوز نوبت ندارد."
    if rate and days >= 5:
        text += f" با سرعت {ops.fa(days)} روز کاری آخر ({{v}} رول در روز) حدود {{d}} روز کار است."
    big = sorted((x for x in open_ if x[1]["remaining"]), key=lambda x: -x[1]["remaining"])
    return _out("برنامه تولید · الان", text, {"r": V(left), "n": V(len(big)), "q": V(len(queue)), "v": V(rate),
                                              "d": V(left / rate if rate else None)},
                ops.jobs_table([(j, led, ops.day(ops.last_run(led)) if led["runs"] else "بدون نوبت") for j, led in big],
                               "نوبت آخر", 12))


# -- مطالبات -----------------------------------------------------------------

def marketers(text: str) -> set[str]:
    """The بازاریاب of the collections report the question names."""
    return _named(text, {r["marketer"] for r in rec.debtors(timezone.localdate())})


def _owed(kind: str, ctx: Ctx, text: str) -> dict:
    from apps.sales2 import owed

    on = rec.as_of(ctx)
    title = f"مطالبات تا {ops.day(on)}"
    if kind == "owed.trend":
        from apps.dashboards.insights_invoices import _shift

        rows = []
        first = rec.first_entry()
        for i in range(5, -1, -1):
            y, m = _shift(ctx.period.jalali_year, ctx.period.jalali_month, -i)
            end = min(jalali.to_gregorian(y, m, jalali.month_days(y, m)), timezone.localdate())
            if first and end >= first:
                rows.append((f"{jalali.MONTHS_FA[m]} {ops.fa(y)}", owed.snapshot(end)))
        a, b = rows[0][1]["total"], rows[-1][1]["total"]
        pct = change(float(b), float(a))
        return _out("روند مطالبات", f"مطالبات از {rows[0][0]} تا {rows[-1][0]} "
                    + (f"{{p}} {trend_word(pct)} داشته و به {{b}} رسیده است." if pct is not None else "به {b} رسیده است."),
                    {"p": V(abs(pct or 0), "percent"), "b": V(b, "rial")},
                    {"columns": ["ماه", "مطالبات", "بیش از ۳ ماه"],
                     "rows": [[n, V(s["total"], "rial"), V(s["old"], "rial")] for n, s in rows]})
    snap = owed.snapshot(on)
    rows = rec.debtors(on)
    who = _named(text, {r["marketer"] for r in rows})
    if who:
        mine = [r for r in rows if r["marketer"] in who]
        return _out(title + " · " + "، ".join(f"«{n}»" for n in sorted(who)),
                    "{n} بدهکار با {t} مانده دارد که {o} آن بیش از سه ماه مانده است:",
                    {"n": V(len(mine)), "t": V(sum(r["balance"] for r in mine), "rial"),
                     "o": V(sum(r["old"] for r in mine), "rial")}, rec.debtors_table(mine, on, 12))
    total, old = snap["total"], snap["old"]
    vals = {"t": V(total, "rial"), "o": V(old, "rial"), "n": V(len(rows)), "c": V(snap["credit"], "rial"),
            "s": V(float(old / total * 100) if total else 0, "percent")}
    if kind == "owed.credit":
        ahead = sorted((r for r in rec.rows_at(on)["rows"] if r["balance"] < 0), key=lambda r: r["balance"])
        return _out(f"پیش‌دریافت تا {ops.day(on)}", "{c} پیش‌دریافت از {k} طرف حساب داریم:",
                    vals | {"k": V(len(ahead))},
                    {"columns": ["طرف حساب", "پیش‌دریافت"], "rows": [[r["name"], V(-r["balance"], "rial")] for r in ahead[:12]]})
    if not rows:
        return _out(title, "هیچ طرف حسابی بدهکار نیست.")
    if kind == "owed.aging":
        return _out(title + " · ماه فاکتور", "{t} طلب داریم که {o} آن ({s}) بیش از سه ماه مانده؛ مانده‌ها به ماه فاکتورشان:",
                    vals, rec.aging_table(on))
    if kind == "owed.marketer":
        by = rec.by_marketer(rows)
        return _out(title + " · بازاریاب", f"بیشترین مانده با «{by[0][0]}» است: {{b}} از {{t}}.", vals | {"b": V(by[0][1], "rial")},
                    {"columns": ["بازاریاب", "مانده", "بیش از ۳ ماه", "بدهکار"],
                     "rows": [[n, V(b, "rial"), V(o, "rial"), V(k)] for n, b, o, k in by[:12]]})
    if kind == "owed.silent":
        quiet = rec.silent(rows, on)
        if not quiet:
            return _out(title, f"همه‌ی بدهکارهای قدیمی در {ops.fa(rec.SILENT_DAYS)} روز اخیر پرداختی داشته‌اند.")
        return _out("بدهکارهای بدون پرداخت", f"{{q}} بدهکار با {{a}} مانده بیش از {ops.fa(rec.SILENT_DAYS)} روز است پولی نداده‌اند:",
                    {"q": V(len(quiet)), "a": V(sum(r["balance"] for r, _ in quiet), "rial")},
                    {"columns": ["طرف حساب", "مانده", "آخرین دریافت", "بازاریاب"],
                     "rows": [[r["name"], V(r["balance"], "rial"), ops.day(d) if d else "در دفتر نیست", r["marketer"] or "—"]
                              for r, d in quiet[:12]]})
    if kind == "owed.old":
        rows = sorted((r for r in rows if r["old"] > 0), key=lambda r: -r["old"])
        if not rows:
            return _out(title, "بدهی بیش از سه ماه نداریم.")
        return _out(title + " · بیش از سه ماه", "{o} از مطالبات ({s}) بیش از سه ماه مانده؛ بیشترین‌ها:", vals,
                    rec.debtors_table(rows, on, 12))
    if kind == "owed.top":
        five = sum(r["balance"] for r in rows[:5])
        return _out(title + " · بدهکارها", f"{{n}} بدهکار داریم با {{t}} مانده؛ «{rows[0]['name']}» با {{f}} اول است و پنج نفر اول "
                    "{p} کل را دارند.", vals | {"f": V(rows[0]["balance"], "rial"), "p": V(float(five / total * 100), "percent")},
                    rec.debtors_table(rows, on, 12))
    start = ops.bounds(ctx.period)[0] - timedelta(days=1)
    before = owed.snapshot(start)["total"]
    pct = change(float(total), float(before))
    vals |= {"p": V(abs(pct or 0), "percent")}
    return _out(title, "مطالبات {t} است از {n} بدهکار" + (f"، {{p}} {trend_word(pct)} نسبت به اول ماه" if pct is not None else "")
                + ". {o} آن ({s}) بیش از سه ماه مانده و {c} هم پیش‌دریافت داریم.", vals, rec.debtors_table(rows, on, 8))


def _both(kind: str, ctx: Ctx, text: str) -> dict:
    owing = ops.orders_of_debtors(ctx.user)
    title = "بدهکارهایی که سفارش باز دارند"
    if not owing:
        return _out(title, "هیچ مشتری با بدهی بیش از سه ماه، سفارش باز ندارد.")
    table = ops.debtors_table(owing, 12)
    table.pop("title")
    return _out(title, "{n} مشتری سفارش باز دارند و بدهی بیش از سه ماهشان روی هم {o} است:",
                {"n": V(len(owing)), "o": V(sum(x[1] for x in owing), "rial")}, table)
