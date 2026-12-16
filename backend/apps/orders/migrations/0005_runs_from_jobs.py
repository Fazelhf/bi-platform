"""
A job used to carry one line and one day itself; give it a run instead.

Changes no quantity and no output's own fields. An old output is tied to the
run only when it is of the same day and does not name the other shift; any
other stays without a run and goes on counting in its job exactly as before.
The old columns stay filled. `plan_migration_report` lists what did not match.
"""
from django.db import migrations
from django.db.models import Sum

CODE = {"صبح": "day", "عصر": "day", "روز": "day", "day": "day", "شب": "night", "night": "night"}


def code(text):
    return CODE.get((text or "").strip())


def forward(apps, schema_editor):
    Job = apps.get_model("orders", "ProductionJob")
    Run = apps.get_model("orders", "ProductionRun")
    Output = apps.get_model("orders", "JobOutput")

    def totals():
        return dict(Output.objects.order_by().values("job_id").annotate(s=Sum("qty")).values_list("job_id", "s"))

    before = totals()
    for job in Job.objects.filter(planned_date__isnull=False, machine__isnull=False, runs__isnull=True):
        same_day = list(Output.objects.filter(job=job, date=job.planned_date, run__isnull=True))
        named = {code(o.shift) for o in same_day} - {None}
        # The old plan had no shift: night only if that is all that was recorded.
        shift = "night" if named == {"night"} else "day"
        run = Run.objects.create(job=job, date=job.planned_date, machine_id=job.machine_id,
                                 shift=shift, sequence=job.sequence)
        ids = [o.pk for o in same_day if code(o.shift) in (None, shift)]
        Output.objects.filter(pk__in=ids).update(run=run)
    # A day without a line is not a run: back to the queue, day still on record.
    Job.objects.filter(status="scheduled", runs__isnull=True).update(status="queued")
    if totals() != before:
        raise RuntimeError("جمع تولید برنامه‌ها پس از مهاجرت عوض شد؛ مهاجرت برگردانده شد.")


def backward(apps, schema_editor):
    """Back to one slot per job: its first run. The outputs stay."""
    Job = apps.get_model("orders", "ProductionJob")
    Output = apps.get_model("orders", "JobOutput")
    Run = apps.get_model("orders", "ProductionRun")
    for job in Job.objects.all():
        run = job.runs.order_by("date", "shift", "id").first()
        if run:
            job.planned_date, job.machine_id, job.sequence = run.date, run.machine_id, run.sequence
            job.save(update_fields=["planned_date", "machine", "sequence"])
        elif job.status == "queued" and job.planned_date:
            job.status = "scheduled"
            job.save(update_fields=["status"])
    Output.objects.update(run=None)
    Run.objects.all().delete()


class Migration(migrations.Migration):

    dependencies = [("orders", "0004_production_runs")]

    operations = [migrations.RunPython(forward, backward)]
