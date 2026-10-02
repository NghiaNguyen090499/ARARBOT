# Generated manually for generic company external API integrations.

from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion
import uuid


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('core', '0029_kpi_event_cost_tracking'),
    ]

    operations = [
        migrations.CreateModel(
            name='ExternalIntegration',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('name', models.CharField(help_text='Display name', max_length=255)),
                ('provider', models.CharField(choices=[('flowise', 'Flowise'), ('crm', 'CRM'), ('erp', 'ERP'), ('inventory', 'Inventory'), ('order', 'Order'), ('shipping', 'Shipping'), ('payment', 'Payment'), ('google_sheets', 'Google Sheets'), ('webhook', 'Webhook'), ('custom', 'Custom API')], default='custom', max_length=50)),
                ('purpose', models.CharField(choices=[('chatbot', 'Chatbot'), ('customer_sync', 'Customer sync'), ('order_lookup', 'Order lookup'), ('inventory_lookup', 'Inventory lookup'), ('lead_push', 'Lead push'), ('notification', 'Notification'), ('reporting', 'Reporting'), ('custom', 'Custom')], default='custom', max_length=50)),
                ('description', models.TextField(blank=True)),
                ('base_url', models.URLField(help_text='Base API URL', max_length=1024)),
                ('health_check_path', models.CharField(blank=True, help_text='Optional path appended to base_url when testing this integration', max_length=512)),
                ('health_check_method', models.CharField(choices=[('GET', 'GET'), ('POST', 'POST')], default='GET', max_length=10)),
                ('auth_type', models.CharField(choices=[('none', 'No authentication'), ('bearer', 'Bearer token'), ('api_key', 'API key header'), ('basic', 'Basic authentication'), ('custom_headers', 'Custom headers')], default='none', max_length=30)),
                ('auth_key_name', models.CharField(blank=True, help_text='Header name for API key auth, or username for Basic auth', max_length=255)),
                ('auth_secret', models.TextField(blank=True, help_text='Token, API key, or Basic auth password')),
                ('extra_headers', models.JSONField(blank=True, default=dict)),
                ('config', models.JSONField(blank=True, default=dict)),
                ('is_active', models.BooleanField(default=True)),
                ('status', models.CharField(choices=[('unchecked', 'Unchecked'), ('ok', 'OK'), ('error', 'Error'), ('disabled', 'Disabled')], default='unchecked', max_length=20)),
                ('last_checked_at', models.DateTimeField(blank=True, null=True)),
                ('last_status_code', models.PositiveIntegerField(blank=True, null=True)),
                ('last_error', models.TextField(blank=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('company', models.ForeignKey(help_text='Company that owns this external API integration', on_delete=django.db.models.deletion.CASCADE, related_name='external_integrations', to='core.company')),
                ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='created_external_integrations', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'verbose_name': 'External Integration',
                'verbose_name_plural': 'External Integrations',
                'ordering': ['provider', 'purpose', 'name'],
                'indexes': [
                    models.Index(fields=['company', 'provider', 'purpose'], name='core_extern_company_fa6bf8_idx'),
                    models.Index(fields=['company', 'is_active'], name='core_extern_company_9898d4_idx'),
                    models.Index(fields=['status', '-updated_at'], name='core_extern_status_4f8f52_idx'),
                ],
            },
        ),
    ]
