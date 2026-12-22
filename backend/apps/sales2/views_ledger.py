"""
مطالبات طبق دفتر آرپا — API.

    ledger/receivables/            the collections report (one book, or both)
    ledger/receivables/export/     the same as «گزارش وصولی».xlsx
    ledger/book-import/            a book's whole «بدهکاران تجاری» export (preview=1 writes nothing)
    ledger/accounts/ignore/        put parties on (or take them off) the ignore list
    ledger/changes/                key changes of the last days, and which can still be undone
    ledger/changes/<id>/undo/      put back what a change replaced (72 hours)

Reading is for whoever may open فروش ۲; every write, and undo, only for
finance's people and the system admin (`LedgerManage`).
    ledger/preview/                read a «دفتر حساب» file, write nothing (older, per customer)
    ledger/import/                 replace a customer's ledger in a book (older, per customer)
    ledger/collections-import/     notes, marketers and figures from finance's workbook
    ledger/accounts/<id>/          one account settled: فاکتورها, دریافت‌ها, rows, checks
    ledger/customers/<id>/export/  one customer, both books, as a workbook
    ledger/accounts/<id>/adjustments/  finance's correction to a balance, with its reason
    ledger/adjustments/<id>/       change or remove one
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.audit import log as audit_log
from apps.core.models import AuditLog
from apps.crm.models import Customer
from apps.sales2 import ledger, ledger_history as history
from apps.sales2.models import LedgerAccount, LedgerAdjustment, LedgerBook, LedgerChange
from apps.sales2.permissions import LedgerManage, can_manage_ledger, customer_ids

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
BOOKS = (LedgerBook.MAIN, LedgerBook.SECOND)


def _book(raw, allow_all=False) -> str:
    raw = (raw or LedgerBook.MAIN).strip()
    if raw in BOOKS or (allow_all and raw == "all"):
        return raw
    raise ValidationError({"book": "دفتر نامعتبر است."})


def _whole_company(request) -> None:
    """Files and logs that name every party: not for one channel's reader."""
    if customer_ids(request.user) is not None:
        raise PermissionDenied("این بخش مطالبات همه‌ی کانال‌هاست و برای شما فقط کانال خودتان باز است.")


def _reach(request, customer_id) -> None:
    ids = customer_ids(request.user)
    if ids is not None and customer_id not in ids:
        raise PermissionDenied("این طرف حساب در کانال شما نیست.")


def _as_of(request) -> date:
    raw = request.query_params.get("as_of")
    if not raw:
        return timezone.localdate()
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        raise ValidationError({"as_of": "تاریخ نامعتبر است."})


def _months(request) -> int:
    try:
        return max(1, min(24, int(request.query_params.get("months") or 11)))
    except ValueError:
        return 11


def _s(v) -> str | None:
    return None if v is None else str(int(v))


def _iso(d) -> str | None:
    return d.isoformat() if d else None


def _row_json(r: dict) -> dict:
    return {
        **{k: r[k] for k in ("id", "customer", "name", "book", "code", "codes", "accounts", "note",
                             "marketer", "entries", "open_items", "issues", "reconciled", "has_ledger",
                             "account_codes", "ignored", "ignored_note")},
        "set_aside": _s(r["set_aside"]) if r["ignored"] else None,
        "set_aside_at": r["set_aside_at"].isoformat() if r["set_aside_at"] else None,
        "prior_balance": _s(r["prior_balance"]),
        "buckets": {k: _s(v) for k, v in r["buckets"].items()},
        "by_book": {k: _s(v) for k, v in r["by_book"].items()},
        "prepayment": _s(r["prepayment"]), "balance": _s(r["balance"]),
        "file_balance": _s(r["file_balance"]) if r["has_ledger"] else None,
        "adjustment": _s(r.get("adjustment") or 0),
        "adjustments": [{**x, "date": _iso(x["date"]), "amount": _s(x["amount"])} for x in r.get("adjustments", [])],
        "manual_balance": _s(r["manual_balance"]), "manual_as_of": _iso(r["manual_as_of"]),
        "oldest_open": _iso(r["oldest_open"]), "last_date": _iso(r["last_date"]),
    }


def _sources() -> list[dict]:
    """Per book: which آرپا file is in, when it was brought in, and how far it runs."""
    from django.db.models import Max

    out = []
    for b in BOOKS:
        qs = LedgerAccount.objects.filter(book=b, imported_at__isnull=False)
        latest = qs.order_by("-imported_at").first()
        agg = qs.aggregate(last=Max("last_date"))
        out.append({
            "book": b, "label": ledger.SECTION_LABEL[b],
            "file": latest.source_file if latest else "", "imported_at": latest.imported_at if latest else None,
            "last_date": _iso(agg["last"]), "accounts": qs.count(),
        })
    return out


class LedgerReceivablesView(APIView):
    permission_classes = [LedgerManage]

    def get(self, request):
        book = _book(request.query_params.get("book"), allow_all=True)
        as_of = _as_of(request)
        show_ignored = request.query_params.get("ignored") == "1"
        data = ledger.report(book, as_of, _months(request), ignored=show_ignored)
        rows = data["rows"]
        ignored_qs = ledger.accounts(book, ignored=True)
        ids = customer_ids(request.user)
        if ids is not None:
            rows = [r for r in rows if r["customer"] in ids]
            ignored_qs = [a for a in ignored_qs if a.customer_id in ids]
        ignored = {"count": len(ignored_qs),
                   "balance": _s(sum((ledger.aside_of(a) for a in ignored_qs), Decimal(0)))}
        finance_as_of = max(filter(None, (r["manual_as_of"] for r in rows)), default=None)
        q = request.query_params.get("q", "").strip()
        if q:
            rows = [r for r in rows if q in r["name"] or q == (r["code"] or "")]
        if request.query_params.get("open") == "1":
            rows = [r for r in rows if r["balance"] != 0 or not r["has_ledger"]]
        if request.query_params.get("not_in_finance") == "1":
            rows = [r for r in rows if r["manual_balance"] is None]
        keys = [c["key"] for c in data["columns"]]
        totals = {
            "buckets": {k: _s(sum((r["buckets"][k] for r in rows), Decimal(0))) for k in keys},
            "prepayment": _s(sum((r["prepayment"] for r in rows), Decimal(0))),
            "balance": _s(sum((r["balance"] for r in rows), Decimal(0))),
            "manual_balance": _s(sum((r["manual_balance"] or 0 for r in rows), Decimal(0))),
            "by_book": {b: _s(sum((r["by_book"].get(b, 0) for r in rows), Decimal(0))) for b in BOOKS},
        }
        return Response({
            "as_of": as_of.isoformat(), "book": book, "columns": data["columns"], "rows": [_row_json(r) for r in rows],
            "totals": totals,
            "counts": {
                "accounts": len(rows),
                "with_ledger": sum(1 for r in rows if r["has_ledger"]),
                "unreconciled": sum(1 for r in rows if r["has_ledger"] and not r["reconciled"]),
                "not_in_finance": sum(1 for r in rows if r["manual_balance"] is None and r["balance"] > 0)
                if finance_as_of else 0,
            },
            "ignored": ignored, "finance_as_of": _iso(finance_as_of),
            "sources": _sources(),
            "can_manage": can_manage_ledger(request.user),
            "books": [{"key": k, "label": v} for k, v in ledger.SECTION_LABEL.items()],
        })


class LedgerReceivablesExportView(APIView):
    permission_classes = [LedgerManage]

    def get(self, request):
        _whole_company(request)
        book = _book(request.query_params.get("book"), allow_all=True)
        as_of = _as_of(request)
        content = ledger.collections_workbook(book, as_of, _months(request))
        resp = HttpResponse(content, content_type=XLSX)
        resp["Content-Disposition"] = f'attachment; filename="vosouli-{book}-{ledger.jdate(as_of).replace("/", "")}.xlsx"'
        return resp


def _parsed_json(p: ledger.Parsed) -> dict:
    from collections import Counter

    kinds = Counter(r.kind for r in p.rows)
    last = next((r.balance for r in reversed(p.rows) if r.balance is not None), None)
    return {
        "rows": len(p.rows), "sheet": p.sheet,
        "first_date": _iso(p.first_date), "last_date": _iso(p.last_date),
        "opening": _s(p.opening),
        "debit": _s(sum((r.debit for r in p.rows), Decimal(0))),
        "credit": _s(sum((r.credit for r in p.rows), Decimal(0))),
        "file_balance": _s(last),
        "invoices": kinds.get("invoice", 0), "receipts": kinds.get("receipt", 0),
        "returns": kinds.get("return", 0), "other": kinds.get("other", 0),
    }


def _read(request) -> tuple[ledger.Parsed, str]:
    upload = request.FILES.get("file")
    if not upload:
        raise ValidationError({"file": "فایل «دفتر حساب» آرپا را انتخاب کنید."})
    try:
        return ledger.read_file(upload), upload.name
    except ledger.LedgerFileError as e:
        raise ValidationError({"file": str(e)})


class LedgerPreviewView(APIView):
    """What the file holds and who it is probably for; writes nothing."""

    permission_classes = [LedgerManage]

    def post(self, request):
        parsed, name = _read(request)
        book = _book(request.data.get("book"))
        out = {"file": name, "parsed": _parsed_json(parsed), "suggestions": ledger.suggest_customers(name)}
        cid = request.data.get("customer")
        if cid:
            existing = LedgerAccount.objects.filter(book=book, customer_id=cid).first()
            out["replaces"] = {
                "rows": existing.entries.count(), "imported_at": existing.imported_at,
                "last_date": _iso(existing.last_date), "source_file": existing.source_file,
            } if existing and existing.imported_at else None
        return Response(out)


class LedgerImportView(APIView):
    """Replace one customer's ledger in one book with the file's."""

    permission_classes = [LedgerManage]

    def post(self, request):
        parsed, name = _read(request)
        book = _book(request.data.get("book"))
        cid = request.data.get("customer")
        if not cid:
            raise ValidationError({"customer": "مشتری این دفتر را انتخاب کنید."})
        customer = get_object_or_404(Customer, pk=cid)
        acc = ledger.save(parsed, customer, book, request.user, name,
                          party_code=(request.data.get("party_code") or "").strip())
        a = ledger.analyse(acc)
        audit_log(request.user, acc, AuditLog.Action.IMPORT,
                  {"ledger_import": {"before": None, "after": f"{name}: {len(parsed.rows)} ردیف"}})
        return Response({
            "account": acc.pk, "customer": customer.pk, "name": customer.name_fa, "book": book,
            "parsed": _parsed_json(parsed), "balance": _s(a.balance), "reconciled": a.reconciled,
            "issues": [{"level": i.level, "message": i.message} for i in a.issues],
        })


class LedgerCollectionsImportView(APIView):
    """Bring «توضیحات»، «بازاریاب» and the hand-typed balances from «گزارش وصولی»."""

    permission_classes = [LedgerManage]

    def post(self, request):
        upload = request.FILES.get("file")
        if not upload:
            raise ValidationError({"file": "فایل «گزارش وصولی» را انتخاب کنید."})
        book = _book(request.data.get("book"))
        before = history.collections_snapshot()
        try:
            res = ledger.import_collections(upload, book)
        except ledger.LedgerFileError as e:
            raise ValidationError({"file": str(e)})
        # Rows no account took yet: a later آرپا import places them.
        before["pending"] = res.pending
        history.record(LedgerChange.Kind.COLLECTIONS_IMPORT,
                       f"«{upload.name}» — برگه‌ی {res.sheet}، {res.matched} ردیف (منتهی به {ledger.jdate(res.as_of)})",
                       request.user, "", before)
        return Response({
            "sheet": res.sheet, "as_of": _iso(res.as_of), "matched": res.matched, "created": res.created,
            "unmatched": [{"code": c, "name": n, "balance": b} for c, n, b in res.unmatched],
            "sheets": [{"sheet": x.sheet, "book": x.book, "matched": x.matched,
                        "unmatched": [{"code": c, "name": n, "balance": b} for c, n, b in x.unmatched]}
                       for x in res.sheets],
        })


def _book_parsed_json(p: ledger.BookParsed) -> dict:
    from collections import Counter

    by_code: Counter = Counter()
    bal_by_code: dict = {}
    for (code, _), a in p.accounts.items():
        by_code[code] += 1
        bal_by_code[code] = bal_by_code.get(code, Decimal(0)) + a.balance
    names = {code: a.account_name for (code, _), a in p.accounts.items()}
    return {
        "rows": p.rows, "parties": len(p.accounts),
        "first_date": _iso(p.first_date), "last_date": _iso(p.last_date),
        "debit": _s(p.debit), "credit": _s(p.credit),
        "file_balance": _s(p.file_balance), "computed_balance": _s(p.computed_balance),
        "reconciled": p.reconciled, "first_bad_row": p.first_bad_row,
        "accounts": [{"code": c, "name": names[c], "parties": n, "balance": _s(bal_by_code[c])}
                     for c, n in sorted(by_code.items())],
    }


class LedgerBookImportView(APIView):
    """
    A book's whole «بدهکاران تجاری» export (آرپا ‹ خروجی اکسل, .slk): every
    party's rows at once. With preview=1 the file is read and nothing saved.
    """

    permission_classes = [LedgerManage]

    def post(self, request):
        upload = request.FILES.get("file")
        if not upload:
            raise ValidationError({"file": "خروجی «بدهکاران تجاری» آرپا را انتخاب کنید."})
        book = _book(request.data.get("book"))
        try:
            parsed = ledger.parse_book(upload.read(), upload.name)
        except ledger.LedgerFileError as e:
            raise ValidationError({"file": str(e)})
        out = {"file": upload.name, "book": book, "parsed": _book_parsed_json(parsed)}
        if str(request.data.get("preview") or "") in ("1", "true"):
            out["replaces"] = LedgerAccount.objects.filter(book=book, imported_at__isnull=False).count()
            return Response(out)
        before = history.book_snapshot(book)
        res = ledger.save_book(parsed, book, request.user, upload.name)
        history.record(LedgerChange.Kind.BOOK_IMPORT,
                       f"{ledger.SECTION_LABEL[book]}: «{upload.name}» — {parsed.rows} ردیف، {res.accounts} طرف حساب "
                       f"(تا {ledger.jdate(parsed.last_date)})", request.user, book, before)
        anchor = LedgerAccount.objects.filter(book=book).order_by("pk").first()
        if anchor is not None:
            audit_log(request.user, anchor, AuditLog.Action.IMPORT,
                      {"ledger_book_import": {"before": None,
                                              "after": f"{ledger.BOOK_LABEL[book]} · {upload.name}: {parsed.rows} ردیف"}})
        out.update({"accounts": res.accounts, "created": res.created, "emptied": res.emptied,
                    "replaced_old": res.replaced_old, "linked": res.linked,
                    "finance_matched": res.finance_matched})
        return Response(out)


class LedgerIgnoreView(APIView):
    """
    Put parties on the ignore list, or take them off: {ids, ignored, note}.
    Setting aside keeps the balance of the moment; a party already set aside
    whose balance has moved on is set aside again at its new balance.
    """

    permission_classes = [LedgerManage]

    def post(self, request):
        ids = [int(i) for i in request.data.get("ids") or [] if str(i).isdigit()]
        if not ids:
            raise ValidationError({"ids": "حسابی انتخاب نشده."})
        flag = str(request.data.get("ignored", True)).lower() in ("1", "true")
        note = str(request.data.get("note") or "").strip()[:200]
        accs = list(LedgerAccount.objects.filter(pk__in=ids).prefetch_related("entries"))
        now_bal = {a.pk: ledger.set_aside_now(a) for a in accs} if flag else {}
        # Restoring: those on the list. Setting aside: those off it, and those
        # whose balance has moved on since (set aside again, at the new one).
        accs = [a for a in accs if ((not a.ignored or a.ignored_amount != now_bal[a.pk]) if flag else a.ignored)]
        if accs:
            names = "، ".join(sorted({a.name for a in accs}))
            history.record(LedgerChange.Kind.IGNORE if flag else LedgerChange.Kind.RESTORE,
                           f"{names}" + (f" — {note}" if note else ""), request.user, accs[0].book,
                           history.flags_snapshot(accs))
        changed = 0
        stamp = timezone.now()
        for acc in accs:
            was = acc.ignored
            if flag:
                acc.ignored, acc.ignored_amount, acc.ignored_at = True, now_bal[acc.pk], stamp
                acc.ignored_note = note or acc.ignored_note
            else:
                acc.ignored, acc.ignored_note, acc.ignored_amount, acc.ignored_at = False, "", None, None
            acc.save(update_fields=["ignored", "ignored_note", "ignored_amount", "ignored_at", "updated_at"])
            audit_log(request.user, acc, AuditLog.Action.UPDATE,
                      {"ignored": {"before": was, "after": flag}})
            changed += 1
        return Response({"changed": changed, "ignored": flag})


def _analysis_json(a: ledger.Analysis, as_of: date) -> dict:
    acc = a.account
    info = ledger.sales_invoices([acc.customer_id]) if acc.book == LedgerBook.MAIN and acc.customer_id else {}
    names = {i.key: (i.number or ("مانده قبل از دوره" if i.kind == "opening" else
                                  "اصلاح حسابدار" if i.kind == ledger.KIND_ADJUST else f"ردیف {i.row_no}"))
             for i in a.items}
    items = []
    for it in a.items:
        inv = info.get((acc.customer_id, it.number)) if it.kind == "invoice" else None
        due = inv["due_date"] if inv else None
        open_ = it.remaining > 0
        items.append({
            "key": it.key, "kind": it.kind, "number": it.number, "label": names[it.key],
            "date": _iso(it.date), "doc_no": it.doc_no, "amount": _s(it.amount), "paid": _s(it.paid),
            "returned": _s(it.returned), "remaining": _s(it.remaining), "settled_on": _iso(it.settled_on),
            "days_open": (as_of - it.date).days if open_ else None,
            "days_to_settle": (it.settled_on - it.date).days if it.settled_on else None,
            "due_date": _iso(due), "overdue_days": (as_of - due).days if open_ and due and as_of > due else None,
            "arpa_total": _s(inv["total"]) if inv else None, "salesperson": inv["owner"] if inv else "",
            "description": it.description,
            "payments": [{"date": _iso(p.date), "doc_no": p.doc_no, "amount": _s(p.amount),
                          "method": p.method, "how": p.how} for p in it.payments],
        })
    return {
        "account": {
            "id": acc.pk, "book": acc.book, "book_label": acc.get_book_display(), "customer": acc.customer_id,
            "customer_name": acc.customer.name_fa if acc.customer_id else "",
            "link_doubt": ledger.link_doubtful(acc, acc.customer.name_fa if acc.customer_id else ""),
            "suggestions": ledger.link_suggestions(acc) if not acc.customer_id or ledger.link_doubtful(
                acc, acc.customer.name_fa) else [],
            "name": acc.name, "party_code": acc.party_code, "party_name": acc.party_name,
            "account_code": acc.account_code, "ignored": acc.ignored, "ignored_note": acc.ignored_note,
            "note": acc.note, "marketer": acc.marketer,
            "source_file": acc.source_file, "imported_at": acc.imported_at,
            "first_date": _iso(acc.first_date), "last_date": _iso(acc.last_date), "opening": _s(acc.opening_rial),
            "manual_balance": _s(acc.manual_balance_rial), "manual_as_of": _iso(acc.manual_as_of),
        },
        "as_of": as_of.isoformat(),
        "balance": _s(a.balance), "file_balance": _s(a.file_balance), "prepayment": _s(a.prepayment),
        "arpa_balance": _s(a.arpa_balance), "adjustment": _s(a.adjustment),
        "adjustments": [_adjustment_json(x) for x in a.account.adjustments.select_related("created_by", "updated_by")],
        "reconciled": a.reconciled, "oldest_open": _iso(a.oldest_open),
        "issues": [{"level": i.level, "message": i.message, "row": i.row_no} for i in a.issues],
        "items": items,
        "credits": [{
            "date": _iso(c.date), "doc_no": c.doc_no, "fixed_no": c.fixed_no, "kind": c.kind, "method": c.method,
            "amount": _s(c.amount), "invoice_no": c.invoice_no, "cheque_count": c.cheque_count,
            "left": _s(c.left), "description": c.description,
            "allocations": [{"label": names.get(k, k), "amount": _s(v), "how": how} for k, v, how in c.allocations],
        } for c in a.credits],
        "rows": [{
            "row": e.row_no, "doc_no": e.doc_no, "fixed_no": e.fixed_no, "date": _iso(e.date),
            "debit": _s(e.debit_rial), "credit": _s(e.credit_rial), "balance": _s(bal),
            "file_balance": _s(e.file_balance_rial), "kind": e.kind, "invoice_no": e.invoice_no,
            "ticked": e.ticked, "description": e.description,
        } for e, bal in a.running],
    }


class LedgerAccountView(APIView):
    permission_classes = [LedgerManage]

    def get(self, request, pk):
        acc = get_object_or_404(LedgerAccount.objects.select_related("customer"), pk=pk)
        _reach(request, acc.customer_id)
        as_of = _as_of(request)
        return Response(_analysis_json(ledger.analyse(acc, as_of), as_of))

    def patch(self, request, pk):
        acc = get_object_or_404(LedgerAccount, pk=pk)
        before = {f: getattr(acc, f) for f in ("note", "marketer", "party_code", "ignored", "ignored_note")}
        if "customer" in request.data:
            # Which CRM customer this party is: link, change or unlink — the
            # system admin's job.
            from apps.crm.models import Customer
            from apps.sales2.permissions import is_system_admin

            if not is_system_admin(request.user):
                raise PermissionDenied("اتصال به مشتری CRM فقط با مدیر سامانه است.")

            cid = request.data.get("customer")
            new = get_object_or_404(Customer, pk=cid) if cid else None
            if (new.pk if new else None) != acc.customer_id:
                old = acc.customer.name_fa if acc.customer_id else "—"
                snap = history.edit_snapshot(acc, ("customer_id",))
                acc.customer = new
                acc.save(update_fields=["customer", "updated_at"])
                history.record(LedgerChange.Kind.EDIT,
                               f"{acc.name}: مشتری CRM {old} ← {new.name_fa if new else 'بدون اتصال'}",
                               request.user, acc.book, snap)
                audit_log(request.user, acc, AuditLog.Action.UPDATE,
                          {"customer": {"before": old, "after": new.name_fa if new else ""}})
        snap_flags = history.flags_snapshot([acc])
        snap_edit = history.edit_snapshot(acc, ("note", "marketer", "party_code", "ignored_note"))
        for f, n in (("note", 400), ("marketer", 100), ("party_code", 32), ("ignored_note", 200)):
            if f in request.data:
                setattr(acc, f, str(request.data.get(f) or "").strip()[:n])
        if "ignored" in request.data:
            acc.ignored = str(request.data.get("ignored")).lower() in ("1", "true")
            if acc.ignored and not before["ignored"]:
                acc.ignored_amount, acc.ignored_at = ledger.set_aside_now(acc), timezone.now()
            elif not acc.ignored:
                acc.ignored_note, acc.ignored_amount, acc.ignored_at = "", None, None
        acc.save()
        if before["ignored"] != acc.ignored:
            history.record(LedgerChange.Kind.IGNORE if acc.ignored else LedgerChange.Kind.RESTORE,
                           acc.name, request.user, acc.book, snap_flags)
        if any(before[f] != getattr(acc, f) for f in ("note", "marketer", "party_code")):
            history.record(LedgerChange.Kind.EDIT, f"{acc.name}: {acc.note or '—'}", request.user, acc.book, snap_edit)
        elif acc.ignored and before["ignored"] and before["ignored_note"] != acc.ignored_note:
            history.record(LedgerChange.Kind.EDIT, f"{acc.name} — چرا کنار گذاشته: {acc.ignored_note or '—'}",
                           request.user, acc.book, snap_edit)
        audit_log(request.user, acc, AuditLog.Action.UPDATE,
                  {f: {"before": before[f], "after": getattr(acc, f)} for f in before if before[f] != getattr(acc, f)})
        return Response({"id": acc.pk, "note": acc.note, "marketer": acc.marketer, "party_code": acc.party_code,
                         "ignored": acc.ignored, "ignored_note": acc.ignored_note, "customer": acc.customer_id,
                         "customer_name": acc.customer.name_fa if acc.customer_id else ""})

    def delete(self, request, pk):
        acc = get_object_or_404(LedgerAccount.objects.prefetch_related("entries", "adjustments"), pk=pk)
        history.record(LedgerChange.Kind.DELETE, f"{acc.get_book_display()} · {acc.name}", request.user, acc.book,
                       {"accounts": history.dump_accounts([acc])})
        audit_log(request.user, acc, AuditLog.Action.DELETE, {"entries": {"before": acc.entries.count(), "after": 0}})
        acc.delete()
        return Response(status=204)


def _adjustment_json(x: LedgerAdjustment) -> dict:
    who = x.updated_by or x.created_by
    return {"id": x.pk, "account": x.account_id, "date": _iso(x.date), "amount": _s(x.amount_rial),
            "reason": x.reason, "by": (who.get_full_name() or who.username) if who else "",
            "created_at": x.created_at, "updated_at": x.updated_at}


def _adjustment_input(data, current: LedgerAdjustment | None = None) -> dict:
    """{date, amount (signed: + owes more, − owes less), reason} — the reason is required."""
    out = {}
    if current is None or "amount" in data:
        try:
            amount = Decimal(str(data.get("amount")).replace(",", "").strip())
        except Exception:  # noqa: BLE001
            raise ValidationError({"amount": "مبلغ را به ریال بنویسید."})
        if not amount.is_finite() or amount == 0 or amount != amount.to_integral_value():
            raise ValidationError({"amount": "مبلغ باید عددی غیر صفر به ریال باشد."})
        out["amount_rial"] = amount
    if current is None or "reason" in data:
        reason = str(data.get("reason") or "").strip()
        if not reason:
            raise ValidationError({"reason": "دلیل این اصلاح را بنویسید."})
        out["reason"] = reason[:400]
    if current is None or "date" in data:
        raw = str(data.get("date") or "").strip()
        try:
            out["date"] = date.fromisoformat(raw) if raw else timezone.localdate()
        except ValueError:
            raise ValidationError({"date": "تاریخ نامعتبر است."})
    return out


def _adjustment_summary(acc: LedgerAccount, x: LedgerAdjustment, verb: str) -> str:
    sign = "اضافه" if x.amount_rial > 0 else "کم"
    return f"{acc.name}: {verb} — {abs(int(x.amount_rial)):,} ریال {sign} ({x.reason})"


class LedgerAdjustmentsView(APIView):
    """An account's corrections; POST adds one."""

    permission_classes = [LedgerManage]

    def get(self, request, pk):
        acc = get_object_or_404(LedgerAccount, pk=pk)
        _reach(request, acc.customer_id)
        return Response([_adjustment_json(x) for x in acc.adjustments.select_related("created_by", "updated_by")])

    def post(self, request, pk):
        acc = get_object_or_404(LedgerAccount, pk=pk)
        x = LedgerAdjustment.objects.create(account=acc, created_by=request.user, **_adjustment_input(request.data))
        history.record(LedgerChange.Kind.ADJUST, _adjustment_summary(acc, x, "اصلاح تازه"), request.user, acc.book,
                       {"pk": x.pk, "account": acc.pk, "before": None})
        audit_log(request.user, acc, AuditLog.Action.UPDATE,
                  {"adjustment": {"before": None, "after": f"{int(x.amount_rial):,} — {x.reason}"}})
        return Response(_adjustment_json(x), status=201)


class LedgerAdjustmentView(APIView):
    """Change one correction, or take it away. Either can be undone for 72 hours."""

    permission_classes = [LedgerManage]

    def patch(self, request, pk):
        x = get_object_or_404(LedgerAdjustment.objects.select_related("account"), pk=pk)
        before = history.dump_adjustment(x)
        old = f"{int(x.amount_rial):,} — {x.reason}"
        for f, v in _adjustment_input(request.data, x).items():
            setattr(x, f, v)
        x.updated_by = request.user
        x.save()
        history.record(LedgerChange.Kind.ADJUST, _adjustment_summary(x.account, x, "ویرایش اصلاح"), request.user,
                       x.account.book, {"pk": x.pk, "account": x.account_id, "before": before})
        audit_log(request.user, x.account, AuditLog.Action.UPDATE,
                  {"adjustment": {"before": old, "after": f"{int(x.amount_rial):,} — {x.reason}"}})
        return Response(_adjustment_json(x))

    def delete(self, request, pk):
        x = get_object_or_404(LedgerAdjustment.objects.select_related("account"), pk=pk)
        history.record(LedgerChange.Kind.ADJUST, _adjustment_summary(x.account, x, "حذف اصلاح"), request.user,
                       x.account.book, {"pk": x.pk, "account": x.account_id, "before": history.dump_adjustment(x)})
        audit_log(request.user, x.account, AuditLog.Action.UPDATE,
                  {"adjustment": {"before": f"{int(x.amount_rial):,} — {x.reason}", "after": None}})
        x.delete()
        return Response(status=204)


class LedgerCustomerExportView(APIView):
    permission_classes = [LedgerManage]

    def get(self, request, pk):
        customer = get_object_or_404(Customer, pk=pk)
        _reach(request, customer.pk)
        as_of = _as_of(request)
        resp = HttpResponse(ledger.customer_workbook(customer, as_of), content_type=XLSX)
        resp["Content-Disposition"] = f'attachment; filename="statement-{pk}-{ledger.jdate(as_of).replace("/", "")}.xlsx"'
        return resp


class LedgerChangesView(APIView):
    """The last 30 days of key changes, newest first; which can still be undone and until when."""

    permission_classes = [LedgerManage]

    def get(self, request):
        from datetime import timedelta

        _whole_company(request)
        history.prune()
        now = timezone.now()
        rows = LedgerChange.objects.filter(created_at__gte=now - timedelta(days=30)) \
            .select_related("user", "undone_by")[:200]
        manage = can_manage_ledger(request.user)

        def who(u):
            return (u.display_name_fa or u.get_username()) if u else ""

        return Response({
            "window_hours": int(LedgerChange.UNDO_WINDOW.total_seconds() // 3600),
            "can_manage": manage,
            "changes": [{
                "id": c.pk, "kind": c.kind, "kind_label": c.get_kind_display(), "book": c.book,
                "book_label": ledger.SECTION_LABEL.get(c.book, "") if c.book else "",
                "summary": c.summary, "created_at": c.created_at, "user": who(c.user),
                "undone_at": c.undone_at, "undone_by": who(c.undone_by),
                "undo_until": c.created_at + LedgerChange.UNDO_WINDOW,
                "undoable": manage and history.undoable(c, now),
                "blocked_by": (lambda b: b and b.pk)(history.blocking(c)) if c.undone_at is None else None,
            } for c in rows],
        })


class LedgerUndoView(APIView):
    """Put back what one change replaced."""

    permission_classes = [LedgerManage]

    def post(self, request, pk):
        change = get_object_or_404(LedgerChange, pk=pk)
        try:
            message = history.undo(change, request.user)
        except history.UndoError as e:
            raise ValidationError({"detail": str(e)})
        anchor = LedgerAccount.objects.order_by("pk").first()
        if anchor is not None:
            audit_log(request.user, anchor, AuditLog.Action.UPDATE,
                      {"ledger_undo": {"before": f"{change.get_kind_display()}: {change.summary}", "after": "برگشت"}})
        return Response({"id": change.pk, "message": message})
