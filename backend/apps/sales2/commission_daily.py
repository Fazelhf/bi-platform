"""
اکسل پورسانت → گزارش روزانه‌ی فروش (فروش همکار).

Finance's monthly commission workbook — one sheet per salesperson, one row per
invoice line — already holds what the daily sales sheet asks for. So instead
of typing it in again, the workbook is read and, per salesperson and «تاريخ
برگه» (the day the invoice was issued; the pre-invoice date only chooses the
price list), it fills four figures of that day:

  * فروش — the sum of «مبلغ خالص»;
  * تعداد فاکتور — distinct «شماره برگه»;
  * مشتری فعال — distinct buyers («نام طرف حساب»);
  * مشتری جدید — buyers whose first purchase ever is that day.

«First purchase ever» is checked against every invoice the system knows of
(آرپا's, فروش ۲'s) and the workbook itself. Buyer names are compared folded
and without spaces («محمود آباد» = «محمودآباد»); a name that matches nothing
but closely resembles a known customer is counted as *old* and listed in the
preview, so a typo in a name never inflates «مشتری جدید».

Everything else is the daily sheet's own import: the same preview, the same
«replaces that day's figures» rule, the same period locks and approval. The
sheet's other rows (سود، تماس، …) are left as they are.
"""
from __future__ import annotations

import difflib
from collections import defaultdict
from decimal import Decimal

from apps.core.excel_import import Col, Row, fold
from apps.sales.importers import SalesFiguresImporter, _unit_for
from apps.sales.models import SalesChannel

FIELDS = ("revenue_rial", "invoice_count", "active_customers", "new_customers")
SIMILAR = 0.88


def buyer_key(name) -> str:
    return fold(name).replace(" ", "")


def purchase_history() -> dict[str, object]:
    """Folded buyer name → the date of the first invoice the system has for it."""
    from apps.crm.models import SalesInvoice
    from apps.sales2.models import SalesDocument

    first: dict[str, object] = {}

    def see(name, day):
        k = buyer_key(name)
        if k and (k not in first or day < first[k]):
            first[k] = day

    for party, cust, day in SalesInvoice.objects.filter(kind=SalesInvoice.Kind.SALE).values_list(
            "party_name", "customer__name_fa", "issued_at"):
        see(party, day)
        see(cust, day)
    for name, cust, day in SalesDocument.objects.filter(
            kind=SalesDocument.Kind.INVOICE, status=SalesDocument.Status.ISSUED,
    ).values_list("customer_name", "customer__name_fa", "doc_date"):
        see(name, day)
        see(cust, day)
    return first


def look_alike(key: str, known: list[str]) -> str | None:
    """A known buyer this name is probably a typo of, or None."""
    best = difflib.get_close_matches(key, known, n=1, cutoff=SIMILAR)
    if best:
        return best[0]
    if len(key) >= 6:
        return next((k for k in known if len(k) >= 6 and (key in k or k in key)), None)
    return None


class CommissionDailyImporter(SalesFiguresImporter):
    all_sheets = True

    def __init__(self):
        super().__init__(SalesChannel.TEAM)
        self.key = "commission-daily"
        self.title = "گزارش روزانه‌ی فروش از اکسل پورسانت"
        self.description = (
            "همان اکسل پورسانت ماه (هر برگه یک فروشنده، نام برگه نام کارشناس). برای هر کارشناس و هر «تاریخ برگه»، "
            "فروش (جمع مبلغ خالص)، تعداد فاکتور، مشتری فعال و مشتری جدید در گزارش روزانه‌ی فروش همکار ثبت می‌شود "
            "و ارقام قبلی همان روز را جایگزین می‌کند. مشتری جدید یعنی اولین خرید عمرش در همان روز بوده است؛ "
            "نامی که شبیه یک مشتری قدیمی است قدیمی حساب و در پیش‌نمایش نشان داده می‌شود. بقیه‌ی ردیف‌های گزارش دست نمی‌خورند."
        )
        self.fields = [(f, l) for f, l in self.fields if f in FIELDS]
        self.labels = dict(self.fields)
        self.columns = [
            Col("تاریخ برگه", "date", required=True, aliases=("تاريخ برگه", "تاریخ فاکتور"),
                help="تاریخ صدور فاکتور؛ فروش زیر همین روز ثبت می‌شود"),
            Col("شماره برگه", "raw", required=True, aliases=("شماره فاکتور",)),
            Col("نام طرف حساب", required=True, aliases=("نام خریدار", "خریدار", "مشتری")),
            Col("مبلغ خالص", "money", required=True),
        ]
        self.preview_columns = ["تاریخ", "کارشناس", *(l for _, l in self.fields)]
        self.sample = [
            ["1405/08/03", 505, "نام خریدار اول", 1_457_400_000],
            ["1405/08/04", 513, "نام خریدار دوم", 589_900_000],
        ]

    def _read_sheet(self, ws, tag: bool):
        # Always tag rows with their sheet: the sheet is the salesperson.
        return super()._read_sheet(ws, True)

    def _employee(self, sheet: str, ctx):
        """The salesperson a sheet is named after — full name or first name, never two."""
        s = fold(sheet)
        hits = [e for k, es in ctx["names"].items() for e in es
                if k == s or k.startswith(s + " ")]
        unique = {e.id: e for e in hits}
        return list(unique.values())

    def run(self, fileobj, params, user):
        ctx = self.context(params, user)
        lines = self.read(fileobj)
        out: list[Row] = []
        groups: dict[tuple, list[Row]] = defaultdict(list)
        sheet_emp: dict[str, object] = {}
        for ln in lines:
            if ln.status == "error":
                out.append(ln)
                continue
            if ln.sheet not in sheet_emp:
                found = self._employee(ln.sheet, ctx)
                sheet_emp[ln.sheet] = found[0] if len(found) == 1 else (
                    "دو کارشناس با این نام هست؛ نام برگه را کامل بنویسید" if found
                    else "نام برگه با هیچ کارشناس فروش همکار یکی نیست")
            emp = sheet_emp[ln.sheet]
            if isinstance(emp, str):
                ln.status, ln.message = "error", emp
                out.append(ln)
                continue
            groups[(ln.values["تاریخ برگه"], emp.id)].append(ln)

        # Who is new: the first day each buyer ever bought, over the system's
        # invoices and this workbook together.
        history = purchase_history()
        known = list(history)
        first = dict(history)
        for (day, _), rows in groups.items():
            for ln in rows:
                k = buyer_key(ln.values["نام طرف حساب"])
                if k not in first or day < first[k]:
                    first[k] = day
        alike_cache: dict[str, str | None] = {}

        emps = {e.id: e for es in ctx["names"].values() for e in es}
        ctx["file_units"] = set()
        for day, _ in groups:
            unit, _r = _unit_for(day, self.channel, ctx["periods"])
            if unit is not None:
                ctx["file_units"].add(unit.id)

        for (day, emp_id), rows in sorted(groups.items(), key=lambda kv: (kv[0][0], emps[kv[0][1]].full_name_fa)):
            emp = emps[emp_id]
            buyers: dict[str, str] = {}
            for ln in rows:
                buyers.setdefault(buyer_key(ln.values["نام طرف حساب"]), fold(ln.values["نام طرف حساب"]))
            new, doubtful = [], []
            for k, shown in buyers.items():
                if first.get(k) != day:
                    continue
                if k not in history:
                    if k not in alike_cache:
                        alike_cache[k] = look_alike(k, known)
                    if alike_cache[k]:
                        doubtful.append(f"{shown} ≈ {alike_cache[k]}")
                        continue
                new.append(shown)
            invoices = {fold(ln.values["شماره برگه"]) for ln in rows if ln.values["شماره برگه"] not in (None, "")}
            values = {
                "تاریخ": day,
                "کارشناس": fold(emp.full_name_fa),
                self.labels["revenue_rial"]: sum((Decimal(ln.values["مبلغ خالص"] or 0) for ln in rows), Decimal(0)),
                self.labels["invoice_count"]: len(invoices),
                self.labels["active_customers"]: len(buyers),
                self.labels["new_customers"]: len(new),
            }
            row = Row(n=rows[0].n, values=values, sheet=rows[0].sheet)
            self.check(row, ctx)
            if row.status != "error":
                extra = [f"{len(rows)} ردیف"]
                if new:
                    extra.append("مشتری جدید: " + "، ".join(new))
                if doubtful:
                    extra.append("شبیه مشتری قدیمی، قدیمی حساب شد: " + "، ".join(doubtful))
                row.message = f"{row.message} · " + " · ".join(extra)
            out.append(row)
        return out, ctx
