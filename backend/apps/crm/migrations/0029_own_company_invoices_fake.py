"""
Invoices the company issued to itself are فروش سوری.

Two of them in the second book (536 and 556, «کاغذ حساس نمابر مهر») carried
«گروه فروش همکار» as مسوول فروش and so were counted as sales. The import now
rules such invoices fake on arrival; this rules the ones already loaded, and
takes away the won deal each of them was given.
"""
from django.db import migrations
from django.utils import timezone

OWN_COMPANY = "کاغذ حساس نمابر مهر"


def forwards(apps, schema_editor):
    from apps.crm.matching import fold

    SalesInvoice = apps.get_model("crm", "SalesInvoice")
    Deal = apps.get_model("crm", "Deal")
    own = [
        inv for inv in SalesInvoice.objects.filter(party_name__contains="نمابر")
        .exclude(review="fake")
        if OWN_COMPANY in fold(inv.party_name)
    ]
    deal_ids = [inv.deal_id for inv in own if inv.deal_id]
    SalesInvoice.objects.filter(pk__in=[inv.pk for inv in own]).update(
        review="fake", channel="", deal=None, reviewed_at=timezone.now(),
    )
    Deal.objects.filter(pk__in=deal_ids).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("crm", "0028_invoice_line_cost"),
    ]

    operations = [
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
