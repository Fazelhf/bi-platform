"""
مطالبات طبق دفتر آرپا — receivables from accounting's own ledger.

Finance's «گزارش وصولی» is typed by hand each week from آرپا's «دفتر حساب»
of every customer: what is still open, aged by the month of the فاکتور it
belongs to. This module does that from the ledger itself:

1. **Read** the export as آرپا writes it (by header text, not column letter):
   شماره سند، شماره ثابت سند، تاریخ سند، مبلغ بدهکار، مبلغ بستانکار، مانده،
   وضعیت، شرح ردیف سند، تیک. The first row, «موجودی قبل از دوره», is the
   opening balance.

2. **Classify** each row from its description: «بابت فاکتور فروش 168» is
   that فاکتور; «دریافت 1 فقره چک بابت تسویه فاکتور فروش168» is a دریافت by
   cheque that settles فاکتور 168.

3. **Settle**: a دریافت pays the فاکتور it names first. What names nothing,
   names a فاکتور already paid, or is left over, pays the oldest open item
   (FIFO). A دریافت naming a فاکتور that is not in the file pays the
   opening balance — the فاکتور is from before the period — or, with no
   opening left, waits as پیش دریافت.

4. **Reconcile**: the balance is recomputed row by row and checked against
   آرپا's own «مانده» on every row; any disagreement is reported, never
   smoothed over. A دریافت split over several فاکتورها under one سند is
   checked against the «مبلغ …» its description states.

5. **Age**: what is left of each item is put in the column of its month, as
   the workbook does — but per فاکتور, so a customer whose old فاکتور is half
   paid and whose new one is untouched shows in two columns, not one.

Two books: دفتر اصلی and دفتر دوم (رول مارکت) are separate آرپا files, so
every account is one customer in one book (`LedgerAccount`), and every
figure is per book; «هر دو» adds them per customer.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from io import BytesIO

from django.db import transaction
from django.utils import timezone

from apps.core import jalali
from apps.crm.matching import fold
from apps.sales2.models import OFFICIAL_ACCOUNT, ZERO, LedgerAccount, LedgerBook, LedgerEntry

Kind = LedgerEntry.Kind
#: An item or credit that is finance's correction, not an آرپا row.
KIND_ADJUST = "adjust"
Method = LedgerEntry.Method

BOOK_LABEL = dict(LedgerBook.choices)
BOOK_SHORT = {LedgerBook.MAIN: "اصلی", LedgerBook.SECOND: "دوم"}

#: The two books as finance names them: «رسمی» is دفتر اصلی (پیشگامان),
#: every حساب of it; «غیر رسمی» is رول مارکت. `all` adds them per customer.
SECTION_LABEL = {
    LedgerBook.MAIN: "رسمی (دفتر اصلی)",
    LedgerBook.SECOND: "غیر رسمی (رول مارکت)",
}


# ---------------------------------------------------------------------------
# Reading the file
# ---------------------------------------------------------------------------
class LedgerFileError(ValueError):
    pass


#: header text (folded) → field. First match wins, so «شماره ثابت سند» is
#: tried before «شماره سند».
HEADERS = (
    ("fixed_no", ("شماره ثابت",)),
    ("doc_no", ("شماره سند",)),
    ("date", ("تاریخ",)),
    ("debit", ("بدهکار",)),
    ("credit", ("بستانکار",)),
    ("balance", ("مانده",)),
    ("status", ("وضعیت", "تشخیص")),
    ("description", ("شرح",)),
    ("ticked", ("تیک",)),
)

INVOICE_RE = re.compile(r"فاکتور\s*(?:فروش)?\s*(?:شماره)?\s*(\d+)")
RETURN_RE = re.compile(r"برگشت\s*از\s*فروش|مرجوع")
CHEQUE_COUNT_RE = re.compile(r"(\d+)\s*فقره\s*چک")
STATED_RE = re.compile(r"مبلغ\s*([\d.,٬]+)")


@dataclass
class Row:
    row_no: int
    doc_no: str
    fixed_no: str
    date: date | None
    debit: Decimal
    credit: Decimal
    balance: Decimal | None
    description: str
    ticked: bool
    kind: str = Kind.OTHER
    method: str = ""
    invoice_no: str = ""
    cheque_count: int = 0


@dataclass
class Parsed:
    rows: list[Row]
    opening: Decimal
    sheet: str

    @property
    def first_date(self):
        return min((r.date for r in self.rows if r.date), default=None)

    @property
    def last_date(self):
        return max((r.date for r in self.rows if r.date), default=None)


def _money(v) -> Decimal:
    if v is None or v == "":
        return ZERO
    if isinstance(v, (int, float, Decimal)):
        return Decimal(str(v)).quantize(Decimal(1))
    text = fold(v).replace(",", "").replace("٬", "").replace(" ", "")
    neg = text.startswith("(") and text.endswith(")") or text.startswith("-")
    text = text.strip("()-")
    try:
        d = Decimal(text or 0).quantize(Decimal(1))
    except InvalidOperation:
        return ZERO
    return -d if neg else d


def parse_jalali(v) -> date | None:
    """«1405/02/06» (or a date cell) → a Gregorian date."""
    if v is None or v == "":
        return None
    if isinstance(v, datetime):
        v = v.date()
    if isinstance(v, date):
        # Excel holds a real date only when someone retyped the cell; a year
        # under 1500 is a Jalali date stored as one.
        if v.year < 1500:
            return jalali.to_gregorian(v.year, v.month, v.day)
        return v
    m = re.search(r"(\d{4})\s*[/\-.]\s*(\d{1,2})\s*[/\-.]\s*(\d{1,2})", fold(v))
    if not m:
        return None
    y, mo, d = (int(x) for x in m.groups())
    if not (1 <= mo <= 12 and 1 <= d <= 31):
        return None
    return jalali.to_gregorian(y, mo, d)


def _signed(balance, status) -> Decimal | None:
    if balance is None or balance == "":
        return None
    amount = abs(_money(balance))
    s = fold(status)
    if s.startswith("بس"):
        return -amount
    return amount


def _text(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return fold(v)


def classify(description: str, debit: Decimal, credit: Decimal) -> tuple[str, str, str, int]:
    """(kind, method, invoice_no, cheque_count) read off a row's description."""
    text = fold(description)
    m = INVOICE_RE.search(text)
    invoice_no = m.group(1) if m else ""
    if "قبل از دوره" in text:
        return Kind.OPENING, "", "", 0
    cheques = CHEQUE_COUNT_RE.search(text)
    count = int(cheques.group(1)) if cheques else (1 if "چک" in text else 0)
    if RETURN_RE.search(text):
        return Kind.RETURN, "", invoice_no, 0
    if credit > 0 and ("دریافت" in text or "وصول" in text or "واریز" in text):
        if "چک" in text:
            method = Method.CHEQUE
        elif "نقد" in text:
            method = Method.CASH
        else:
            method = Method.TRANSFER
        return Kind.RECEIPT, method, invoice_no, count if method == Method.CHEQUE else 0
    if debit > 0 and invoice_no and "دریافت" not in text:
        return Kind.INVOICE, "", invoice_no, 0
    return Kind.OTHER, "", invoice_no, 0


def read_file(fileobj) -> Parsed:
    from openpyxl import load_workbook

    try:
        wb = load_workbook(fileobj, data_only=True, read_only=True)
    except Exception as exc:  # noqa: BLE001 — any unreadable file is the same answer
        raise LedgerFileError("فایل اکسل خوانده نشد.") from exc
    for ws in wb.worksheets:
        rows = list(ws.iter_rows(values_only=True))
        for h, header in enumerate(rows[:15]):
            names = [fold(c) for c in header]
            cols: dict[str, int] = {}
            for i, name in enumerate(names):
                for key, needles in HEADERS:
                    if key not in cols and any(n in name for n in needles):
                        cols[key] = i
                        break
            if {"debit", "credit", "date"} <= cols.keys():
                return _rows(rows[h + 1:], cols, ws.title)
    raise LedgerFileError(
        "ستون‌های «تاریخ سند»، «مبلغ بدهکار» و «مبلغ بستانکار» پیدا نشد؛ "
        "خروجی «دفتر حساب» یک طرف حساب را از آرپا بدهید."
    )


def _rows(raw, cols, sheet) -> Parsed:
    def get(r, key):
        i = cols.get(key)
        return r[i] if i is not None and i < len(r) else None

    out: list[Row] = []
    opening = ZERO
    for r in raw:
        desc = _text(get(r, "description"))
        debit, credit = _money(get(r, "debit")), _money(get(r, "credit"))
        when = parse_jalali(get(r, "date"))
        balance = _signed(get(r, "balance"), get(r, "status"))
        if "قبل از دوره" in desc:
            # Its own مانده is the opening; its بدهکار/بستانکار are zero.
            opening = balance if balance is not None else debit - credit
            continue
        if when is None:
            # The totals row (=SUM…) and blank rows have no date.
            continue
        if debit == 0 and credit == 0:
            continue
        kind, method, inv, count = classify(desc, debit, credit)
        out.append(Row(
            row_no=len(out) + 1, doc_no=_text(get(r, "doc_no")), fixed_no=_text(get(r, "fixed_no")),
            date=when, debit=debit, credit=credit, balance=balance, description=desc[:500],
            ticked=fold(get(r, "ticked")).lower() in ("true", "1", "بله", "✓"),
            kind=kind, method=method, invoice_no=inv, cheque_count=count,
        ))
    if not out and not opening:
        raise LedgerFileError("ردیفی با تاریخ و مبلغ در فایل نیست.")
    return Parsed(rows=out, opening=opening, sheet=sheet)


# ---------------------------------------------------------------------------
# Saving
# ---------------------------------------------------------------------------
@transaction.atomic
def save(parsed: Parsed, customer, book: str, user=None, filename: str = "",
         party_code: str = "") -> LedgerAccount:
    """
    Replace the customer's ledger in `book` with the file's. The export is
    the whole account for its period, so a fresh one supersedes the last;
    nothing is merged row by row.
    """
    acc, _ = LedgerAccount.objects.get_or_create(book=book, customer=customer)
    acc.entries.all().delete()
    LedgerEntry.objects.bulk_create([
        LedgerEntry(
            account=acc, row_no=r.row_no, doc_no=r.doc_no[:20], fixed_no=r.fixed_no[:20], date=r.date,
            debit_rial=r.debit, credit_rial=r.credit, file_balance_rial=r.balance,
            description=r.description, ticked=r.ticked, kind=r.kind, method=r.method,
            invoice_no=r.invoice_no[:20], cheque_count=r.cheque_count,
        )
        for r in parsed.rows
    ])
    acc.opening_rial = parsed.opening
    acc.first_date, acc.last_date = parsed.first_date, parsed.last_date
    acc.source_file = filename[:200]
    acc.imported_at, acc.imported_by = timezone.now(), user if getattr(user, "is_authenticated", False) else None
    if party_code:
        acc.party_code = party_code[:32]
    elif not acc.party_code and book == LedgerBook.MAIN:
        acc.party_code = arpa_code(customer)
    acc.save()
    return acc


# ---------------------------------------------------------------------------
# The whole book: آرپا's «بدهکاران تجاری» export, every party in one file
# ---------------------------------------------------------------------------
#: header text (folded) → field, tried in order per header cell.
BOOK_HEADERS = (
    ("party_code", ("کد شخص", "کد تفصیل")),
    ("party_name", ("نام شخص", "نام تفصیل")),
    ("account_code", ("کد حساب",)),
    ("account_name", ("نام حساب",)),
    ("doc_no", ("شماره سند",)),
    ("date", ("تاریخ",)),
    ("debit", ("بدهکار",)),
    ("credit", ("بستانکار",)),
    ("balance", ("مانده",)),
    ("description", ("شرح",)),
)
OPENING_RE = re.compile(r"افتتاحیه|قبل از دوره")


@dataclass
class BookAccount:
    account_code: str
    account_name: str
    party_code: str
    party_name: str
    opening: Decimal = ZERO
    opening_date: date | None = None
    rows: list[Row] = field(default_factory=list)

    @property
    def balance(self) -> Decimal:
        return self.opening + sum((r.debit - r.credit for r in self.rows), ZERO)


@dataclass
class BookParsed:
    accounts: dict[tuple[str, str], BookAccount]
    rows: int
    debit: Decimal
    credit: Decimal
    #: آرپا's «مانده» after the last row — the whole account's balance.
    file_balance: Decimal | None
    computed_balance: Decimal
    #: first file row (1-based, after the header) whose running total
    #: disagrees with آرپا's «مانده»; None when every row agrees.
    first_bad_row: int | None
    first_date: date | None
    last_date: date | None

    @property
    def reconciled(self) -> bool:
        return self.first_bad_row is None


def parse_book(data: bytes, filename: str = "") -> BookParsed:
    """
    Read a book's «بدهکاران تجاری» export (SYLK as آرپا saves it, or xlsx):
    one row per voucher line, every party, with کد شخص and کد حساب. Rows are
    split by (کد حساب, کد شخص); «افتتاحیه» rows become each account's opening.

    The file's «مانده» is the running total of the whole حساب, not of a
    party, so it is checked once over the file — every row must agree.
    آرپا prints it without sign, so only its size is compared.
    """
    from apps.crm.arpa_file import ArpaFileError, read_sheet

    try:
        raw = read_sheet(data, filename)
    except ArpaFileError as e:
        raise LedgerFileError(str(e)) from e
    head, cols = None, {}
    for h, header in enumerate(raw[:15]):
        names = [fold(c) for c in header]
        found: dict[str, int] = {}
        for i, name in enumerate(names):
            for key, needles in BOOK_HEADERS:
                if key not in found and any(n in name for n in needles):
                    found[key] = i
                    break
        if {"party_code", "date", "debit", "credit"} <= found.keys():
            head, cols = h, found
            break
    if head is None:
        raise LedgerFileError(
            "ستون‌های «کد شخص»، «تاریخ سند»، «مبلغ بدهکار» و «مبلغ بستانکار» پیدا نشد؛ "
            "از آرپا گزارش «بدهکاران تجاری» (همه‌ی اشخاص) را با خروجی اکسل بگیرید."
        )

    def get(r, key):
        i = cols.get(key)
        return r[i] if i is not None and i < len(r) else None

    accounts: dict[tuple[str, str], BookAccount] = {}
    running = ZERO
    first_bad = None
    file_balance = None
    total_debit = total_credit = ZERO
    n = 0
    dates = []
    for line, r in enumerate(raw[head + 1:], 1):
        when = parse_jalali(get(r, "date"))
        code = _text(get(r, "party_code"))
        if when is None or not code:
            continue
        debit, credit = _money(get(r, "debit")), _money(get(r, "credit"))
        n += 1
        total_debit += debit
        total_credit += credit
        dates.append(when)
        running += debit - credit
        shown = get(r, "balance")
        if shown not in (None, ""):
            file_balance = _money(shown)
            if first_bad is None and abs(file_balance) != abs(running):
                first_bad = line
        acc_code = _text(get(r, "account_code"))
        key = (acc_code, code)
        acc = accounts.get(key)
        if acc is None:
            acc = accounts[key] = BookAccount(acc_code, _text(get(r, "account_name")), code,
                                              _text(get(r, "party_name")))
        desc = _text(get(r, "description"))
        if OPENING_RE.search(desc):
            acc.opening += debit - credit
            acc.opening_date = acc.opening_date or when
            continue
        if debit == 0 and credit == 0:
            continue
        kind, method, inv, count = classify(desc, debit, credit)
        acc.rows.append(Row(
            row_no=len(acc.rows) + 1, doc_no=_text(get(r, "doc_no")), fixed_no="", date=when,
            debit=debit, credit=credit, balance=None, description=desc[:500], ticked=False,
            kind=kind, method=method, invoice_no=inv, cheque_count=count,
        ))
    if not n:
        raise LedgerFileError("ردیفی با تاریخ، کد شخص و مبلغ در فایل نیست.")
    if file_balance is not None and abs(file_balance) == abs(running):
        file_balance = running  # آرپا drops the sign; the running total has it
    return BookParsed(
        accounts=accounts, rows=n, debit=total_debit, credit=total_credit, file_balance=file_balance,
        computed_balance=running, first_bad_row=first_bad,
        first_date=min(dates), last_date=max(dates),
    )


def _similar(a: str, b: str) -> bool:
    return bool(a and b) and (a == b or (min(len(a), len(b)) >= 4 and (a in b or b in a)))


def _share_words(a: str, b: str) -> bool:
    """Most words of the shorter name are in the other («رضا اسدی» ≠ «همایون اسدی»)."""
    if _similar(a, b):
        return True
    wa, wb = ({w for w in x.split() if len(w) >= 3} for x in (a, b))
    short = min(wa, wb, key=len)
    return bool(short) and len(wa & wb) / len(short) >= 0.6


def _link_customers(book: str, accs: list[LedgerAccount]) -> None:
    """
    Point each unlinked account at its CRM customer. CRM holds دفتر اصلی's
    codes, but not always rightly (116001 is «رول مارکت» in آرپا and
    «امید رایتی» in CRM), so a code counts only when most words of the
    names agree; رول مارکت numbers its parties itself, so there the names must
    agree. Failing that, the name alone must pick one customer.
    """
    from apps.crm.matching import name_key
    from apps.crm.models import Customer, CustomerExternalRef, ExternalSource

    todo = [a for a in accs if a.customer_id is None]
    if not todo:
        return
    by_code = dict(CustomerExternalRef.objects.filter(source=ExternalSource.ARPA)
                   .values_list("external_id", "customer_id"))
    keys: dict[int, str] = {}
    by_name: dict[str, list[int]] = {}
    for cid, name in Customer.objects.values_list("id", "name_fa"):
        k = name_key(name)
        keys[cid] = k
        by_name.setdefault(k, []).append(cid)
    for a in todo:
        key = name_key(a.party_name)
        cid = by_code.get(a.party_code)
        same = _share_words if book == LedgerBook.MAIN else _similar
        if cid is not None and same(key, keys.get(cid, "")):
            a.customer_id = cid
        else:
            hits = by_name.get(key, []) if key else []
            if len(hits) == 1:
                a.customer_id = hits[0]
        if a.customer_id:
            a.save(update_fields=["customer"])


@dataclass
class BookImport:
    book: str
    parsed: BookParsed
    accounts: int = 0
    created: int = 0
    emptied: int = 0
    replaced_old: int = 0
    linked: int = 0
    finance_matched: int = 0


@transaction.atomic
def save_book(parsed: BookParsed, book: str, user=None, filename: str = "") -> BookImport:
    """
    Replace `book` with the file: every (کد حساب, کد شخص) gets the file's
    rows; an account the file no longer has is emptied (its note and ignore
    flag stay). The older per-customer uploads of the book are dropped, their
    notes carried to the party's new account.
    """
    now = timezone.now()
    who = user if getattr(user, "is_authenticated", False) else None
    result = BookImport(book=book, parsed=parsed)
    existing = {(a.account_code, a.party_code): a
                for a in LedgerAccount.objects.filter(book=book).exclude(account_code="")}
    touched = []
    for key, src in parsed.accounts.items():
        acc = existing.pop(key, None)
        if acc is None:
            acc = LedgerAccount(book=book, account_code=src.account_code, party_code=src.party_code[:32])
            result.created += 1
        acc.party_name = src.party_name[:200]
        acc.opening_rial = src.opening
        acc.first_date = src.opening_date or min((r.date for r in src.rows), default=None)
        acc.last_date = max((r.date for r in src.rows), default=src.opening_date)
        acc.source_file, acc.imported_at, acc.imported_by = filename[:200], now, who
        acc.save()
        acc.entries.all().delete()
        LedgerEntry.objects.bulk_create([
            LedgerEntry(
                account=acc, row_no=r.row_no, doc_no=r.doc_no[:20], date=r.date,
                debit_rial=r.debit, credit_rial=r.credit, description=r.description,
                kind=r.kind, method=r.method, invoice_no=r.invoice_no[:20], cheque_count=r.cheque_count,
            )
            for r in src.rows
        ])
        touched.append(acc)
    for acc in existing.values():
        acc.entries.all().delete()
        acc.opening_rial, acc.first_date, acc.last_date = ZERO, None, None
        acc.source_file, acc.imported_at, acc.imported_by = filename[:200], now, who
        acc.save()
        result.emptied += 1
    result.accounts = len(touched)

    _link_customers(book, touched)
    result.linked = sum(1 for a in touched if a.customer_id)

    # The per-customer uploads this replaces: keep what finance typed.
    for old in LedgerAccount.objects.filter(book=book, account_code=""):
        heir = next((a for a in touched if old.party_code and a.party_code == old.party_code), None) \
            or next((a for a in touched if old.customer_id and a.customer_id == old.customer_id), None)
        if heir is not None:
            for f in ("note", "marketer"):
                if getattr(old, f) and not getattr(heir, f):
                    setattr(heir, f, getattr(old, f))
            if old.manual_balance_rial is not None and heir.manual_balance_rial is None:
                heir.manual_balance_rial, heir.manual_as_of = old.manual_balance_rial, old.manual_as_of
            heir.save()
        old.delete()
        result.replaced_old += 1
    # Finance's rows that came in before these parties were in the book.
    result.finance_matched = apply_pending_collections(book)
    return result


def link_doubtful(acc, customer_name: str) -> bool:
    """
    Linked to a CRM customer whose name has little in common with the
    party's — the code matched but the people do not (116001: «رول مارکت»
    in آرپا, «امید رایتی» in CRM).
    """
    from apps.crm.matching import name_key

    if not acc.customer_id or not customer_name:
        return False
    a, b = name_key(acc.party_name or acc.name), name_key(customer_name)
    return bool(a and b) and not _share_words(a, b)


def link_suggestions(acc, limit: int = 6) -> list[dict]:
    """CRM customers whose name is closest to the party's, best first."""
    from difflib import SequenceMatcher

    from apps.crm.matching import name_key
    from apps.crm.models import Customer

    key = name_key(acc.party_name or acc.name)
    if not key:
        return []
    words = {w for w in key.split() if len(w) >= 3}
    scored = []
    for cid, name in Customer.objects.filter(merged_into__isnull=True).values_list("id", "name_fa"):
        k = name_key(name)
        if not k:
            continue
        common = len(words & {w for w in k.split() if len(w) >= 3})
        if not common and not _similar(key, k):
            continue
        scored.append((common + SequenceMatcher(None, key, k).ratio(), cid, name))
    scored.sort(reverse=True)
    return [{"id": cid, "name": name} for _, cid, name in scored[:limit]]


def arpa_code(customer) -> str:
    from apps.crm.models import CustomerExternalRef, ExternalSource

    ref = CustomerExternalRef.objects.filter(customer=customer, source=ExternalSource.ARPA) \
        .order_by("pk").values_list("external_id", flat=True).first()
    return ref or ""


def suggest_customers(filename: str, limit: int = 5) -> list[dict]:
    """Customers whose name holds the file's name («اجاقلو.xlsx» → اجاقلو)."""
    from apps.crm.models import Customer

    stem = re.sub(r"\.(xlsx|xlsm|xls)$", "", fold(filename), flags=re.I)
    stem = re.sub(r"\(\d+\)|\d{6,}|دفتر|حساب|معین|تفصیلی|آقای|خانم|شرکت|[_\-]", " ", stem)
    words = [w for w in stem.split() if len(w) > 1]
    if not words:
        return []
    qs = Customer.objects.all()
    for w in words:
        qs = qs.filter(name_fa__icontains=w)
    found = list(qs.order_by("name_fa")[:limit])
    if not found:
        longest = max(words, key=len)
        found = list(Customer.objects.filter(name_fa__icontains=longest).order_by("name_fa")[:limit])
    return [{"id": c.id, "name": c.name_fa} for c in found]


# ---------------------------------------------------------------------------
# Settling: which دریافت paid which فاکتور
# ---------------------------------------------------------------------------
@dataclass
class Payment:
    date: date
    doc_no: str
    amount: Decimal
    method: str
    how: str          # named · fifo · opening
    row_no: int


@dataclass
class Item:
    """Something owed: a فاکتور, the opening balance, or another بدهکار row."""
    key: str
    kind: str
    number: str
    date: date
    amount: Decimal
    row_no: int
    doc_no: str = ""
    description: str = ""
    payments: list[Payment] = field(default_factory=list)
    returned: Decimal = ZERO

    @property
    def paid(self) -> Decimal:
        return sum((p.amount for p in self.payments), ZERO)

    @property
    def remaining(self) -> Decimal:
        return self.amount - self.paid

    @property
    def settled_on(self) -> date | None:
        if self.remaining > 0 or not self.payments:
            return None
        return max(p.date for p in self.payments)


@dataclass
class Credit:
    date: date
    doc_no: str
    fixed_no: str
    amount: Decimal
    kind: str
    method: str
    invoice_no: str
    row_no: int
    description: str
    cheque_count: int = 0
    left: Decimal = ZERO
    #: names a فاکتور not booked (yet): waits as پیش دریافت, never FIFO'd
    earmarked: bool = False
    allocations: list[tuple[str, Decimal, str]] = field(default_factory=list)  # (item key, amount, how)


@dataclass
class Issue:
    level: str        # error · warn · info
    message: str
    row_no: int | None = None


@dataclass
class Analysis:
    account: LedgerAccount
    as_of: date | None
    items: list[Item]
    credits: list[Credit]
    entries: list[LedgerEntry]
    running: list[tuple[LedgerEntry, Decimal]]   # each row and the computed مانده after it
    prepayment: Decimal
    balance: Decimal
    file_balance: Decimal | None
    issues: list[Issue]
    #: آرپا's balance alone, and finance's corrections on top of it
    #: (`balance` is the two together).
    arpa_balance: Decimal = ZERO
    adjustment: Decimal = ZERO
    adjustments: list = field(default_factory=list)

    @property
    def open_items(self) -> list[Item]:
        return [i for i in self.items if i.remaining > 0]

    @property
    def oldest_open(self) -> date | None:
        return min((i.date for i in self.open_items), default=None)

    @property
    def reconciled(self) -> bool:
        return not any(i.level == "error" for i in self.issues)


def _stated_amount(text: str) -> Decimal | None:
    m = STATED_RE.search(fold(text))
    if not m:
        return None
    digits = re.sub(r"\D", "", m.group(1))
    return Decimal(digits) if digits else None


def analyse(account: LedgerAccount, as_of: date | None = None, entries=None) -> Analysis:
    if entries is None:
        entries = list(account.entries.all())
    adjustments = [x for x in account.adjustments.all() if as_of is None or x.date <= as_of] \
        if account.pk else []
    adjustments.sort(key=lambda x: (x.date, x.pk))
    entries = [e for e in entries if as_of is None or e.date <= as_of]
    entries.sort(key=lambda e: e.row_no)
    issues: list[Issue] = []

    # ---- reconcile against آرپا's own مانده, row by row -----------------
    running: list[tuple[LedgerEntry, Decimal]] = []
    bal = account.opening_rial
    first_bad = None
    for e in entries:
        bal += e.debit_rial - e.credit_rial
        running.append((e, bal))
        if first_bad is None and e.file_balance_rial is not None and e.file_balance_rial != bal:
            first_bad = e
    if first_bad is not None:
        issues.append(Issue("error", f"مانده‌ی محاسبه‌شده در ردیف {first_bad.row_no} (سند {first_bad.doc_no}) "
                                     f"با «مانده»ی آرپا نمی‌خواند؛ دفتر کامل نیست یا ردیفی جا افتاده.",
                            first_bad.row_no))
    file_balance = next((e.file_balance_rial for e in reversed(entries) if e.file_balance_rial is not None),
                        account.opening_rial if not entries else None)

    # ---- what is owed --------------------------------------------------
    items: dict[str, Item] = {}
    order: list[Item] = []
    first_day = account.first_date or (entries[0].date if entries else as_of or date.today())
    if account.opening_rial > 0:
        it = Item("opening", Kind.OPENING, "", first_day, account.opening_rial, 0,
                  description="موجودی قبل از دوره")
        items[it.key] = it
        order.append(it)
    credits: list[Credit] = []
    if account.opening_rial < 0:
        credits.append(Credit(first_day, "", "", -account.opening_rial, Kind.OPENING, "", "", 0,
                              "موجودی بستانکار قبل از دوره", left=-account.opening_rial))
    for e in entries:
        if e.debit_rial > 0:
            if e.kind == Kind.INVOICE and e.invoice_no:
                key = f"inv:{e.invoice_no}"
                if key in items:
                    # One فاکتور booked over two rows (or a correction): one item.
                    items[key].amount += e.debit_rial
                    continue
                it = Item(key, Kind.INVOICE, e.invoice_no, e.date, e.debit_rial, e.row_no,
                          doc_no=e.doc_no, description=e.description)
            else:
                it = Item(f"row:{e.row_no}", Kind.OTHER, e.invoice_no, e.date, e.debit_rial, e.row_no,
                          doc_no=e.doc_no, description=e.description)
            items[it.key] = it
            order.append(it)
        if e.credit_rial > 0:
            credits.append(Credit(e.date, e.doc_no, e.fixed_no, e.credit_rial, e.kind, e.method,
                                  e.invoice_no, e.row_no, e.description, e.cheque_count, left=e.credit_rial))

    def pay(c: Credit, it: Item, amount: Decimal, how: str):
        if amount <= 0:
            return
        it.payments.append(Payment(c.date, c.doc_no, amount, c.method or c.kind, how, c.row_no))
        if c.kind == Kind.RETURN:
            it.returned += amount
        c.left -= amount
        c.allocations.append((it.key, amount, how))

    # 1. each credit pays the فاکتور it names
    for c in credits:
        if not c.invoice_no:
            continue
        it = items.get(f"inv:{c.invoice_no}")
        if it is None:
            opening = items.get("opening")
            if opening is not None and opening.remaining > 0:
                pay(c, opening, min(c.left, opening.remaining), "opening")
            else:
                c.earmarked = True
                issues.append(Issue("info", f"سند {c.doc_no}: فاکتور {c.invoice_no} تا این تاریخ در دفتر نیست؛ "
                                            f"مبلغ پیش‌دریافت حساب شد.", c.row_no))
            continue
        take = min(c.left, it.remaining)
        if take < c.left:
            issues.append(Issue("warn", f"سند {c.doc_no}: بیش از مانده‌ی فاکتور {c.invoice_no} دریافت شده؛ "
                                        f"{int(c.left - take):,} ریال به قدیمی‌ترین بدهی رفت.", c.row_no))
        pay(c, it, take, "named")

    # Finance's corrections: one that adds is owed from its date like a
    # فاکتور; one that takes off pays the oldest open item, like a دریافت.
    for x in adjustments:
        label = f"اصلاح حسابدار: {x.reason}"
        if x.amount_rial > 0:
            it = Item(f"adj:{x.pk}", KIND_ADJUST, "", x.date, x.amount_rial, 0, description=label)
            items[it.key] = it
            order.append(it)
        elif x.amount_rial < 0:
            credits.append(Credit(x.date, "", "", -x.amount_rial, KIND_ADJUST, "", "", 0, label,
                                  left=-x.amount_rial))

    # 2. the rest pays the oldest open item first
    pending = sorted((c for c in credits if c.left > 0 and not c.earmarked), key=lambda c: (c.date, c.row_no))
    for c in pending:
        for it in sorted(order, key=lambda i: (i.date, i.row_no)):
            if c.left <= 0:
                break
            if it.remaining > 0:
                pay(c, it, min(c.left, it.remaining), "fifo")

    prepayment = sum((c.left for c in credits), ZERO)
    arpa_balance = account.opening_rial + sum((e.debit_rial - e.credit_rial for e in entries), ZERO)
    adjustment = sum((x.amount_rial for x in adjustments), ZERO)
    balance = arpa_balance + adjustment
    if account.account_code and file_balance is None:
        # A whole-book import: آرپا's «مانده» runs over the whole حساب and
        # is checked when the file is read; the party's balance is its rows.
        file_balance = arpa_balance
    owed = sum((i.remaining for i in order), ZERO)
    if owed - prepayment != balance:  # pragma: no cover — an invariant, not a branch
        issues.append(Issue("error", "جمع اقلام باز با مانده‌ی حساب نمی‌خواند."))
    if file_balance is not None and file_balance != arpa_balance:
        issues.append(Issue("error", f"مانده‌ی پایانی محاسبه‌شده {int(arpa_balance):,} و طبق آرپا "
                                     f"{int(file_balance):,} است."))

    # ---- a دریافت over several فاکتورها under one سند: check the stated sum
    by_doc: dict[tuple, list[Credit]] = {}
    for c in credits:
        if c.kind == Kind.RECEIPT and c.doc_no:
            by_doc.setdefault((c.doc_no, c.date), []).append(c)
    for (doc, _), group in by_doc.items():
        stated = _stated_amount(group[0].description)
        total = sum((c.amount for c in group), ZERO)
        # «2 فقره چک … به مبلغ X» states each cheque's amount, not the sum.
        count = max(1, group[0].cheque_count)
        if stated is not None and total not in (stated, stated * count) and len(group) > 1:
            issues.append(Issue("warn", f"سند {doc}: شرح «مبلغ {int(stated):,}» می‌گوید ولی جمع ردیف‌ها "
                                        f"{int(total):,} است.", group[0].row_no))

    return Analysis(account=account, as_of=as_of, items=order, credits=credits, entries=entries,
                    running=running, prepayment=prepayment, balance=balance,
                    file_balance=file_balance, issues=issues,
                    arpa_balance=arpa_balance, adjustment=adjustment, adjustments=adjustments)


# ---------------------------------------------------------------------------
# Invoices as آرپا's sales list has them — due date and salesperson
# ---------------------------------------------------------------------------
def sales_invoices(customer_ids) -> dict[tuple[int, str], dict]:
    """(customer, شماره برگه) → due date, total and salesperson from CRM's آرپا copy."""
    from apps.crm.models import SalesInvoice

    out = {}
    customer_ids = [c for c in customer_ids if c]
    for inv in SalesInvoice.objects.filter(customer_id__in=customer_ids, kind=SalesInvoice.Kind.SALE) \
            .select_related("owner").order_by("issued_at"):
        out[(inv.customer_id, str(inv.number).strip())] = {
            "due_date": inv.due_date, "total": inv.total_rial, "issued_at": inv.issued_at,
            "owner": inv.owner.full_name_fa if inv.owner_id else "",
        }
    return out


# ---------------------------------------------------------------------------
# The collections report («گزارش وصولی»)
# ---------------------------------------------------------------------------
def month_columns(as_of: date, months: int) -> list[dict]:
    """The aging columns: «ماه‌های قبل», then `months` months ending with as_of's."""
    y, m, _ = jalali.from_gregorian(as_of)
    keys = []
    for _ in range(months):
        keys.append((y, m))
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    keys.reverse()
    cols = [{"key": "before", "label": "ماه های قبل", "year": None, "month": None}]
    for yy, mm in keys:
        label = jalali.MONTHS_FA[mm] if yy == keys[-1][0] else f"{jalali.MONTHS_FA[mm]} {yy}"
        cols.append({"key": f"{yy}-{mm:02d}", "label": label, "year": yy, "month": mm})
    return cols


def bucket_of(d: date, cols: list[dict]) -> str:
    y, m, _ = jalali.from_gregorian(d)
    key = f"{y}-{m:02d}"
    return key if any(c["key"] == key for c in cols) else "before"


def jdate(d: date | None) -> str:
    if not d:
        return ""
    y, m, dd = jalali.from_gregorian(d)
    return f"{y}/{m:02d}/{dd:02d}"


def accounts(book: str, ignored: bool | None = False):
    """
    The accounts of `main` (رسمی), `second` (غیر رسمی) or `all`. Ignored
    parties are left out unless asked for.
    """
    qs = LedgerAccount.objects.select_related("customer__owner").prefetch_related("entries", "adjustments")
    if book in (LedgerBook.MAIN, LedgerBook.SECOND):
        qs = qs.filter(book=book)
    if ignored is not None:
        qs = qs.filter(ignored=ignored)
    return qs


def set_aside_now(acc: LedgerAccount) -> Decimal:
    """The balance to set aside when a party is put on the ignore list: all of آرپا's rows to date."""
    return analyse(acc).balance


def aside_of(acc: LedgerAccount) -> Decimal:
    """
    What was set aside for an account on the ignore list. One set aside
    before amounts were kept set aside its whole balance: that is filled in
    the first time it is asked for.
    """
    if not acc.ignored:
        return ZERO
    if acc.ignored_amount is None:
        acc.ignored_amount = set_aside_now(acc)
        acc.save(update_fields=["ignored_amount"])
    return acc.ignored_amount


def split_aside(buckets: dict, prepayment: Decimal, amount: Decimal):
    """
    Take `amount` (set aside) out of an account's aging. A debit comes off
    the oldest months first — what was set aside is what was old; a credit
    comes off its پیش دریافت. Whatever the aging cannot cover moves to the
    other side, so each part still sums to its balance.
    Returns (rest_buckets, rest_prepayment, aside_buckets, aside_prepayment).
    """
    rest, aside = dict(buckets), {k: ZERO for k in buckets}
    rest_pre, aside_pre = prepayment, ZERO
    if amount > 0:
        left = amount
        for k in buckets:  # «ماه های قبل» first, then month by month
            t = min(rest[k], left)
            if t > 0:
                rest[k] -= t
                aside[k] += t
                left -= t
        if left:
            aside["before"] += left
            rest_pre += left
    elif amount < 0:
        left = -amount
        t = min(rest_pre, left)
        rest_pre -= t
        aside_pre += t
        left -= t
        if left:
            aside_pre += left
            rest["before"] += left
    return rest, rest_pre, aside, aside_pre


def report(book: str, as_of: date, months: int = 11, ignored: bool | None = False) -> dict:
    """
    One row per account (or per customer, for «all»): the workbook's columns
    — کد تفصیل، نام، تاریخ (oldest open), the month buckets, پیش دریافت,
    مانده بدهکاران — plus what the workbook could not say: آرپا's own
    balance, whether the two agree, and the hand-typed figure beside it.

    A party on the ignore list is out of it for the amount that was set
    aside; if آرپا's balance has moved on since, the difference is back in,
    with what was set aside beside it. `ignored=True` lists what was set
    aside instead.
    """
    cols = month_columns(as_of, months)
    rows: dict = {}
    for acc in accounts(book, True if ignored else None):
        a = analyse(acc, as_of)
        acc_buckets = {c["key"]: ZERO for c in cols}
        for it in a.open_items:
            # What was owed before the period (آرپا's «افتتاحیه») is from
            # before it, whatever date آرپا books it on: «ماه های قبل».
            acc_buckets["before" if it.kind == Kind.OPENING else bucket_of(it.date, cols)] += it.remaining
        aside = aside_of(acc)
        rest_b, rest_pre, aside_b, aside_pre = split_aside(acc_buckets, a.prepayment, aside)
        oldest = a.oldest_open
        if ignored:
            part_b, part_pre, part_bal = aside_b, aside_pre, aside
        else:
            if acc.ignored and a.balance == aside:
                continue
            part_b, part_pre, part_bal = rest_b, rest_pre, a.balance - aside
            if aside > 0:
                # The oldest invoice still open once what was set aside is taken off.
                left, oldest = aside, None
                for it in sorted(a.open_items, key=lambda i: i.date):
                    if left >= it.remaining:
                        left -= it.remaining
                        continue
                    oldest = it.date
                    break
        # One row per party: دفتر اصلی keeps some parties under both
        # 12/008/001 and 12/008/002, and «all» joins the books per customer.
        if book == "all" and acc.customer_id:
            key = ("c", acc.customer_id)
        elif acc.account_code:
            key = ("p", acc.book, acc.party_code)
        else:
            key = ("a", acc.pk)
        row = rows.get(key)
        if row is None:
            owner = acc.customer.owner.full_name_fa if acc.customer_id and acc.customer.owner_id else ""
            cname = acc.customer.name_fa if acc.customer_id else ""
            row = rows[key] = {
                "id": acc.pk, "customer": acc.customer_id, "name": acc.name,
                "customer_name": cname, "link_doubt": link_doubtful(acc, cname),
                "book": acc.book if book != "all" else "all",
                "account_codes": [],
                "ignored": acc.ignored, "ignored_note": acc.ignored_note,
                "set_aside": ZERO, "set_aside_at": None, "prior_balance": ZERO,
                "code": acc.party_code, "codes": {}, "accounts": [],
                "buckets": {c["key"]: ZERO for c in cols},
                "prepayment": ZERO, "balance": ZERO, "file_balance": ZERO,
                "adjustment": ZERO, "adjustments": [],
                "by_book": {}, "oldest_open": None,
                "manual_balance": None, "manual_as_of": None,
                "note": acc.note, "marketer": acc.marketer or owner,
                "last_date": None, "entries": 0, "open_items": 0,
                "issues": [], "reconciled": True, "has_ledger": False,
            }
        row["accounts"].append(acc.pk)
        if acc.account_code and acc.account_code not in row["account_codes"]:
            row["account_codes"].append(acc.account_code)
        row["codes"].setdefault(acc.book, acc.party_code)
        if not row["code"]:
            row["code"] = acc.party_code
        if acc.note and acc.note not in row["note"]:
            row["note"] = f"{row['note']} · {acc.note}" if row["note"] else acc.note
        for k, v in part_b.items():
            row["buckets"][k] += v
        row["prepayment"] += part_pre
        row["balance"] += part_bal
        row["file_balance"] += (a.file_balance or ZERO) - (a.balance - part_bal)
        row["by_book"][acc.book] = row["by_book"].get(acc.book, ZERO) + part_bal
        row["adjustment"] += a.adjustment
        row["adjustments"] += [{"id": x.pk, "account": acc.pk, "date": x.date, "amount": x.amount_rial,
                                "reason": x.reason} for x in a.adjustments]
        row["prior_balance"] += a.balance
        if acc.ignored:
            row["ignored"] = True
            row["set_aside"] += aside
            if acc.ignored_note and acc.ignored_note not in row["ignored_note"]:
                row["ignored_note"] = (f"{row['ignored_note']} · {acc.ignored_note}"
                                       if row["ignored_note"] else acc.ignored_note)
            if acc.ignored_at and (row["set_aside_at"] is None or acc.ignored_at > row["set_aside_at"]):
                row["set_aside_at"] = acc.ignored_at
        row["open_items"] += len(a.open_items)
        if oldest and (row["oldest_open"] is None or oldest < row["oldest_open"]):
            row["oldest_open"] = oldest
        if acc.last_date and (row["last_date"] is None or acc.last_date > row["last_date"]):
            row["last_date"] = acc.last_date
        has = acc.imported_at is not None
        row["has_ledger"] = row["has_ledger"] or has
        row["entries"] += len(a.entries)
        row["issues"] += [{"level": i.level, "message": i.message, "book": acc.book} for i in a.issues]
        row["reconciled"] = row["reconciled"] and a.reconciled
        if acc.manual_balance_rial is not None:
            row["manual_balance"] = (row["manual_balance"] or ZERO) + acc.manual_balance_rial
            row["manual_as_of"] = max(filter(None, [row["manual_as_of"], acc.manual_as_of]), default=None)
    out = sorted(rows.values(), key=lambda r: (-r["balance"], r["name"]))
    return {"columns": cols, "rows": out, "as_of": as_of, "book": book}


# ---------------------------------------------------------------------------
# Excel
# ---------------------------------------------------------------------------
#: One colour per sheet, carried by its tab, title band, header and totals.
SHEET_COLOR = {
    LedgerBook.MAIN: "1F4E79",      # رسمی — deep blue
    LedgerBook.SECOND: "B4541A",    # غیر رسمی — burnt orange
    "all": "5B2C6F",                # تجمیع — plum
    "ignored": "6B7280",            # کنار گذاشته — slate
    "invoices": "1B6E54",           # ریز فاکتورها — green
    "receipts": "0F6C81",           # ریز دریافت‌ها — teal
    "control": "9F1D1D",            # کنترل — dark red
    "summary": "1F4E79",
}
FONT = "Tahoma"


def _tint(hex_color: str, amount: float) -> str:
    """`hex_color` mixed with white: 0 = the colour, 1 = white."""
    r, g, b = (int(hex_color[i:i + 2], 16) for i in (0, 2, 4))
    return "".join(f"{round(c + (255 - c) * amount):02X}" for c in (r, g, b))


def _styles(color: str = "1F4E79"):
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

    thin = Side(style="thin", color="D5DBE3")
    return {
        "head_fill": PatternFill("solid", fgColor=color),
        "head_font": Font(name=FONT, bold=True, color="FFFFFF", size=10),
        "title_fill": PatternFill("solid", fgColor=_tint(color, 0.85)),
        "title_font": Font(name=FONT, bold=True, size=14, color=color),
        "total_fill": PatternFill("solid", fgColor=_tint(color, 0.7)),
        "band_fill": PatternFill("solid", fgColor=_tint(color, 0.94)),
        "bad_fill": PatternFill("solid", fgColor="FDE2E1"),
        "ok_fill": PatternFill("solid", fgColor="DDF3E4"),
        "warn_fill": PatternFill("solid", fgColor="FFF1CC"),
        "font": Font(name=FONT, size=10),
        "muted": Font(name=FONT, size=10, color="6B7280"),
        "bold": Font(name=FONT, bold=True, size=10, color=_tint(color, 0) if color else "000000"),
        "border": Border(left=thin, right=thin, top=thin, bottom=thin),
        "center": Alignment(horizontal="center", vertical="center", wrap_text=True),
        "right": Alignment(horizontal="right", vertical="center"),
    }


RIAL = "#,##0;[Red]-#,##0"
#: A balance as آرپا prints it — the amount with «بد» or «بس» — still a number, so SUM works.
BALANCE = '#,##0 "بد";[Color10]#,##0 "بس";0'


def _table(ws, headers, body, money_cols=(), widths=None, start=1, total_label=None, sum_cols=(), balance_cols=(),
           color: str = "1F4E79", filters: bool = True):
    """
    Header + rows, styled in the sheet's colour: Tahoma throughout, banded
    rows, a filter on the header, the tab coloured; optional totals row with
    real SUM formulas.
    """
    from openpyxl.utils import get_column_letter

    st = _styles(color)
    ws.sheet_properties.tabColor = color
    ws.sheet_view.showGridLines = False
    ws.row_dimensions[start].height = 30
    for c, h in enumerate(headers, 1):
        cell = ws.cell(row=start, column=c, value=h)
        cell.fill, cell.font, cell.border, cell.alignment = st["head_fill"], st["head_font"], st["border"], st["center"]
    for r, values in enumerate(body, start + 1):
        band = (r - start) % 2 == 0
        ws.row_dimensions[r].height = 19
        for c, v in enumerate(values, 1):
            cell = ws.cell(row=r, column=c, value=v)
            cell.border, cell.font = st["border"], st["font"]
            cell.alignment = st["right"]
            if band:
                cell.fill = st["band_fill"]
            if c - 1 in money_cols or c - 1 in balance_cols:
                # Centred under its header, so the column reads straight down.
                cell.number_format = BALANCE if c - 1 in balance_cols else RIAL
                cell.alignment = st["center"]
    end = start + len(body)
    if filters and body:
        ws.auto_filter.ref = f"A{start}:{get_column_letter(len(headers))}{end}"
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    if total_label is not None and body:
        tr = end + 1
        ws.cell(row=tr, column=1, value=total_label)
        ws.row_dimensions[tr].height = 24
        for c in range(1, len(headers) + 1):
            cell = ws.cell(row=tr, column=c)
            cell.fill, cell.font, cell.border = st["total_fill"], st["bold"], st["border"]
            if c - 1 in sum_cols:
                L = get_column_letter(c)
                cell.value = f"=SUM({L}{start + 1}:{L}{end})"
                cell.number_format = BALANCE if c - 1 in balance_cols else RIAL
                cell.alignment = st["center"]
    for c, h in enumerate(headers, 1):
        w = (widths or {}).get(c - 1)
        if w is None:
            longest = max([len(str(h))] + [len(f"{v:,}") if isinstance(v, (int, Decimal)) else len(str(v or ""))
                                           for v in (row[c - 1] for row in body)]) if body else len(str(h))
            w = min(48, max(10, longest + 3))
        ws.column_dimensions[get_column_letter(c)].width = w
    ws.freeze_panes = ws.cell(row=start + 1, column=1)
    ws.sheet_view.rightToLeft = True
    return end


def _n(v) -> int | None:
    """A Rial figure for a cell: an int, or empty for zero (as the workbook leaves it)."""
    if v is None:
        return None
    v = int(v)
    return v or None


def _collections_sheet(ws, data: dict, title: str, color: str = "1F4E79"):
    """
    The «گزارش وصولی» sheet itself, column for column, with live formulas —
    and coloured to be read: the month columns shade from red (ماه های قبل)
    through amber (older than three months), a bar in «مانده بدهکاران», and
    every place finance's figure differs, or is missing, marked.
    """
    from openpyxl.formatting.rule import DataBarRule, FormulaRule
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    st = _styles(color)
    cols = data["columns"]
    headers = (["ردیف", "کد تفصیل", "نام طرف حساب", "تاریخ "] + [c["label"] for c in cols]
               + ["پیش دریافت", "مانده بدهکاران", "جمع", "توضیحات", "بازاریاب",
                  "مانده طبق آرپا", "اصلاح حسابدار", "کنترل با آرپا", "طبق گزارش حسابداری", "اختلاف با حسابداری",
                  "آخرین ردیف دفتر", "فاکتور باز"])
    first_bucket = 5
    last_bucket = first_bucket + len(cols) - 1
    c_pre = last_bucket + 1
    c_bal, c_sum = c_pre + 1, c_pre + 2
    c_arpa, c_adj, c_check, c_manual, c_diff = c_pre + 5, c_pre + 6, c_pre + 7, c_pre + 8, c_pre + 9
    L = get_column_letter
    body = []
    for i, r in enumerate(data["rows"], 1):
        excel_row = i + 2
        body.append(
            [i, r["code"] or "", r["name"], jdate(r["oldest_open"])]
            + [_n(r["buckets"][c["key"]]) for c in cols]
            + [_n(r["prepayment"]),
               f"=SUM({L(first_bucket)}{excel_row}:{L(last_bucket)}{excel_row})-N({L(c_pre)}{excel_row})",
               f"={L(c_bal)}{excel_row}",
               r["note"], r["marketer"],
               int(r["file_balance"]) if r["has_ledger"] else None,
               _n(r.get("adjustment")),
               ("✓" if r["reconciled"] else "✗ " + "؛ ".join(x["message"] for x in r["issues"] if x["level"] == "error"))
               if r["has_ledger"] else "دفتر وارد نشده",
               _n(r["manual_balance"]),
               f"=N({L(c_bal)}{excel_row})-N({L(c_manual)}{excel_row})" if r["manual_balance"] is not None else None,
               jdate(r["last_date"]), r["open_items"] or None]
        )
    balances = {c_bal - 1, c_sum - 1, c_arpa - 1, c_manual - 1}
    money = (set(range(first_bucket - 1, c_sum)) | {c_diff - 1, c_adj - 1}) - balances
    widths = {0: 6, 1: 11, 2: 34, 3: 12, c_pre + 2: 30, c_pre + 3: 18, c_check - 1: 28}
    for k in range(first_bucket - 1, c_sum):
        widths[k] = 16
    for k in (c_arpa - 1, c_adj - 1, c_manual - 1, c_diff - 1):
        widths[k] = 17
    end = _table(ws, headers, body, money_cols=money, widths=widths, start=2, total_label="مجموع",
                 sum_cols=money | balances, balance_cols=balances, color=color)
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(headers))
    t = ws.cell(row=1, column=1, value=title)
    t.font, t.alignment, t.fill = st["title_font"], st["center"], st["title_fill"]
    ws.row_dimensions[1].height = 34
    ws.row_dimensions[2].height = 34
    ws.freeze_panes = ws.cell(row=3, column=4)

    # Month columns by age: the header and every open amount in it.
    RED, AMBER = "B42318", "B54708"
    old_cut = last_bucket - 3          # the three latest months are «recent»
    for k in range(first_bucket, last_bucket + 1):
        tone = RED if k == first_bucket else (AMBER if k <= old_cut else None)
        if tone is None:
            continue
        ws.cell(row=2, column=k).fill = PatternFill("solid", fgColor=tone)
        soft = PatternFill("solid", fgColor=_tint(tone, 0.86))
        for row in range(3, end + 1):
            cell = ws.cell(row=row, column=k)
            if cell.value:
                cell.fill = soft
                cell.font = Font(name=FONT, size=10, color=tone)
    ws.cell(row=2, column=c_pre).fill = PatternFill("solid", fgColor="1B6E54")
    for col in (c_bal, c_sum):
        ws.cell(row=2, column=col).fill = PatternFill("solid", fgColor="111827")
    for row in range(3, end + 1):
        for col in (c_bal, c_sum):
            ws.cell(row=row, column=col).font = Font(name=FONT, size=10, bold=True)
    if data["rows"]:
        rng = f"{L(c_bal)}3:{L(c_bal)}{end}"
        ws.conditional_formatting.add(rng, DataBarRule(start_type="num", start_value=0, end_type="max",
                                                       color=_tint(color, 0.45), showValue=True))
        # Finance's figure differs …
        ws.conditional_formatting.add(
            f"{L(c_diff)}3:{L(c_diff)}{end}",
            FormulaRule(formula=[f"AND({L(c_diff)}3<>\"\",ABS({L(c_diff)}3)>=1)"],
                        fill=PatternFill("solid", fgColor="FDE2E1"), font=Font(name=FONT, color="B42318", bold=True)))
        # … or finance does not list a party that owes.
        ws.conditional_formatting.add(
            f"{L(c_manual)}3:{L(c_manual)}{end}",
            FormulaRule(formula=[f"AND(ISBLANK({L(c_manual)}3),N({L(c_bal)}3)>0)"],
                        fill=PatternFill("solid", fgColor="FFF1CC")))
    from openpyxl.comments import Comment

    for i, r in enumerate(data["rows"], 1):
        if r.get("adjustments"):
            # Why: each correction and its date, on the cell itself.
            ws.cell(row=i + 2, column=c_adj).comment = Comment("\n".join(
                f"{jdate(x['date'])}: {int(x['amount']):,} — {x['reason']}" for x in r["adjustments"]), "حسابداری")
        if r["has_ledger"]:
            cell = ws.cell(row=i + 2, column=c_check)
            cell.fill = st["ok_fill"] if r["reconciled"] else st["bad_fill"]
            cell.alignment = st["center"]
    # The legend under the totals.
    note = ws.cell(row=end + 3, column=3, value=(
        "رنگ‌ها: ستون قرمز = ماه‌های قبل · ستون‌های کهربایی = بیش از سه ماه · "
        "زرد در «طبق گزارش حسابداری» = بدهکار است ولی در گزارش حسابداری نیامده (گزارش حسابداری بستانکار ندارد) · "
        "قرمز در «اختلاف» = با گزارش حسابداری نمی‌خواند"))
    note.font = st["muted"]


def _detail_rows(analyses: list[Analysis], inv_info: dict, as_of: date):
    inv_rows, rec_rows, issue_rows = [], [], []
    for a in analyses:
        acc = a.account
        who = [BOOK_SHORT[acc.book] + (f" {acc.account_code}" if acc.account_code else ""), acc.party_code, acc.name]
        names = {i.key: (i.number or ("مانده قبل از دوره" if i.kind == Kind.OPENING else
                                      "اصلاح حسابدار" if i.kind == KIND_ADJUST else f"ردیف {i.row_no}"))
                 for i in a.items}
        for it in a.items:
            info = inv_info.get((acc.customer_id, it.number)) if it.kind == Kind.INVOICE else None
            due = info["due_date"] if info else None
            open_ = it.remaining > 0
            overdue = (as_of - due).days if open_ and due and as_of > due else None
            settled = it.settled_on
            inv_rows.append(who + [
                "فاکتور" if it.kind == Kind.INVOICE else ("مانده قبل از دوره" if it.kind == Kind.OPENING else
                                                         "اصلاح حسابدار" if it.kind == KIND_ADJUST else "سایر بدهکار"),
                it.number or "", jdate(it.date), it.doc_no, int(it.amount), _n(it.returned),
                _n(it.paid - it.returned), int(it.remaining) if open_ else 0,
                "باز" if open_ and not it.payments else ("جزئی" if open_ else "تسویه"),
                jdate(settled), (settled - it.date).days if settled else None,
                (as_of - it.date).days if open_ else None, jdate(due), overdue,
                (info or {}).get("owner", ""),
                "؛ ".join(f"{jdate(p.date)} سند {p.doc_no}: {int(p.amount):,}" +
                         ("" if p.how == "named" else " (قدیمی‌ترین)" if p.how == "fifo" else " (از مانده قبل)")
                         for p in it.payments),
                it.description,
            ])
        for c in a.credits:
            rec_rows.append(who + [
                jdate(c.date), c.doc_no, c.fixed_no,
                {Kind.RECEIPT: "دریافت", Kind.RETURN: "برگشت از فروش", Kind.OPENING: "مانده بستانکار قبل",
                 KIND_ADJUST: "اصلاح حسابدار"}
                .get(c.kind, "سایر بستانکار"),
                dict(Method.choices).get(c.method, "") if c.method else "", c.cheque_count or None,
                int(c.amount), c.invoice_no,
                "؛ ".join(f"{names.get(k, k)}: {int(v):,}" for k, v, _ in c.allocations),
                _n(c.left), c.description,
            ])
        for i in a.issues:
            issue_rows.append(who + [{"error": "خطا", "warn": "هشدار", "info": "توضیح"}[i.level], i.row_no, i.message])
    return inv_rows, rec_rows, issue_rows


def _mark_status(ws, inv_rows):
    """«وضعیت» of each فاکتور in colour: باز red, جزئی amber, تسویه green; overdue days red."""
    from openpyxl.styles import Font

    st = _styles()
    status_col = INV_HEADERS.index("وضعیت") + 1
    overdue_col = INV_HEADERS.index("روز گذشته از سررسید") + 1
    fills = {"باز": (st["bad_fill"], "B42318"), "جزئی": (st["warn_fill"], "B54708"), "تسویه": (st["ok_fill"], "1B6E54")}
    for i, row in enumerate(inv_rows, 2):
        hit = fills.get(row[status_col - 1])
        if hit:
            cell = ws.cell(row=i, column=status_col)
            cell.fill, cell.font, cell.alignment = hit[0], Font(name=FONT, size=10, bold=True, color=hit[1]), st["center"]
        if row[overdue_col - 1]:
            ws.cell(row=i, column=overdue_col).font = Font(name=FONT, size=10, bold=True, color="B42318")


INV_HEADERS = ["دفتر", "کد تفصیل", "مشتری", "نوع", "شماره فاکتور", "تاریخ", "شماره سند", "مبلغ",
               "برگشت از فروش", "دریافت‌شده", "مانده", "وضعیت", "تاریخ تسویه", "روز تا تسویه",
               "روز باز", "سررسید (آرپا)", "روز گذشته از سررسید", "بازاریاب فاکتور", "ریز دریافت‌ها", "شرح"]
INV_MONEY = {7, 8, 9, 10}
REC_HEADERS = ["دفتر", "کد تفصیل", "مشتری", "تاریخ", "شماره سند", "شماره ثابت", "نوع", "روش",
               "تعداد چک", "مبلغ", "بابت فاکتور", "تسویه‌شده با", "پیش دریافت", "شرح"]
REC_MONEY = {9, 12}
ISSUE_HEADERS = ["دفتر", "کد تفصیل", "مشتری", "سطح", "ردیف", "شرح"]


def collections_workbook(book: str, as_of: date, months: int = 11) -> bytes:
    """
    «گزارش وصولی» as finance keeps it — one sheet per book in its exact
    layout, then what it never had: «تجمیع» of both books per customer,
    «ریز فاکتورها» (every فاکتور, what paid it and when), «ریز دریافت‌ها»
    (every دریافت and the فاکتورها it settled) and «کنترل» (every place the
    ledger and the computation disagree).
    """
    from openpyxl import Workbook

    wb = Workbook()
    wb.remove(wb.active)
    books = [LedgerBook.MAIN, LedgerBook.SECOND] if book == "all" else [book]
    for b in books:
        data = report(b, as_of, months)
        ws = wb.create_sheet(SECTION_LABEL[b][:30])
        _collections_sheet(ws, data, f"گزارش وصولی منتهی به تاریخ {jdate(as_of)} — {SECTION_LABEL[b]}",
                           color=SHEET_COLOR[b])
    if book == "all":
        data = report("all", as_of, months)
        ws = wb.create_sheet("تجمیع دو دفتر")
        body = [[i, r["codes"].get(LedgerBook.MAIN, ""), r["codes"].get(LedgerBook.SECOND, ""), r["name"],
                 _n(r["by_book"].get(LedgerBook.MAIN)), _n(r["by_book"].get(LedgerBook.SECOND)),
                 f"=N(E{i + 1})+N(F{i + 1})", jdate(r["oldest_open"]), r["marketer"]]
                for i, r in enumerate(data["rows"], 1)]
        _table(ws, ["ردیف", "کد تفصیل اصلی", "کد تفصیل دوم", "نام طرف حساب", "مانده رسمی",
                    "مانده غیر رسمی", "جمع", "قدیمی‌ترین فاکتور باز", "بازاریاب"], body,
               balance_cols={4, 5, 6}, widths={3: 34}, total_label="مجموع", sum_cols={4, 5, 6},
               color=SHEET_COLOR["all"])
    ignored = [(acc, aside_of(acc), analyse(acc, as_of).balance)
               for b in books for acc in accounts(b, ignored=True)]
    if ignored:
        body = [[i, SECTION_LABEL[acc.book], acc.account_code, acc.party_code, acc.name, _n(aside),
                 jdate(timezone.localtime(acc.ignored_at).date()) if acc.ignored_at else "",
                 _n(now - aside), acc.ignored_note]
                for i, (acc, aside, now) in enumerate(sorted(ignored, key=lambda x: -abs(x[1])), 1)]
        _table(wb.create_sheet("کنار گذاشته"), ["ردیف", "بخش", "کد حساب", "کد تفصیل", "نام طرف حساب",
                                               "مبلغ کنار گذاشته", "تاریخ", "گردش بعد از آن (در گزارش)", "چرا"],
               body, balance_cols={5, 7}, widths={1: 24, 4: 34, 8: 40}, total_label="مجموع", sum_cols={5, 7},
               color=SHEET_COLOR["ignored"])
    analyses = [analyse(acc, as_of) for b in books for acc in accounts(b) if acc.imported_at]
    inv_info = sales_invoices({a.account.customer_id for a in analyses})
    inv_rows, rec_rows, issue_rows = _detail_rows(analyses, inv_info, as_of)
    _table(wb.create_sheet("ریز فاکتورها"), INV_HEADERS, inv_rows, money_cols=INV_MONEY,
           widths={2: 30, 18: 60, 19: 50}, total_label="مجموع", sum_cols=INV_MONEY, color=SHEET_COLOR["invoices"])
    _mark_status(wb["ریز فاکتورها"], inv_rows)
    _table(wb.create_sheet("ریز دریافت‌ها"), REC_HEADERS, rec_rows, money_cols=REC_MONEY,
           widths={2: 30, 11: 50, 13: 60}, total_label="مجموع", sum_cols=REC_MONEY, color=SHEET_COLOR["receipts"])
    _table(wb.create_sheet("کنترل"), ISSUE_HEADERS, issue_rows or [["", "", "", "—", None, "همه‌ی دفترها با آرپا می‌خوانند."]],
           widths={2: 30, 5: 90}, color=SHEET_COLOR["control"])
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def customer_workbook(customer, as_of: date) -> bytes:
    """One customer, both books: summary, فاکتورها, دریافت‌ها and the ledger itself."""
    from openpyxl import Workbook

    st = _styles()
    wb = Workbook()
    ws = wb.active
    ws.title = "خلاصه"
    ws.sheet_view.rightToLeft = True
    accs = list(LedgerAccount.objects.filter(customer=customer).prefetch_related("entries"))
    analyses = [analyse(acc, as_of) for acc in accs]
    ws["A1"] = f"صورت مطالبات {customer.name_fa} — منتهی به {jdate(as_of)}"
    ws["A1"].font = st["title_font"]
    ws.row_dimensions[1].height = 30
    body = []
    for a in analyses:
        acc = a.account
        body.append([BOOK_LABEL[acc.book], acc.party_code, jdate(acc.first_date), jdate(acc.last_date),
                     int(acc.opening_rial), int(sum((e.debit_rial for e in a.entries), ZERO)),
                     int(sum((e.credit_rial for e in a.entries), ZERO)), int(a.balance),
                     int(a.file_balance) if a.file_balance is not None else None,
                     "✓" if a.reconciled else "✗", _n(a.prepayment), len(a.open_items),
                     jdate(a.oldest_open), acc.note])
    _table(ws, ["دفتر", "کد تفصیل", "از تاریخ", "تا تاریخ", "موجودی قبل از دوره", "جمع بدهکار",
                "جمع بستانکار", "مانده", "مانده طبق آرپا", "کنترل", "پیش دریافت", "فاکتور باز",
                "قدیمی‌ترین فاکتور باز", "توضیحات"], body, money_cols={5, 6, 10}, balance_cols={4, 7, 8},
           start=3, total_label="جمع" if len(body) > 1 else None, sum_cols={4, 5, 6, 7, 8, 10},
           color=SHEET_COLOR["summary"], filters=False)
    ws.freeze_panes = None
    inv_rows, rec_rows, issue_rows = _detail_rows(analyses, sales_invoices({customer.pk}), as_of)
    _table(wb.create_sheet("فاکتورها"), INV_HEADERS, inv_rows, money_cols=INV_MONEY,
           widths={2: 26, 18: 70, 19: 50}, total_label="مجموع", sum_cols=INV_MONEY, color=SHEET_COLOR["invoices"])
    _mark_status(wb["فاکتورها"], inv_rows)
    _table(wb.create_sheet("دریافت‌ها"), REC_HEADERS, rec_rows, money_cols=REC_MONEY,
           widths={2: 26, 11: 50, 13: 70}, total_label="مجموع", sum_cols=REC_MONEY, color=SHEET_COLOR["receipts"])
    for a in analyses:
        def side(v):
            return "بد" if v > 0 else ("بس" if v < 0 else "--")

        ob = a.account.opening_rial
        body = [[BOOK_SHORT[a.account.book], None, "", "", jdate(a.account.first_date), None, None,
                 abs(int(ob)), side(ob), abs(int(ob)), "✓", "", "", "موجودی قبل از دوره"]]
        for e, bal in a.running:
            fb = e.file_balance_rial
            body.append([BOOK_SHORT[a.account.book], e.row_no, e.doc_no, e.fixed_no, jdate(e.date),
                         _n(e.debit_rial), _n(e.credit_rial), abs(int(bal)), side(bal),
                         abs(int(fb)) if fb is not None else None,
                         "✓" if fb in (None, bal) else "✗",
                         e.get_kind_display(), e.invoice_no, e.description])
        code = a.account.account_code[-3:] if a.account.account_code else ""
        ws2 = wb.create_sheet(f"دفتر {BOOK_SHORT[a.account.book]} {code}".strip())
        _table(ws2, ["دفتر", "ردیف", "شماره سند", "شماره ثابت", "تاریخ", "بدهکار", "بستانکار",
                     "مانده (محاسبه)", "تشخیص", "مانده طبق آرپا", "کنترل", "نوع", "فاکتور", "شرح"], body,
               money_cols={5, 6, 7, 9}, widths={13: 80}, color=SHEET_COLOR[a.account.book])
    if issue_rows:
        _table(wb.create_sheet("کنترل"), ISSUE_HEADERS, issue_rows, widths={2: 26, 5: 90}, color=SHEET_COLOR["control"])
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# The hand-kept «گزارش وصولی» — notes, marketers and figures to compare with
# ---------------------------------------------------------------------------
@dataclass
class CollectionsSheet:
    sheet: str
    book: str
    matched: int = 0
    created: int = 0
    unmatched: list = field(default_factory=list)   # (code, name, balance)
    #: The unmatched rows whole, kept so a later آرپا import can still place them.
    pending: list = field(default_factory=list)


@dataclass
class CollectionsImport:
    as_of: date | None
    sheets: list[CollectionsSheet] = field(default_factory=list)

    @property
    def sheet(self) -> str:
        return " · ".join(s.sheet for s in self.sheets)

    @property
    def matched(self) -> int:
        return sum(s.matched for s in self.sheets)

    @property
    def created(self) -> int:
        return sum(s.created for s in self.sheets)

    @property
    def unmatched(self) -> list:
        return [u for s in self.sheets for u in s.unmatched]

    @property
    def pending(self) -> list:
        return [p for s in self.sheets for p in s.pending]


def _sheet_key(ws) -> int:
    """«14050917 رسمی» → 14050917; «1405089 غیر رسمی» (a day typed short) → 14050809."""
    digits = re.sub(r"\D", "", fold(ws.title))
    if len(digits) == 7 and digits.startswith("140"):
        digits = digits[:6] + "0" + digits[6]
    return int(digits) if len(digits) == 8 else 0


def _sheet_book(title: str, default: str) -> str:
    t = fold(title)
    if "غیر رسمی" in t or "غيررسمی" in t.replace(" ", ""):
        return LedgerBook.SECOND
    if "رسمی" in t:
        return LedgerBook.MAIN
    return default


def import_collections(fileobj, book: str) -> CollectionsImport:
    """
    Take «توضیحات», «بازاریاب» and «مانده بدهکاران» from finance's own
    workbook, so the notes carry over and every row can be compared with
    what the ledger says. The newest date's sheets are read; since 1405/08
    finance keeps two per date, «رسمی» (دفتر اصلی) and «غیر رسمی» (رول
    مارکت), and each goes to its own book; an older single sheet goes to
    `book`.

    A row is matched to the book's account by کد تفصیل, then by name. Where
    the book was never imported whole, the older way applies: the CRM
    customer by آرپا code or name, and an account made for it.
    """
    from openpyxl import load_workbook

    try:
        wb = load_workbook(fileobj, data_only=True)
    except Exception as exc:  # noqa: BLE001
        raise LedgerFileError("فایل اکسل خوانده نشد.") from exc

    newest = max(_sheet_key(w) for w in wb.worksheets)
    sheets = [w for w in wb.worksheets if _sheet_key(w) == newest] if newest else [wb.worksheets[-1]]
    result = CollectionsImport(as_of=None)
    with transaction.atomic():
        for ws in sheets:
            target = _sheet_book(ws.title, book)
            res, as_of = _import_collections_sheet(ws, target)
            result.sheets.append(res)
            result.as_of = result.as_of or as_of
    return result


def _import_collections_sheet(ws, book: str) -> tuple[CollectionsSheet, date | None]:
    from apps.crm.matching import name_key
    from apps.crm.models import Customer, CustomerExternalRef, ExternalSource

    rows = list(ws.iter_rows(values_only=True))
    head_i, cols = None, {}
    for i, r in enumerate(rows[:10]):
        names = [fold(c) for c in r]
        if any("نام طرف" in n for n in names):
            head_i = i
            for j, n in enumerate(names):
                if "کد تفصیل" in n:
                    cols["code"] = j
                elif "نام طرف" in n:
                    cols["name"] = j
                elif "مانده بدهکار" in n:
                    cols["balance"] = j
                elif n == "جمع":
                    cols["total"] = j
                elif "توضیح" in n:
                    cols["note"] = j
                elif "بازاریاب" in n:
                    cols["marketer"] = j
            break
    if head_i is None or "name" not in cols:
        raise LedgerFileError(f"ستون «نام طرف حساب» در برگه‌ی «{ws.title}» پیدا نشد.")
    # «غیر رسمی» has no «مانده بدهکاران»: its «جمع» is the balance.
    cols.setdefault("balance", cols.get("total"))
    title = " ".join(fold(c) for c in rows[0] if c) if head_i > 0 else ""
    as_of = parse_jalali(title)
    if as_of is None and _sheet_key(ws):
        k = str(_sheet_key(ws))
        as_of = jalali.to_gregorian(int(k[:4]), int(k[4:6]), int(k[6:]))
    result = CollectionsSheet(sheet=ws.title.strip(), book=book)

    section = list(accounts(book, ignored=None).exclude(account_code=""))
    whole_book = bool(section)
    find = _finance_matcher(section)
    if not whole_book:
        by_code = dict(CustomerExternalRef.objects.filter(source=ExternalSource.ARPA)
                       .values_list("external_id", "customer_id"))
        by_name: dict[str, list[int]] = {}
        for cid, name in Customer.objects.values_list("id", "name_fa"):
            by_name.setdefault(name_key(name), []).append(cid)

    def cell(r, k):
        j = cols.get(k)
        return r[j] if j is not None and j < len(r) else None

    seen: set[int] = set()
    for r in rows[head_i + 1:]:
        name = _text(cell(r, "name"))
        if not name or name.startswith("مجموع"):
            continue
        code = _text(cell(r, "code"))
        balance = cell(r, "balance")
        acc = None
        if whole_book:
            acc = find(code, name)
        else:
            cid = by_code.get(code)
            if cid is None:
                key = name_key(name)
                hits = by_name.get(key, [])
                if not hits and len(key) >= 4:
                    # The workbook writes «اجاقلو» for «آقای اجاقلو (زنجان)».
                    hits = [i for k, ids in by_name.items() if key in k for i in ids]
                cid = hits[0] if len(hits) == 1 else None
            if cid is not None:
                acc, created = LedgerAccount.objects.get_or_create(book=book, customer_id=cid, account_code="")
                result.created += int(created)
        if acc is None:
            result.unmatched.append((code, name, int(_money(balance)) if balance not in (None, "") else None))
            if whole_book:
                result.pending.append({
                    "book": book, "code": code, "name": name,
                    "balance": str(_money(balance)) if isinstance(balance, (int, float, Decimal)) else None,
                    "note": _text(cell(r, "note")), "marketer": _text(cell(r, "marketer")),
                    "as_of": as_of.isoformat() if as_of else None,
                })
            continue
        note, marketer = _text(cell(r, "note")), _text(cell(r, "marketer"))
        if note and note != "0":
            acc.note = note[:400]
        if marketer:
            acc.marketer = marketer[:100]
        if code and not acc.party_code:
            acc.party_code = code[:32]
        if isinstance(balance, (int, float, Decimal)):
            # Two rows for one party (finance split it): their sum.
            prior = acc.manual_balance_rial if acc.pk in seen and acc.manual_as_of == as_of else ZERO
            acc.manual_balance_rial = prior + _money(balance)
            acc.manual_as_of = as_of
        acc.save()
        seen.add(acc.pk)
        result.matched += 1
    if whole_book:
        # Not in this sheet: finance did not chase it on that date.
        LedgerAccount.objects.filter(pk__in=[a.pk for a in section if a.pk not in seen]) \
            .update(manual_balance_rial=None, manual_as_of=as_of)
    return result, as_of

def _finance_matcher(section: list[LedgerAccount]):
    """
    Finance's row → the book's account: by کد تفصیل, then by name (exact,
    then close). None where it names no one account. A party moved to رول
    مارکت keeps its دفتر اصلی code in finance's sheet («مهدوی - اردبیل»
    122082 is رول مارکت's 146723), so the name has to carry it.
    """
    from apps.crm.matching import name_key

    acc_by_code: dict[str, list[LedgerAccount]] = {}
    acc_by_name: dict[str, list[LedgerAccount]] = {}
    for a in section:
        acc_by_code.setdefault(a.party_code, []).append(a)
        acc_by_name.setdefault(name_key(a.name), []).append(a)
        acc_by_name.setdefault(name_key(a.party_name), []).append(a)

    def find(code: str, name: str) -> LedgerAccount | None:
        hits = list(acc_by_code.get(code, []))
        if not hits:
            key = name_key(name)
            hits = list({a.pk: a for a in acc_by_name.get(key, [])}.values())
            for close in (_similar, _share_words):
                if hits or len(key) < 4:
                    break
                # «نوین طب میرزایی» for آرپا's «نوین طب زمان میرزایی».
                hits = list({a.pk: a for k, accs in acc_by_name.items() if close(key, k)
                             for a in accs}.values())
        # «رسمی» is 12/008/002; a party may also hold an older account.
        hits.sort(key=lambda a: a.account_code != OFFICIAL_ACCOUNT)
        return hits[0] if len(hits) == 1 or (hits and hits[0].account_code == OFFICIAL_ACCOUNT) else None

    return find


def apply_pending_collections(book: str) -> int:
    """
    After a book comes in from آرپا: the rows of finance's latest workbook
    that found no account when it was read (the book was older, the party
    not in it yet) are tried again, so «طبق گزارش حسابداری» does not read
    «نیست» for a party finance does list. A note or marketer typed since is
    kept. Returns how many accounts got their figure.
    """
    from apps.sales2.models import LedgerChange

    change = (LedgerChange.objects.filter(kind=LedgerChange.Kind.COLLECTIONS_IMPORT, undone_at__isnull=True)
              .order_by("-created_at", "-pk").first())
    rows = [p for p in (change.snapshot.get("pending") or []) if p.get("book") == book] if change else []
    if not rows:
        return 0
    find = _finance_matcher(list(accounts(book, ignored=None).exclude(account_code="")))
    got: dict[int, tuple[LedgerAccount, list]] = {}
    for p in rows:
        acc = find(p.get("code") or "", p.get("name") or "")
        if acc is not None:
            got.setdefault(acc.pk, (acc, []))[1].append(p)
    for acc, ps in got.values():
        figures = [Decimal(p["balance"]) for p in ps if p.get("balance") is not None]
        if figures:
            acc.manual_balance_rial = sum(figures, ZERO)
            acc.manual_as_of = date.fromisoformat(ps[0]["as_of"]) if ps[0].get("as_of") else acc.manual_as_of
        note = next((p["note"] for p in ps if p.get("note") and p["note"] != "0"), "")
        marketer = next((p["marketer"] for p in ps if p.get("marketer")), "")
        if note and not acc.note:
            acc.note = note[:400]
        if marketer and not acc.marketer:
            acc.marketer = marketer[:100]
        acc.save()
    return len(got)
