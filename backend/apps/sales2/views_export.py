"""
خروجی اکسل فروش ۲ — one address for every page that has none of its own:

    GET /api/sales2/export/<what>/?<the same parameters the page sends>

Each builder asks the page's own view for its rows, so the file answers the
question on the screen; only the screen's row limits are lifted. Amounts are
always in ریال, as numbers Excel can sum, whatever unit the page is showing.
(لیست فروش، پورسانت، لیست قیمت و مطالبات have exports of their own.)
"""
from datetime import date, datetime

from django.utils import timezone
from rest_framework.exceptions import NotFound
from rest_framework.views import APIView

from apps.sales2 import analytics, views, views_grades
from apps.sales2.permissions import Sales2Access
from apps.sales2.serializers import DocumentListSerializer, ReceiptSerializer, customer_row

YESNO = {True: "بله", False: "خیر"}
CHANNELS = {"all": "همه‌ی کانال‌ها", **analytics.CHANNEL_LABELS}


def _jd(v) -> str:
    """A date (or its ISO text) as ۱۴۰۵/۰۹/۲۵, empty when there is none."""
    if not v:
        return ""
    if isinstance(v, str):
        v = date.fromisoformat(v[:10])
    if isinstance(v, datetime):
        v = timezone.localtime(v).date() if timezone.is_aware(v) else v.date()
    return views.jalali_str(v)


def _sheet(name, cols, rows, total=(), **extra) -> dict:
    """
    `cols`: [(key, label, fmt)], fmt one of text / rial / count / pct / date.
    `total`: the columns a sum makes sense for.
    """
    out = []
    for r in rows:
        row = {"_fmt": r["_fmt"]} if "_fmt" in r else {}
        for key, _, fmt in cols:
            v = r.get(key)
            if fmt == "date":
                v = _jd(v)
            elif fmt != "text":
                v = None if v in (None, "") else float(v)
            elif isinstance(v, str) and v.startswith("="):
                v = " " + v  # a customer's text is never a formula
            row[key] = v
        out.append(row)
    sheet = {"name": name, "rows": out, **extra, "columns": [
        {"key": k, "label": f"{label} (ریال)" if f == "rial" else label, "fmt": "text" if f == "date" else f}
        for k, label, f in cols]}
    if total and out:
        sheet["total"] = {k: sum(r[k] or 0 for r in out) for k in total}
    return sheet


def _ask(cls, request, action="list", **kwargs):
    """A page's own viewset, ready to be asked for its queryset or its answer."""
    v = cls()
    v.request, v.action, v.kwargs, v.format_kwarg = request, action, kwargs, None
    return v


def _listed(cls, request):
    v = _ask(cls, request)
    return v.get_serializer(v.filter_queryset(v.get_queryset()), many=True).data


# ---------------------------------------------------------------------------
# فهرست‌ها
# ---------------------------------------------------------------------------
DOC_COLS = [
    ("kind_label", "نوع", "text"), ("number", "شماره", "text"), ("doc_date", "تاریخ", "date"),
    ("display_customer", "مشتری", "text"), ("salesperson_name", "فروشنده", "text"),
    ("status_label", "وضعیت", "text"), ("source_number", "از سند", "text"),
    ("due_date", "سررسید", "date"), ("valid_until", "اعتبار تا", "date"),
    ("net_rial", "خالص", "rial"), ("vat_rial", "ارزش افزوده", "rial"), ("total_rial", "قابل پرداخت", "rial"),
    ("profit_rial", "سود", "rial"), ("override_reason", "دلیل عبور از کنترل", "text"),
]
DOC_TITLES = {"proforma": "پیش‌فاکتورها", "invoice": "فاکتورهای فروش", "return": "مرجوعی‌ها"}


def _doc_rows(rows):
    # No cost on record is no profit known — not a profit of the whole sale.
    return [{**r, "profit_rial": r["profit_rial"] if float(r["cost_rial"] or 0) else None} for r in rows]


def documents(request):
    kind = request.query_params.get("kind", "")
    title = DOC_TITLES.get(kind, "اسناد فروش")
    # Drafts and cancelled papers are listed but are no sale, so nothing is
    # summed here: a total over them would be a figure the page never shows.
    return title, [_sheet(title, DOC_COLS, _doc_rows(_listed(views.DocumentViewSet, request)))]


def deliveries(request):
    rows = []
    for d in _listed(views.DeliveryViewSet, request):
        for ln in d["lines"] or [{}]:
            rows.append({**d, "product_name": ln.get("product_name", ""), "unit": ln.get("unit", ""),
                         "quantity": ln.get("quantity")})
    return "حواله‌های خروج", [_sheet("حواله‌ها", [
        ("number", "شماره", "text"), ("delivery_date", "تاریخ", "date"), ("status_label", "وضعیت", "text"),
        ("invoice_number", "فاکتور", "text"), ("customer_name", "مشتری", "text"),
        ("product_name", "کالا", "text"), ("quantity", "مقدار", "count"), ("unit", "واحد", "text"),
        ("warehouse_name", "انبار", "text"), ("driver_name", "راننده", "text"), ("driver_phone", "تلفن راننده", "text"),
        ("vehicle_plate", "پلاک", "text"), ("waybill_no", "بارنامه", "text"), ("receiver_name", "تحویل‌گیرنده", "text"),
        ("shipping_address", "نشانی", "text"), ("note", "یادداشت", "text"), ("cancel_reason", "دلیل ابطال", "text"),
    ], rows)]


RECEIPT_COLS = [
    ("number", "شماره", "text"), ("received_on", "تاریخ", "date"), ("customer_name", "مشتری", "text"),
    ("method_label", "روش", "text"), ("amount_rial", "مبلغ", "rial"), ("status_label", "وضعیت", "text"),
    ("finance_status_label", "تأیید مالی", "text"), ("finance_note", "یادداشت مالی", "text"),
    ("bank_account_label", "حساب", "text"), ("reference_no", "شماره پیگیری", "text"),
    ("cheque_no", "شماره چک", "text"), ("sayad_no", "شناسه صیاد", "text"), ("cheque_bank", "بانک چک", "text"),
    ("cheque_due_date", "سررسید چک", "date"), ("cheque_status_label", "وضعیت چک", "text"),
    ("sayad", "ثبت در صیاد", "text"), ("settled", "تسویه‌ی فاکتورها", "text"),
    ("unallocated_rial", "علی‌الحساب", "rial"), ("note", "یادداشت", "text"), ("cancel_reason", "دلیل ابطال", "text"),
]


def _receipt_rows(rows):
    return [{**r, "sayad": YESNO[r["sayad_registered"]] if r["method"] == "cheque" else "",
             "settled": "، ".join(a["invoice_number"] for a in r["allocations"]) if r["counts_as_paid"] else "",
             "unallocated_rial": r["unallocated_rial"] if r["counts_as_paid"] else None} for r in rows]


def receipts(request):
    rows = _receipt_rows(_listed(views.ReceiptViewSet, request))
    title = "دریافت‌ها"
    if request.query_params.get("open_cheques") == "1":
        title = "چک‌های در جریان"
        rows = [r for r in rows if r["cheque_status"] in ("in_hand", "deposited")]
    return title, [_sheet(title, RECEIPT_COLS, rows)]


def customers(request):
    rows = []
    for c in _ask(views.CustomerViewSet, request).get_queryset():
        r = customer_row(c)
        b = r.get("balance") or {}
        rows.append({**r, **b, "hold": YESNO[bool(b.get("on_hold"))]})
    return "مشتریان و اعتبار", [_sheet("مشتریان", [
        ("code", "کد", "text"), ("name_fa", "مشتری", "text"), ("national_id", "شناسه ملی", "text"),
        ("phone", "تلفن", "text"), ("province", "استان", "text"), ("city", "شهر", "text"),
        ("owner_name", "کارشناس", "text"), ("balance_rial", "مانده بدهی", "rial"),
        ("cheques_pending_rial", "چک در جریان", "rial"), ("credit_limit_rial", "سقف اعتبار", "rial"),
        ("available_rial", "اعتبار باقی", "rial"), ("hold", "توقف فروش", "text"),
    ], rows, total=("balance_rial", "cheques_pending_rial"))]


def customer(request):
    pk = request.query_params.get("id", "")
    if not pk.isdigit():
        raise NotFound("مشتری مشخص نیست.")
    v = _ask(views.CustomerViewSet, request, "retrieve", pk=pk)
    c = v.get_object()
    data = v.retrieve(request, pk=pk).data
    b = data["balance"]
    docs = c.sales2_documents.exclude(status=views.Status.DRAFT).select_related("customer", "salesperson", "source")
    recs = c.sales2_receipts.select_related("customer", "bank_account").prefetch_related("allocations__invoice")
    facts = [
        ("مانده بدهی", b["balance_rial"]), ("چک‌های وصول‌نشده", b["cheques_pending_rial"]),
        ("ریسک کل (مانده + چک)", b["exposure_rial"]), ("سقف اعتبار", b["credit_limit_rial"]),
        ("اعتبار باقی‌مانده", b["available_rial"]),
    ]
    return f"پرونده فروش {c.name_fa}", [
        _sheet("خلاصه", [("label", "عنوان", "text"), ("value", "مبلغ", "rial")],
               [{"label": k, "value": x} for k, x in facts],
               subtitle=" · ".join(x for x in (data["national_id"], data["phone"], data["city"]) if x)),
        _sheet("صورتحساب", [("date", "تاریخ", "date"), ("label", "شرح", "text"), ("debit", "بدهکار", "rial"),
                            ("credit", "بستانکار", "rial"), ("balance", "مانده", "rial")],
               v.statement(request, pk=pk).data["entries"]),
        _sheet("اسناد", DOC_COLS, _doc_rows(DocumentListSerializer(docs, many=True).data)),
        _sheet("دریافت‌ها", RECEIPT_COLS, _receipt_rows(ReceiptSerializer(recs, many=True).data)),
        _sheet("فاکتورهای باز", [("number", "شماره", "text"), ("doc_date", "تاریخ", "date"),
                                 ("due_date", "سررسید", "date"), ("total_rial", "مبلغ", "rial"),
                                 ("remaining_rial", "مانده", "rial")],
               data["open_invoices"], total=("remaining_rial",)),
    ]


def grades(request):
    data = views_grades.GradesView().get(request).data
    f = request.query_params.get("filter", "")
    keep = {
        "": lambda r: True, "pending": lambda r: not r["grade"],
        "differs": lambda r: r["grade"] and r["grade"] not in ("SP", r["suggested"]),
    }.get(f, lambda r: r["grade"] == f)
    rows = [{**r, **{f"p_{k}": r["parts"].get(k) for k in data["parts"]},
             **{f"f_{k}": r["facts"].get(k, "") for k in data["parts"]}} for r in data["rows"] if keep(r)]
    parts = [c for k, label in data["parts"].items()
             for c in ((f"p_{k}", f"امتیاز {label}", "count"), (f"f_{k}", label, "text"))]
    return "گرید مشتریان", [_sheet("گرید مشتریان", [
        ("code", "کد", "text"), ("name", "مشتری", "text"), ("owner_name", "کارشناس", "text"), ("score", "امتیاز", "count"),
        ("suggested", "پیشنهاد", "text"), ("grade", "گرید تأییدشده", "text"), *parts,
        ("grade_note", "یادداشت", "text"), ("grade_set_by", "تأییدکننده", "text"), ("grade_set_at", "تاریخ تأیید", "date"),
    ], rows)]


def products(request):
    data = _ask(views.ProductViewSet, request).list(request).data
    f = request.query_params.get("filter", "")
    rows = []
    for p in data["rows"]:
        if (f == "sellable" and not p["is_sellable"]) or (f == "off" and p["is_sellable"]):
            continue
        for g, cost in p["costs"].items():
            price = p["prices"].get(g, {})
            official, c = float(price.get("official") or 0), float(cost["cost_rial"] or 0)
            rows.append({
                **p, "size": f"{p['width_mm']}×{p['length_m']}" if p["is_roll"] else "",
                "grammage": None if g == "0" else g, "active": YESNO[p["is_sellable"]],
                "official": price.get("official"), "unofficial": price.get("unofficial"), "cost": cost["cost_rial"],
                "margin": round((official / c - 1) * 100, 1) if official and c else None,
            })
    title = f"کالاها {data['jalali_year']}-{data['jalali_month']:02d}-{data['day'] or 1:02d}"
    return title, [_sheet("کالاها", [
        ("code", "کد", "text"), ("name_fa", "کالا", "text"), ("category", "گروه", "text"), ("unit_label", "واحد", "text"),
        ("size", "اندازه رول", "text"), ("grammage", "گرماژ", "count"), ("active", "فعال", "text"),
        ("official", "قیمت رسمی", "rial"), ("unofficial", "قیمت غیررسمی", "rial"), ("cost", "فی حسابداری", "rial"),
        ("margin", "سود رسمی", "pct"),
    ], rows)]


# ---------------------------------------------------------------------------
# داشبورد
# ---------------------------------------------------------------------------
KPIS = [
    ("net_rial", "فروش خالص", "rial"), ("gross_rial", "فروش پیش از مرجوعی", "rial"), ("returns_rial", "مرجوعی", "rial"),
    ("target_rial", "تارگت", "rial"), ("target_pct", "تحقق تارگت", "pct"), ("invoices", "تعداد فاکتور", "count"),
    ("avg_invoice_rial", "میانگین هر فاکتور", "rial"), ("active_customers", "مشتری فعال", "count"),
    ("new_customers", "مشتری جدید", "count"), ("collected_rial", "وصول در بازه", "rial"),
    ("collection_pct", "نرخ وصول", "pct"), ("receivable_rial", "مانده مطالبات", "rial"),
    ("profit_rial", "سود ناخالص", "rial"), ("margin_pct", "حاشیه سود", "pct"),
    ("calls", "تماس CRM", "count"), ("call_success_pct", "تماس موفق", "pct"), ("proformas", "پیش‌فاکتور", "count"),
]
UNIT = {"rial": "ریال", "pct": "درصد", "count": "تعداد", "days": "روز"}
KIND_FMT = {"money": "rial", "num": "count", "pct": "pct", "date": "date"}
INVOICE_COLS = [("date", "تاریخ", "date"), ("number", "فاکتور", "text"), ("customer", "مشتری", "text"),
                ("rep", "کارشناس", "text"), ("province", "استان", "text"), ("channel", "کانال", "text"),
                ("net_rial", "مبلغ", "rial")]


def _invoice_rows(rows):
    return [{**r, "channel": CHANNELS.get(r["channel"], r["channel"])} for r in rows]


def _detail_sheets(d):
    return [_sheet(t["title"] or d["title"],
                   [(c["key"], c["label"], KIND_FMT.get(c["kind"], "text")) for c in t["columns"]], t["rows"])
            for t in d["tables"]]


def _scope_name(scope) -> str:
    """Whose card it is, else which channel — the start of the file's name."""
    from apps.sales.models import DimEmployee

    _, channel, rep, _ = scope
    name = DimEmployee.objects.filter(pk=rep).values_list("full_name_fa", flat=True).first() if rep else None
    return name or CHANNELS[channel]


def dashboard(request):
    scope = views_grades.analytics_scope(request)
    d = analytics.report(*scope)
    sheets = [
        _sheet("خلاصه", [("label", "شاخص", "text"), ("unit", "واحد", "text"), ("now", d["range"]["label"], "count"),
                         ("prev", d["previous"]["label"], "count")],
               [{"label": label, "unit": UNIT[f], "_fmt": f, "now": d["kpis"][k], "prev": d["kpis_prev"][k]} for k, label, f in KPIS]),
        _sheet("کارشناس‌ها", [
            ("name", "کارشناس", "text"), ("net_rial", "فروش", "rial"), ("share_pct", "سهم", "pct"),
            ("prev_net_rial", "فروش دوره قبل", "rial"), ("target_rial", "تارگت", "rial"), ("target_pct", "تحقق", "pct"),
            ("invoices", "فاکتور", "count"), ("avg_invoice_rial", "میانگین فاکتور", "rial"),
            ("active_customers", "مشتری فعال", "count"), ("new_customers", "مشتری جدید", "count"),
            ("rolls", "رول", "count"), ("roll_price_rial", "میانگین هر رول", "rial"),
            ("collected_rial", "وصول", "rial"), ("collection_pct", "نرخ وصول", "pct"),
            ("receivable_rial", "مانده مطالبات", "rial"), ("profit_rial", "سود", "rial"), ("margin_pct", "درصد سود", "pct"),
            ("calls", "تماس", "count"), ("call_success_pct", "تماس موفق", "pct"),
        ], d["reps"],
            total=("net_rial", "prev_net_rial", "target_rial", "invoices", "rolls", "collected_rial")),
        _sheet("ماه به ماه", [
            ("label", "ماه", "text"), ("net_rial", "فروش", "rial"), ("target_rial", "تارگت", "rial"),
            *((c, CHANNELS[c], "rial") for c in analytics.CHANNELS),
            ("invoices", "فاکتور", "count"), ("active_customers", "مشتری فعال", "count"),
            ("new_customers", "مشتری جدید", "count")], d["trend"]),
        _sheet("استان‌ها", [
            ("name", "استان", "text"), ("net_rial", "فروش", "rial"), ("share_pct", "سهم", "pct"),
            ("target_rial", "تارگت", "rial"), ("invoices", "فاکتور", "count"), ("customers", "مشتری", "count"),
        ], d["provinces"], total=("net_rial", "invoices")),
    ]
    for metric, name in (("customers", "مشتریان"), ("products", "محصولات")):
        sheets.append({**_detail_sheets(analytics.detail(metric, *scope, full=True))[0], "name": name})
    sheets.append(_sheet("روزانه", [("date", "تاریخ", "date"), ("net_rial", "فروش", "rial"),
                                    ("invoices", "فاکتور", "count")], d["daily"], total=("net_rial", "invoices")))
    sheets.append(_sheet("فاکتورها", INVOICE_COLS, _invoice_rows(
        analytics.invoice_list(*scope, limit=None)["rows"]), total=("net_rial",)))
    return f"{'کارنامه' if scope[2] else 'داشبورد'} {_scope_name(scope)} {d['range']['label']}", sheets


def detail(request):
    scope = views_grades.analytics_scope(request)
    d = analytics.detail(request.query_params.get("metric", "invoices"), *scope, full=True)
    return f"{d['title']} {_scope_name(scope)} {scope[0].label()}", _detail_sheets(d)


def invoices(request):
    scope = views_grades.analytics_scope(request)
    rows = views_grades.AnalyticsView(list_mode=True, limit=None).get(request).data["rows"]
    return f"فاکتورها {_scope_name(scope)} {scope[0].label()}", [
        _sheet("فاکتورها", INVOICE_COLS, _invoice_rows(rows), total=("net_rial",))]


def today(request):
    s = views.SummaryView().get(request).data
    k = views_grades.KpiView().get(request).data
    now = [
        ("فروش خالص ماه", s["month_invoiced_rial"], "rial"), ("تعداد فاکتور ماه", s["month_invoice_count"], "count"),
        ("سود ناخالص ماه", s["month_profit_rial"], "rial"), ("مرجوعی ماه", s["month_returns_rial"], "rial"),
        ("دریافتی ماه", s["month_received_rial"], "rial"), ("کل مطالبات", s["receivable_rial"], "rial"),
        ("معوق بیش از سه ماه", s["overdue_rial"], "rial"), ("چک‌های وصول‌نشده", s["cheques_pending_rial"], "rial"),
        ("پیش‌فاکتور معتبر باز", s["open_proformas"], "count"), ("پیش‌نویس", s["drafts"], "count"),
        ("سند با عبور از کنترل", s["loss_overrides"], "count"),
        ("فاکتور تحویل‌نشده (۹۰ روز)", s["undelivered_invoices"], "count"),
        ("فرصت بدون اقدام بعدی (CRM)", k["deals_without_next_action"], "count"),
    ]
    quality = [
        ("margin_pct", "حاشیه سود ناخالص", "pct"), ("proformas", "پیش‌فاکتور", "count"), ("converted", "تبدیل‌شده", "count"),
        ("conversion_pct", "تبدیل پیش‌فاکتور به فاکتور", "pct"), ("avg_conversion_days", "میانگین روز تبدیل", "days"),
        ("due_rial", "سررسید ماه", "rial"), ("on_time_pct", "وصول در سررسید", "pct"), ("repeat_pct", "خرید مجدد", "pct"),
        ("active_customers", "مشتری فعال", "count"), ("profitable_customers", "مشتری فعال سودآور", "count"),
        ("new_customers", "مشتری جدید فعال", "count"),
    ]
    return "وضعیت جاری فروش", [
        _sheet("وضعیت جاری", [("label", "عنوان", "text"), ("value", "مقدار", "count"), ("unit", "واحد", "text")],
               [{"label": a, "value": v, "unit": UNIT[f], "_fmt": f} for a, v, f in now]),
        _sheet("کیفیت فروش", [("label", "شاخص", "text"), ("now", "این ماه", "count"), ("prev", "ماه قبل", "count"),
                              ("unit", "واحد", "text")],
               [{"label": label, "now": k["current"][key], "prev": k["previous"][key], "unit": UNIT[f], "_fmt": f}
                for key, label, f in quality]),
        _sheet("چک‌های هفته پیش رو", [
            ("customer_name", "مشتری", "text"), ("cheque_no", "شماره چک", "text"),
            ("cheque_due_date", "سررسید", "date"), ("amount_rial", "مبلغ", "rial")],
            s["cheques_due_week"], total=("amount_rial",)),
        _sheet("مشتریان برتر ماه", [("name", "مشتری", "text"), ("net_rial", "فروش", "rial")], s["top_customers"]),
    ]


EXPORTS = {f.__name__: f for f in (
    documents, deliveries, receipts, customers, customer, grades, products, dashboard, detail, invoices, today)}


def _context(request, title) -> list[tuple[str, str]]:
    """The question the file answers, in words: it is read away from the screen."""
    from apps.sales.models import DimProvince

    q = request.query_params
    rows = [("گزارش", title), ("جستجو", q.get("q") or q.get("search"))]
    if q.get("channel"):
        rng, channel, _, province = views_grades.analytics_scope(request)
        rows += [("بازه", rng.label()), ("کانال", CHANNELS[channel])]
        if province:
            rows.append(("استان", DimProvince.objects.filter(pk=province).values_list("name_fa", flat=True).first()))
        rows += [("روز", _jd(q.get("day"))), ("محصول", q.get("product")), ("گروه کالا", q.get("category"))]
    if q.get("date_from") or q.get("date_to"):
        rows.append(("بازه", f"{_jd(q.get('date_from')) or '…'} تا {_jd(q.get('date_to')) or '…'}"))
    if q.get("status"):
        rows.append(("وضعیت", {"draft": "پیش‌نویس", "issued": "صادر شده", "cancelled": "ابطال"}.get(q["status"])))
    return rows + [("تهیه‌شده توسط", request.user.get_full_name() or request.user.username),
                   ("تاریخ خروجی", _jd(timezone.localdate()))]


class ExportView(APIView):
    permission_classes = [Sales2Access]

    def get(self, request, what: str):
        from apps.crm.export import sheets_workbook
        from apps.crm.views import xlsx_response

        if what not in EXPORTS:
            raise NotFound("این خروجی تعریف نشده است.")
        title, sheets = EXPORTS[what](request)
        return xlsx_response(sheets_workbook(title, sheets, _context(request, title)), title)
