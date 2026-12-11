from django.apps import AppConfig


class Sales2Config(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.sales2"
    label = "sales2"
    verbose_name = "Sales 2 (فروش ۲)"

    def ready(self):
        from apps.crm.arpa_import import arpa_imported

        arpa_imported.connect(_sync_after_arpa, dispatch_uid="sales2-sync-after-arpa")

        # مطالبات is cached (apps.sales2.owed): any change to the ledger drops it.
        from django.db.models.signals import post_delete, post_save

        from apps.sales2.models import LedgerAccount, LedgerAdjustment, LedgerChange

        # Not LedgerEntry: a signal per row would slow every re-import; the
        # account and the change history are saved with each import anyway.
        for model in (LedgerAccount, LedgerAdjustment, LedgerChange):
            post_save.connect(_forget_owed, sender=model, dispatch_uid=f"sales2-owed-save-{model.__name__}")
            post_delete.connect(_forget_owed, sender=model, dispatch_uid=f"sales2-owed-del-{model.__name__}")


def _forget_owed(sender, **kwargs):
    from apps.sales2 import owed

    owed.forget()


def _sync_after_arpa(sender, **kwargs):
    """A committed آرپا import: copy what is new into فروش ۲ (see `cutover.sync`)."""
    from apps.sales2 import cutover

    report = cutover.sync()
    if report is None:
        return None
    return {"sales2": {
        "invoices": report.invoices, "returns": report.returns,
        "receipts": report.receipts, "receipts_updated": report.receipts_updated,
        "unmatched": len(report.unmatched),
        "cancelled": len(report.cancelled), "returns_linked": report.returns_linked,
    }}
