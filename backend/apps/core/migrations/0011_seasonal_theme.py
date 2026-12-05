from django.db import migrations, models


def carry_over(apps, schema_editor):
    """A company that already switched Christmas on keeps it."""
    SiteSetting = apps.get_model("core", "SiteSetting")
    SiteSetting.objects.filter(xmas_theme=True).update(seasonal_theme="xmas")


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0010_site_xmas_theme"),
    ]

    operations = [
        migrations.AddField(
            model_name="sitesetting",
            name="seasonal_theme",
            field=models.CharField(
                choices=[("off", "خاموش"), ("xmas", "کریسمس و سال نو"), ("snow", "بارش برف"), ("rain", "بارش باران"), ("yalda", "شب یلدا")],
                default="off", help_text="تم مناسبتی برای همه", max_length=8,
            ),
        ),
        migrations.RunPython(carry_over, migrations.RunPython.noop),
        migrations.RemoveField(model_name="sitesetting", name="xmas_theme"),
    ]
