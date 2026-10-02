import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    """Tóm tắt lịch sử khách hàng (core/customer_summary.py)."""

    dependencies = [
        ('core', '0052_customer_need_topic'),
    ]

    operations = [
        migrations.AddField(
            model_name='customer',
            name='history_summary',
            field=models.JSONField(blank=True, default=dict),
        ),
        migrations.AddField(
            model_name='customer',
            name='history_summary_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='customer',
            name='history_summary_until',
            field=models.DateTimeField(blank=True, help_text='Mốc tin nhắn cuối cùng đã được đưa vào bản tóm tắt', null=True),
        ),
        migrations.AddField(
            model_name='customer',
            name='history_summary_messages',
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.CreateModel(
            name='CustomerSummarySnapshot',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('data', models.JSONField(default=dict)),
                ('until', models.DateTimeField(blank=True, help_text='Tin nhắn cuối cùng có trong bản này', null=True)),
                ('messages_added', models.PositiveIntegerField(default=0)),
                ('model', models.CharField(blank=True, max_length=120)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('customer', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='summary_snapshots', to='core.customer')),
            ],
            options={
                'ordering': ['-created_at'],
                'indexes': [models.Index(fields=['customer', '-created_at'], name='core_custsum_cust_created_idx')],
            },
        ),
    ]
