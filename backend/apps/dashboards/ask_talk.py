"""
The parts of «بپرس» that are not «one figure for one month»:

* **conversation** — سلام، ممنون، «چه کاری بلدی»، «گزارش بده»، «چیکار کنیم» —
  answered from the month's analysis (:mod:`apps.dashboards.insights`), so
  «اوضاع چطوره» gets the same five points the analysis page leads with;
* **invoices** — customers, who stopped buying, overdue debts, products — read
  from the issued invoices (:mod:`apps.dashboards.insights_invoices`), which
  the monthly sales table cannot answer.

Answers keep the shape :func:`apps.dashboards.ask.answer` returns: text with
``{placeholders}``, the numbers beside it, optional ``bullets`` and ``table``.
"""
from __future__ import annotations

import re
from decimal import Decimal

from apps.dashboards.insights import V

ZERO = Decimal(0)


def _merge(findings: list[dict], limit: int, with_action: bool = False) -> list[dict]:
    """Findings as bullets, each keeping its own numbers."""
    bullets = []
    for f in findings[:limit]:
        b = {"tone": f["tone"], "text": f["text"], "values": f["values"]}
        if with_action and f.get("action"):
            b["action"] = f["action"]
        if f.get("section"):
            b["section"] = f["section"]
        bullets.append(b)
    return bullets


GREETINGS = ("سلام! من دستیار تحلیل عددهای شرکت هستم.", "سلام، وقت بخیر.")


def talk(kind: str, user, period_id, request, examples: list[str], subjects: str) -> dict:
    from apps.dashboards import insights

    if kind == "greeting":
        data = insights.analyse(user, period_id, request)
        top = data.get("summary") or []
        text = (GREETINGS[0] + f" از {subjects} هر چه بخواهید بپرسید؛ به زبان خودمانی هم بنویسید "
                "می‌فهمم.")
        out = {"ok": True, "answer": text, "values": {}, "suggestions": examples}
        if top:
            out["answer"] += f" مهم‌ترین نکته‌ی {data['period']['label']}:"
            out["bullets"] = _merge(top, 1)
        return out
    if kind == "thanks":
        return {"ok": True, "answer": "خواهش می‌کنم. سؤال دیگری دارید؟", "values": {},
                "suggestions": examples}
    if kind == "smalltalk":
        return {"ok": True, "answer": "خوبم، ممنون! آماده‌ام عددها را برایتان بخوانم. مثلاً بپرسید:",
                "values": {}, "suggestions": examples}
    if kind == "whoami":
        return {"ok": True, "values": {}, "suggestions": examples,
                "answer": ("من «بپرس» هستم: دستیار تحلیل داخل همین سامانه. عددهای ثبت‌شده را می‌خوانم، "
                           "مقایسه می‌کنم و توضیح می‌دهم چه چیزی تغییر کرده. همه‌چیز روی سرور خود شرکت "
                           "محاسبه می‌شود و هیچ داده‌ای بیرون نمی‌رود.")}
    if kind == "help":
        return {"ok": True, "values": {}, "suggestions": examples,
                "answer": (f"می‌توانید درباره‌ی {subjects} بپرسید — یک عدد («فروش مهر چقدر بود؟»)، "
                           "مقایسه («فروش این ماه با پارسال»)، رتبه‌بندی («کدوم استانا بیشتر فروختن؟»)، "
                           "روند («روند ضایعات ۶ ماه»)، علت («چرا تولید کم شد؟»)، مشتری‌ها («کیا دیگه خرید "
                           "نکردن؟»، «مشتری‌های جدید»)، وضعیت همین لحظه («سفارش‌ها کجا گیر کرده‌اند؟»، «برنامه تولید فردا»، "
                           "«کی بیشتر بدهکاره؟»)، یا بنویسید «گزارش بده» و «چیکار کنیم؟». "
                           "اشتباه تایپی و محاوره‌ای نوشتن اشکالی ندارد.")}

    data = insights.analyse(user, period_id, request)
    label = (data.get("period") or {}).get("label", "")
    if kind == "actions":
        acts = data.get("actions") or []
        if not acts:
            return {"ok": True, "values": {}, "suggestions": examples,
                    "answer": f"برای {label} اقدام فوری‌ای پیدا نکردم؛ وضعیت عددها عادی است."}
        bullets = _merge(acts, 6, with_action=True)
        return {"ok": True, "values": {}, "bullets": bullets, "understood": f"اقدام‌های پیشنهادی · {label}",
                "answer": f"برای {label} این کارها را پیشنهاد می‌کنم، مهم‌ترین اول:",
                "suggestions": ["گزارش بده", "چرا فروش تغییر کرد؟", "کیا دیگه خرید نکردن؟"]}
    return report(data, examples)


#: The headline figures each section opens with in «گزارش بده», by stat label.
HEADLINE = {
    "sales": ("فروش", "تحقق تارگت", "حاشیه سود"),
    "invoices": ("فروش فاکتورشده", "مشتری فعال", "سهم ۵ مشتری اول", "سررسید گذشته"),
    "production": ("تولید (شاخص)", "ضایعات", "خواب دستگاه", "هزینه هر واحد شاخص"),
    "commercial": ("خرید ماه", "تعداد سفارش", "درخواست باز"),
    "crm": ("ارتباط با مشتری", "مشتری‌های تماس‌گرفته", "نرخ موفقیت", "فرصت بی‌اقدام"),
    "finance": ("دریافت", "پرداخت", "خالص"),
    "orders": ("ردیف سفارش", "رول سفارش", "سفارش باز", "از موعد گذشته"),
    "plan": ("مانده‌ی تولید (رول)", "بدون نوبت", "تحقق هدف نوبت‌ها", "پر بودن خط‌ها (۷ روز)"),
    "receivables": ("مطالبات", "معوق بیش از ۳ ماه", "بدهکار"),
}


def _headline(section: dict) -> dict | None:
    """«فروش: ۶۸۵ میلیارد (▲۲۶٪)، تحقق تارگت ۹۴٪ …» — one line of a section's figures."""
    wanted = HEADLINE.get(section["key"])
    stats = [st for st in section.get("stats") or [] if not wanted or st["label"] in wanted]
    if not stats:
        return None
    parts, values = [], {}
    for i, st in enumerate(stats):
        values[f"h{i}"] = st["value"]
        part = f"{st['label']} {{h{i}}}"
        ch = (st.get("change") or {}).get("v")
        if ch is not None and abs(ch) >= 0.5:
            values[f"c{i}"] = {"v": abs(ch), "unit": "percent"}
            part += f" ({{c{i}}} {'افزایش' if ch > 0 else 'کاهش'})"
        parts.append(part)
    bad = sum(1 for f in section["findings"] if f["tone"] == "bad")
    tone = "bad" if bad >= 2 else "warn" if bad else "good"
    return {"tone": tone, "section": section["label"], "text": "، ".join(parts) + ".", "values": values}


def _renamed(text: str, values: dict, prefix: str) -> tuple[str, dict]:
    """A finding's {placeholders} renamed, so several can share one sentence."""
    return (re.sub(r"\{(\w+)\}", lambda m: "{" + prefix + m[1] + "}", text),
            {prefix + k: v for k, v in values.items()})


def report(data: dict, examples: list[str]) -> dict:
    """
    «گزارش بده» — a summary of every section in a few lines: its main figures
    against last month and the one thing in it that matters most, then the
    first three things to do. The full detail is the report tab.
    """
    label = (data.get("period") or {}).get("label", "")
    compared = data.get("compared_to")
    sections = data.get("sections") or []
    if not any(s.get("stats") for s in sections):
        return {"ok": True, "values": {}, "suggestions": examples,
                "answer": f"برای {label} هنوز عدد تاییدشده‌ای برای گزارش ثبت نشده است."}

    bullets, missing = [], []
    for i, s in enumerate(sections):
        head = _headline(s)
        # The worst problem first; «not approved yet» is housekeeping, never the headline.
        real = [f for f in s["findings"] if "تایید نشده" not in f["text"]]
        bad = [f for f in real if f["tone"] == "bad"]
        judged = ([f for f in bad if f.get("action")] or bad or [f for f in real if f["tone"] == "warn"]
                  or [f for f in real if f["tone"] == "good"])
        if not head and not judged:
            if s.get("stats") == [] and s["findings"]:
                missing.append(s["label"])
            continue
        text, values = (head["text"].rstrip("."), dict(head["values"])) if head else ("", {})
        tone = head["tone"] if head else "info"
        action = None
        if judged:
            f = judged[0]
            t, v = _renamed(f["text"], f["values"], f"s{i}_")
            text = (text + "؛ " if text else "") + "مهم‌ترین نکته: " + t
            values |= v
            action = f.get("action")
        bullets.append({"tone": tone, "section": s["label"], "text": text if text.endswith(".") else text + ".",
                        "values": values, **({"action": action} if action else {})})

    lead = f"خلاصه‌ی {label}" + (f" در مقایسه با {compared}" if compared else "") + "، بخش به بخش:"
    groups = [{"title": "خلاصه‌ی بخش‌ها", "bullets": bullets}]
    if missing:
        groups[0]["note"] = "هنوز عدد تاییدشده ندارند: " + "، ".join(missing)
    actions = (data.get("actions") or [])[:3]
    if actions:
        groups.append({"title": "سه اقدام اول", "bullets": [
            {"tone": a["tone"], "text": a["action"], "values": {}, "section": a.get("section", "")}
            for a in actions]})
    return {"ok": True, "values": {}, "understood": f"گزارش مدیریتی · {label}", "answer": lead,
            "groups": groups, "open_report": True,
            "suggestions": ["چیکار کنیم؟", "چرا فروش تغییر کرد؟", "کیا دیگه خرید نکردن؟",
                            "مشتری‌ها چی خریدن؟", "مشتری‌های جدید"]}


# ---------------------------------------------------------------------------
# Questions about customers, debts and products — read from the invoices
# ---------------------------------------------------------------------------

LAPSED_RE = re.compile(r"(خرید ?نکرد|نخرید|نخریده|ریزش|از ?دست ?رفت|غیر ?فعال|قطع ?کرد|دیگه ?نیومد|برنگشت)")
NEW_RE = re.compile(r"مشتری ?(های ?)?جدید|مشتری ?تازه|اولین ?خرید")
OVERDUE_RE = re.compile(r"(معوق|سررسید|وصول ?نشده|نداده|بدهکار|مطالبات ?مشتری|بدهی)")
PRODUCT_RE = re.compile(r"(محصول|کدام ?رول|رول ?(57|79|۵۷|۷۹)|سایز|عرض)")
BOUGHT_RE = re.compile(r"(چی|چه ?چیزی|چه ?محصولی|کدام ?محصول) ?(ها|ها ?رو|رو)? ?(خریدن|خریدند|خرید ?کردن|می ?خرن|خرید)")


def invoice_kind(text: str) -> str | None:
    """Which invoice question this is, or None for one the sales table answers."""
    if "گروه مشتری" in text:
        return None
    # «کیا دیگه خرید نکردن» — only customers stop buying; the company's own
    # purchasing has no one to stop.
    if LAPSED_RE.search(text):
        return "lapsed"
    if NEW_RE.search(text):
        return "new"
    if BOUGHT_RE.search(text):
        return "bought"
    if OVERDUE_RE.search(text) and ("مشتری" in text or "معوق" in text or "سررسید" in text):
        return "overdue"
    if PRODUCT_RE.search(text):
        return "products"
    if "مشتری" in text:
        return "customers"
    return None


def invoices(kind: str, ctx, limit: int = 10) -> dict:
    from django.utils import timezone

    from apps.core import jalali
    from apps.dashboards.insights_invoices import (
        LAPSE_LOOKBACK, Month, _month_bounds, _overdue, _shift, has_invoices,
    )
    from apps.sales2.models import SalesDocument

    jy, jm = ctx.period.jalali_year, ctx.period.jalali_month
    label = ctx.period.label
    if kind != "overdue" and not has_invoices(jy, jm):
        return {"ok": True, "values": {}, "answer": f"برای {label} فاکتوری در آرپا ثبت نشده است."}
    rows: list[list] = []

    if kind == "overdue":
        as_of = min(timezone.localdate(), _month_bounds(jy, jm)[1])
        total, debtors = _overdue(ctx.channels, as_of, limit)
        if not total:
            return {"ok": True, "values": {}, "answer": "طبق آرپا، بدهی سررسیدگذشته‌ای نیست."}
        rows = [[n, V(v, "rial"), V(d)] for n, v, d in debtors]
        return {"ok": True, "understood": f"بدهی سررسیدگذشته · تا {jalali.format_day(*jalali.from_gregorian(as_of))}",
                "answer": "طبق تسویه‌های آرپا، {a} از فاکتورهای سررسیدشده وصول نشده است. "
                          "بیشترین‌ها در جدول؛ «روز» یعنی قدیمی‌ترین بدهی چند روز از سررسیدش گذشته.",
                "values": {"a": V(total, "rial")},
                "table": {"columns": ["مشتری", "مانده‌ی سررسیدگذشته", "روز"], "rows": rows}}

    now = Month(jy, jm, ctx.channels)
    if kind == "customers":
        ranked = sorted(now.customers.values(), key=lambda v: -v[1])
        if not ranked:
            return {"ok": True, "values": {}, "answer": f"در {label} فاکتوری صادر نشده است."}
        top = ranked[0]
        share = float(top[1] / now.net * 100) if now.net else 0
        five = float(sum(v[1] for v in ranked[:5]) / now.net * 100) if now.net else 0
        rows = [[n, V(v, "rial"), V(float(v / now.net * 100) if now.net else 0, "percent")]
                for n, v in ranked[:limit]]
        return {"ok": True, "understood": f"مشتری‌ها · {label}",
                "answer": (f"در {label} از {{n}} مشتری خرید شد. بزرگ‌ترین خریدار «{top[0]}» با {{a}} "
                           "({p} فروش) بود و پنج مشتری اول روی هم {f} فروش را ساختند."),
                "values": {"n": V(len(ranked)), "a": V(top[1], "rial"), "p": V(share, "percent"),
                           "f": V(five, "percent")},
                "table": {"columns": ["مشتری", "خرید", "سهم"], "rows": rows}}

    if kind == "new":
        earlier = set(SalesDocument.objects.counted().filter(
            kind=SalesDocument.Kind.INVOICE, status=SalesDocument.Status.ISSUED,
            customer_id__in=list(now.customers), doc_date__lt=now.start,
        ).values_list("customer_id", flat=True))
        new = sorted(((v[0], v[1]) for c, v in now.customers.items() if c not in earlier),
                     key=lambda x: -x[1])
        if not new:
            return {"ok": True, "values": {}, "answer": f"در {label} مشتری تازه‌ای اولین خریدش را نکرد."}
        total = sum((v for _, v in new), ZERO)
        return {"ok": True, "understood": f"مشتری‌های جدید · {label}",
                "answer": f"در {label} {{n}} مشتری اولین خرید خود را انجام دادند؛ روی هم {{a}}.",
                "values": {"n": V(len(new)), "a": V(total, "rial")},
                "table": {"columns": ["مشتری", "خرید"], "rows": [[n, V(v, "rial")] for n, v in new[:limit]]}}

    if kind == "lapsed":
        regular: dict[int, list] = {}
        for k in range(1, LAPSE_LOOKBACK + 1):
            for cid, (name, net) in Month(*_shift(jy, jm, -k), ctx.channels).customers.items():
                r = regular.setdefault(cid, [name, ZERO, 0])
                r[1] += net
                r[2] += 1
        lapsed = sorted(((v[0], v[1] / LAPSE_LOOKBACK, v[2]) for cid, v in regular.items()
                         if cid not in now.customers and v[2] >= 2), key=lambda x: -x[1])
        if not lapsed:
            return {"ok": True, "values": {}, "answer": (f"همه‌ی مشتری‌هایی که در {LAPSE_LOOKBACK} ماه قبل "
                                                         f"مرتب خرید می‌کردند در {label} هم خرید کردند.")}
        total = sum((x[1] for x in lapsed), ZERO)
        return {"ok": True, "understood": f"مشتری‌هایی که خرید نکردند · {label}",
                "answer": (f"{{n}} مشتری که در {LAPSE_LOOKBACK} ماه قبل دست‌کم دو بار خرید کرده بودند، در "
                           f"{label} فاکتوری نداشتند؛ میانگین خرید ماهانه‌شان روی هم {{a}} است. "
                           "پیشنهاد: کارشناس هر کدام تماس بگیرد و علت را در CRM ثبت کند."),
                "values": {"n": V(len(lapsed)), "a": V(total, "rial")},
                "table": {"columns": ["مشتری", "میانگین خرید ماهانه", "ماه‌های خرید"],
                          "rows": [[n, V(a, "rial"), V(m)] for n, a, m in lapsed[:limit]]}}

    if kind == "bought":
        from apps.dashboards.insights_crm import _bought

        cats, groups = _bought(jy, jm, ctx.channels)
        total = sum(cats.values(), ZERO)
        if not total:
            return {"ok": True, "values": {}, "answer": f"در {label} فروشی با محصول ثبت نشده است."}
        top = sorted(cats.items(), key=lambda kv: -kv[1])
        rows = []
        for g, by_cat in sorted(groups.items(), key=lambda kv: -sum(kv[1].values()))[:limit]:
            g_total = sum(by_cat.values(), ZERO)
            ranked = sorted(by_cat.items(), key=lambda kv: -kv[1])[:2]
            rows.append([g, V(g_total, "rial")] + [
                f"{c} ({float(v / g_total * 100):.0f}٪)" if g_total else c for c, v in ranked]
                + ([""] if len(ranked) < 2 else []))
        return {"ok": True, "understood": f"مشتری‌ها چه خریدند · {label}",
                "answer": ("در {l} مشتری‌ها بیشتر «" + top[0][0] + "» خریدند ({a}، {p} فروش)"
                           + (f"، بعد «{top[1][0]}» ({{q}})" if len(top) > 1 else "")
                           + ". جدول نشان می‌دهد هر گروه مشتری بیشتر چه خریده است.").replace("{l}", label),
                "values": {"a": V(top[0][1], "rial"), "p": V(float(top[0][1] / total * 100), "percent"),
                           "q": V(float(top[1][1] / total * 100) if len(top) > 1 else 0, "percent")},
                "table": {"columns": ["گروه مشتری", "خرید", "بیشترین محصول", "دومین محصول"], "rows": rows}}

    # products
    fams = sorted(now.products.items(), key=lambda kv: -kv[1][1])
    if not fams:
        return {"ok": True, "values": {}, "answer": f"در {label} فروش محصولی ثبت نشده است."}
    before = Month(*_shift(jy, jm, -1), ctx.channels)
    rows = []
    for f, (q, net) in fams[:limit]:
        b = before.products.get(f, [ZERO, ZERO])[1]
        rows.append([f, V(q), V(net, "rial"), V(float(net / now.net * 100) if now.net else 0, "percent"),
                     V(None if not b else float((net - b) / b * 100), "percent")])
    top = fams[0]
    return {"ok": True, "understood": f"محصولات · {label}",
            "answer": f"در {label} پرفروش‌ترین گروه «{top[0]}» بود با {{a}} ({{p}} فروش) و {{q}} رول.",
            "values": {"a": V(top[1][1], "rial"),
                       "p": V(float(top[1][1] / now.net * 100) if now.net else 0, "percent"),
                       "q": V(top[1][0])},
            "table": {"columns": ["محصول", "رول", "فروش", "سهم", "تغییر نسبت به ماه قبل"], "rows": rows}}
