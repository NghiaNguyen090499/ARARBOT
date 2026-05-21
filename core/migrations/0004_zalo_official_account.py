# Generated migration for Zalo Official Account model

from django.db import migrations, models
import uuid


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0003_conversation_metadata'),
    ]

    operations = [
        migrations.CreateModel(
            name='ZaloOfficialAccount',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('oa_id', models.CharField(db_index=True, help_text='Zalo Official Account ID', max_length=255, unique=True)),
                ('oa_name', models.CharField(blank=True, help_text='Display name of the OA', max_length=255)),
                ('oa_avatar', models.URLField(blank=True, help_text='Avatar URL of the OA', null=True)),
                ('app_id', models.CharField(help_text='Zalo App ID', max_length=255)),
                ('app_secret', models.CharField(help_text='Zalo App Secret Key', max_length=255)),
                ('access_token', models.TextField(blank=True, help_text='OAuth Access Token')),
                ('refresh_token', models.TextField(blank=True, help_text='OAuth Refresh Token')),
                ('token_expires_at', models.DateTimeField(blank=True, help_text='When the access token expires', null=True)),
                ('webhook_secret', models.CharField(blank=True, help_text='Secret key for webhook signature verification', max_length=255)),
                ('status', models.CharField(choices=[('active', 'Active'), ('expired', 'Token Expired'), ('revoked', 'Revoked'), ('error', 'Error')], default='active', max_length=20)),
                ('is_active', models.BooleanField(default=True, help_text='Enable/disable this OA')),
                ('metadata', models.JSONField(blank=True, default=dict, help_text='Additional OA information')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('last_sync_at', models.DateTimeField(blank=True, help_text='Last time OA info was synced', null=True)),
            ],
            options={
                'verbose_name': 'Zalo Official Account',
                'verbose_name_plural': 'Zalo Official Accounts',
                'ordering': ['-created_at'],
            },
        ),
        migrations.AddIndex(
            model_name='zaloofficialaccount',
            index=models.Index(fields=['oa_id'], name='core_zalooff_oa_id_idx'),
        ),
        migrations.AddIndex(
            model_name='zaloofficialaccount',
            index=models.Index(fields=['status', 'is_active'], name='core_zalooff_status_is_active_idx'),
        ),
    ]

