import django.db.models.deletion
import django.utils.timezone
import uuid
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0049_marketinglead'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='MessageDraft',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('session_id', models.CharField(db_index=True, help_text='FK tới Conversation qua session_id, giống Message.', max_length=255)),
                ('channel', models.CharField(default='facebook', max_length=50)),
                ('source_text', models.TextField(blank=True, help_text='Câu khách hỏi, chép lại để danh sách nháp không phải join Message.')),
                ('original_text', models.TextField(help_text='Nguyên văn AI sinh ra, không bao giờ ghi đè.')),
                ('edited_text', models.TextField(blank=True, help_text='Bản nhân viên sửa trước khi gửi.')),
                ('status', models.CharField(choices=[('pending', 'Chờ duyệt'), ('approved', 'Đã duyệt & gửi'), ('edited', 'Sửa rồi gửi'), ('rejected', 'Bỏ qua'), ('stale', 'Khách đã nhắn thêm'), ('expired', 'Quá hạn'), ('failed', 'Gửi lỗi')], db_index=True, default='pending', max_length=20)),
                ('stale_reason', models.CharField(blank=True, help_text='Vì sao nháp không còn hợp lệ (khách nhắn thêm, quá hạn...).', max_length=255)),
                ('reviewed_at', models.DateTimeField(blank=True, null=True)),
                ('error', models.TextField(blank=True, help_text='Lỗi kênh trả về nếu gửi thất bại.')),
                ('ai_meta', models.JSONField(blank=True, default=dict, help_text='Ngữ cảnh lúc sinh nháp: intent, stop_bot, page_id, mid gốc...')),
                ('created_at', models.DateTimeField(db_index=True, default=django.utils.timezone.now)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('company', models.ForeignKey(blank=True, help_text='Công ty sở hữu nháp. Denormalize từ Conversation để lọc rẻ.', null=True, on_delete=django.db.models.deletion.CASCADE, related_name='message_drafts', to='core.company')),
                ('reviewed_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='reviewed_drafts', to=settings.AUTH_USER_MODEL)),
                ('sent_message', models.ForeignKey(blank=True, help_text='Tin đã gửi cho khách sau khi duyệt.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='approved_drafts', to='core.message')),
                ('source_message', models.ForeignKey(blank=True, help_text='Tin của khách đã kích hoạt nháp này.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='drafts', to='core.message')),
            ],
            options={
                'verbose_name': 'Nháp chờ duyệt',
                'verbose_name_plural': 'Nháp chờ duyệt',
                'ordering': ['-created_at'],
            },
        ),
        migrations.AddIndex(
            model_name='messagedraft',
            index=models.Index(fields=['session_id', '-created_at'], name='core_messag_session_53ff49_idx'),
        ),
        migrations.AddIndex(
            model_name='messagedraft',
            index=models.Index(fields=['company', 'status', '-created_at'], name='core_messag_company_b80ca7_idx'),
        ),
        migrations.AddIndex(
            model_name='messagedraft',
            index=models.Index(fields=['status', '-created_at'], name='core_messag_status_9a1987_idx'),
        ),
    ]
