"""
رول‌های نمابر مهر که وقتی خریدنی حساب می‌شدند شماره‌ی «PO» گرفته بودند:
کارخانه آن‌ها را می‌سازد، پس شماره‌ی بعدیِ سری «MO» را می‌گیرند.

The row's own history keeps the old number, so a paper that carries it can
still be traced. Labels and ribbons are bought in and stay «PO».
"""
import re

from django.db import migrations

BOUGHT_NAMES = ("لیبل", "ليبل", "ریبون", "ريبون")


def renumber(apps, schema_editor):
    Job = apps.get_model("orders", "ProductionJob")
    Counter = apps.get_model("orders", "Counter")
    jobs = Job.objects.filter(number__contains="PO-", line__item="roll").select_related("line").order_by("number")
    for job in jobs:
        m = re.fullmatch(r"(DEMO-)?PO-(\d{4})-\d+", job.number)
        if not m or any(n in job.line.product_label for n in BOUGHT_NAMES):
            continue
        demo, year = m.group(1) or "", int(m.group(2))
        # The same series `next_number` counts on.
        counter, _ = Counter.objects.get_or_create(prefix="MO-DEMO" if demo else "MO", jalali_year=year)
        counter.last_value += 1
        counter.save(update_fields=["last_value"])
        job.number = f"{demo}MO-{year}-{counter.last_value:04d}"
        job.save(update_fields=["number"])


class Migration(migrations.Migration):

    dependencies = [("orders", "0011_private_channel")]

    operations = [migrations.RunPython(renumber, migrations.RunPython.noop)]
