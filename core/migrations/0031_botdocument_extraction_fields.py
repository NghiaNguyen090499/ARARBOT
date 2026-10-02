from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("core", "0030_externalintegration")]

    operations = [
        migrations.AddField(
            model_name="botdocument",
            name="extracted_text",
            field=models.TextField(blank=True, help_text="Nội dung text đã trích xuất để bot sử dụng"),
        ),
        migrations.AddField(
            model_name="botdocument",
            name="processing_error",
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name="botdocument",
            name="processing_status",
            field=models.CharField(choices=[("pending", "Pending"), ("ready", "Ready"), ("failed", "Failed")], default="pending", max_length=20),
        ),
    ]
