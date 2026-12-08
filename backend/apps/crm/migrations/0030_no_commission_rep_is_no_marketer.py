"""
«بازاریاب بدون پورسانت» invoices go to «فروش بدون بازاریاب».

The import used to leave their بازاریاب blank, so reports gave them to the
customer's owner or to nobody. Now `RepMatcher` reads that name as the sales
sheet's «فروش بدون بازاریاب» column; this does the same for the invoices
already loaded, their won deals and their فروش ۲ documents.
"""
from django.db import migrations

NO_REP = "بازاریاب بدون پورسانت"


def forwards(apps, schema_editor):
    from apps.crm.matching import fold

    DimEmployee = apps.get_model("sales", "DimEmployee")
    SalesInvoice = apps.get_model("crm", "SalesInvoice")
    Deal = apps.get_model("crm", "Deal")
    SalesDocument = apps.get_model("sales2", "SalesDocument")

    column = DimEmployee.objects.filter(code="no-marketer").first()
    if column is None:
        return
    mine = [
        (pk, code, deal_id)
        for pk, code, deal_id, row in SalesInvoice.objects.filter(owner__isnull=True)
        .values_list("pk", "code", "deal_id", "arpa_row").iterator()
        if fold((row or {}).get("نام بازاریاب")) == NO_REP
    ]
    if not mine:
        return
    SalesInvoice.objects.filter(pk__in=[m[0] for m in mine]).update(owner=column)
    Deal.objects.filter(pk__in=[m[2] for m in mine if m[2]]).update(owner=column)
    SalesDocument.objects.filter(external_ref__in=[f"arpa:{m[1]}" for m in mine]).update(salesperson=column)


class Migration(migrations.Migration):

    dependencies = [
        ("crm", "0029_own_company_invoices_fake"),
        ("sales", "0020_inquiries_db_default"),
        ("sales2", "0011_arpa_ledger"),
    ]

    operations = [
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
