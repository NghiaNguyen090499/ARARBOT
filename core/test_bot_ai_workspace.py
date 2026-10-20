from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .admin_models import Company, UserRole
from .models import (
    AutomationRule,
    BotConfig,
    BotDocument,
    CompanyIntent,
    FlowiseIntentRecord,
    FlowiseLog,
    IntentExample,
)


class BotAIWorkspaceTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.user = user_model.objects.create_user(
            username='workspace-admin@example.com',
            email='workspace-admin@example.com',
            password='test-password',
        )
        self.company = Company.objects.create(
            name='Workspace Demo',
            code='WORKSPACE_DEMO',
            created_by=self.user,
        )
        UserRole.objects.create(
            user=self.user,
            company=self.company,
            role='admin',
            created_by=self.user,
        )

    def test_anonymous_user_is_redirected(self):
        response = self.client.get(reverse('bot_ai_hub'))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse('login'), response.url)

    def test_empty_workspace_shows_guided_next_step(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse('bot_ai_hub'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Trung tâm điều khiển AI')
        self.assertContains(response, 'Tiếp theo: Cấu hình bot')
        self.assertContains(response, '0%')
        self.assertContains(response, 'Duyệt cách bot hiểu khách')

    def test_ready_workspace_reports_all_four_steps(self):
        bot = BotConfig.objects.create(
            company=self.company,
            name='Bot Website',
            channel='web',
            prompt='Bạn là trợ lý của Workspace Demo.',
            is_active=True,
        )
        BotDocument.objects.create(
            company=self.company,
            bot_config=bot,
            name='Chính sách',
            type='text',
            extracted_text='Bảo hành trong 12 tháng.',
            processing_status='ready',
            is_active=True,
        )
        intent = CompanyIntent.objects.create(
            company=self.company,
            key='bao-hanh',
            name='Hỏi bảo hành',
            status=CompanyIntent.STATUS_PUBLISHED,
            enabled=True,
        )
        IntentExample.objects.create(
            intent=intent,
            text='Sản phẩm được bảo hành bao lâu?',
            approved=True,
        )
        AutomationRule.objects.create(
            company=self.company,
            name='Chuyển người khi bot không chắc',
            trigger=AutomationRule.TRIGGER_BOT_UNSURE,
            actions=[{'type': 'handoff'}],
            is_active=True,
            created_by=self.user,
        )
        FlowiseIntentRecord.objects.create(
            company=self.company,
            session_id='web:test-session',
            intent='bao-hanh',
            review_status=FlowiseIntentRecord.REVIEW_STATUS_PENDING,
        )
        FlowiseLog.objects.create(
            company=self.company,
            session_id='web:test-session',
            channel='web',
            question='Bảo hành bao lâu?',
            response_text='Sản phẩm được bảo hành 12 tháng.',
        )

        self.client.force_login(self.user)
        response = self.client.get(reverse('bot_ai_hub'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '4/4 bước đã sẵn sàng')
        self.assertContains(response, '100%')
        self.assertEqual(response.context['pending_reviews'], 1)
        self.assertEqual(response.context['recent_logs'], 1)

    def test_workspace_navigation_is_shared_by_feature_pages(self):
        self.client.force_login(self.user)
        for route_name in (
            'bot_ai_hub',
            'bot_settings',
            'knowledge_hub',
            'automation_hub',
            'intent_studio',
            'flowise_intents',
            'flowise_logs',
        ):
            with self.subTest(route_name=route_name):
                response = self.client.get(reverse(route_name))
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, 'aria-label="Điều hướng Bot và AI"')


class LoginExperienceTests(TestCase):
    def test_login_page_uses_ararbot_identity(self):
        response = self.client.get(reverse('login'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Đăng nhập ARARBOT')
        self.assertContains(response, 'Email công việc')
        self.assertContains(response, 'auth-layout')

    def test_login_page_ignores_the_collapsed_sidebar_flag(self):
        """Cờ thu gọn sidebar còn trong localStorage từng ép trang đăng nhập vào cột 68px."""
        from pathlib import Path

        response = self.client.get(reverse('login'))
        self.assertNotContains(response, "getItem('araSideCollapsed')")

        css = (Path(__file__).resolve().parent / 'static/css/app-shell.css').read_text(encoding='utf-8')
        self.assertIn('.app-shell.app-shell--noside.side-collapsed', css)
