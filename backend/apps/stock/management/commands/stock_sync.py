"""Make انبار agree with the orders again — safe to run at any time."""
from django.core.management.base import BaseCommand

from apps.orders.models import JobOutput, OrderLine, Stage
from apps.stock.models import StockStore
from apps.stock.sync import sync_line, sync_output


class Command(BaseCommand):
    help = __doc__

    def handle(self, *args, **options):
        since = StockStore.objects.filter(live_at__isnull=False).order_by("live_at").values_list("live_at", flat=True).first()
        if since is None:
            self.stdout.write("no store is live")
            return
        outs = list(JobOutput.objects.filter(created_at__gte=since).values_list("pk", flat=True))
        for pk in outs:
            sync_output(pk)
        lines = list(OrderLine.objects.exclude(stage=Stage.DRAFT).values_list("pk", flat=True))
        for pk in lines:
            sync_line(pk)
        self.stdout.write(f"{len(outs)} outputs, {len(lines)} rows")
