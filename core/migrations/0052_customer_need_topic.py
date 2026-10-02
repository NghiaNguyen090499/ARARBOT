from django.db import migrations, models


class Migration(migrations.Migration):
    """Chủ đề nhu cầu do LLM phân loại, lưu trên hồ sơ khách (core/need_topics.py)."""

    dependencies = [
        ('core', '0051_sales_customer_phone_per_company'),
    ]

    operations = [
        migrations.AddField(
            model_name='customer',
            name='need_topic',
            field=models.CharField(blank=True, db_index=True, max_length=50),
        ),
        migrations.AddField(
            model_name='customer',
            name='body_region',
            field=models.CharField(blank=True, max_length=50),
        ),
        migrations.AddField(
            model_name='customer',
            name='need_topic_source',
            field=models.CharField(blank=True, help_text="'llm' hoặc 'rules' (dự phòng khi gọi mô hình lỗi — sẽ được phân loại lại)", max_length=10),
        ),
        migrations.AddField(
            model_name='customer',
            name='need_topic_hash',
            field=models.CharField(blank=True, help_text='Băm của needs_latest + bộ chủ đề lúc phân loại; lệch nghĩa là phải phân loại lại', max_length=16),
        ),
        migrations.AddField(
            model_name='customer',
            name='need_topic_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddIndex(
            model_name='customer',
            index=models.Index(fields=['company', 'need_topic'], name='core_cust_company_topic_idx'),
        ),
    ]
