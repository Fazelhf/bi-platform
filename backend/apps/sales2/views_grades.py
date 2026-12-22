"""گرید مشتری و شاخص‌های فروش — کتاب فروش، فصل ۱۲، ۱۶ و ۱۷."""
from __future__ import annotations

from django.db.models import Q
from django.shortcuts import get_object_or_404
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.audit import log as audit_log
from apps.core.models import AuditLog
from apps.crm.models import Customer
from apps.sales2 import grading, kpis
from apps.sales2.models import CustomerAccount
from apps.sales2.permissions import Sales2Access, customer_ids
from apps.sales2.views_pricing import _month


class GradesView(APIView):
    """Every customer who bought in the last year: score, its parts, suggested and approved grade."""

    permission_classes = [Sales2Access]

    def get(self, request):
        scores = grading.compute()
        accounts = {a.customer_id: a for a in CustomerAccount.objects.filter(
            Q(customer_id__in=list(scores)) | ~Q(grade="")).select_related("grade_set_by")}
        ids = set(scores) | set(accounts)
        mine = customer_ids(request.user)
        if mine is not None:
            ids &= mine
            scores = {k: v for k, v in scores.items() if k in ids}
        missing = ids - set(scores)
        if missing:
            scores.update(grading.compute(missing))
        customers = {c.id: c for c in Customer.objects.filter(pk__in=ids).select_related("owner")}
        q = (request.query_params.get("q") or "").strip()
        rows = []
        for cid, s in scores.items():
            c = customers.get(cid)
            if c is None or (q and q not in c.name_fa and q not in c.code):
                continue
            acc = accounts.get(cid)
            rows.append({
                "customer": cid, "name": c.name_fa, "code": c.code,
                "owner_name": c.owner.full_name_fa if c.owner else "",
                "score": s.total, "suggested": s.suggested,
                "parts": {k: round(v) for k, v in s.parts.items()}, "facts": s.facts,
                "grade": acc.grade if acc else "",
                "strategic_score": acc.strategic_score if acc else 50,
                "grade_score": acc.grade_score if acc else None,
                "grade_note": acc.grade_note if acc else "",
                "grade_set_at": acc.grade_set_at if acc else None,
                "grade_set_by": (acc.grade_set_by.get_full_name() or acc.grade_set_by.username)
                if acc and acc.grade_set_by else "",
            })
        rows.sort(key=lambda r: -r["score"])
        return Response({"weights": grading.weights(), "parts": grading.PARTS, "rows": rows})


class GradeSetView(APIView):
    """تأیید گرید — management sets the grade (and the strategic part of the score)."""

    permission_classes = [Sales2Access]

    def post(self, request, customer_id: int):
        customer = get_object_or_404(Customer, pk=customer_id)
        before = CustomerAccount.objects.filter(customer=customer).values_list("grade", flat=True).first() or ""
        strategic = request.data.get("strategic_score")
        acc = grading.set_grade(customer, request.user, request.data.get("grade", ""),
                                request.data.get("note", "") or "",
                                None if strategic in (None, "") else int(strategic))
        audit_log(request.user, acc, AuditLog.Action.UPDATE,
                  {"grade": {"before": before, "after": acc.grade}})
        s = grading.score_of(customer)
        return Response({"grade": acc.grade, "strategic_score": acc.strategic_score,
                         "score": s.total if s else None, "suggested": s.suggested if s else None})


class KpiView(APIView):
    permission_classes = [Sales2Access]

    def get(self, request):
        jy, jm = _month(request)
        return Response(kpis.report(jy, jm, request.user))


def analytics_scope(request):
    """(range, channel, rep, province) as the dashboard's address names them."""
    from django.utils import timezone

    from apps.core import jalali
    from apps.sales2 import analytics

    def ym(key, default):
        raw = request.query_params.get(key, "")
        try:
            y, m = (int(x) for x in raw.split("-"))
            if 1 <= m <= 12 and 1300 < y < 1600:
                return y, m
        except ValueError:
            pass
        return default

    # Unasked, the newest month that has a sale: on the first days of a month
    # the page opened on zeros, which read as «locked» rather than «not yet».
    to = ym("to", analytics.latest_month() or jalali.from_gregorian(timezone.localdate())[:2])
    frm = ym("from", to)
    if frm > to:
        frm, to = to, frm
    channel = request.query_params.get("channel", "all")
    if channel not in analytics.CHANNELS:
        channel = "all"

    def num(key):
        v = request.query_params.get(key, "")
        return int(v) if v.isdigit() else None

    from apps.sales2.permissions import scope_filter

    _, emp, own_ch = scope_filter(request.user)
    return analytics.Range(*frm, *to), own_ch or channel, emp or num("rep"), num("province")


class AnalyticsView(APIView):
    """
    داشبورد کانال‌ها — `?channel=all|team|b2b|organizational&from=1405-05&to=1405-08`
    (`&rep=<id>` for one کارشناس, `&province=<id>`). Defaults to this month.
    """

    permission_classes = [Sales2Access]
    #: `analytics/invoices/` — the documents behind a figure, same filters.
    list_mode = False
    #: Rows of that list; None for a file, which takes them all.
    limit = 300

    def get(self, request):
        from apps.sales2 import analytics

        rng, channel, rep, province = analytics_scope(request)
        if self.list_mode == "detail":
            return Response(analytics.detail(
                request.query_params.get("metric", "invoices"), rng, channel, rep, province))
        if self.list_mode:
            from datetime import date as _date

            q = request.query_params
            try:
                day = _date.fromisoformat(q.get("day", ""))
            except ValueError:
                day = None
            wd = int(q["weekday"]) if q.get("weekday", "").isdigit() else None
            return Response(analytics.invoice_list(
                rng, channel, rep, province, day=day,
                weekday=wd if wd is not None and wd < 7 else None,
                product=q.get("product", "")[:200], category=q.get("category", "")[:200],
                limit=self.limit))
        return Response({
            **analytics.report(rng, channel, rep, province),
            "months": analytics.available_months(),
        })
