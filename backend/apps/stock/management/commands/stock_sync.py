"""Make انبار agree with the orders again — safe to run at any time."""
from django.core.management.base import BaseCommand

from apps.stock.sync import catch_up


class Command(BaseCommand):
    help = __doc__

    def handle(self, *args, **options):
        outs, lines = catch_up()
        self.stdout.write(f"{outs} outputs, {lines} rows" if lines else "انبار خاموش است یا هنوز شروع نشده")
