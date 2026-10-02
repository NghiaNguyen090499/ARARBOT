import json
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .admin_models import Company, UserRole
from .automation import run_automations
from .models import AutomationRule, BotDocument, Conversation, FlowiseLog, Message
from .tasks import process_bot_document_task


User = get_user_model()


class KnowledgeProcessingTaskTests(TestCase):
    @patch('core.tasks.close_old_connections')
    def test_task_processes_current_document_idempotently(self, _mocked_close):
        company = Company.objects.create(name='Task Co', code='TASK_CO')
        document = BotDocument.objects.create(
            company=company,
            name='Chính sách',
            type='text',
            extracted_text='Bảo hành chính hãng 12 tháng.',
            processing_status='pending',
        )

        first = process_bot_document_task.run(str(document.id))
        second = process_bot_document_task.run(str(document.id))
        document.refresh_from_db()

        self.assertEqual(first['status'], 'ready')
        self.assertEqual(second['status'], 'ready')
        self.assertEqual(document.processing_status, 'ready')
        self.assertIn('12 tháng', document.extracted_text)


class AutomationOutboundSecurityTests(TestCase):
    @override_settings(
        AUTOMATION_WEBHOOK_ALLOWED_SCHEMES=('http', 'https'),
        AUTOMATION_WEBHOOK_ALLOWED_HOSTS=[],
        AUTOMATION_WEBHOOK_ALLOW_PRIVATE_HOSTS=False,
    )
    @patch('requests.post')
    def test_private_webhook_is_blocked_before_request(self, mocked_post):
        company = Company.objects.create(name='Automation Co', code='AUTOMATION_CO')
        conversation = Conversation.objects.create(
            company=company,
            session_id='web:ssrf',
            channel='web',
            user_id='ssrf',
        )
        rule = AutomationRule.objects.create(
            company=company,
            name='Webhook nội bộ',
            trigger=AutomationRule.TRIGGER_MESSAGE_IN,
            actions=[{'type': 'notify_webhook', 'url': 'http://127.0.0.1/admin'}],
        )
        message = Message.objects.create(
            session_id=conversation.session_id,
            direction='in',
            type='text',
            text='xin chào',
            ts=timezone.now(),
        )

        runs = run_automations(
            AutomationRule.TRIGGER_MESSAGE_IN,
            conversation,
            message=message,
        )

        self.assertEqual(len(runs), 1)
        self.assertFalse(runs[0].results[0]['ok'])
        self.assertIn('Webhook bị chặn', runs[0].results[0]['detail'])
        mocked_post.assert_not_called()
        rule.refresh_from_db()
        self.assertEqual(rule.run_count, 1)


class FlowiseReplaySecurityTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='Replay Co', code='REPLAY_CO')
        self.manager = User.objects.create_user(
            username='replay-manager@example.com',
            email='replay-manager@example.com',
            password='safe-password',
        )
        self.viewer = User.objects.create_user(
            username='replay-viewer@example.com',
            email='replay-viewer@example.com',
            password='safe-password',
        )
        UserRole.objects.create(user=self.manager, company=self.company, role='manager')
        UserRole.objects.create(user=self.viewer, company=self.company, role='viewer')
        self.log = FlowiseLog.objects.create(
            company=self.company,
            session_id='web:replay',
            channel='web',
            question='Xin chào',
        )

    def test_replay_requires_manage_permission(self):
        self.client.force_login(self.viewer)

        response = self.client.post(
            reverse('flowise_log_replay', args=[self.log.id]),
            data=json.dumps({'question': 'Thử lại'}),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 403)

    def test_replay_is_csrf_protected(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.manager)

        response = client.post(
            reverse('flowise_log_replay', args=[self.log.id]),
            data=json.dumps({'question': 'Thử lại'}),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 403)
