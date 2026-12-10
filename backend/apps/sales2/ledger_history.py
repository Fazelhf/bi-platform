"""
مطالبات — what changed, and putting it back.

Every key change to the ledger (a book brought in from آرپا, finance's
workbook brought in, parties put on or taken off the ignore list, an account
deleted, a note rewritten) is recorded as a `LedgerChange` holding what it
replaced. For `LedgerChange.UNDO_WINDOW` (72 hours) a finance person or the
admin can undo it from one page.

Undo puts back exactly what was there, by primary key, so references stay
valid. A book import or a finance-workbook import replaces many rows at
once; undoing one is refused while a later one of the same kind is still in
force — the later one has to go first, or it would be silently lost.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from apps.sales2.models import LedgerAccount, LedgerAdjustment, LedgerChange, LedgerEntry

Kind = LedgerChange.Kind

ACCOUNT_FIELDS = (
    "book", "customer_id", "party_code", "party_name", "account_code", "ignored", "ignored_note",
    "ignored_amount", "ignored_at",
    "note", "marketer", "source_file", "imported_at", "imported_by_id", "opening_rial",
    "first_date", "last_date", "manual_balance_rial", "manual_as_of",
)
ENTRY_FIELDS = (
    "row_no", "doc_no", "fixed_no", "date", "debit_rial", "credit_rial", "file_balance_rial",
    "description", "ticked", "kind", "method", "invoice_no", "cheque_count",
)
ADJUSTMENT_FIELDS = ("date", "amount_rial", "reason", "created_by_id", "updated_by_id")
#: What finance's workbook writes onto an account.
COLLECTIONS_FIELDS = ("note", "marketer", "party_code", "manual_balance_rial", "manual_as_of")


class UndoError(ValueError):
    pass


# ---------------------------------------------------------------------------
# JSON in and out
# ---------------------------------------------------------------------------
def _dump(v):
    if isinstance(v, Decimal):
        return str(v)
    if hasattr(v, "isoformat"):
        return v.isoformat()
    return v


def _load(field: str, v):
    if v is None:
        return None
    if field.endswith("_rial") or field == "ignored_amount":
        return Decimal(v)
    if field in ("imported_at", "ignored_at"):
        from django.utils.dateparse import parse_datetime

        return parse_datetime(v)
    if field in ("first_date", "last_date", "manual_as_of", "date"):
        return date.fromisoformat(v)
    return v


def dump_accounts(accounts) -> list[dict]:
    out = []
    for a in accounts:
        out.append({
            "pk": a.pk, **{f: _dump(getattr(a, f)) for f in ACCOUNT_FIELDS},
            "entries": [{f: _dump(getattr(e, f)) for f in ENTRY_FIELDS} for e in a.entries.all()],
            "adjustments": [dump_adjustment(x) for x in a.adjustments.all()],
        })
    return out


def _recreate(rows: list[dict]) -> None:
    for row in rows:
        acc = LedgerAccount(pk=row["pk"], **{f: _load(f, row.get(f)) for f in ACCOUNT_FIELDS})
        acc.save(force_insert=True)
        LedgerEntry.objects.bulk_create([
            LedgerEntry(account=acc, **{f: _load(f, e.get(f)) for f in ENTRY_FIELDS}) for e in row["entries"]
        ])
        for x in row.get("adjustments") or []:
            _put_adjustment(acc.pk, x)


def dump_adjustment(x: LedgerAdjustment) -> dict:
    return {"pk": x.pk, **{f: _dump(getattr(x, f)) for f in ADJUSTMENT_FIELDS}}


def _put_adjustment(account_id: int, d: dict) -> None:
    """Back as it was, under its own key: a new row, or the edited one rewritten."""
    fields = {f: _load(f, d.get(f)) for f in ADJUSTMENT_FIELDS}
    LedgerAdjustment.objects.update_or_create(pk=d["pk"], defaults={"account_id": account_id, **fields})


# ---------------------------------------------------------------------------
# Recording
# ---------------------------------------------------------------------------
def record(kind: str, summary: str, user=None, book: str = "", snapshot: dict | None = None) -> LedgerChange:
    return LedgerChange.objects.create(
        kind=kind, book=book, summary=summary[:400], snapshot=snapshot or {},
        user=user if getattr(user, "is_authenticated", False) else None,
    )


def book_snapshot(book: str) -> dict:
    """Every account of `book` and its rows, as they are before an import."""
    accs = LedgerAccount.objects.filter(book=book).prefetch_related("entries", "adjustments")
    return {"accounts": dump_accounts(accs)}


def collections_snapshot() -> dict:
    """What finance's workbook may overwrite, on every account; and which accounts exist."""
    return {"fields": {str(a["pk"]): {f: _dump(a[f]) for f in COLLECTIONS_FIELDS}
                       for a in LedgerAccount.objects.values("pk", *COLLECTIONS_FIELDS)}}


def flags_snapshot(accounts) -> dict:
    return {"flags": {str(a.pk): [a.ignored, a.ignored_note, _dump(a.ignored_amount), _dump(a.ignored_at)]
                      for a in accounts}}


def edit_snapshot(acc: LedgerAccount, fields) -> dict:
    return {"pk": acc.pk, "fields": {f: getattr(acc, f) for f in fields}}


# ---------------------------------------------------------------------------
# Undoing
# ---------------------------------------------------------------------------
def undoable(change: LedgerChange, now=None) -> bool:
    now = now or timezone.now()
    return change.undone_at is None and now - change.created_at <= LedgerChange.UNDO_WINDOW and bool(change.snapshot)


def blocking(change: LedgerChange) -> LedgerChange | None:
    """A later import of the same kind still in force, which must be undone first."""
    if change.kind not in (Kind.BOOK_IMPORT, Kind.COLLECTIONS_IMPORT):
        return None
    later = LedgerChange.objects.filter(kind=change.kind, created_at__gt=change.created_at, undone_at__isnull=True)
    if change.kind == Kind.BOOK_IMPORT:
        later = later.filter(book=change.book)
    return later.order_by("created_at").first()


@transaction.atomic
def undo(change: LedgerChange, user=None) -> str:
    change = LedgerChange.objects.select_for_update().get(pk=change.pk)
    if change.undone_at is not None:
        raise UndoError("این تغییر قبلاً برگردانده شده.")
    if not undoable(change):
        raise UndoError("مهلت ۷۲ ساعته‌ی بازگردانی این تغییر گذشته است.")
    later = blocking(change)
    if later is not None:
        raise UndoError(f"اول «{later.get_kind_display()}» تاریخ بعدتر را برگردانید؛ وگرنه آن تغییر گم می‌شود.")
    snap = change.snapshot
    if change.kind == Kind.BOOK_IMPORT:
        LedgerAccount.objects.filter(book=change.book).delete()
        _recreate(snap["accounts"])
        result = f"دفتر به پیش از این ورود برگشت ({len(snap['accounts'])} حساب)."
    elif change.kind == Kind.COLLECTIONS_IMPORT:
        fields = snap["fields"]
        # Accounts the import made (the older per-customer way) go again.
        made = LedgerAccount.objects.exclude(pk__in=[int(k) for k in fields]).filter(account_code="", imported_at=None)
        made.delete()
        for acc in LedgerAccount.objects.filter(pk__in=[int(k) for k in fields]):
            for f, v in fields[str(acc.pk)].items():
                setattr(acc, f, _load(f, v))
            acc.save(update_fields=list(COLLECTIONS_FIELDS) + ["updated_at"])
        result = "توضیحات، بازاریاب و مانده‌های حسابداری به پیش از این ورود برگشت."
    elif change.kind in (Kind.IGNORE, Kind.RESTORE):
        n = 0
        for acc in LedgerAccount.objects.filter(pk__in=[int(k) for k in snap["flags"]]):
            flags = snap["flags"][str(acc.pk)] + [None, None]  # older entries kept two
            acc.ignored, acc.ignored_note = flags[0], flags[1]
            acc.ignored_amount = _load("ignored_amount", flags[2])
            acc.ignored_at = _load("ignored_at", flags[3])
            acc.save(update_fields=["ignored", "ignored_note", "ignored_amount", "ignored_at", "updated_at"])
            n += 1
        result = f"{n} حساب به حالت قبل برگشت."
    elif change.kind == Kind.DELETE:
        rows = snap["accounts"]
        for row in rows:
            clash = LedgerAccount.objects.filter(pk=row["pk"]).exists() or (
                row["account_code"] and LedgerAccount.objects.filter(
                    book=row["book"], account_code=row["account_code"], party_code=row["party_code"]).exists())
            if clash:
                raise UndoError("این حساب دوباره با ورود فایل ساخته شده؛ بازگرداندن آن را تکراری می‌کند.")
        _recreate(rows)
        result = "حساب و ردیف‌هایش برگشت."
    elif change.kind == Kind.ADJUST:
        # {"pk": …, "account": …, "before": None (it was added) or how it was}
        if snap.get("before") is None:
            LedgerAdjustment.objects.filter(pk=snap["pk"]).delete()
        elif LedgerAccount.objects.filter(pk=snap["account"]).exists():
            _put_adjustment(snap["account"], snap["before"])
        else:
            raise UndoError("این حساب دیگر نیست.")
        result = "اصلاح حسابدار به حالت قبل برگشت."
    elif change.kind == Kind.EDIT:
        acc = LedgerAccount.objects.filter(pk=snap["pk"]).first()
        if acc is None:
            raise UndoError("این حساب دیگر نیست.")
        for f, v in snap["fields"].items():
            setattr(acc, f, v)
        acc.save()
        result = "توضیحات به حالت قبل برگشت."
    else:  # pragma: no cover
        raise UndoError("این نوع تغییر برگشت‌پذیر نیست.")
    change.undone_at = timezone.now()
    change.undone_by = user if getattr(user, "is_authenticated", False) else None
    change.save(update_fields=["undone_at", "undone_by"])
    return result


def prune(now=None) -> None:
    """Snapshots past the window are of no use; the log line stays."""
    now = now or timezone.now()
    LedgerChange.objects.filter(created_at__lt=now - LedgerChange.UNDO_WINDOW).exclude(snapshot={}) \
        .update(snapshot={})
