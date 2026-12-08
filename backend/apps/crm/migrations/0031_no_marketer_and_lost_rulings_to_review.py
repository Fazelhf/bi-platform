"""
Back to «بررسی فروش سوری»: what slipped past it.

* «بازاریاب بدون پورسانت» invoices that came with «مسوول فروش» filled in
  were counted as sales straight away (امید رایتی 524, 538, 545 …).
* Invoices a manager had ruled were counted again once آرپا filled the column
  in, and the ruling was lost (515, 520). Which way it went is no longer
  stored, so they are asked again.

The import now holds both (see `arpa_import.Importer.row`); this holds the
ones already loaded. Their won deals go, as a suspect invoice has none.
"""
from django.db import migrations
from django.db.models import Q


def forwards(apps, schema_editor):
    SalesInvoice = apps.get_model("crm", "SalesInvoice")
    Deal = apps.get_model("crm", "Deal")
    back = SalesInvoice.objects.filter(review="").filter(
        Q(owner__code="no-marketer") | Q(reviewed_by__isnull=False)
    )
    deal_ids = list(back.exclude(deal__isnull=True).values_list("deal_id", flat=True))
    back.update(review="suspect", channel="", deal=None, reviewed_by=None, reviewed_at=None)
    Deal.objects.filter(pk__in=deal_ids).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("crm", "0030_no_commission_rep_is_no_marketer"),
    ]

    operations = [
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
