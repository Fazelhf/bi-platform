"""
Orders know nothing of انبار; it listens. A fault here must not stop an order
from being signed or sent, so it is logged and the row is made to agree the
next time it — or `manage.py stock_sync` — runs.
"""
import logging

from django.db import transaction
from django.db.models.signals import post_save
from django.dispatch import receiver

from apps.orders.models import Dispatch, JobOutput, OrderLine

log = logging.getLogger(__name__)


def _quietly(work, pk) -> None:
    try:
        with transaction.atomic():
            work(pk)
    except Exception:
        log.exception("stock sync failed: %s %s", work.__name__, pk)


@receiver(post_save, sender=Dispatch, dispatch_uid="stock_load")
def on_load(instance, raw=False, **_):
    from apps.stock.sync import sync_line

    if not raw:
        _quietly(sync_line, instance.line_id)


@receiver(post_save, sender=OrderLine, dispatch_uid="stock_line")
def on_line(instance, raw=False, created=False, **_):
    from apps.stock.sync import sync_line

    if not raw and not created:
        _quietly(sync_line, instance.pk)


@receiver(post_save, sender=JobOutput, dispatch_uid="stock_output")
def on_output(instance, raw=False, **_):
    from apps.stock.sync import sync_output

    if not raw:
        _quietly(sync_output, instance.pk)
