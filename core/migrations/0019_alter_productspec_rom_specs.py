from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0018_flowiseintentrecord"),
    ]

    operations = [
        migrations.AlterField(
            model_name="productspec",
            name="rom_specs",
            field=models.TextField(
                blank=True,
                help_text="Dung lượng bộ nhớ trong",
                null=True,
            ),
        ),
    ]

