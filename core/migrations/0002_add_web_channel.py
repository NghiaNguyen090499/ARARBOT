# Generated manually to add web channel support

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0001_initial'),
    ]

    operations = [
        migrations.AlterField(
            model_name='conversation',
            name='channel',
            field=models.CharField(
                choices=[
                    ('facebook', 'Facebook'),
                    ('zalo', 'Zalo'),
                    ('web', 'Web')
                ],
                max_length=50
            ),
        ),
    ]

