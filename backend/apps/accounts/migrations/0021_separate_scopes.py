from django.db import migrations, models

CHOICES = [("own", "فقط خودش"), ("channel", "کانال فروش خودش"), ("all", "کل بخش فروش")]
SALES = ("sales_team", "sales_org", "sales_b2b")


def split(apps, schema_editor):
    """
    One setting used to decide فروش ۱, فروش ۲ and سفارش‌ها together. Each gets
    its own copy, so nobody's فروش pages change — except that «کل بخش فروش»
    no longer reaches another channel's orders.
    """
    for name in ("User", "RoleSalesScope"):
        model = apps.get_model("accounts", name)
        for row in model.objects.exclude(sales_scope=""):
            row.sales2_scope = row.sales_scope
            if not (row.sales_scope == "all" and row.department in SALES):
                row.orders_scope = row.sales_scope
            row.save(update_fields=["sales2_scope", "orders_scope"])


def field(label=None):
    extra = {"verbose_name": label} if label else {}
    return models.CharField(blank=True, choices=CHOICES, default="", max_length=16, **extra)


class Migration(migrations.Migration):

    dependencies = [("accounts", "0020_user_sales_scope_rolesalesscope")]

    operations = [
        migrations.RenameField("rolesalesscope", "scope", "sales_scope"),
        migrations.AlterField("rolesalesscope", "sales_scope", field()),
        migrations.AddField("rolesalesscope", "sales2_scope", field()),
        migrations.AddField("rolesalesscope", "orders_scope", field()),
        migrations.AlterField("user", "sales_scope", field("محدوده‌ی فروش ۱")),
        migrations.AddField("user", "sales2_scope", field("محدوده‌ی فروش ۲")),
        migrations.AddField("user", "orders_scope", field("محدوده‌ی سفارش‌ها")),
        migrations.RunPython(split, migrations.RunPython.noop),
    ]
