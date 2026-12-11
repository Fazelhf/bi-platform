"""
Sheets still waiting for مدیر فروش go to the head of their channel's sales
unit (roles.sales_manager_for with the channel). Before this, the signer was
read off the submitter's own seat, so a sheet مدیر سیستم typed in for a
کارشناس waited in his own کارتابل. Only rows not yet signed by مدیر فروش
move; anything already past that step keeps its history.
"""
from django.db import migrations

DEPT = {"team": "sales_team", "organizational": "sales_org", "b2b": "sales_b2b"}


def head_of(apps, channel):
    OrgUnit = apps.get_model("hr", "OrgUnit")
    User = apps.get_model("accounts", "User")
    for unit in OrgUnit.objects.filter(is_active=True, sales_channel=channel):
        while unit is not None:
            for p in unit.positions.filter(is_head=True).select_related("holder__user"):
                u = p.holder.user if p.holder_id else None
                if u and u.is_active:
                    return u
            unit = unit.parent
    dept = DEPT.get(channel)
    if dept:
        return User.objects.filter(is_active=True, role="manager", department=dept).first()
    return None


def forwards(apps, schema_editor):
    OrderSheet = apps.get_model("orders", "OrderSheet")
    heads = {}
    for sheet in OrderSheet.objects.filter(lines__stage="sales").distinct():
        if sheet.channel not in heads:
            heads[sheet.channel] = head_of(apps, sheet.channel)
        head = heads[sheet.channel]
        if head is not None and sheet.sales_manager_id != head.pk:
            sheet.sales_manager_id = head.pk
            sheet.save(update_fields=["sales_manager"])


class Migration(migrations.Migration):
    dependencies = [
        ("orders", "0002_dispatch_planned_on_alter_lineevent_action"),
        ("hr", "0001_initial"),
    ]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
