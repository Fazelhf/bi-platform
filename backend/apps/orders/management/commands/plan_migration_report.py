"""
What the move to production runs (orders 0008 and 0009) meets in this
database. Reads only, and only columns that exist on both sides of the
migration — run it before, keep the output, run it again after: the totals
at the top must be the same.

    python manage.py plan_migration_report
"""
from collections import defaultdict

from django.core.management.base import BaseCommand
from django.db.models import Count, Sum

from apps.orders.models import Dispatch, JobOutput, OrderLine, ProductionJob
from apps.orders.planning import shift_code

OPEN = ["queued", "scheduled", "running"]


class Command(BaseCommand):
    help = "Read-only check of production jobs and outputs around the runs migration."

    def handle(self, *args, **opts):
        jobs = {j["id"]: j for j in ProductionJob.objects.order_by("id").values(
            "id", "number", "line_id", "qty", "status", "machine_id", "planned_date")}
        outs = list(JobOutput.objects.order_by("id").values("id", "job_id", "date", "qty", "shift"))
        made, by_job = defaultdict(int), defaultdict(list)
        for o in outs:
            made[o["job_id"]] += o["qty"]
            by_job[o["job_id"]].append(o)
        lines = {x["id"]: x for x in OrderLine.objects.filter(stage="execution").values(
            "id", "row", "sheet__number", "rolls")}

        loads = Dispatch.objects.exclude(status="cancelled").order_by()
        self.stdout.write("== جمع‌ها (قبل و بعد باید یکی باشد)")
        self.stdout.write(f"برنامه‌ها: {len(jobs)} · مقدار: {sum(j['qty'] for j in jobs.values())}")
        self.stdout.write(f"ثبت‌های تولید: {len(outs)} · جمع: {sum(made.values())}")
        self.stdout.write(f"بارهای زنده: {loads.count()} · جمع: {loads.aggregate(s=Sum('qty'))['s'] or 0}")

        def name(j):
            return f"{j['number'] or j['id']} ({j['status']}، {made[j['id']]} از {j['qty']})"

        dup = ProductionJob.objects.filter(status__in=OPEN).order_by().values("line_id") \
            .annotate(n=Count("id")).filter(n__gt=1).values_list("line_id", flat=True)
        self.section("ردیف‌های با بیش از یک برنامه‌ی باز — جلوی مهاجرت را می‌گیرد", [f"ردیف {x}" for x in dup])
        self.section("برنامه‌های تاریخ‌دار بدون خط — تاریخ، موعد می‌ماند و نوبتی ساخته نمی‌شود",
                     [name(j) for j in jobs.values() if j["planned_date"] and not j["machine_id"]])
        self.section("برنامه‌های لغوشده‌ای که تولید دارند",
                     [name(j) for j in jobs.values() if j["status"] == "cancelled" and made[j["id"]]])
        self.section("تولید بیش از مقدار برنامه", [name(j) for j in jobs.values() if made[j["id"]] > j["qty"]])

        loose = []
        for j in jobs.values():
            # The run the migration makes for this job, worked out the same way.
            day = [o for o in by_job[j["id"]] if j["machine_id"] and o["date"] == j["planned_date"]]
            shift = "night" if {shift_code(o["shift"]) for o in day} - {None} == {"night"} else "day"
            tied = {o["id"] for o in day if shift_code(o["shift"]) in (None, shift)}
            loose += [f"{j['number'] or j['id']}: {o['qty']} در {o['date']}" + (f" ({o['shift']})" if o["shift"] else "")
                      for o in by_job[j["id"]] if o["id"] not in tied]
        self.section("ثبت‌هایی که به نوبتی وصل نمی‌شوند — در جمع برنامه می‌مانند", loose)

        def per_line(qs):
            return dict(qs.values("line_id").annotate(s=Sum("qty")).values_list("line_id", "s"))

        from_prod, all_sent = per_line(loads.filter(from_production=True)), per_line(loads)
        by_line = defaultdict(int)
        for j in jobs.values():
            by_line[j["line_id"]] += made[j["id"]]
        open_lines = {j["line_id"] for j in jobs.values() if j["status"] in OPEN}

        def row(x):
            return f"{x['sheet__number']} ردیف {x['row']}"

        self.section("تولیدشده ولی هنوز آماده‌ی ارسال نشده — با ثبت یا پایان بعدی آماده می‌شود",
                     [f"{row(x)}: {by_line[i] - from_prod.get(i, 0)} رول" for i, x in lines.items()
                      if by_line[i] > from_prod.get(i, 0)])
        self.section("سفارش‌های در حال اجرا که کسری‌شان تازه دیده می‌شود",
                     [f"{row(x)}: {x['rolls'] - all_sent.get(i, 0)} رول" for i, x in lines.items()
                      if i not in open_lines and x["rolls"] > all_sent.get(i, 0)])

    def section(self, title, rows):
        self.stdout.write(f"\n== {title}: {len(rows)}")
        for r in rows:
            self.stdout.write(f"  - {r}")
